"""Was ein Linux-Rechner gerade tut, und die gängigen Handgriffe daran. Nur Standardbibliothek und eine einzige
Datei: Für andere Rechner wird sie über SSH an `python3 -` geschickt."""
import glob
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import threading
import time

TAGE_TEMP = 3
TEMP_ORTE = ("/tmp", "/var/tmp")
TEMP_BLEIBT = (".X", ".ICE", ".font", ".Test", "tmux-", "systemd-", "snap", "ssh-")
APT_CACHE = "/var/cache/apt/archives"
AKTIONEN = ("neustart", "standby", "bildschirm", "updates", "entschlacken", "energie", "wlan", "hotspot")
GRAFIK = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_CURRENT_DESKTOP")
MUTTER = ("org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig", "org.gnome.Mutter.DisplayConfig", "PowerSaveMode")


class Fehler(Exception):
    pass


def lauf(befehl, eingabe=None, zeit=30, env=None):
    """(Rückgabewert, Ausgabe, Fehlerausgabe); ein fehlendes Programm ist kein Absturz."""
    try:
        r = subprocess.run(befehl, capture_output=True, text=True, errors="replace", timeout=zeit, env=env,
                           input=eingabe, stdin=subprocess.DEVNULL if eingabe is None else None)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 127, "", str(e)


def _datei(pfad):
    try:
        with open(pfad, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _zahl(text):
    t = str(text).strip()
    return int(float(t)) if re.match(r"^\d+(\.\d+)?$", t) else None


def sudo_ok():
    return os.getuid() == 0 or bool(shutil.which("sudo")) and lauf(["sudo", "-n", "true"])[0] == 0


def als_root(befehl):
    return befehl if os.getuid() == 0 else ["sudo", "-n"] + befehl


def sitzung_env():
    """Mit den Variablen der angemeldeten Oberfläche: Dienste und SSH haben sie nicht."""
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid())
    rc, aus, _ = lauf(["systemctl", "--user", "show-environment"], env=env)
    for zeile in aus.splitlines() if rc == 0 else []:
        name, gleich, wert = zeile.partition("=")
        if gleich and name in GRAFIK and not wert.startswith("$'"):
            env.setdefault(name, wert)
    return env


# ---- Messen ----

def _proc_stat():
    aus = {}
    for z in _datei("/proc/stat").splitlines():
        if z.startswith("cpu"):
            teile = z.split()
            werte = [int(x) for x in teile[1:9]]
            aus[teile[0]] = (sum(werte), werte[3] + werte[4])      # gesamt, untätig (mit Warten auf Platten)
    return aus


def cpu(dauer=0.3):
    vorher = _proc_stat()
    time.sleep(dauer)
    nachher = _proc_stat()

    def anteil(n):
        gesamt = nachher[n][0] - vorher[n][0]
        frei = nachher[n][1] - vorher[n][1]
        return max(0, min(100, round(100 * (gesamt - frei) / gesamt))) if gesamt > 0 else 0

    kerne = sorted((n for n in nachher if n != "cpu" and n in vorher), key=lambda n: int(n[3:]))
    name = re.search(r"model name\s*:\s*(.*)", _datei("/proc/cpuinfo"))
    return {"name": name.group(1) if name else os.uname().machine, "gesamt": anteil("cpu"), "kerne": [anteil(n) for n in kerne]}


def speicher():
    m = {k: int(v.split()[0]) * 1024 for k, v in (z.split(":", 1) for z in _datei("/proc/meminfo").splitlines()) if v.split()}
    ram = {"gesamt": m.get("MemTotal", 0), "belegt": m.get("MemTotal", 0) - m.get("MemAvailable", 0)}
    swap = {"gesamt": m.get("SwapTotal", 0), "belegt": m.get("SwapTotal", 0) - m.get("SwapFree", 0)}
    return ram, swap


def platten():
    rc, aus, _ = lauf(["df", "-P", "-B1", "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs", "-x", "overlay", "-x", "efivarfs"])
    alle, geraete = [], set()
    for z in aus.splitlines()[1:]:
        t = z.split()
        # Kleine Start-Partitionen sagen nichts; dasselbe Gerät zählt nur einmal.
        if len(t) < 6 or not t[1].isdigit() or int(t[1]) < 2e9 or t[0] in geraete:
            continue
        geraete.add(t[0])
        alle.append({"ort": " ".join(t[5:]), "gesamt": int(t[1]), "belegt": int(t[2])})
    return alle


# ---- Grafik-Verlauf ----
# nvidia-smi nennt nur den Augenblick: Eine Anfrage an ein Modell dauert oft kürzer als der Abstand zweier Messungen,
# und die Anzeige stünde immer bei 0 %. Der Treiber selbst misst etwa 5-mal je Sekunde und hebt die letzten Sekunden
# auf; die werden hier eingesammelt.

