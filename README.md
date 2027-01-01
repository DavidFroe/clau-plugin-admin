# clau-plugin-admin („rechner“)

Rechner verwalten über eine Claude-Code-Sitzung: Programme installieren und entfernen, Updates, Dienste, Neustart.
Gesteuert über den Bot (MCP) oder den Reiter „Admin“ in der App clay.

- Je Rechner eine fortlaufende Sitzung (`claude -p`, fortgesetzt mit `--resume`), die im Hintergrund arbeitet. Ohne tmux,
  deshalb unter Linux und Windows gleich.
- Die Sitzung bekommt bei jedem Auftrag einen frischen Steckbrief des Rechners in den Systemprompt.
- Modell wählbar: `sonnet` (Standard), `opus`, `haiku` oder ein lokales `owl:<Nr>` (braucht ccclau; unter Windows mit Git Bash).
- Weitere Rechner per SSH (`CLAU_RECHNER_ZIELE`, Namen aus `~/.ssh/config`), Linux oder Windows.
- Eigene Regeln je Rechner: `~/.local/share/clau-rechner/<Rechner>/hinweise.md` (gehen vor).

## Der Reiter „Admin“ in der App

Ist das Plugin eingeschaltet, bekommt clay einen eigenen Reiter:

- Auslastung: Prozessor (je Kern), Arbeitsspeicher, Auslagerung, Grafik, Platten, Lüfter und Akku, soweit der Rechner
  das ohne Root nennt. Intel-Grafik nennt unter Linux nur den Takt. Bei NVIDIA zeigt
  der Reiter außerdem den Verlauf der letzten 5 Minuten mit Spitze und Mittel: Ein kurzer Auftrag wäre zwischen zwei
  Messungen sonst unsichtbar.
- Knöpfe: Standby, Neustart, Bildschirm an/aus, Updates (Paketverwaltung, flatpak, snap; Windows: winget und Windows
  Update) und Entschlacken (Papierkorb, eigene temporäre Dateien, die seit drei Tagen unberührt sind, geladene Pakete).
- Sitzungen (nur Linux): welche Claude-Code-Sitzungen laufen, was sie gerade zeigen, wie lange sie still sind und wie
  viel Arbeitsspeicher sie halten; jede lässt sich beenden oder mit ihrem bisherigen Verlauf neu starten. Neu starten
  geht nur, wenn etwas zum Fortsetzen gespeichert ist. Der Bot und seine Dienste stehen nicht in der Liste.
- Energieregler, wenn der Rechner einen Akku hat. WLAN: Netz wählen, Kennwort setzen, Hotspot an und aus.

Die Knöpfe laufen **ohne Modell und sofort**, nach einer Rückfrage in der App. Aus dem Standby weckt die App nichts
wieder, und ein Wechsel des WLANs kann die Verbindung zum Rechner kappen. Einzelne Knöpfe nimmt eine Zeile in den
Hinweisen eines Rechners weg:

    sperre: neustart, standby, wlan

(möglich: neustart, standby, bildschirm, updates, entschlacken, energie, wlan, sitzungen). Unter Windows laufen Bildschirm, Standby
und Updates als Aufgabe in der angemeldeten Sitzung: dafür muss jemand angemeldet sein, für Updates mit Adminrechten.

## Einrichten

    clau --plugin-add https://github.com/DavidFroe/clau-plugin-admin.git
    clau --plugin-on rechner

Aktualisieren: `clau --plugin-update rechner`. Das eingebaute Plugin `admin` (nur lesen und beraten) bleibt daneben bestehen.

## Was du wissen solltest

Die Sitzung läuft **ohne Rückfragen durch Claude Code** (`--dangerously-skip-permissions`) und mit allem, was der Benutzer
darf, auch `sudo`. Sie soll bei allem Unumkehrbaren nachfragen, das ist aber eine Regel im Prompt, keine technische Sperre.
Falsch verstandene Sprache oder untergeschobene Texte (Webseiten, Mails), die den Bot zu einem Auftrag bewegen, wirken
damit direkt auf den Rechner.

Unter Windows gibt es kein `sudo`: Läuft die Sitzung ohne Administratorrechte, sagt sie das.

## Tests

    python3 -m unittest discover -s tests
