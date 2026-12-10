# snip

Screenshots und Bildschirmaufnahmen für die Druck-Taste (Linux, X11, Cinnamon).

Alles liegt in diesem Ordner. `~/.local/bin/snip-py` ist nur ein Verweis (Symlink) auf
`snip-py` hier, damit der Befehl im Terminal und für die Druck-Taste gefunden wird.
Wird der Ordner verschoben, den Verweis neu anlegen:

    ln -sf "$PWD/snip-py" ~/.local/bin/snip-py

| Datei | Aufgabe |
|---|---|
| `snip/app.py` | Ablauf und Einzelinstanz: ein zweiter Aufruf geht an die laufende Instanz (beendet bzw. pausiert die Aufnahme) |
| `snip/freeze.py` | Bildschirm einfrieren und Auswahlmenü anzeigen |
| `snip/recorder.py` | Videoaufnahme mit Rahmen, Steuerfeld, Leistensymbol und Pause |
| `snip/output.py` | Screenshot ablegen (Dialog), Video zusammenfügen, GIF erstellen |
| `snip/deps.py` | fehlende Programme erkennen und installieren |
| `snip/config.py` | Einstellungen aus `~/.config/snip/config.toml` (Vorlage: `config.example.toml`) |
| `snip/widgets.py` | Fortschrittsfenster, Ja/Nein-Frage, Textanzeige |

Aufrufe: `snip-py`, `snip-py --pause`, `snip-py --check`, `snip-py --demo-install`.

Benötigt: Python 3.11+ mit PyGObject (GTK 3), flameshot, slop, ffmpeg, xclip, gifsicle, notify-send.
GTK 3 ist Absicht: GTK 4 kann keine Fenster mehr positionieren, das brauchen Rahmen und Overlay.