VERLAUF_S, ABSCHNITT_S, HOLEN_S = 300, 10, 8
NACHLAUF_S = 900  # so lange nach dem letzten Hinsehen weitersammeln; dauernd hielte es auf Laptops die Karte wach
_gesehen = 0.0
_proben = {}  # Kartennummer → {Zeit in Mikrosekunden: Prozent}
_proben_sperre = threading.Lock()
_sammler = None


def _nvml_proben():
    """{Kartennummer: [(Zeit in Mikrosekunden, Prozent)]} aus dem Puffer des Treibers, {} ohne NVIDIA."""
    import ctypes as c

    class Wert(c.Union):
        _fields_ = [("d", c.c_double), ("u", c.c_uint), ("ull", c.c_ulonglong)]

    class Probe(c.Structure):
        _fields_ = [("zeit", c.c_ulonglong), ("wert", Wert)]

    try:
        n = c.CDLL("libnvidia-ml.so.1")
        if n.nvmlInit_v2() != 0:
            return {}
        try:
            alle, anzahl = {}, c.c_uint()
            n.nvmlDeviceGetCount_v2(c.byref(anzahl))
            for i in range(anzahl.value):
                karte, art, viele = c.c_void_p(), c.c_int(), c.c_uint(0)
                n.nvmlDeviceGetHandleByIndex_v2(i, c.byref(karte))
                seit = c.c_ulonglong(0)
                # 1 = Auslastung; erst ohne Puffer fragen, wie viele es sind
                n.nvmlDeviceGetSamples(karte, 1, seit, c.byref(art), c.byref(viele), None)
                puffer = (Probe * max(viele.value, 1))()
                if n.nvmlDeviceGetSamples(karte, 1, seit, c.byref(art), c.byref(viele), puffer) == 0:
                    alle[i] = [(p.zeit, min(p.wert.u, 100)) for p in puffer[:viele.value] if p.zeit]
            return alle
        finally:
            n.nvmlShutdown()
    except (OSError, AttributeError):
        return {}


def grafik_sammeln(jetzt=None):
    """Neue Messungen zum Verlauf legen und Altes vergessen. True, wenn es hier etwas zu sammeln gibt."""
    neu = _nvml_proben()
    grenze = ((jetzt or time.time()) - VERLAUF_S) * 1e6
    with _proben_sperre:
        for karte, proben in neu.items():
            alle = _proben.setdefault(karte, {})
            alle.update(proben)
            for zeit in [z for z in alle if z < grenze]:
                del alle[zeit]
    return bool(neu)


def grafik_verlauf(karte):
    """Spitze, Mittel und je Abschnitt der höchste Wert (alt → neu) der letzten Minuten; None ohne Messungen."""
    with _proben_sperre:
        alle = sorted(_proben.get(karte, {}).items())
    if not alle:
        return None
    ende = alle[-1][0]
    abschnitte = {}
    for zeit, wert in alle:
        nr = int((ende - zeit) / (ABSCHNITT_S * 1e6))
        abschnitte[nr] = max(wert, abschnitte.get(nr, 0))
    return {"spitze": max(w for _, w in alle), "mittel": round(sum(w for _, w in alle) / len(alle)),
            "balken": [abschnitte.get(nr, 0) for nr in range(max(abschnitte), -1, -1)],
            "sekunden": round((ende - alle[0][0]) / 1e6)}


def _sammeln_im_hintergrund():
    """Im dauerhaft laufenden Dienst eine Weile weitersammeln, auch wenn die Seite gerade zu ist."""
    global _sammler, _gesehen
    _gesehen = time.time()
    # Über SSH läuft diese Datei einmal und endet: dort lohnt kein Faden.
    if __name__ == "__main__" or (_sammler and _sammler.is_alive()):
        return
    hier = globals()

    def lauf_weiter():
        # Nach einem Update des Plugins gibt es eine neue Fassung dieses Moduls: dann hört die alte auf.
        while time.time() - _gesehen < NACHLAUF_S and getattr(sys.modules.get(__name__), "__dict__", None) is hier:
            grafik_sammeln()
            time.sleep(HOLEN_S)

    _sammler = threading.Thread(target=lauf_weiter, daemon=True)
    _sammler.start()


