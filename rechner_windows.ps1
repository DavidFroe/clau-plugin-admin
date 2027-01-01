# Dasselbe wie rechner_geraet.py, für Windows. Davor steht eine Zeile, die $b64 setzt: der Auftrag als JSON
# [was, {werte}] in Base64, damit SSID und Kennwort nie Teil des Skripttexts werden.
$ErrorActionPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'

$TAGE = 3
$ABLAGE = Join-Path $env:LOCALAPPDATA 'clau-rechner'
$LOG = Join-Path $ABLAGE 'updates.log'

function Zahl($x) { if ($null -eq $x) { $null } else { [long]$x } }

# Manches (Bildschirm, Standby) geht nur in der angemeldeten Sitzung, nicht in der von SSH: dafür eine Aufgabe.
function InSitzung($name, $skript, [switch]$hoechste) {
  $code = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($skript))
  $aktion = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -EncodedCommand $code"
  $stufe = if ($hoechste) { 'Highest' } else { 'Limited' }
  $wer = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel $stufe
  $wie = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 4)
  Register-ScheduledTask -TaskName $name -Action $aktion -Principal $wer -Settings $wie -Force -ErrorAction Stop | Out-Null
  Start-ScheduledTask -TaskName $name -ErrorAction Stop
}

function Akku {
  $b = Get-CimInstance Win32_Battery | Select-Object -First 1
  if (-not $b) { return $null }
  @{ prozent = Zahl $b.EstimatedChargeRemaining; laedt = ($b.BatteryStatus -ne 1) }
}

$PLAENE = @{ 'power-saver' = 'a1841308-3541-4fab-bc81-f71556f20b4a'; 'balanced' = '381b4222-f694-41f0-9685-ff5bb260df2e'
             'performance' = '8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c' }
$REGLER = @{ 'power-saver' = '961cc777-2547-4f9d-8174-7d86181b8a7a'; 'balanced' = '00000000-0000-0000-0000-000000000000'
             'performance' = 'ded574b5-45a0-4f42-8737-46345c09c238' }
$REIHE = 'power-saver', 'balanced', 'performance'

function Energie {
  if (-not (Akku)) { return $null }
  $liste = (powercfg /list) -join ' '
  $da = @($REIHE | Where-Object { $liste -match $PLAENE[$_] })
  if ($da.Count -gt 1) {
    $aktiv = (powercfg /getactivescheme) -join ' '
    return @{ wahl = $da; jetzt = @($da | Where-Object { $aktiv -match $PLAENE[$_] })[0]; art = 'plan' }
  }
  # Neuere Windows haben nur noch einen Plan und darüber den Regler „Energiemodus“.
  $k = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes'
  $netz = (Get-CimInstance Win32_Battery | Select-Object -First 1).BatteryStatus -ne 1
  $g = if ($netz) { $k.ActiveOverlayAcPowerScheme } else { $k.ActiveOverlayDcPowerScheme }
  $jetzt = @($REIHE | Where-Object { $REGLER[$_] -eq $g })[0]
  if (-not $jetzt) { $jetzt = 'balanced' }
  @{ wahl = $REIHE; jetzt = $jetzt; art = 'regler' }
}

