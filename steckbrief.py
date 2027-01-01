"""Was man über einen Rechner wissen muss, frisch erhoben, nur lesend: dieser (Linux oder Windows) oder einer per SSH."""
import base64
import os
import shutil
import subprocess
import time

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]

WINDOWS = r"""
$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$os=Get-CimInstance Win32_OperatingSystem; $cs=Get-CimInstance Win32_ComputerSystem
$cpu=Get-CimInstance Win32_Processor | Select-Object -First 1
$adm=([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
"Rechner: $($cs.Name), Benutzer $env:USERNAME, Administratorrechte: $(if($adm){'ja'}else{'NEIN (Installieren, Dienste und Neustart gehen dann nur teilweise)'})"
"System: $($os.Caption) $($os.Version), $($os.OSArchitecture)"
"CPU: $($cpu.Name.Trim()), $($cpu.NumberOfLogicalProcessors) Threads"
"Speicher: {0:N1} GB RAM ({1:N1} GB frei)" -f ($cs.TotalPhysicalMemory/1GB), ($os.FreePhysicalMemory/1MB)
"Platten: " + ((Get-CimInstance Win32_LogicalDisk | Where-Object { $_.Size } | ForEach-Object { "{0} {1:N0} GB, frei {2:N1} GB" -f $_.DeviceID, ($_.Size/1GB), ($_.FreeSpace/1GB) }) -join '; ')
"Paketverwaltung: " + ((@('winget','choco','scoop','pip','npm','git') | Where-Object { Get-Command $_ }) -join ', ')
"Netz: " + ((Get-CimInstance Win32_NetworkAdapterConfiguration -Filter "IPEnabled=TRUE" | ForEach-Object { "$($_.Description): $(($_.IPAddress | Where-Object { $_ -notmatch ':' }) -join ',')" }) -join '; ')
$aus=(Get-CimInstance Win32_Service -Filter "StartMode='Auto' and State!='Running'").Name
"Automatische Dienste, die nicht laufen: $(if($aus){$aus -join ', '}else{'keine'})"
$auto=(Get-CimInstance Win32_StartupCommand).Name
"Autostart: $(if($auto){$auto -join ', '}else{'nichts'})"
if ((Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') -or (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired')) { "Ein Neustart steht an (Updates)." }
"""


