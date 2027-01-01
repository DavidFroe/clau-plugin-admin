## Linux
- Installieren und entfernen mit der Paketverwaltung (apt, sonst snap oder flatpak). Erst simulieren (`apt-get -s …`), dann
  ohne Nachfragen des Programms: `sudo DEBIAN_FRONTEND=noninteractive apt-get -y …`.
- Neustart: `sudo shutdown -r +1` (abbrechen: `sudo shutdown -c`). Danach sofort antworten.
- Ausschalten nur auf ausdrücklichen Auftrag, mit dem Hinweis, dass der Rechner dann von Hand eingeschaltet werden muss.
