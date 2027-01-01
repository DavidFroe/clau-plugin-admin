"""Ohne Modell und ohne Änderungen am Rechner: die Claude-Aufrufe sind Attrappen."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["CLAU_RECHNER_ARBEIT"] = tempfile.mkdtemp()
os.environ["CLAU_RECHNER_STUMM"] = "1"
os.environ["CCCLAU_DIR"] = "/nirgends"
os.environ["CLAU_CLAUDE"] = "1"  # unabhängig davon, was auf diesem Rechner eingeschaltet ist
os.environ.pop("CLAU_RECHNER_MODELL", None)
os.environ["CLAU_RECHNER_ZIELE"] = "tablet, -oProxyCommand=böse, nas"

import rechner as R      # noqa: E402
import rechner_mcp as M  # noqa: E402
import steckbrief        # noqa: E402


class Lauf:
    def __init__(self, stdout, stderr=""):
        self.stdout, self.stderr, self.returncode = stdout, stderr, 0


class Test(unittest.TestCase):
    def setUp(self):
        os.environ["CLAU_RECHNER_ARBEIT"] = tempfile.mkdtemp()
        self.fuer = steckbrief.fuer
        steckbrief.fuer = lambda ziel: ("windows" if ziel == "tablet" else "linux", "System: Probe")
        self.addCleanup(setattr, steckbrief, "fuer", self.fuer)

    def test_ziele_ohne_optionen(self):
        self.assertEqual(["hier", "tablet", "nas"], R.ziele())
        self.assertEqual("hier", R.ziel_pruefen(""))
        self.assertEqual("tablet", R.ziel_pruefen("Tablet"))
        with self.assertRaises(R.Fehler):
            R.ziel_pruefen("fremd")

    def test_auftrag_bis_ergebnis_und_sitzung_wird_fortgesetzt(self):
        rufe = []

        def claude(ziel, m, sid, fort, systemdatei, text):
            with open(systemdatei, encoding="utf-8") as f:
                rufe.append((ziel, m, sid, fort, f.read(), text))
            return "Erledigt: " + text

        def sofort(ziel):
            R.arbeite(ziel, rufe=claude, warte_auf_abholung=0)

        _, _, e = R.auftrag("installiere htop", "hier", starte=sofort)
        self.assertEqual((True, "Erledigt: installiere htop"), (e["ok"], e["text"]))
        R.auftrag("und wieder weg", "hier", starte=sofort)
        self.assertEqual([False, True], [r[3] for r in rufe])
        self.assertEqual(rufe[0][2], rufe[1][2])
        self.assertIn("System: Probe", rufe[0][4])
        self.assertIn("## Linux", rufe[0][4])
        self.assertNotIn("Der Rechner ist ein anderer", rufe[0][4])

        R.auftrag("was läuft", "tablet", starte=sofort)
        self.assertIn("## Windows", rufe[2][4])
        self.assertIn("ssh tablet", rufe[2][4])
        self.assertNotEqual(rufe[0][2], rufe[2][2])

        R.beenden("hier")
        R.auftrag("neu", "hier", starte=sofort)
        self.assertFalse(rufe[3][3])

    def test_waehrend_gearbeitet_wird_reiht_sich_ein(self):
        halter = R._sperre(R.ordner("hier", "lauf.lock"))
        self.addCleanup(halter.close)
        gestartet = []
        _, _, e = R.auftrag("später", warten=0, starte=gestartet.append)
        self.assertIsNone(e)
        self.assertEqual([], gestartet)
        self.assertEqual(1, R.status()[0]["wartend"])

    def test_fehler_reisst_die_folgenden_nicht_mit(self):
        def claude(ziel, m, sid, fort, systemdatei, text):
            if text == "eins":
                raise R.Fehler("kaputt")
            return "gut"

        R._schlange("hier", dazu={"nr": "a1", "text": "eins"})
        R._schlange("hier", dazu={"nr": "a2", "text": "zwei"})
        R.arbeite("hier", rufe=claude, warte_auf_abholung=0)
        self.assertFalse(R.ergebnis("hier", "a1")["ok"])
        self.assertTrue(R.ergebnis("hier", "a2")["ok"])

    def test_claude_aufruf(self):
        gesehen = {}

        def run(befehl, **kw):
            gesehen.update(befehl=befehl, **kw)
            return Lauf('Vorspann\n{"type":"result","is_error":false,"result":"fertig"}\n')

        echt = R.claude_programm
        R.claude_programm = lambda: "claude"
        self.addCleanup(setattr, R, "claude_programm", echt)
        self.assertEqual("fertig", R.rufe_claude("hier", "sonnet", "abc", False, "s.md", "tu was", run=run))
        self.assertIn("--session-id", gesehen["befehl"])
        self.assertIn("--dangerously-skip-permissions", gesehen["befehl"])
        self.assertEqual("tu was", gesehen["input"])
        self.assertEqual("hier", gesehen["env"]["CLAU_RECHNER_SITZUNG"])
        R.rufe_claude("hier", "sonnet", "abc", True, "s.md", "weiter", run=run)
        self.assertIn("--resume", gesehen["befehl"])

    def test_grafik_umgebung(self):
        class Aus:
            stdout = "DISPLAY=:0\nHOME=/x\nGEHEIM=nein\nXDG_CURRENT_DESKTOP=$'a\\nb'\nWAYLAND_DISPLAY=wayland-0\n"
        u = R.grafik_umgebung(run=lambda *a, **k: Aus())
        if R.WINDOWS or not R.shutil.which("systemctl"):
            self.assertEqual(u, {})
        else:
            self.assertEqual((u["DISPLAY"], u["WAYLAND_DISPLAY"]), (":0", "wayland-0"))
            self.assertNotIn("GEHEIM", u)
            self.assertNotIn("XDG_CURRENT_DESKTOP", u)

    def test_mcp(self):
        liste = M.antworten({"id": 1, "method": "tools/list"})["result"]["tools"]
        self.assertEqual({"auftrag", "ergebnis", "status", "modell", "system", "beenden"}, {t["name"] for t in liste})
        aus = M.antworten({"id": 2, "method": "tools/call", "params": {"name": "status"}})["result"]
        self.assertIn("tablet: frei", aus["content"][0]["text"])
        aus = M.antworten({"id": 3, "method": "tools/call", "params": {"name": "auftrag", "arguments": {"text": "x", "rechner": "fremd"}}})
        self.assertTrue(aus["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