def lauf(*cmd, eingabe=None, zeit=60):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=zeit, input=eingabe,
                           stdin=subprocess.DEVNULL if eingabe is None else None,
                           creationflags=0x08000000 if os.name == "nt" else 0)
        return r.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _datei(pfad):
    try:
        with open(pfad, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _wert(text, name, trenner):
    for z in text.splitlines():
        k, t, v = z.partition(trenner)
        if t and k.strip() == name:
            return v.strip().strip('"')
    return ""


def _gb(kb):
    return "%.1f GB" % (int(kb.split()[0]) / 1048576) if kb else "?"


def _einheiten(*wahl):
    return [z.split()[0] for z in lauf("systemctl", *wahl, "--no-legend", "--plain").splitlines() if z.split()]


def linux():
    mem = _datei("/proc/meminfo")
    netze = [z.split() for z in lauf("ip", "-br", "-4", "address").splitlines()]
    netze = ["%s %s" % (n[0], " ".join(n[2:])) for n in netze if len(n) > 2 and not n[0].startswith(("lo", "veth", "br-", "docker"))]
    geteilt = []
    for z in lauf("nmcli", "-t", "-f", "NAME,DEVICE", "connection", "show", "--active").splitlines():
        name, _, geraet = z.rpartition(":")
        if name and lauf("nmcli", "-g", "ipv4.method", "connection", "show", name) == "shared":
            geteilt.append("%s (%s)" % (geraet, name))
    platten = lauf("df", "-h", "--output=target,size,avail,pcent", "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs",
                   "-x", "efivarfs", "-x", "overlay").splitlines()[1:]
    grafik = [z.split(": ", 1)[-1] for z in lauf("lspci").splitlines() if any(w in z for w in ("VGA", "3D controller", "Display"))]
    sudo = False
    if shutil.which("sudo"):
        sudo = subprocess.run(["sudo", "-n", "true"], capture_output=True, stdin=subprocess.DEVNULL).returncode == 0
    pakete = [p for p in ("apt-get", "dnf", "pacman", "snap", "flatpak", "pipx", "pip3", "npm", "cargo", "docker") if shutil.which(p)]
    vpn_auto = [n.split()[0] for n in netze if n.startswith("wg") and lauf("systemctl", "is-enabled", "wg-quick@" + n.split()[0]) == "enabled"]
    eigene = [e.replace(".service", "") for e in _einheiten("--user", "list-unit-files", "--type=service", "--state=enabled")]
    kaputt = _einheiten("list-units", "--state=failed") + ["%s (Benutzer)" % e for e in _einheiten("--user", "list-units", "--state=failed")]
    zeilen = [
        "Stand: %s" % time.strftime("%Y-%m-%d %H:%M"),
        "Rechner: %s, Benutzer %s, sudo %s" % (os.uname().nodename, os.environ.get("USER") or os.getuid(),
                                               "ohne Passwort" if sudo else "nur mit Passwort (du kommst nicht an root)"),
        "System: %s, Kernel %s, %s" % (_wert(_datei("/etc/os-release"), "PRETTY_NAME", "="), os.uname().release, os.uname().machine),
        "CPU: %s, %d Kerne" % (_wert(_datei("/proc/cpuinfo"), "model name", ":"), os.cpu_count() or 0),
        "Speicher: %s RAM (%s frei), Swap %s" % (_gb(_wert(mem, "MemTotal", ":")), _gb(_wert(mem, "MemAvailable", ":")),
                                                 _gb(_wert(mem, "SwapTotal", ":"))),
        "Grafik: %s" % ("; ".join(grafik) or "unbekannt"),
        "Platten (Ziel, Größe, frei, belegt): %s" % "; ".join(" ".join(z.split()) for z in platten),
        "Paketverwaltung: %s" % ", ".join(pakete),
        "Netz: %s" % "; ".join(netze),
    ]
    if geteilt:
        zeilen.append("Achtung: Dieser Rechner teilt seine Verbindung weiter über %s. Bei Neustart oder Netzänderung sind "
                      "die Geräte dahinter getrennt." % ", ".join(geteilt))
    zeilen += [
        "Beim Hochfahren: VPN %s; Benutzerdienste %s." % (", ".join(vpn_auto) or "keins", ", ".join(eigene) or "keine"),
        "Laufende tmux-Sitzungen enden bei einem Neustart.",
        "Fehlgeschlagene Dienste: %s" % (", ".join(kaputt) or "keine"),
    ]
    if os.path.isdir(os.path.expanduser("~/.local/share/clau/front/bot")) and "clay-bot" not in eigene:
        zeilen.append("Der Propellerbot hat keinen Autostart: nach einem Neustart wäre er weg.")
    if os.path.exists("/var/run/reboot-required"):
        zeilen.append("Ein Neustart steht an (Updates).")
    return "\n".join(zeilen)


def _ps():
    return ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", base64.b64encode(WINDOWS.encode("utf-16-le")).decode()]


def fuer(ziel):
    """(Art, Steckbrief) mit Art "linux" oder "windows". ziel: "hier" oder ein SSH-Name."""
    if ziel == "hier":
        if os.name == "nt":
            return "windows", lauf(*_ps()) or "Der Steckbrief ließ sich nicht erheben."
        return "linux", linux()
    art = lauf(*SSH, ziel, "uname -s || ver")
    if "Windows" in art:
        text, art = lauf(*SSH, ziel, " ".join(_ps()), zeit=120), "windows"
    elif "Linux" in art:
        with open(os.path.abspath(__file__), "rb") as f:
            text, art = lauf(*SSH, ziel, "python3 - ", eingabe=f.read(), zeit=120), "linux"
    else:
        raise RuntimeError("%s ist per SSH nicht erreichbar." % ziel)
    return art, text or "Der Steckbrief ließ sich nicht erheben."


if __name__ == "__main__":
    print(linux())
