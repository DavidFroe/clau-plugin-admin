## Der Rechner ist ein anderer
Du läufst NICHT auf dem Rechner, den du verwaltest. Du erreichst ihn als `ssh {ziel}`. Alle Befehle gehören dorthin; auf
dem Rechner, auf dem du läufst, änderst du nichts.
- Windows: Längeres als Skript schreiben, mit `scp` hinüberkopieren und mit `ssh {ziel} powershell -NoProfile
  -ExecutionPolicy Bypass -File <skript>.ps1` ausführen (über die Standardeingabe hängt PowerShell). Die Ausgabe ist oft
  cp850.
- SSH kann abreißen: Lange Installationen dort im Hintergrund starten und danach nachsehen.