function Zugang {
  [void][Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType = WindowsRuntime]
  [void][Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager, Windows.Networking.NetworkOperators, ContentType = WindowsRuntime]
  $p = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile()
  if (-not $p) { return $null }
  [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($p)
}

function HotspotStand {
  $t = Zugang
  if ($t -and "$($t.TetheringOperationalState)" -eq 'On') { @{ ssid = $t.GetCurrentAccessPointConfiguration().Ssid } }
}

function WlanDa { [bool](netsh wlan show interfaces | Select-String 'SSID') }   # Get-NetAdapter braucht Sekunden

function Jetzt-Netz {
  $z = netsh wlan show interfaces | Select-String '^\s*SSID\s*:\s*(.*)$' | Select-Object -First 1
  if ($z) { $z.Matches[0].Groups[1].Value.Trim() } else { '' }
}

function Bekannte {
  @(netsh wlan show profiles | Select-String '(All User Profile|Profil f.r alle Benutzer|Current User Profile|Profil des aktuellen Benutzers)\s*:\s*(.*)$' |
    ForEach-Object { $_.Matches[0].Groups[2].Value.Trim() })
}

function Wlan {
  if (-not (WlanDa)) { return $null }
  $jetzt = Jetzt-Netz
  $bekannt = Bekannte
  $netze = [ordered]@{}
  $n = $null
  foreach ($z in (netsh wlan show networks mode=bssid)) {
    if ($z -match '^SSID \d+ : (.*)$') {
      $name = $Matches[1].Trim()
      $n = $null
      if ($name) {
        $n = @{ ssid = $name; signal = 0; schutz = ''; aktiv = ($name -ceq $jetzt); bekannt = ($bekannt -ccontains $name) }
        $netze[$name] = $n
      }
    } elseif ($n -and $z -match '(Authentication|Authentifizierung)\s*:\s*(.*)$') { $n.schutz = $Matches[2].Trim() }
    elseif ($n -and $z -match 'Signal\s*:\s*(\d+)%') { $n.signal = [Math]::Max($n.signal, [int]$Matches[1]) }
  }
  $liste = @($netze.Values | Sort-Object { -[int]$_.aktiv }, { -$_.signal } | Select-Object -First 30)
  @{ geraet = 'WLAN'; netze = $liste; jetzt = $jetzt; hotspot = (HotspotStand) }
}

function UpdatesStand {
  if (-not (Test-Path $LOG)) { return @{ laeuft = $false; ergebnis = $null; zeilen = '' } }   # die Aufgabenplanung ist langsam
  $text = (Get-Content $LOG -Tail 12 -Encoding UTF8) -join "`n"
  $ergebnis = if ($text -match '== fertig: (\d+)\s*$') { [int]$Matches[1] } else { $null }
  $laeuft = $null -eq $ergebnis -and "$((Get-ScheduledTask -TaskName clau_updates).State)" -eq 'Running'
  @{ laeuft = $laeuft; ergebnis = $ergebnis; zeilen = $text }
}

function Messen {
  $os = Get-CimInstance Win32_OperatingSystem
  $cpu = (Get-ItemProperty 'HKLM:\HARDWARE\DESCRIPTION\System\CentralProcessor\0').ProcessorNameString   # Win32_Processor ist zäh
  $last = Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor
  $kerne = @($last | Where-Object { $_.Name -match '^\d+$' } | Sort-Object { [int]$_.Name } | ForEach-Object { [int]$_.PercentProcessorTime })
  $gesamt = [int]($last | Where-Object { $_.Name -eq '_Total' }).PercentProcessorTime
  $seite = Get-CimInstance Win32_PageFileUsage | Measure-Object AllocatedBaseSize, CurrentUsage -Sum
  $platten = @(Get-CimInstance Win32_LogicalDisk | Where-Object { $_.Size -gt 2e9 } | ForEach-Object {
      @{ ort = $_.DeviceID; gesamt = [long]$_.Size; belegt = [long]($_.Size - $_.FreeSpace) } })

  $grafik = @()
  if (Get-Command nvidia-smi) {
    $grafik = @(nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,fan.speed --format=csv,noheader,nounits |
      ForEach-Object {
        $f = $_ -split '\s*,\s*'
        @{ name = $f[0]; auslastung = ($f[1] -as [int]); speicher_belegt = (($f[2] -as [long]) * 1MB); speicher_gesamt = (($f[3] -as [long]) * 1MB)
           temp = ($f[4] -as [int]); luefter = ($f[5] -as [int]) } })
  }
  if (-not $grafik.Count) {
    $karten = @(Get-CimInstance Win32_VideoController | Where-Object { $_.Name -notmatch 'Mirage|Mirror|Basic|Remote|Virtual|DameWare' })
    $motor = Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -Filter "Name LIKE '%engtype_3D'"
    $belegt = (Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory |
      Measure-Object DedicatedUsage -Sum).Sum
    $erste = $true
    $grafik = @($karten | ForEach-Object {
        $g = @{ name = $_.Name; auslastung = $null; speicher_gesamt = $null; speicher_belegt = $null; temp = $null; luefter = $null }
        if ($erste) {
          if ($motor) { $g.auslastung = [Math]::Min(100, [int]($motor | Measure-Object UtilizationPercentage -Sum).Sum) }
          if ($_.AdapterRAM -gt 0) { $g.speicher_gesamt = [long]$_.AdapterRAM; $g.speicher_belegt = Zahl $belegt }
          $erste = $false
        }
        $g })
  }

  $luefter = @(Get-CimInstance Win32_Fan | Where-Object { $_.DesiredSpeed -gt 0 } | ForEach-Object { @{ name = $_.Name; upm = [int]$_.DesiredSpeed } })
  $hotspot = HotspotStand
  $teilt = @(); if ($hotspot) { $teilt = @("Hotspot $($hotspot.ssid)") }
  @{ art = 'windows'; name = $env:COMPUTERNAME; system = $os.Caption
     cpu = @{ name = "$cpu".Trim(); gesamt = $gesamt; kerne = $kerne }
     ram = @{ gesamt = [long]($os.TotalVisibleMemorySize * 1KB); belegt = [long](($os.TotalVisibleMemorySize - $os.FreePhysicalMemory) * 1KB) }
     swap = @{ gesamt = [long](($seite | Where-Object Property -eq 'AllocatedBaseSize').Sum * 1MB)
               belegt = [long](($seite | Where-Object Property -eq 'CurrentUsage').Sum * 1MB) }
     grafik = $grafik; platten = $platten; luefter = $luefter; akku = (Akku); energie = (Energie); bildschirm = $null
     teilt = $teilt; wlan_da = (WlanDa); updates = (UpdatesStand) }
}

# ---- Aufräumen ----

# Ein Durchgang je Eintrag, in C#: in %TEMP% liegen schnell Zehntausende. Liefert Bytes, Dateien, jüngste Änderung und
# ob etwas dagegen spricht: Verzweigungen (dahinter läge Fremdes) oder ein Ordner, den man nicht lesen darf.
$BAUM = @'
using System.Collections.Generic;
using System.IO;
public static class ClauBaum {
  public static long[] Mass(string pfad) {
    long bytes = 0, anzahl = 0, neu = 0;
    try {
      var stapel = new Stack<FileSystemInfo>();
      stapel.Push(Directory.Exists(pfad) ? (FileSystemInfo)new DirectoryInfo(pfad) : new FileInfo(pfad));
      while (stapel.Count > 0) {
        var x = stapel.Pop();
        if ((x.Attributes & FileAttributes.ReparsePoint) != 0) return new long[] { 0, 0, 0, 1 };
        if (x.LastWriteTimeUtc.Ticks > neu) neu = x.LastWriteTimeUtc.Ticks;
        var ordner = x as DirectoryInfo;
        if (ordner != null) { foreach (var k in ordner.EnumerateFileSystemInfos()) stapel.Push(k); }
        else { bytes += ((FileInfo)x).Length; anzahl++; }
      }
    } catch { return new long[] { 0, 0, 0, 1 }; }
    return new long[] { bytes, anzahl, neu, 0 };
  }
}
'@

function Aufraeumen([bool]$wirklich) {
  Add-Type -TypeDefinition $BAUM -ErrorAction Stop
  $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
  $korb = @(Get-PSDrive -PSProvider FileSystem | ForEach-Object {
      Get-ChildItem -LiteralPath (Join-Path $_.Root "`$Recycle.Bin\$sid") -Force } | Where-Object { $_.Name -ne 'desktop.ini' })
  $temp = @(Get-ChildItem -LiteralPath $env:TEMP -Force)
  $grenze = (Get-Date).ToUniversalTime().AddDays(-$TAGE).Ticks
  $posten = @()
  foreach ($paar in @(@('Papierkorb', $korb, [long]::MaxValue), @("Temporäre Dateien, seit $TAGE Tagen unberührt", $temp, $grenze))) {
    $groesse = [long]0; $anzahl = [long]0
    foreach ($x in $paar[1]) {
      $m = [ClauBaum]::Mass($x.FullName)
      if ($m[3] -or $m[2] -ge $paar[2]) { continue }
      if ($wirklich) {
        try { if ($x.PSIsContainer) { [IO.Directory]::Delete($x.FullName, $true) } else { [IO.File]::Delete($x.FullName) } }
        catch { continue }     # in Benutzung oder schreibgeschützt
      }
      $groesse += $m[0]; $anzahl += $m[1]
    }
    $posten += @{ was = $paar[0]; bytes = $groesse; dateien = $anzahl }
  }
  , $posten
}

# ---- Schalten ----

function Bildschirm([bool]$an) {
  $wert = if ($an) { -1 } else { 2 }
  $skript = @'
Add-Type -Namespace Clau -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, int m, IntPtr w, IntPtr l); [DllImport("user32.dll")] public static extern void mouse_event(int f, int x, int y, int d, IntPtr e);'
if (__WERT__ -eq -1) { [Clau.U]::mouse_event(1, 0, 1, 0, [IntPtr]::Zero); [Clau.U]::mouse_event(1, 0, -1, 0, [IntPtr]::Zero) }
[void][Clau.U]::PostMessage([IntPtr]0xffff, 0x0112, [IntPtr]0xF170, [IntPtr](__WERT__))
'@
  InSitzung 'clau_bildschirm' $skript.Replace('__WERT__', "$wert")
}

