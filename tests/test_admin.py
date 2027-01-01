"""Der Admin-Reiter. Nichts hier schaltet, löscht oder verbindet wirklich: Programme sind Attrappen, und gelöscht
wird nur in Wegwerf-Ordnern."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("CCCLAU_DIR", "/nirgends")
os.environ["CLAU_RECHNER_ARBEIT"] = tempfile.mkdtemp()
os.environ["CLAU_RECHNER_ZIELE"] = "tablet"

import app as A              # noqa: E402
import rechner_geraet as G   # noqa: E402


class Nmcli:
    """Spielt nmcli: Antworten nach dem Anfang der Argumente, alles wird mitgeschrieben."""

    def __init__(self, scheitert=()):
        self.befehle, self.scheitert = [], scheitert

    def __call__(self, befehl, eingabe=None, zeit=30, env=None):
        self.befehle.append(befehl)
        a = " ".join(befehl)
        if any(s in a for s in self.scheitert):
            return 4, "", "Error: Connection activation failed."
        if "DEVICE,TYPE device" in a:
            return 0, "eno1:ethernet\nwls1:wifi", ""
        if "wifi list" in a:
            return 0, " :40:WPA2:Nachbar\n*:55:WPA2:Daheim\\: oben\n :90:WPA2:Daheim\\: oben\n :70::Cafe\n :10:WPA2:", ""
        if "--active" in a:
            return 0, "Daheim:802-11-wireless:wls1\nKabel:802-3-ethernet:eno1", ""
        if "NAME,TYPE,DEVICE connection show" in a:
            return 0, "Daheim:802-11-wireless:\nCafe:802-11-wireless:", ""
        if "802-11-wireless.mode" in a:
            return 0, "infrastructure\nDaheim", ""
        return 0, "", ""


class Test(unittest.TestCase):
    def setUp(self):
        os.environ["CLAU_RECHNER_ARBEIT"] = tempfile.mkdtemp()
        # Sicherheitsnetz: nichts in diesen Tests darf ein echtes Programm starten.
        for ziel in ("subprocess.Popen", "subprocess.run"):
            p = mock.patch("rechner_geraet." + ziel, side_effect=AssertionError("echtes Programm"))
            p.start()
            self.addCleanup(p.stop)

    def notiz(self, ziel, text):
        with open(A.R.ordner(ziel, "hinweise.md"), "w", encoding="utf-8") as f:
            f.write(text)

    def test_gesperrte_knoepfe_tun_nichts(self):
        self.notiz("tablet", "- Nicht aus der Ferne neu starten.\n- sperre: neustart, Standby; wlan\n")
        self.assertEqual({"neustart", "standby", "wlan", "hotspot"}, A.sperren("tablet")[0])
        with mock.patch.object(A, "auf", side_effect=AssertionError("ausgeführt")):
            for aktion in ("neustart", "standby", "wlan", "hotspot"):
                with self.assertRaises(A.AppFehler) as f:
                    A.anfrage("POST", ["tun"], {"ziel": "tablet", "aktion": aktion}, {}, {})
                self.assertEqual(403, f.exception.status)

    def test_anfrage_reicht_nur_bekannte_werte_weiter(self):
        with mock.patch.object(A, "auf", return_value="gut") as auf:
            status, d = A.anfrage("POST", ["tun"], {"aktion": "wlan", "ssid": "x", "kennwort": "geheim123", "boese": 1}, {}, {})
            self.assertEqual((200, {"meldung": "gut"}), (status, d))
            auf.assert_called_once_with("hier", "wlan", {"ssid": "x", "kennwort": "geheim123"})
        for daten, q in (({"aktion": "formatieren"}, {}), ({"aktion": "neustart"}, {"ziel": "fremd"}), ({"aktion": "neustart"}, {"ziel": "-oProxyCommand=x"})):
            with self.assertRaises(A.AppFehler):
                A.anfrage("POST", ["tun"], daten, q, {})
        with self.assertRaises(A.AppFehler):     # lesend heißt lesend
            A.anfrage("GET", ["tun"], {}, {}, {})

    def test_neustart_nur_mit_rechten_und_mit_verzug(self):
        with mock.patch.object(G, "spaeter") as spaeter:
            with mock.patch.object(G, "sudo_ok", return_value=True):
                G.tun("neustart", {})
            self.assertEqual(["systemctl", "reboot"], spaeter.call_args[0][0][-2:])
            spaeter.reset_mock()
            with mock.patch.object(G, "sudo_ok", return_value=False), mock.patch.object(G, "lauf", return_value=(0, 's "challenge"', "")):
                with self.assertRaises(G.Fehler):
                    G.tun("standby", {})
            spaeter.assert_not_called()

    def test_wlan_liste(self):
        with mock.patch.object(G, "lauf", Nmcli()), mock.patch.object(G.shutil, "which", return_value="/usr/bin/nmcli"):
            w = G.wlan()
        self.assertEqual(["Daheim: oben", "Cafe", "Nachbar"], [n["ssid"] for n in w["netze"]])
        self.assertEqual("Daheim: oben", w["jetzt"])
        self.assertEqual((True, True), (w["netze"][1]["bekannt"], w["netze"][1]["schutz"] == ""))
        self.assertIsNone(w["hotspot"])

    def test_wlan_geht_zurueck_wenn_es_scheitert(self):
        nmcli = Nmcli(scheitert=("wifi connect",))
        with mock.patch.object(G, "lauf", nmcli), mock.patch.object(G.shutil, "which", return_value="/usr/bin/nmcli"):
            with self.assertRaises(G.Fehler):
                G.wlan_verbinden("Neu", "falsch-falsch")
        self.assertEqual(["nmcli", "connection", "up", "id", "Daheim"], nmcli.befehle[-1])
        for ssid, kennwort in (("-x", ""), ("Netz", "kurz"), ("", ""), ("a" * 40, "")):
            with self.assertRaises(G.Fehler):
                G.wlan_verbinden(ssid, kennwort)

    def test_entschlacken_nur_altes_und_eigenes(self):
        heim, temp = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, heim, True)
        self.addCleanup(shutil.rmtree, temp, True)
        draussen = os.path.join(heim, "bleibt.txt")
        alt = time.time() - 10 * 86400

        def datei(pfad, zeit=None):
            os.makedirs(os.path.dirname(pfad), exist_ok=True)
            with open(pfad, "w") as f:
                f.write("x" * 100)
            if zeit:
                for p in (pfad, os.path.dirname(pfad)):
                    os.utime(p, (zeit, zeit))

        datei(draussen)
        datei(os.path.join(heim, ".local/share/Trash/files/weg.txt"))
        datei(os.path.join(temp, "alt", "a"), alt)
        datei(os.path.join(temp, "benutzt", "a"), alt)
        datei(os.path.join(temp, "tmux-1000", "a"), alt)
        datei(os.path.join(temp, "neu", "a"))
        datei(os.path.join(temp, "gemischt", "alt"), alt)
        datei(os.path.join(temp, "gemischt", "frisch"))
        verweis = os.path.join(temp, "alt", "zeigt-raus")
        os.symlink(draussen, verweis)
        os.utime(verweis, (alt, alt), follow_symlinks=False)
        os.utime(os.path.join(temp, "alt"), (alt, alt))
        datei_real = G._datei
        with mock.patch.dict(os.environ, {"HOME": heim}), mock.patch.object(G, "TEMP_ORTE", (temp,)), \
                mock.patch.object(G, "APT_CACHE", os.path.join(heim, "keiner")), \
                mock.patch.object(G, "_datei", lambda p: "" if p == "/proc/mounts" else datei_real(p)), \
                mock.patch.object(G, "_in_benutzung", return_value={os.path.join(temp, "benutzt", "a")}):
            vorschau = G.aufraeumen(False)
            self.assertTrue(os.path.exists(os.path.join(temp, "alt", "a")))
            self.assertEqual([1, 2], [p["dateien"] for p in vorschau])    # Datei und Verweis
            G.aufraeumen(True)
        self.assertEqual(sorted(["benutzt", "gemischt", "neu", "tmux-1000"]), sorted(os.listdir(temp)))
        self.assertTrue(os.path.exists(draussen))
        self.assertEqual([], os.listdir(os.path.join(heim, ".local/share/Trash/files")))

    def test_auftrag_ueber_ssh_ohne_geheimes_auf_der_befehlszeile(self):
        class Lauf:
            def __init__(self, stdout):
                self.stdout, self.stderr = stdout, b""

        rufe = []

        def run(befehl, **kw):
            rufe.append((befehl, kw.get("input", b"")))
            return Lauf(b"Linux\n" if befehl[-1].startswith("uname") else b'{"ok": true, "daten": "fertig"}\n')

        A._art.clear()
        with mock.patch.object(A.subprocess, "run", run):
            self.assertEqual("fertig", A.auf("tablet", "wlan", {"kennwort": "sehr-geheim"}))
        befehl, eingabe = rufe[-1]
        self.assertEqual("python3 -", befehl[-1])
        self.assertNotIn("sehr-geheim", " ".join(befehl))
        self.assertIn(b"sehr-geheim", eingabe)
        compile(eingabe, "<ssh>", "exec")

        A._art["tablet"] = "windows"
        with mock.patch.object(A.subprocess, "run", run):
            A.auf("tablet", "wlan", {"kennwort": "sehr-geheim"})
        befehl, eingabe = rufe[-1]
        self.assertNotIn("sehr-geheim", " ".join(befehl))
        self.assertTrue(eingabe.startswith(b"$b64 = '"))
        A._art.clear()


class Verlauf(unittest.TestCase):
    """Die Grafik-Auslastung über die Zeit; der Treiber wird nur gespielt."""

    def setUp(self):
        G._proben.clear()
        self.addCleanup(G._proben.clear)

    def test_kurze_spitzen_bleiben_sichtbar_und_altes_faellt_raus(self):
        t = 1_000_000
        proben = [(t - 400, 100), (t - 25, 0), (t - 24, 87), (t - 12, 3), (t - 1, 0), (t, 0)]
        with mock.patch.object(G, "_nvml_proben", return_value={0: [(s * 10 ** 6, w) for s, w in proben]}):
            self.assertTrue(G.grafik_sammeln(jetzt=t))
        v = G.grafik_verlauf(0)
        self.assertEqual((87, 18, [87, 3, 0], 25), (v["spitze"], v["mittel"], v["balken"], v["sekunden"]))
        self.assertIsNone(G.grafik_verlauf(1))

    def test_sammelt_nur_eine_weile_nach_dem_letzten_hinsehen(self):
        with mock.patch.object(G, "_nvml_proben", return_value={}), mock.patch.object(G, "HOLEN_S", 0.01), \
                mock.patch.object(G, "NACHLAUF_S", 0.05):
            G._sammeln_im_hintergrund()
            self.assertTrue(G._sammler.is_alive())
            G._sammler.join(2)
            self.assertFalse(G._sammler.is_alive())

    def test_ohne_nvidia_nichts(self):
        with mock.patch.object(G, "_nvml_proben", return_value={}):
            self.assertFalse(G.grafik_sammeln())
        self.assertIsNone(G.grafik_verlauf(0))


class Schalter(unittest.TestCase):
    def test_ohne_plugin_claude_startet_nichts(self):
        gerufen = []
        with mock.patch.dict(os.environ, {"CLAU_CLAUDE": "0"}):
            with self.assertRaisesRegex(A.R.Fehler, "Plugin claude"):
                A.R.rufe_claude("hier", "sonnet", "s", False, "d", "t", run=lambda *a, **k: gerufen.append(a))
        self.assertEqual([], gerufen)
        with mock.patch.dict(os.environ, {"CLAU_CLAUDE": "1"}):
            self.assertFalse(A.R.claude_aus())


class Tmux:
    """Spielt tmux: zwei echte Sitzungen, dazu der Bot und das Koppelfenster, die nie dazugehören dürfen."""

    def __init__(self, ordner):
        self.befehle, self.ordner = [], ordner

    def __call__(self, befehl, eingabe=None, zeit=30, env=None):
        self.befehle.append(befehl)
        if befehl[:2] == ["tmux", "list-panes"]:
            namen = ("clau-aaaaaaaa", "clau-bbbbbbbb", "clau-front-bot", "clau-koppeln")
            return 0, "\n".join("%s|%d|%s" % (n, os.getpid(), self.ordner) for n in namen), ""
        if befehl[:2] == ["tmux", "capture-pane"]:
            strich = "─" * 40
            return 0, "● Ich lese die Datei\n  Fertig.\n%s\n❯ angefangen\n%s\n  Opus · 12 %%" % (strich, strich), ""
        return 0, "", ""


class Sitzungen(unittest.TestCase):
    def setUp(self):
        self.heim = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.heim, True)
        projekt = os.path.join(self.heim, ".claude", "projects", "-x")
        os.makedirs(projekt)
        with open(os.path.join(projekt, "aaaaaaaa-1111-2222-3333-444444444444.jsonl"), "w") as f:
            f.write("{}\n")
        cache = os.path.join(self.heim, ".cache", "clau", "tmux")
        os.makedirs(cache)
        self.skript = os.path.join(cache, "clau-aaaaaaaa.sh")
        with open(self.skript, "w") as f:
            f.write("action=new; sid=aaaaaaaa-1111-2222-3333-444444444444; name=Werkstatt; self=/x/clau.sh\n")
        with open(os.path.join(cache, "clau-aaaaaaaa.name"), "w") as f:
            f.write("Werkstatt\n")
        self.tmux = Tmux(self.heim)
        for p in (mock.patch.dict(os.environ, {"HOME": self.heim, "CCCLAU_DIR": "/nirgends", "XDG_CACHE_HOME": ""}),
                  mock.patch.object(G, "lauf", self.tmux), mock.patch.object(G, "sitzung_env", return_value={}),
                  mock.patch.object(G.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)

    def taten(self):
        return [b[1] for b in self.tmux.befehle if b[:1] == ["tmux"] and b[1] in ("kill-session", "new-session")]

    def test_liste_ohne_bot_und_koppelfenster(self):
        liste = G.sitzungen()
        self.assertEqual(["clau-bbbbbbbb", "clau-aaaaaaaa"], [s["tmux"] for s in liste])
        a = liste[1]
        self.assertEqual(("Werkstatt", True, ["● Ich lese die Datei", "Fertig."]), (a["name"], a["neustart"], a["zuletzt"]))
        self.assertGreater(a["speicher"], 0)
        self.assertFalse(liste[0]["neustart"])  # nichts gespeichert: nur beenden
        self.assertEqual([], self.taten())

    def test_neustart_setzt_fort_und_beendet_nie_ohne_rueckweg(self):
        with self.assertRaisesRegex(G.Fehler, "läuft weiter"):
            G.sitzung_tun("clau-bbbbbbbb", "neustart")
        for falsch in ("clau-front-bot", "clau-koppeln", "clau-cccccccc", "", "clau-aaaaaaaa; rm"):
            with self.assertRaises(G.Fehler):
                G.sitzung_tun(falsch, "beenden")
        with self.assertRaises(G.Fehler):
            G.sitzung_tun("clau-aaaaaaaa", "löschen")
        self.assertEqual([], self.taten())
        self.assertEqual("Neu gestartet: Werkstatt", G.sitzung_tun("clau-aaaaaaaa", "neustart"))
        self.assertEqual(["kill-session", "new-session"], self.taten())
        self.assertIn("clau-aaaaaaaa.sh", self.tmux.befehle[-1][-1])
        with open(self.skript) as f:
            self.assertTrue(f.read().startswith("action=resume; "))
        self.assertEqual("Beendet: Werkstatt", G.sitzung_tun("clau-aaaaaaaa", "beenden"))

    def test_ccclau_ist_das_wohin_clau_zeigt(self):
        def lege(ordner):
            os.makedirs(os.path.join(self.heim, ordner))
            with open(os.path.join(self.heim, ordner, "clau.sh"), "w") as f:
                f.write("#!/bin/sh\n")
            return os.path.realpath(os.path.join(self.heim, ordner))
        alt, neu = lege(".local/share/ccclau"), lege("ccclau")
        with mock.patch.dict(os.environ, {"CCCLAU_DIR": ""}), mock.patch("shutil.which", return_value=None):
            for ort in (A.R.ccclau_ort, G._ccclau):
                self.assertEqual(alt, os.path.realpath(ort()))  # ohne Befehl: die installierte Kopie
            os.makedirs(os.path.join(self.heim, ".local/bin"))
            os.symlink(os.path.join(neu, "clau.sh"), os.path.join(self.heim, ".local/bin/clau"))
            for ort in (A.R.ccclau_ort, G._ccclau):
                self.assertEqual(neu, ort())

    def test_seite_reicht_nur_sitzung_und_tat_weiter(self):
        with mock.patch.object(A, "auf", return_value="gut") as auf:
            A.anfrage("POST", ["sitzung"], {"tmux": "clau-aaaaaaaa", "tat": "beenden", "boese": 1}, {}, {})
            auf.assert_called_once_with("hier", "sitzung", {"tmux": "clau-aaaaaaaa", "tat": "beenden"})
            with mock.patch.object(A, "sperren", return_value=({"sitzungen"}, "")):
                with self.assertRaises(A.AppFehler):
                    A.anfrage("POST", ["sitzung"], {"tmux": "clau-aaaaaaaa", "tat": "beenden"}, {}, {})
        with self.assertRaises(A.AppFehler):     # lesend heißt lesend
            A.anfrage("GET", ["sitzung"], {}, {}, {})


if __name__ == "__main__":
    unittest.main()
