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


if __name__ == "__main__":
    unittest.main()
