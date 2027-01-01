"""Der Reiter „Admin“ in clay: ansehen, was ein Rechner gerade tut, und die gängigen Handgriffe per Knopf. Die Knöpfe
drückt ein Mensch in der App; sie laufen ohne Modell. „hier“ ist der Rechner mit dem clay-Dienst, andere per SSH."""
import base64
import json
import os
import re
import subprocess
import sys

HIER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HIER)

import rechner as R          # noqa: E402
import rechner_geraet as G   # noqa: E402

LESEN = ("messen", "wlan", "aufraeumen")
NAMEN = {"neustart": "Neustart", "standby": "Standby", "bildschirm": "Bildschirm", "updates": "Updates",
         "entschlacken": "Entschlacken", "energie": "Energieprofil", "wlan": "WLAN", "hotspot": "Hotspot"}
_art = {}   # SSH-Name -> "linux" | "windows"


class AppFehler(Exception):
    def __init__(self, status, text):
        super().__init__(text)
        self.status = status


def sperren(ziel):
    """(Gesperrtes, Hinweise) aus den Notizen des Besitzers zu diesem Rechner. Eine Zeile „sperre: neustart, wlan“
    nimmt die Knöpfe weg; die Admin-Sitzung liest dieselben Notizen als Regeln."""
    try:
        with open(R.ordner(ziel, "hinweise.md"), encoding="utf-8") as f:
            text = f.read().strip()
    except OSError:
        return set(), ""
    gesperrt = set()
    for m in re.finditer(r"(?im)^\s*(?:[-*]\s*)?sperre\s*:\s*(.+)$", text):
        gesperrt |= {w.strip().lower() for w in re.split(r"[,;]", m.group(1)) if w.strip()}
    if "wlan" in gesperrt:
        gesperrt.add("hotspot")
    return gesperrt, text


def _powershell(auftrag, ziel=None, zeit=90):
    with open(os.path.join(HIER, "rechner_windows.ps1"), encoding="utf-8") as f:
        skript = f.read()
    b64 = base64.b64encode(json.dumps(auftrag).encode()).decode()
    start = "$ProgressPreference='SilentlyContinue';[Console]::InputEncoding=[Text.Encoding]::UTF8;iex ([Console]::In.ReadToEnd())"
    befehl = ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand",
              base64.b64encode(start.encode("utf-16-le")).decode()]
    if ziel:
        befehl = R.steckbrief.SSH + [ziel, " ".join(befehl)]
    return subprocess.run(befehl, input=("$b64 = '%s'\n%s" % (b64, skript)).encode("utf-8"), capture_output=True,
                          timeout=zeit, creationflags=0x08000000 if os.name == "nt" else 0)


def _antwort(r, ziel):
    for zeile in reversed(r.stdout.decode("utf-8", "replace").splitlines()):
        if zeile.startswith("{"):
            try:
                d = json.loads(zeile)
            except ValueError:
                continue
            if not d.get("ok"):
                raise AppFehler(400, d.get("fehler") or "Fehlgeschlagen")
            return d.get("daten")
    grund = r.stderr.decode("utf-8", "replace").strip().splitlines()
    raise AppFehler(502, "%s antwortet nicht%s" % (ziel, ": " + grund[-1][:200] if grund else ""))


def _ohne_tmux(was):
    if was == "sitzungen":
        return None  # die Seite blendet die Karte dann aus
    raise AppFehler(400, "Sitzungen lassen sich nur auf Linux-Rechnern steuern.")


def auf(ziel, was, werte=None):
    """Führt `was` auf dem Rechner aus: lesend (messen, wlan, aufraeumen, sitzungen) oder eine Aktion."""
    auftrag = [was, werte or {}]
    zeit = 240 if was in ("entschlacken", "aufraeumen") else 90
    try:
        if ziel == "hier":
            if R.WINDOWS:
                if was.startswith("sitzung"):
                    return _ohne_tmux(was)
                return _antwort(_powershell(auftrag, zeit=zeit), ziel)
            return G.antworte(auftrag)
        if ziel not in _art:
            probe = subprocess.run(R.steckbrief.SSH + [ziel, "uname -s || ver"], capture_output=True, timeout=25,
                                   stdin=subprocess.DEVNULL)
            text = probe.stdout.decode("utf-8", "replace")
            if "Linux" not in text and "Windows" not in text:
                raise AppFehler(502, "%s ist per SSH nicht erreichbar." % ziel)
            _art[ziel] = "windows" if "Windows" in text else "linux"
        if _art[ziel] == "windows":
            if was.startswith("sitzung"):
                return _ohne_tmux(was)
            return _antwort(_powershell(auftrag, ziel, zeit), ziel)
        with open(os.path.join(HIER, "rechner_geraet.py"), encoding="utf-8") as f:
            quelle = f.read()
        # Auftrag samt Kennwort geht über die Standardeingabe, nicht über die Befehlszeile.
        r = subprocess.run(R.steckbrief.SSH + [ziel, "python3 -"], capture_output=True, timeout=zeit,
                           input=("AUFTRAG = %r\n%s" % (auftrag, quelle)).encode("utf-8"))
        return _antwort(r, ziel)
    except G.Fehler as e:
        raise AppFehler(400, str(e))
    except subprocess.TimeoutExpired:
        raise AppFehler(504, "%s braucht zu lange." % ziel)
    except OSError as e:
        raise AppFehler(500, str(e))


def anfrage(methode, teile, daten, q, env):
    """Was die Seite des Plugins aufruft: GET stand|wlan|aufraeumen|sitzungen, POST tun {aktion, …} und
    sitzung {tmux, tat: beenden|neustart}."""
    try:
        ziel = R.ziel_pruefen(q.get("ziel") or (daten or {}).get("ziel") or "")
    except R.Fehler as e:
        raise AppFehler(400, str(e))
    was = "/".join(teile) or "stand"
    gesperrt, hinweise = sperren(ziel)
    if methode == "GET" and was == "stand":
        return 200, {"ziele": R.ziele(), "ziel": ziel, "gesperrt": sorted(gesperrt),
                     "hinweise": hinweise if ziel != "hier" else "", "stand": auf(ziel, "messen")}
    if methode == "GET" and was in ("wlan", "aufraeumen", "sitzungen"):
        return 200, {was: auf(ziel, was)}
    if methode == "POST" and was == "tun":
        aktion = daten.get("aktion")
        if aktion not in G.AKTIONEN:
            raise AppFehler(404, "Das kenne ich nicht.")
        if aktion in gesperrt:
            raise AppFehler(403, "%s ist für %s gesperrt." % (NAMEN[aktion], ziel))
        werte = {k: v for k, v in daten.items() if k in ("an", "profil", "ssid", "kennwort")}
        return 200, {"meldung": auf(ziel, aktion, werte)}
    if methode == "POST" and was == "sitzung":
        if "sitzungen" in gesperrt:
            raise AppFehler(403, "Sitzungen sind für %s gesperrt." % ziel)
        return 200, {"meldung": auf(ziel, "sitzung", {"tmux": daten.get("tmux"), "tat": daten.get("tat")})}
    raise AppFehler(404, "Das gibt es hier nicht")