def grafik():
    aus = []
    if shutil.which("nvidia-smi"):
        if grafik_sammeln():
            _sammeln_im_hintergrund()
        rc, text, _ = lauf(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,fan.speed,power.draw",
                            "--format=csv,noheader,nounits"])
        for z in text.splitlines() if rc == 0 else []:
            f = [x.strip() for x in z.split(",")]
            if len(f) < 6:
                continue
            mib = [_zahl(f[2]), _zahl(f[3])]
            aus.append({"name": f[0], "auslastung": _zahl(f[1]), "speicher_belegt": mib[0] and mib[0] * 2**20 if mib[0] != 0 else 0,
                        "speicher_gesamt": mib[1] * 2**20 if mib[1] else None, "temp": _zahl(f[4]), "luefter": _zahl(f[5]),
                        "watt": _zahl(f[6]) if len(f) > 6 else None, "verlauf": grafik_verlauf(len(aus))})
    nvidia = bool(aus)
    for karte in sorted(glob.glob("/sys/class/drm/card[0-9]*")):
        geraet = os.path.join(karte, "device")
        if "-" in os.path.basename(karte) or (nvidia and _datei(geraet + "/vendor").strip() == "0x10de"):
            continue
        platz = os.path.basename(os.path.realpath(geraet))
        rc, text, _ = lauf(["lspci", "-s", platz])
        name = text.split(": ", 1)[-1] if rc == 0 and text else "Grafik " + os.path.basename(karte)
        g = {"name": re.sub(r"\s*\(rev [0-9a-f]+\)$", "", name), "auslastung": _zahl(_datei(geraet + "/gpu_busy_percent")),
             "speicher_gesamt": _zahl(_datei(geraet + "/mem_info_vram_total")),
             "speicher_belegt": _zahl(_datei(geraet + "/mem_info_vram_used")), "temp": None, "luefter": None}
        takt, hoechst = _zahl(_datei(karte + "/gt_act_freq_mhz")), _zahl(_datei(karte + "/gt_max_freq_mhz"))
        if g["auslastung"] is None and takt is not None and hoechst:
            g["takt"] = [takt, hoechst]       # Intel nennt ohne Root keine Auslastung, nur den Takt
        for t in glob.glob(geraet + "/hwmon/hwmon*/temp1_input"):
            w = _zahl(_datei(t))
            g["temp"] = w // 1000 if w else None
        aus.append(g)
    return aus


def luefter():
    aus = []
    for h in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        wer = _datei(h + "/name").strip()
        for f in sorted(glob.glob(h + "/fan*_input")):
            upm = _zahl(_datei(f))
            if upm is None:
                continue
            schild = _datei(f.replace("_input", "_label")).strip() or "Lüfter %s" % os.path.basename(f)[3:].split("_")[0]
            aus.append({"name": "%s (%s)" % (schild, wer), "upm": upm})
    return aus


def akku():
    """Der Akku des Rechners selbst (nicht der einer Maus), oder None: dann ist es keiner zum Mitnehmen."""
    for s in sorted(glob.glob("/sys/class/power_supply/*")):
        if _datei(s + "/type").strip() == "Battery" and _datei(s + "/scope").strip() != "Device":
            return {"prozent": _zahl(_datei(s + "/capacity")), "laedt": _datei(s + "/status").strip() in ("Charging", "Full")}
    return None


def energie():
    if not akku() or not shutil.which("powerprofilesctl"):
        return None
    _, liste, _ = lauf(["powerprofilesctl", "list"])
    wahl = [p for p in ("power-saver", "balanced", "performance") if re.search(r"^\*?\s*%s:" % p, liste, re.M)]
    rc, jetzt, _ = lauf(["powerprofilesctl", "get"])
    return {"wahl": wahl, "jetzt": jetzt} if rc == 0 and len(wahl) > 1 else None


def bildschirm():
    rc, aus, _ = lauf(["busctl", "--user", "get-property", *MUTTER], env=sitzung_env())
    return ("an" if aus == "i 0" else "aus") if rc == 0 and aus.startswith("i ") else None


def _felder(zeile):
    """Eine Zeile von `nmcli -t`: Doppelpunkte im Wert stehen als \\: da."""
    return [f.replace("\\:", ":").replace("\\\\", "\\") for f in re.split(r"(?<!\\):", zeile)]