function Updates {
  if ((UpdatesStand).laeuft) { throw 'Die Updates laufen schon.' }
  New-Item -ItemType Directory -Force -Path $ABLAGE | Out-Null
  'Updates werden gestartet ...' | Out-File $LOG -Encoding utf8
  $skript = @'
$log = '__LOG__'
function Sage($t) { $t | Out-File $log -Append -Encoding utf8 }
$fehler = 0
if (Get-Command winget -ErrorAction SilentlyContinue) {
  Sage '== Programme (winget)'
  winget upgrade --all --silent --accept-package-agreements --accept-source-agreements 2>&1 | Out-File $log -Append -Encoding utf8
}
try {
  Sage '== Windows Update: suchen'
  $s = New-Object -ComObject Microsoft.Update.Session
  $neu = $s.CreateUpdateSearcher().Search("IsInstalled=0 and IsHidden=0 and Type='Software'").Updates
  Sage "$($neu.Count) gefunden"
  if ($neu.Count) {
    foreach ($u in $neu) { if (-not $u.EulaAccepted) { $u.AcceptEula() }; Sage $u.Title }
    Sage '== laden und installieren'
    $d = $s.CreateUpdateDownloader(); $d.Updates = $neu; [void]$d.Download()
    $i = $s.CreateUpdateInstaller(); $i.Updates = $neu; $r = $i.Install()
    if ($r.RebootRequired) { Sage 'Ein Neustart steht an.' }
  }
} catch { Sage "$_"; $fehler = 1 }
Sage "== fertig: $fehler"
'@
  InSitzung 'clau_updates' $skript.Replace('__LOG__', $LOG.Replace("'", "''")) -hoechste
}

