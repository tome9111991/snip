# snip

Screenshots und Bildschirmaufnahmen für die Druck-Taste (Linux, X11, Cinnamon).

Alles liegt in diesem Ordner. `~/.local/bin/snip-py` ist nur ein Verweis (Symlink) auf
`snip-py` hier, damit der Befehl im Terminal und für die Druck-Taste gefunden wird.
Wird der Ordner verschoben, den Verweis neu anlegen:

    ln -sf "$PWD/snip-py" ~/.local/bin/snip-py

| Datei | Aufgabe |
|---|---|
| `snip/app.py` | Ablauf und Einzelinstanz: ein zweiter Aufruf geht an die laufende Instanz (beendet bzw. pausiert die Aufnahme) |
| `snip/freeze.py` | Bildschirm einfrieren, Leiste anzeigen, Bereich / Fenster / Vollbild auswählen |
| `snip/windows.py` | Position der sichtbaren Fenster auslesen (für den Fenster-Modus) |
| `snip/recorder.py` | Videoaufnahme mit Rahmen, Steuerfeld, Leistensymbol und Pause |
| `snip/output.py` | Screenshot ablegen (Dialog), Video zusammenfügen, GIF erstellen |
| `snip/deps.py` | fehlende Programme erkennen und installieren |
| `snip/config.py` | Einstellungen aus `~/.config/snip/config.toml` (Vorlage: `config.example.toml`) |
| `snip/widgets.py` | Fortschrittsfenster, Ja/Nein-Frage, Textanzeige |

## Bedienung

Druck-Taste friert den Bildschirm ein. Oben erscheint eine Leiste:

- **Ziel:** 📷 Bild, 🎬 MP4 oder 🎞️ GIF (Tasten `B` `M` `G`)
- **Art:** ▭ Bereich aufziehen, 🪟 Fenster anklicken oder 🖥️ Vollbild (Tasten `1` `2` `3`)
- `Esc` bricht ab (beim Aufziehen erst nur das Rechteck), Rechtsklick verwirft das Rechteck

Ein Bild landet im Ablage-Dialog, ein Video startet sofort. Erneuter Druck beendet die Aufnahme.

Aufrufe: `snip-py`, `snip-py --pause`, `snip-py --check`, `snip-py --demo-install`.

Benötigt: Python 3.11+ mit PyGObject (GTK 3), pycairo und python-xlib, dazu ffmpeg, xclip, gifsicle, notify-send.
GTK 3 ist Absicht: GTK 4 kann keine Fenster mehr positionieren, das brauchen Rahmen und Overlay.