def _verbindungen(aktiv=False):
    _, text, _ = lauf(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show"] + (["--active"] if aktiv else []))
    return [f for f in map(_felder, text.splitlines()) if len(f) == 3]


def geteilt():
    """Über welche Anschlüsse der Rechner sein Netz weitergibt: dahinter hängen dann andere an ihm."""
    if not shutil.which("nmcli"):
        return []
    return ["%s (%s)" % (geraet, name) for name, art, geraet in _verbindungen(aktiv=True) if art != "loopback"
            and lauf(["nmcli", "-g", "ipv4.method", "connection", "show", name])[1] == "shared"]


def wlan_geraet():
    if not shutil.which("nmcli"):
        return None
    _, text, _ = lauf(["nmcli", "-t", "-f", "DEVICE,TYPE", "device"])
    return next((f[0] for f in map(_felder, text.splitlines()) if len(f) == 2 and f[1] == "wifi"), None)


def _hotspot_verbindung():
    """(Name, SSID) der laufenden Verbindung, mit der der Rechner selbst Hotspot ist."""
    for name, art, _geraet in _verbindungen(aktiv=True):
        if art == "802-11-wireless":
            werte = lauf(["nmcli", "-g", "802-11-wireless.mode,802-11-wireless.ssid", "connection", "show", name])[1].splitlines()
            if werte[:1] == ["ap"]:
                return name, werte[1] if len(werte) > 1 else name
    return None


def wlan():
    geraet = wlan_geraet()
    if not geraet:
        return None
    _, text, _ = lauf(["nmcli", "-t", "-f", "IN-USE,SIGNAL,SECURITY,SSID", "device", "wifi", "list"])
    bekannt = {name for name, art, _ in _verbindungen() if art == "802-11-wireless"}
    netze = {}
    for f in map(_felder, text.splitlines()):
        if len(f) < 4 or not f[3]:
            continue
        n = {"ssid": f[3], "signal": _zahl(f[1]) or 0, "schutz": f[2], "aktiv": f[0] == "*", "bekannt": f[3] in bekannt}
        alt = netze.get(f[3])
        # Mehrere Sender eines Netzes: der verbundene zählt, sonst der stärkste.
        if not alt or n["aktiv"] or (not alt["aktiv"] and n["signal"] > alt["signal"]):
            netze[f[3]] = n
    liste = sorted(netze.values(), key=lambda n: (not n["aktiv"], -n["signal"]))
    hotspot = _hotspot_verbindung()
    return {"geraet": geraet, "netze": liste[:30], "jetzt": next((n["ssid"] for n in liste if n["aktiv"]), ""),
            "hotspot": {"ssid": hotspot[1]} if hotspot else None}


def messen():
    ram, swap = speicher()
    system = re.search(r'^PRETTY_NAME="?([^"\n]*)', _datei("/etc/os-release"), re.M)
    return {"art": "linux", "name": os.uname().nodename, "system": system.group(1) if system else os.uname().sysname,
            "cpu": cpu(), "ram": ram, "swap": swap, "grafik": grafik(), "platten": platten(), "luefter": luefter(),
            "akku": akku(), "energie": energie(), "bildschirm": bildschirm(), "teilt": geteilt(),
            "wlan_da": bool(wlan_geraet()), "updates": updates_stand()}


# ---- Aufräumen ----

def _baum(pfad):
    """(Bytes, Dateien, jüngste Änderung), ohne Verweisen zu folgen."""
    s = os.lstat(pfad)
    if not stat.S_ISDIR(s.st_mode):
        return s.st_size, 1, s.st_mtime
    groesse, anzahl, neuste = 0, 0, s.st_mtime
    for wurzel, ordner, dateien in os.walk(pfad):
        for name in ordner + dateien:
            try:
                s = os.lstat(os.path.join(wurzel, name))
            except OSError:
                continue
            neuste = max(neuste, s.st_mtime)
            if not stat.S_ISDIR(s.st_mode):
                groesse, anzahl = groesse + s.st_size, anzahl + 1
    return groesse, anzahl, neuste


def _weg(pfad):
    try:
        if os.path.isdir(pfad) and not os.path.islink(pfad):
            shutil.rmtree(pfad, ignore_errors=True)
        else:
            os.remove(pfad)
    except OSError:
        pass


def papierkorb():
    """(Pfad, Bytes, Dateien) jedes Eintrags, auch aus den Papierkörben eingehängter Platten."""
    orte = [os.path.expanduser("~/.local/share/Trash")]
    for z in _datei("/proc/mounts").splitlines():
        ort = z.split()[1].replace("\\040", " ")
        for k in (os.path.join(ort, ".Trash-%d" % os.getuid()), os.path.join(ort, ".Trash", str(os.getuid()))):
            if os.path.isdir(k) and not os.path.islink(k):
                orte.append(k)
    for ort in orte:
        for teil in ("files", "expunged", "info"):
            try:
                namen = os.listdir(os.path.join(ort, teil))
            except OSError:
                continue
            for name in namen:
                pfad = os.path.join(ort, teil, name)
                try:
                    groesse, anzahl, _ = _baum(pfad)
                except OSError:
                    continue
                yield pfad, 0 if teil == "info" else groesse, 0 if teil == "info" else anzahl


def _in_benutzung():
    aus = set()
    for p in glob.glob("/proc/[0-9]*"):
        for verweis in [p + "/cwd", p + "/exe"] + glob.glob(p + "/fd/*"):
            try:
                aus.add(os.readlink(verweis))
            except OSError:
                pass
    aus.update(z.split()[7] for z in _datei("/proc/net/unix").splitlines()[1:] if len(z.split()) > 7)
    return aus


def alte_temp():
    """(Pfad, Bytes, Dateien) eigener Einträge in /tmp, in denen sich seit TAGE_TEMP nichts getan hat und die keiner
    offen hat. Was Programme zum Laufen brauchen (Sockets, tmux, X), bleibt."""
    grenze, offen = time.time() - TAGE_TEMP * 86400, _in_benutzung()
    for basis in TEMP_ORTE:
        try:
            namen = os.listdir(basis)
        except OSError:
            continue
        for name in namen:
            pfad = os.path.join(basis, name)
            try:
                s = os.lstat(pfad)
                if name.startswith(TEMP_BLEIBT) or s.st_uid != os.getuid() or stat.S_ISSOCK(s.st_mode) or stat.S_ISFIFO(s.st_mode):
                    continue
                if any(o == pfad or o.startswith(pfad + "/") for o in offen):
                    continue
                groesse, anzahl, neuste = _baum(pfad)
            except OSError:
                continue
            if neuste < grenze:
                yield pfad, groesse, anzahl


def aufraeumen(wirklich=False):
    """Was „Entschlacken“ löscht; mit wirklich=True wird es gelöscht."""
    posten = []
    for was, eintraege in (("Papierkorb", list(papierkorb())),
                           ("Temporäre Dateien, seit %d Tagen unberührt" % TAGE_TEMP, list(alte_temp()))):
        posten.append({"was": was, "bytes": sum(e[1] for e in eintraege), "dateien": sum(e[2] for e in eintraege)})
        if wirklich:
            for pfad, _, _ in eintraege:
                _weg(pfad)
    pakete = glob.glob(os.path.join(APT_CACHE, "*.deb"))
    if pakete and sudo_ok():
        posten.append({"was": "Heruntergeladene Pakete", "bytes": sum(os.path.getsize(p) for p in pakete), "dateien": len(pakete)})
        if wirklich:
            lauf(als_root(["apt-get", "clean"]), zeit=120)
    return posten


# ---- Updates ----

def _ablage(name):
    ordner = os.path.expanduser("~/.cache/clau-rechner")
    os.makedirs(ordner, mode=0o700, exist_ok=True)
    return os.path.join(ordner, name)


def update_befehl():
    apt = "sudo -n env DEBIAN_FRONTEND=noninteractive apt-get"
    if shutil.which("apt-get"):
        teile = [apt + " update", apt + " -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold upgrade"]
    elif shutil.which("dnf"):
        teile = ["sudo -n dnf -y upgrade --refresh"]
    elif shutil.which("pacman"):
        teile = ["sudo -n pacman -Syu --noconfirm"]
    else:
        raise Fehler("Hier gibt es keine Paketverwaltung, die ich kenne.")
    if shutil.which("flatpak"):
        teile.append("flatpak update -y --noninteractive")
    if shutil.which("snap"):
        teile.append("sudo -n snap refresh")
    return " && ".join(teile)


def updates_stand():
    text = _datei(os.path.expanduser("~/.cache/clau-rechner/updates.log"))[-6000:]
    if not text:
        return {"laeuft": False, "ergebnis": None, "zeilen": ""}
    fertig = re.search(r"== fertig: (\d+)\s*$", text)
    laeuft = False
    if not fertig:
        try:
            os.kill(int(_datei(os.path.expanduser("~/.cache/clau-rechner/updates.pid"))), 0)
            laeuft = True
        except (OSError, ValueError):
            pass
    return {"laeuft": laeuft, "ergebnis": int(fertig.group(1)) if fertig else None, "zeilen": "\n".join(text.splitlines()[-12:])}


def updates_starten():
    if not sudo_ok():
        raise Fehler("Updates brauchen hier sudo ohne Kennwort.")
    if updates_stand()["laeuft"]:
        raise Fehler("Die Updates laufen schon.")
    befehl = ["sh", "-c", '%s; echo "== fertig: $?"' % update_befehl()]
    # Eigene Sitzung, unter systemd auch eigener Bereich: weder ein Neustart des Dienstes noch eine abgerissene
    # SSH-Verbindung darf die Installation mittendrin beenden.
    if shutil.which("systemd-run") and lauf(["systemd-run", "--user", "--scope", "--quiet", "--collect", "true"])[0] == 0:
        befehl = ["systemd-run", "--user", "--scope", "--quiet", "--collect"] + befehl
    with open(_ablage("updates.log"), "w") as log:
        p = subprocess.Popen(befehl, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    with open(_ablage("updates.pid"), "w") as f:
        f.write(str(p.pid))


# ---- Schalten ----

def spaeter(befehl, sekunden=3):
    """Erst antworten, dann handeln: sonst käme vom Neustart keine Rückmeldung mehr."""
    subprocess.Popen(["sh", "-c", 'sleep %d; exec "$@"' % sekunden, "sh"] + befehl, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def strom(was):
    """was: "reboot" oder "suspend"."""
    befehl = ["systemctl", was]
    if sudo_ok():
        befehl = als_root(befehl)
    elif '"yes"' not in lauf(["busctl", "call", "org.freedesktop.login1", "/org/freedesktop/login1",
                              "org.freedesktop.login1.Manager", "Can" + was.title()])[1]:
        raise Fehler("Dafür fehlen auf diesem Rechner die Rechte (sudo ohne Kennwort).")
    spaeter(befehl)


def bildschirm_setzen(an):
    env = sitzung_env()
    for befehl in (["busctl", "--user", "set-property", *MUTTER, "i", "0" if an else "3"],
                   ["kscreen-doctor", "--dpms", "on" if an else "off"],
                   ["xset", "dpms", "force", "on" if an else "off"]):
        if shutil.which(befehl[0]) and lauf(befehl, env=env)[0] == 0:
            return
    raise Fehler("Der Bildschirm lässt sich hier nicht schalten (keine angemeldete Oberfläche?).")


def _nmcli(argumente):
    rc, aus, fehler = lauf(["nmcli"] + argumente, zeit=60)
    if rc and re.search(r"not authorized|nicht berechtigt|insufficient priv", aus + fehler, re.I) and sudo_ok():
        rc, aus, fehler = lauf(als_root(["nmcli"] + argumente), zeit=60)
    if rc:
        raise Fehler((fehler or aus or "nmcli meldet einen Fehler").splitlines()[-1][:200])
    return aus


def _pruefe_netz(ssid, kennwort, pflicht=False):
    if not ssid or len(ssid.encode()) > 32 or ssid.startswith("-") or "\n" in ssid:
        raise Fehler("So kann kein Netz heißen.")
    if (kennwort or pflicht) and not (8 <= len(kennwort) <= 63 and kennwort.isprintable()):
        raise Fehler("Ein WLAN-Kennwort hat 8 bis 63 Zeichen.")


def wlan_verbinden(ssid, kennwort=""):
    _pruefe_netz(ssid, kennwort)
    if not wlan_geraet():
        raise Fehler("Hier gibt es kein WLAN.")
    wlans = [v for v in _verbindungen(aktiv=True) if v[1] == "802-11-wireless"]
    vorher = wlans[0][0] if wlans else None
    bekannt = any(name == ssid and art == "802-11-wireless" for name, art, _ in _verbindungen())
    try:
        if bekannt:
            if kennwort:
                _nmcli(["connection", "modify", "id", ssid, "wifi-sec.psk", kennwort])
            _nmcli(["connection", "up", "id", ssid])
        else:
            _nmcli(["device", "wifi", "connect", ssid] + (["password", kennwort] if kennwort else []))
    except Fehler as e:
        # Nicht ohne Netz sitzen bleiben: zurück zu dem, was vorher ging.
        if vorher and vorher != ssid:
            lauf(["nmcli", "connection", "up", "id", vorher], zeit=60)
        raise Fehler("Verbinden ging nicht: %s" % e)


def hotspot(an, ssid="", kennwort=""):
    geraet = wlan_geraet()
    if not geraet:
        raise Fehler("Hier gibt es kein WLAN.")
    if an:
        _pruefe_netz(ssid, kennwort, pflicht=True)
        _nmcli(["device", "wifi", "hotspot", "ifname", geraet, "con-name", "clau-hotspot", "ssid", ssid, "password", kennwort])
        return
    laeuft = _hotspot_verbindung()
    if laeuft:
        _nmcli(["connection", "down", "id", laeuft[0]])


def mensch(bytes_):
    for einheit in ("B", "KB", "MB", "GB"):
        if bytes_ < 1000 or einheit == "GB":
            return ("%.1f %s" % (bytes_, einheit) if einheit == "GB" else "%d %s" % (bytes_, einheit)).replace(".", ",")
        bytes_ /= 1000


def tun(aktion, werte):
    """Ein Knopfdruck; liefert den Satz, den man danach liest."""
    if aktion == "neustart":
        strom("reboot")
        return "Neustart in ein paar Sekunden."
    if aktion == "standby":
        strom("suspend")
        return "Geht gleich in den Standby."
    if aktion == "bildschirm":
        an = bool(werte.get("an"))
        bildschirm_setzen(an)
        return "Bildschirm an." if an else "Bildschirm aus."
    if aktion == "updates":
        updates_starten()
        return "Updates laufen."
    if aktion == "entschlacken":
        posten = aufraeumen(True)
        return "Aufgeräumt: %s frei geworden." % mensch(sum(p["bytes"] for p in posten))
    if aktion == "energie":
        profil = str(werte.get("profil") or "")
        if profil not in (energie() or {}).get("wahl", []):
            raise Fehler("Dieses Energieprofil gibt es hier nicht.")
        rc, _, fehler = lauf(["powerprofilesctl", "set", profil])
        if rc:
            raise Fehler(fehler[-200:] or "Umschalten ging nicht.")
        return "Energieprofil umgeschaltet."
    if aktion == "wlan":
        wlan_verbinden(str(werte.get("ssid") or ""), str(werte.get("kennwort") or ""))
        return "Verbunden mit %s." % werte.get("ssid")
    if aktion == "hotspot":
        an = bool(werte.get("an"))
        hotspot(an, str(werte.get("ssid") or ""), str(werte.get("kennwort") or ""))
        return "Hotspot an." if an else "Hotspot aus."
    raise Fehler("Das kenne ich nicht.")


# ---- Claude-Code-Sitzungen in tmux ----

SITZUNG_RE = re.compile(r"^clau-[0-9a-f]{8}$")  # nie Bot-Dienste (clau-front-…) oder das Koppelfenster


def _cache(*teile):
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "clau", "tmux", *teile)


def _ccclau():
    """Wie rechner.ccclau_ort; steht hier noch einmal, weil diese Datei über SSH allein läuft."""
    ordner = os.environ.get("CCCLAU_DIR")
    if not ordner:
        befehl = shutil.which("clau") or os.path.expanduser("~/.local/bin/clau")
        ordner = os.path.dirname(os.path.realpath(befehl))
        if not os.path.isfile(os.path.join(ordner, "clau.sh")):
            ordner = os.path.expanduser("~/.local/share/ccclau")
    return ordner if os.path.isfile(os.path.join(ordner, "clau.sh")) else ""


def _fenster():
    """{Sitzung: (Prozess, Ordner)} aller Sitzungen, je erstes Fenster."""
    rc, aus, _ = lauf(["tmux", "list-panes", "-a", "-F", "#{session_name}|#{pane_pid}|#{pane_current_path}"])
    fenster = {}
    for zeile in aus.splitlines() if rc == 0 else []:
        teile = zeile.split("|", 2)
        if len(teile) == 3 and SITZUNG_RE.match(teile[0]) and teile[1].isdigit():
            fenster.setdefault(teile[0], (int(teile[1]), teile[2]))
    return fenster


def _belegt_je_baum(wurzeln):
    """Arbeitsspeicher je Wurzelprozess samt allen Kindern, in Bytes (ungefähr: Geteiltes zählt mehrfach)."""
    kinder, rss, seite = {}, {}, os.sysconf("SC_PAGE_SIZE")
    for eintrag in os.listdir("/proc"):
        if eintrag.isdigit():
            felder = _datei("/proc/%s/stat" % eintrag).rsplit(")", 1)[-1].split()
            if len(felder) > 21:
                kinder.setdefault(int(felder[1]), []).append(int(eintrag))
                rss[int(eintrag)] = int(felder[21]) * seite
    summen = {}
    for wurzel in wurzeln:
        offen, summe = [wurzel], 0
        while offen:
            pid = offen.pop()
            summe += rss.get(pid, 0)
            offen.extend(kinder.get(pid, []))
        summen[wurzel] = summe
    return summen


def _zuletzt(sitzung, zeilen=3):
    """Die letzten Zeilen, die die Sitzung gerade zeigt, ohne das Eingabefeld darunter."""
    rc, aus, _ = lauf(["tmux", "capture-pane", "-p", "-t", "=%s:" % sitzung])
    alle = aus.splitlines() if rc == 0 else []
    striche = [i for i, z in enumerate(alle) if z.strip().startswith("─" * 10)]
    if len(striche) >= 2:
        alle = alle[:striche[-2]]
    return [z.strip()[:200] for z in alle if z.strip()][-zeilen:]


def _sitzungsname(sitzung):
    return _datei(_cache(sitzung + ".name")).strip()[:80]


def _fortsetzen(sitzung):
    """Der Befehl, mit dem die Sitzung samt bisherigem Verlauf wieder startet; "" heißt: es gäbe nichts fortzusetzen."""
    kurz = sitzung[5:]
    verlaeufe = glob.glob(os.path.expanduser("~/.claude/projects/*/%s*.jsonl" % kurz))
    if not verlaeufe:
        return ""
    vorne = 'PATH="$HOME/.local/bin:$PATH" CLAU_UPDATE_CHECK=0 '
    # Das Startskript von clau kennt Modell, Ordner und Rechte dieser Sitzung.
    if re.search(r"(?m)^action=\w+; sid=%s" % kurz, _datei(_cache(sitzung + ".sh"))):
        return vorne + "bash " + shlex.quote(_cache(sitzung + ".sh"))
    ordner = _ccclau()
    if not ordner or len(verlaeufe) != 1:
        return ""
    sid = os.path.basename(verlaeufe[0])[:-len(".jsonl")]
    teile = ["bash", os.path.join(ordner, "clau.sh"), "--tmux-inner", "resume", sid, _sitzungsname(sitzung)]
    return vorne + " ".join(shlex.quote(t) for t in teile) + " || { echo; echo Start fehlgeschlagen.; sleep 600; }"


def sitzungen():
    """Die laufenden Sitzungen: was sie tun, wie lange sie still sind, wie viel Arbeitsspeicher sie halten."""
    fenster = _fenster()
    if not fenster:
        return []
    stand, ordner = {}, _ccclau()
    if ordner:
        rc, aus, _ = lauf(["bash", os.path.join(ordner, "clau.sh"), "--spawn-list", "--json"], zeit=40)
        try:
            stand = {s["tmux"]: s for s in json.loads(aus)} if rc == 0 else {}
        except (ValueError, KeyError, TypeError):
            stand = {}
    belegt = _belegt_je_baum([pid for pid, _ in fenster.values()])
    liste = []
    for sitzung, (pid, wo) in fenster.items():
        s = stand.get(sitzung, {})
        liste.append({"tmux": sitzung, "name": s.get("name") or _sitzungsname(sitzung) or sitzung, "ordner": wo,
                      "zustand": s.get("zustand") or "", "still_min": s.get("still_min"), "speicher": belegt.get(pid, 0),
                      "zuletzt": _zuletzt(sitzung), "neustart": bool(_fortsetzen(sitzung))})
    return sorted(liste, key=lambda e: e["name"].lower())


def sitzung_tun(sitzung, tat):
    """Eine Sitzung beenden oder neu starten; liefert den Satz, den man danach liest."""
    sitzung = str(sitzung or "")
    fenster = _fenster()
    if sitzung not in fenster:
        raise Fehler("Diese Sitzung läuft nicht (mehr).")
    if tat not in ("beenden", "neustart"):
        raise Fehler("Das kenne ich nicht.")
    name, wo = _sitzungsname(sitzung) or sitzung, fenster[sitzung][1]
    # Erst sicher sein, dass sie wiederkommt, dann beenden.
    befehl = _fortsetzen(sitzung) if tat == "neustart" else ""
    if tat == "neustart" and not befehl:
        raise Fehler("Bei dieser Sitzung ist nichts gespeichert, das sich fortsetzen ließe. Sie läuft weiter.")
    skript = _cache(sitzung + ".sh")
    rc, _, fehler = lauf(["tmux", "kill-session", "-t", "=" + sitzung])
    if rc:
        raise Fehler(fehler[-200:] or "Beenden ging nicht.")
    if tat == "beenden":
        return "Beendet: %s" % name
    text = _datei(skript)
    if "action=new;" in text:  # sonst legte sie dieselbe Kennung ein zweites Mal an
        with open(skript, "w", encoding="utf-8") as f:
            f.write(re.sub(r"(?m)^action=new;", "action=resume;", text))
    time.sleep(1)
    rc, _, fehler = lauf(["tmux", "new-session", "-d", "-s", sitzung, "-x", "200", "-y", "50", "-c",
                          wo if os.path.isdir(wo) else os.path.expanduser("~"), befehl], env=sitzung_env())
    if rc:
        raise Fehler("Beendet, aber der Neustart ging nicht: %s" % fehler[-200:])
    return "Neu gestartet: %s" % name


def antworte(auftrag):
    was, werte = auftrag[0], auftrag[1] if len(auftrag) > 1 else {}
    if was == "messen":
        return messen()
    if was == "wlan":
        return wlan()
    if was == "aufraeumen":
        return aufraeumen(False)
    if was == "sitzungen":
        return sitzungen()
    if was == "sitzung":
        return sitzung_tun(werte.get("tmux"), werte.get("tat"))
    return tun(was, werte)


def haupt(auftrag):
    try:
        print(json.dumps({"ok": True, "daten": antworte(auftrag)}))
    except Fehler as e:
        print(json.dumps({"ok": False, "fehler": str(e)}))


if __name__ == "__main__":
    # Über SSH steht der Auftrag als erste Zeile vor diesem Text (Kennwörter gehören nicht auf die Befehlszeile).
    haupt(globals().get("AUFTRAG") or [sys.argv[1] if len(sys.argv) > 1 else "messen"])