function Pruefe($ssid, $kennwort, [bool]$pflicht) {
  if (-not $ssid -or $ssid.Length -gt 32 -or $ssid -match '["\r\n]') { throw 'So kann kein Netz heißen.' }
  if (($kennwort -or $pflicht) -and ($kennwort.Length -lt 8 -or $kennwort.Length -gt 63)) { throw 'Ein WLAN-Kennwort hat 8 bis 63 Zeichen.' }
}

function Verbinden($ssid, $kennwort) {
  Pruefe $ssid $kennwort $false
  $vorher = Jetzt-Netz
  if ($kennwort) {
    $n = [Security.SecurityElement]::Escape($ssid)
    $k = [Security.SecurityElement]::Escape($kennwort)
    $xml = "<?xml version=`"1.0`"?><WLANProfile xmlns=`"http://www.microsoft.com/networking/WLAN/profile/v1`"><name>$n</name>" +
      "<SSIDConfig><SSID><name>$n</name></SSID></SSIDConfig><connectionType>ESS</connectionType><connectionMode>auto</connectionMode>" +
      "<MSM><security><authEncryption><authentication>WPA2PSK</authentication><encryption>AES</encryption><useOneX>false</useOneX></authEncryption>" +
      "<sharedKey><keyType>passPhrase</keyType><protected>false</protected><keyMaterial>$k</keyMaterial></sharedKey></security></MSM></WLANProfile>"
    $datei = Join-Path $env:TEMP "clau_wlan_$PID.xml"
    [IO.File]::WriteAllText($datei, $xml)
    netsh wlan add profile filename="$datei" user=current | Out-Null
    Remove-Item -LiteralPath $datei -Force
  }
  netsh wlan connect name="$ssid" | Out-Null
  foreach ($i in 1..15) { Start-Sleep -Seconds 1; if ((Jetzt-Netz) -ceq $ssid) { return } }
  # Nicht ohne Netz sitzen bleiben.
  if ($vorher -and $vorher -cne $ssid) { netsh wlan connect name="$vorher" | Out-Null }
  throw 'Verbinden ging nicht (Kennwort oder Empfang?).'
}

