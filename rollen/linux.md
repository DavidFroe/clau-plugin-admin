## Linux
- Bildschirm, Bildschirmschoner, Helligkeit, Ton, Fenster: Das geht in der angemeldeten Desktop-Sitzung; ihre Variablen
  (DISPLAY, WAYLAND_DISPLAY, DBUS_SESSION_BUS_ADDRESS) sind gesetzt. GNOME-Bildschirmschoner:
  `gdbus call --session --dest org.gnome.ScreenSaver --object-path /org/gnome/ScreenSaver --method org.gnome.ScreenSaver.SetActive true`
  (`false` weckt wieder). Ton: `wpctl` oder `pactl`.
- Installieren und entfernen mit der Paketverwaltung (apt, sonst snap oder flatpak). Erst simulieren (`apt-get -s …`), dann
  ohne Nachfragen des Programms: `sudo DEBIAN_FRONTEND=noninteractive apt-get -y …`.
- Neustart: `sudo shutdown -r +1` (abbrechen: `sudo shutdown -c`). Danach sofort antworten.
- Ausschalten nur auf ausdrücklichen Auftrag, mit dem Hinweis, dass der Rechner dann von Hand eingeschaltet werden muss.
