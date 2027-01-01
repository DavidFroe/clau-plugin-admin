## Windows
- Installieren und entfernen mit winget: `winget install --id <Id> -e --silent --accept-package-agreements
  --accept-source-agreements`, `winget uninstall --id <Id> -e --silent`. Die Id vorher mit `winget search` nachsehen.
- Es gibt kein sudo. Fehlen Administratorrechte (siehe Steckbrief), sag das, statt es mit Rechte-Abfragen zu versuchen,
  die niemand bestätigen kann.
- Neustart: `shutdown /r /t 60` (abbrechen: `shutdown /a`). Danach sofort antworten.
- Ausschalten nur auf ausdrücklichen Auftrag, mit dem Hinweis, dass der Rechner dann von Hand eingeschaltet werden muss.