function Hotspot([bool]$an, $ssid, $kennwort) {
  if ($an) { Pruefe $ssid $kennwort $true }
  $t = Zugang
  if (-not $t) { throw 'Ohne Internetverbindung gibt es hier keinen Hotspot.' }
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $als = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
  $mitWert = @($als | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  $ohne = @($als | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
  $art = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]
  if ($an) {
    $c = $t.GetCurrentAccessPointConfiguration()
    $c.Ssid = $ssid
    $c.Passphrase = $kennwort
    [void]$ohne.Invoke($null, @($t.ConfigureAccessPointAsync($c))).Wait(20000)
    $auftrag = $t.StartTetheringAsync()
  } else {
    $auftrag = $t.StopTetheringAsync()
  }
  $lauf = $mitWert.MakeGenericMethod($art).Invoke($null, @($auftrag))
  [void]$lauf.Wait(30000)
  if ("$($lauf.Result.Status)" -ne 'Success') { throw "Hotspot: $($lauf.Result.Status)" }
}

function Tun($was, $w) {
  switch ($was) {
    'neustart' { shutdown.exe /r /t 10 | Out-Null; if ($LASTEXITCODE) { throw 'Neustart ging nicht (Rechte?).' }; return 'Neustart in zehn Sekunden.' }
    'standby' {
      InSitzung 'clau_standby' "Add-Type -AssemblyName System.Windows.Forms; Start-Sleep 3; [void][System.Windows.Forms.Application]::SetSuspendState('Suspend', `$false, `$false)"
      return 'Geht gleich in den Standby.'
    }
    'bildschirm' { Bildschirm ([bool]$w.an); if ($w.an) { return 'Bildschirm an.' } else { return 'Bildschirm aus.' } }
    'updates' { Updates; return 'Updates laufen.' }
    'entschlacken' {
      $frei = (Aufraeumen $true | ForEach-Object { $_.bytes } | Measure-Object -Sum).Sum
      return ('Aufgeräumt: {0:N0} MB frei geworden.' -f ($frei / 1MB))
    }
    'energie' {
      $e = Energie
      $p = "$($w.profil)"
      if (-not $e -or $e.wahl -notcontains $p) { throw 'Dieses Energieprofil gibt es hier nicht.' }
      if ($e.art -eq 'plan') { powercfg /setactive $PLAENE[$p] } else { powercfg /overlaysetactive $REGLER[$p] }
      if ($LASTEXITCODE) { throw 'Umschalten ging nicht.' }
      return 'Energieprofil umgeschaltet.'
    }
    'wlan' { Verbinden "$($w.ssid)" "$($w.kennwort)"; return "Verbunden mit $($w.ssid)." }
    'hotspot' { Hotspot ([bool]$w.an) "$($w.ssid)" "$($w.kennwort)"; if ($w.an) { return 'Hotspot an.' } else { return 'Hotspot aus.' } }
  }
  throw 'Das kenne ich nicht.'
}

try {
  $auftrag = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b64)) | ConvertFrom-Json
  $was = $auftrag[0]
  $daten = switch ($was) {
    'messen' { Messen }
    'wlan' { Wlan }
    'aufraeumen' { , (Aufraeumen $false) }
    default { Tun $was $auftrag[1] }
  }
  $aus = @{ ok = $true; daten = $daten }
} catch {
  $aus = @{ ok = $false; fehler = "$($_.Exception.Message)" }
}
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$aus | ConvertTo-Json -Depth 6 -Compress
