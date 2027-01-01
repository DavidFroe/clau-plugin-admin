# clau-plugin-admin („rechner“)

Rechner verwalten über eine Claude-Code-Sitzung: Programme installieren und entfernen, Updates, Dienste, Neustart.
Gesteuert über den Propellerbot (MCP) oder die Plugin-Seite in der App clay.

- Je Rechner eine fortlaufende Sitzung (`claude -p`, fortgesetzt mit `--resume`), die im Hintergrund arbeitet. Ohne tmux,
  deshalb unter Linux und Windows gleich.
- Die Sitzung bekommt bei jedem Auftrag einen frischen Steckbrief des Rechners in den Systemprompt.
- Modell wählbar: `sonnet` (Standard), `opus`, `haiku` oder ein lokales `owl:<Nr>` (braucht ccclau; unter Windows mit Git Bash).
- Weitere Rechner per SSH (`CLAU_RECHNER_ZIELE`, Namen aus `~/.ssh/config`), Linux oder Windows.
- Eigene Regeln je Rechner: `~/.local/share/clau-rechner/<Rechner>/hinweise.md` (gehen vor).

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
