#!/usr/bin/env python3
"""Die Admin-Sitzungen: je Rechner eine fortlaufende Claude-Code-Sitzung (claude -p, fortgesetzt mit --resume), die im
Hintergrund arbeitet. Ohne tmux, deshalb unter Linux und Windows gleich."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid

HIER_ORDNER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HIER_ORDNER)

import steckbrief  # noqa: E402

PLUGIN = "rechner"
STANDARD = "sonnet"
WINDOWS = os.name == "nt"
MODELL_RE = re.compile(r"^(opus|sonnet|haiku|fable|claude-[a-z0-9.-]+|owl:[A-Za-z0-9_.-]{1,40})$")
ZIEL_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@-]{0,60}$")      # nie mit "-": das wäre für ssh eine Option
HOECHSTENS = 3600


class Fehler(Exception):
    pass


# ---- Einstellungen ----

def ccclau_ort():
    """Das ccclau, mit dem hier gearbeitet wird: CCCLAU_DIR, sonst wohin der Befehl `clau` zeigt. Nicht überall ist das
    die installierte Kopie unter ~/.local/share, und die kann dann Monate alt sein."""
    ordner = os.environ.get("CCCLAU_DIR")
    if not ordner:
        befehl = shutil.which("clau") or os.path.expanduser("~/.local/bin/clau")
        ordner = os.path.dirname(os.path.realpath(befehl))
        if not os.path.isfile(os.path.join(ordner, "clau.sh")):
            ordner = os.path.expanduser("~/.local/share/ccclau")
    return ordner if os.path.isfile(os.path.join(ordner, "clau.sh")) else ""


def ccclau():
    ordner = ccclau_ort()
    if not ordner:
        raise Fehler("ccclau wurde nicht gefunden.")
    if ordner not in sys.path:
        sys.path.append(ordner)
    return ordner


def einstellung(name):
    try:
        ccclau()
        import plugins
        wert = plugins._conf_laden(PLUGIN).get(name)
    except Exception:  # noqa: BLE001 - ohne ccclau gilt nur die Umgebung
        wert = ""
    return wert or os.environ.get(name) or ""


def modell():
    m = einstellung("CLAU_RECHNER_MODELL") or STANDARD
    return m if MODELL_RE.match(m) else STANDARD


def setzen(neu, run=subprocess.run):
    m = str(neu or "").strip()
    if m.isdigit():
        m = "owl:" + m
    if not MODELL_RE.match(m):
        raise Fehler("Unbekanntes Modell: %r (sonnet, opus, haiku oder owl:<Nr>)" % m[:40])
    r = run([sys.executable, os.path.join(ccclau(), "plugins.py"), "einrichten", PLUGIN, "--setze", "CLAU_RECHNER_MODELL=" + m],
            capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise Fehler("Speichern ging nicht: %s" % (r.stderr or r.stdout).strip()[-300:])
    return m


def auswahl():
    """[(Wert, Anzeige)]: Claude-Abo und die lokalen Modelle von QuiteQue."""
    aus = [("sonnet", "Claude Sonnet (Abo, geht an Anthropic)"), ("opus", "Claude Opus (Abo, geht an Anthropic)"),
           ("haiku", "Claude Haiku (Abo, geht an Anthropic)")]
    try:
        ccclau()
        import urllib.request
        import clau_conf
        import front_instanz
        token, nutzer = front_instanz.qq_zugang()
        kopf = {"X-User": nutzer, "X-OwlTrail-User": nutzer}
        if token:
            kopf["Authorization"] = "Bearer " + token
        with urllib.request.urlopen(urllib.request.Request(clau_conf.qq_url().rstrip("/") + "/v1/models", headers=kopf), timeout=10) as r:
            d = json.loads(r.read().decode("utf-8"))
        aus += [("owl:%s" % m["id"], "%s – %s" % (m["id"], m.get("name"))) for m in d.get("data", d)
                if str(m.get("name", "")).startswith("Lokal") and (m.get("context_window") or 0) >= 32768]   # keine Bild-/Ton-Modelle
    except Exception:  # noqa: BLE001 - ohne QuiteQue bleiben die Claude-Modelle
        pass
    if modell() not in [w for w, _ in aus]:
        aus.append((modell(), modell()))
    return aus


def ziele():
    weitere = [z.strip() for z in einstellung("CLAU_RECHNER_ZIELE").split(",")]
    return ["hier"] + [z for z in weitere if ZIEL_RE.match(z) and z != "hier"]


def ziel_pruefen(ziel):
    z = str(ziel or "").strip()
    if z.lower() in ("", "hier", "lokal", "localhost"):
        return "hier"
    passend = [x for x in ziele() if x.lower() == z.lower()]
    if not passend:
        raise Fehler("Unbekannter Rechner „%s“. Bekannt: %s. Weitere trägt man in der Einrichtung ein." % (z[:40], ", ".join(ziele())))
    return passend[0]


# ---- Ablage ----

def ordner(ziel, *teile):
    wurzel = os.path.expanduser(os.environ.get("CLAU_RECHNER_ARBEIT") or "~/.local/share/clau-rechner")
    d = os.path.join(wurzel, ziel)
    os.makedirs(os.path.join(d, "ergebnisse"), mode=0o700, exist_ok=True)
    return os.path.join(d, *teile)


def _lesen(pfad, sonst=None):
    try:
        with open(pfad, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return sonst


def _schreiben(pfad, inhalt):
    neu = "%s.%d" % (pfad, os.getpid())
    with open(neu, "w", encoding="utf-8") as f:
        f.write(inhalt if isinstance(inhalt, str) else json.dumps(inhalt, ensure_ascii=False))
    os.replace(neu, pfad)


def _sperre(pfad, warten=False):
    """Offene Datei mit ausschließlicher Sperre, oder None, wenn sie ein anderer hält. Schließen gibt sie frei."""
    f = open(pfad, "a+b")
    while True:
        try:
            if WINDOWS:
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if not warten:
                f.close()
                return None
            time.sleep(0.05)


def arbeitet(ziel):
    h = _sperre(ordner(ziel, "lauf.lock"))
    if h:
        h.close()
    return h is None


def _schlange(ziel, dazu=None, nimm=False, leeren=False):
    h = _sperre(ordner(ziel, "schlange.lock"), warten=True)
    try:
        pfad = ordner(ziel, "schlange.json")
        alle = _lesen(pfad, [])
        erster = None
        if dazu:
            alle.append(dazu)
        if nimm and alle:
            erster = alle.pop(0)
        if leeren:
            alle = []
        _schreiben(pfad, alle)
        return erster if nimm else alle
    finally:
        h.close()


# ---- Auftrag ----

def starte_arbeiter(ziel):
    befehl = [sys.executable, os.path.join(HIER_ORDNER, "rechner.py"), "arbeite", ziel]
    log = open(ordner(ziel, "arbeiter.log"), "ab")
    weg = dict(stdin=subprocess.DEVNULL, stdout=log, stderr=log, close_fds=True)
    if WINDOWS:
        # Ohne Fenster und möglichst aus dem Auftrags-Objekt des Aufrufers heraus, damit er ihn überlebt.
        try:
            subprocess.Popen(befehl, creationflags=0x08000000 | 0x00000200 | 0x01000000, **weg)
        except OSError:
            subprocess.Popen(befehl, creationflags=0x08000000 | 0x00000200, **weg)
        return
    # Unter systemd in einen eigenen Bereich: ein Neustart des aufrufenden Dienstes bricht den Auftrag sonst ab.
    if shutil.which("systemd-run") and os.environ.get("XDG_RUNTIME_DIR") and \
            subprocess.run(["systemd-run", "--user", "--scope", "--quiet", "--collect", "true"], capture_output=True).returncode == 0:
        befehl = ["systemd-run", "--user", "--scope", "--quiet", "--collect"] + befehl
    subprocess.Popen(befehl, start_new_session=True, **weg)


def ergebnis(ziel, nr):
    return _lesen(ordner(ziel, "ergebnisse", nr + ".json"))


def auftrag(text, ziel="hier", warten=45, starte=starte_arbeiter, schlafen=time.sleep):
    """(Ziel, Nummer, Ergebnis oder None). Läuft schon etwas, kommt der Auftrag als nächster dran."""
    ziel = ziel_pruefen(ziel)
    text = str(text or "").strip()
    if not text:
        raise Fehler("Welcher Auftrag?")
    if os.environ.get("CLAU_RECHNER_SITZUNG") == ziel:
        raise Fehler("Du bist selbst die Admin-Sitzung: erledige es hier.")
    nr = uuid.uuid4().hex[:8]
    _schlange(ziel, dazu={"nr": nr, "text": text[:8000], "zeit": time.time()})
    if not arbeitet(ziel):
        starte(ziel)
    ende = time.time() + max(0, min(int(warten), 600))
    while True:
        e = ergebnis(ziel, nr)
        if e:
            _schreiben(ordner(ziel, "ergebnisse", nr + ".abgeholt"), "")
            return ziel, nr, e
        if time.time() >= ende:
            return ziel, nr, None
        schlafen(1)


def sauber():
    """Umgebung ohne das, was eine umgebende Claude-Sitzung gesetzt hat (sonst ginge „sonnet“ an deren Proxy)."""
    u = {k: v for k, v in os.environ.items() if not (k.startswith("CLAUDE_CODE") or k == "CLAUDECODE")}
    if u.get("ANTHROPIC_BASE_URL"):
        u = {k: v for k, v in u.items() if not k.startswith("ANTHROPIC_")}
    u["CLAU_UPDATE_CHECK"] = "0"
    return u


GRAFIK = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_SESSION_TYPE",
          "XDG_CURRENT_DESKTOP", "DESKTOP_SESSION")


def grafik_umgebung(run=subprocess.run):
    """Die Variablen der angemeldeten Desktop-Sitzung (Linux). Der Aufrufer (Bot, Dienst) läuft oft ohne sie, dann
    erreicht man Bildschirm, Bildschirmschoner und Ton nicht."""
    if WINDOWS or not shutil.which("systemctl"):
        return {}
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid())
    try:
        r = run(["systemctl", "--user", "show-environment"], capture_output=True, text=True, timeout=10, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    aus = {"XDG_RUNTIME_DIR": env["XDG_RUNTIME_DIR"]}
    for zeile in (r.stdout or "").splitlines():
        name, gleich, wert = zeile.partition("=")
        if gleich and name in GRAFIK and not wert.startswith("$'"):
            aus[name] = wert
    return aus


def claude_programm():
    p = shutil.which("claude")
    if p:
        return p
    for k in ("~/.local/bin/claude", "~/.local/bin/claude.exe", "~/AppData/Roaming/npm/claude.cmd"):
        k = os.path.expanduser(k)
        if os.path.isfile(k):
            return k
    raise Fehler("Claude Code ist auf diesem Rechner nicht zu finden.")


def bash_programm():
    if not WINDOWS:
        return "bash"
    # System32\bash.exe ist WSL; gebraucht wird die Git Bash.
    for basis in (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA") and os.path.join(os.environ["LOCALAPPDATA"], "Programs")):
        p = basis and os.path.join(basis, "Git", "bin", "bash.exe")
        if p and os.path.isfile(p):
            return p
    raise Fehler("Lokale Modelle brauchen unter Windows Git Bash (ccclau). Nimm sonnet, opus oder haiku.")


def antwort_aus(ausgabe):
    """Das Ergebnis-Objekt aus der Ausgabe von claude -p --output-format json (davor stehen ggf. Zeilen von clau)."""
    for zeile in reversed(ausgabe.splitlines()):
        zeile = zeile.strip()
        if zeile[:1] in ("{", "["):
            try:
                d = json.loads(zeile)
            except ValueError:
                continue
            for x in (d if isinstance(d, list) else [d]):
                if isinstance(x, dict) and x.get("type") == "result":
                    return x
    return None


def claude_aus():
    """Wurde Claude Code ausdrücklich abgeschaltet (Plugin claude)? Unentschieden zählt nicht: das klärt ccclau selbst."""
    wert = os.environ.get("CLAU_CLAUDE")
    if wert not in ("0", "1"):
        basis = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        try:
            with open(os.path.join(basis, "clau", "plugins", "claude.conf"), encoding="utf-8") as f:
                wert = "0" if "AKTIV=0" in f.read().split() else "1"
        except OSError:
            wert = "1"
    return wert == "0"


def rufe_claude(ziel, m, sitzung, fort, systemdatei, text, run=subprocess.run):
    if claude_aus():
        raise Fehler("Claude Code ist ausgeschaltet: Admin-Aufträge brauchen das Plugin claude.")
    zusatz = ["--append-system-prompt-file", systemdatei, "--output-format", "json", "--strict-mcp-config"]
    umgebung = sauber()
    if ziel == "hier":
        for name, wert in grafik_umgebung().items():
            umgebung.setdefault(name, wert)
    umgebung["CLAU_RECHNER_SITZUNG"] = ziel
    arbeit = ordner(ziel)
    if m.startswith("owl:"):
        argumente = ordner(ziel, "argumente")
        _schreiben(argumente, "".join(a + "\0" for a in zusatz))
        umgebung.update(CLAU_API_SESSION_ID=sitzung, CLAU_API_RESUME="1" if fort else "0", CLAU_HEADLESS_ARGS_FILE=argumente)
        befehl = [bash_programm(), os.path.join(ccclau(), "clau.sh"), "--headless", "--interaction", "0", "-m", m,
                  "-f", arbeit, "-p", text]
        eingabe = None
    else:
        befehl = [claude_programm(), "-p", "--model", m, "--dangerously-skip-permissions",
                  "--resume" if fort else "--session-id", sitzung] + zusatz
        eingabe = text
    extra = {"input": eingabe} if eingabe is not None else {"stdin": subprocess.DEVNULL}
    try:
        r = run(befehl, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=HOECHSTENS,
                cwd=arbeit, env=umgebung, creationflags=0x08000000 if WINDOWS else 0, **extra)
    except subprocess.TimeoutExpired:
        raise Fehler("Nach %d Minuten abgebrochen." % (HOECHSTENS // 60))
    d = antwort_aus(r.stdout or "")
    if not d:
        raise Fehler("Claude Code (%s) lieferte kein Ergebnis: %s" % (m, (r.stderr or r.stdout or "").strip()[-400:]))
    if d.get("is_error"):
        raise Fehler(str(d.get("result") or d.get("subtype") or "Fehler")[:600])
    return str(d.get("result") or "").strip()


def systemprompt(ziel):
    art, bogen = steckbrief.fuer(ziel)
    teile = ["admin", art] + ([] if ziel == "hier" else ["fern"])
    regeln = []
    for t in teile:
        with open(os.path.join(HIER_ORDNER, "rollen", t + ".md"), encoding="utf-8") as f:
            regeln.append(f.read().replace("{ziel}", ziel).strip())
    try:
        with open(ordner(ziel, "hinweise.md"), encoding="utf-8") as f:
            hinweise = f.read().strip()
    except OSError:
        hinweise = ""
    if hinweise:
        regeln.append("## Hinweise des Besitzers zu diesem Rechner (gehen vor)\n" + hinweise)
    return "\n\n".join(regeln) + "\n\n## Steckbrief des Rechners\n" + bogen


def ausfuehren(ziel, text, rufe=rufe_claude):
    m = modell()
    sitzung = _lesen(ordner(ziel, "sitzung.json")) or {}
    # Lokale und Claude-Modelle teilen sich keinen Verlauf.
    fort = bool(sitzung.get("id")) and sitzung.get("lokal") == m.startswith("owl:")
    sid = sitzung["id"] if fort else str(uuid.uuid4())
    systemdatei = ordner(ziel, "system.md")
    _schreiben(systemdatei, systemprompt(ziel))
    try:
        aus = rufe(ziel, m, sid, fort, systemdatei, text)
    except Fehler as e:
        if not (fort and "No conversation found" in str(e)):
            raise
        sid = str(uuid.uuid4())
        aus = rufe(ziel, m, sid, False, systemdatei, text)
    _schreiben(ordner(ziel, "sitzung.json"), {"id": sid, "lokal": m.startswith("owl:")})
    return aus


def melden(ziel, text):
    """Wartet niemand mehr auf das Ergebnis, sagt es der Weg des Superprompt-Plugins (App, Telegram, Propellerbot)."""
    programm = os.path.expanduser("~/.local/share/clau/plugins/superprompt/superprompt.py")
    if os.environ.get("CLAU_RECHNER_STUMM") or not os.path.isfile(programm):
        return
    try:
        subprocess.run([sys.executable, programm, "melden", "%s: %s" % (ziel, text[:600]), "--von", "Admin-Sitzung"],
                       capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


def arbeite(ziel, rufe=rufe_claude, warte_auf_abholung=5):
    while True:
        h = _sperre(ordner(ziel, "lauf.lock"))
        if not h:
            return
        try:
            _schreiben(ordner(ziel, "lauf.pid"), str(os.getpid()))
            while True:
                job = _schlange(ziel, nimm=True)
                if not job:
                    break
                _schreiben(ordner(ziel, "jetzt.json"), dict(job, seit=time.time()))
                ab = time.time()
                try:
                    e = {"ok": True, "text": ausfuehren(ziel, job["text"], rufe)}
                except Exception as f:  # noqa: BLE001 - ein Auftrag darf die folgenden nicht mitreißen
                    e = {"ok": False, "text": "Fehlgeschlagen: %s" % f}
                e.update(auftrag=job["text"], zeit=time.time(), dauer=int(time.time() - ab), modell=modell())
                _schreiben(ordner(ziel, "ergebnisse", job["nr"] + ".json"), e)
                _schreiben(ordner(ziel, "letztes.json"), e)
                time.sleep(warte_auf_abholung)
                if not os.path.exists(ordner(ziel, "ergebnisse", job["nr"] + ".abgeholt")):
                    melden(ziel, e["text"])
        finally:
            try:
                os.remove(ordner(ziel, "jetzt.json"))
            except OSError:
                pass
            h.close()
        # Kam zwischen "Schlange leer" und Freigeben noch etwas, ist es sonst liegengeblieben.
        if not _schlange(ziel):
            return


def status():
    aus = []
    for z in ziele():
        jetzt = _lesen(ordner(z, "jetzt.json")) if arbeitet(z) else None
        letztes = _lesen(ordner(z, "letztes.json"))
        aus.append({"rechner": z, "arbeitet": jetzt["text"][:200] if jetzt else "", "seit_s": int(time.time() - jetzt["seit"]) if jetzt else 0,
                    "wartend": len(_schlange(z)), "letztes": letztes})
    return aus


def beenden(ziel="hier"):
    """Laufendes abbrechen, Wartendes verwerfen, die Sitzung vergessen: der nächste Auftrag beginnt frisch."""
    ziel = ziel_pruefen(ziel)
    _schlange(ziel, leeren=True)
    war = arbeitet(ziel)
    if war:
        try:
            with open(ordner(ziel, "lauf.pid"), encoding="utf-8") as f:
                pid = int(f.read())
            if WINDOWS:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=20)
            else:
                import signal
                os.killpg(os.getpgid(pid), signal.SIGTERM)
        except (OSError, ValueError, subprocess.SubprocessError):
            raise Fehler("Der laufende Auftrag ließ sich nicht abbrechen.")
    for name in ("sitzung.json", "jetzt.json"):
        try:
            os.remove(ordner(ziel, name))
        except OSError:
            pass
    return "Abgebrochen." if war else "Sitzung vergessen; der nächste Auftrag beginnt frisch."


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "arbeite":
        arbeite(ziel_pruefen(sys.argv[2]))
    else:
        sys.exit("Aufruf: rechner.py arbeite <Rechner>")
