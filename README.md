# snip

Screenshots und Bildschirmaufnahmen für die Druck-Taste (Linux, X11, Cinnamon).

Alles liegt in diesem Ordner. `~/.local/bin/snip-py` ist nur ein Verweis (Symlink) auf
`snip-py` hier, damit der Befehl im Terminal und für die Druck-Taste gefunden wird.
Wird der Ordner verschoben, den Verweis neu anlegen:

    ln -sf "$PWD/snip-py" ~/.local/bin/snip-py

## Druck-Taste

Die Druck-Taste belegt nicht Cinnamon, sondern der Tastenwächter `snip-py --hotkey`. Er läuft
im Hintergrund und wird beim Anmelden gestartet (`~/.config/autostart/snip-hotkey.desktop`):

    [Desktop Entry]
    Type=Application
    Name=snip Tastenwächter
    Exec=/home/tommi/.local/bin/snip-py --hotkey
    X-GNOME-Autostart-enabled=true

Grund: Ein offenes Kontextmenü (z. B. Rechtsklick auf den Desktop) hält die Tastatur fest,
ein Cinnamon-Tastenkürzel kommt dann nicht an. Der Wächter liest die rohen Tastenereignisse
von XInput 2, die auch dann ankommen. Ein Cinnamon-Tastenkürzel für `Print` darf es daneben
nicht geben, sonst meldet der Wächter „Druck-Taste ist schon belegt“ und beendet sich.
Umschalt/Strg/Alt+Druck bleiben bei Cinnamon.

| Datei | Aufgabe |
|---|---|
| `snip/app.py` | Ablauf und Einzelinstanz: ein zweiter Aufruf geht an die laufende Instanz (beendet bzw. pausiert die Aufnahme) |
| `snip/freeze.py` | Bildschirm einfrieren, Bereich / Fenster / Vollbild auswählen |
| `snip/startbar.py` | Startleiste über dem Standbild: Ziel, Art, Hinweis, verschiebbar |
| `snip/hotkey.py` | Tastenwächter: startet snip bei Druck, auch wenn ein Menü die Tastatur festhält |
| `snip/windows.py` | Position der sichtbaren Fenster auslesen (für den Fenster-Modus) |
| `snip/editor.py` | Screenshot bearbeiten (Stift, Marker, Formen, Schwärzen, Zuschneiden) und ablegen |
| `snip/ocr.py` | Texterkennung mit tesseract, Persönliches (E-Mail, Telefon, IBAN) finden |
| `snip/recorder.py` | Videoaufnahme mit Rahmen, Steuerfeld, Leistensymbol und Pause |
| `snip/output.py` | Screenshot ablegen (Zwischenablage/Datei), Video zusammenfügen, GIF erstellen |
| `snip/deps.py` | fehlende Programme erkennen und installieren |
| `snip/config.py` | Einstellungen aus `~/.config/snip/config.toml` (Vorlage: `config.example.toml`) |
| `snip/widgets.py` | Fortschrittsfenster, Ja/Nein-Frage, Textanzeige |

## Bedienung

Druck-Taste friert den Bildschirm ein. Oben erscheint eine Leiste:

- **Ziel:** Bild, MP4 oder GIF (Tasten `B` `M` `G`, stehen auch an den Knöpfen)
- **Art:** Bereich aufziehen, Fenster anklicken oder Vollbild (Tasten `1` `2` `3`)
- `Esc` bricht ab (beim Aufziehen erst nur das Rechteck), Rechtsklick verwirft das Rechteck
- Die Leiste lässt sich an jeder freien Stelle anfassen und verschieben, falls sie im Weg ist

Ein Video startet nach einem kurzen Countdown (3 s, einstellbar mit `[video] countdown`,
0 = sofort); erneuter Druck beendet die Aufnahme bzw. bricht den Countdown ab. Ein Bild öffnet sich im
Bearbeitungsfenster:

- **Werkzeuge** (Tasten `1`–`8`): Stift, Textmarker, Pfeil, Rechteck, Ellipse, Schwärzen,
  Radierer (löscht ganze Striche), Zuschneiden. Mit `Umschalt` rastet der Pfeil in 45°-Schritten
  ein, Rechteck und Ellipse werden gleichmäßig. Rechtsklick bricht den aktuellen Strich ab.
- **Zuschneiden** zeigt das ganze Bild, das Weggeschnittene abgedunkelt. Den gestrichelten
  Rahmen an Ecken und Kanten ziehen, innen anfassen zum Verschieben, außerhalb neu aufziehen.
  `Enter` kehrt zum vorigen Werkzeug zurück.
- **Text** (`9`) erkennt den Text im Bild und hebt die Wörter hervor. Zum Markieren darüber
  ziehen, `Strg+C` kopiert die Markierung (oder alles), `Strg+A` markiert alles.
  „Persönliches schwärzen“ legt Balken über E-Mail-Adressen, Telefonnummern und IBANs.
  Geschwärzter Text wird nie mitkopiert.
- **Farbe und Stärke** gelten für Stift und Formen gemeinsam, der Textmarker hat eigene.
- `Strg+Z` / `Strg+Y` nimmt zurück bzw. wiederholt, auch das Zuschneiden.
- **Ablegen:** `Enter` oder `Strg+C` kopiert, `Strg+S` speichert, `Strg+Umschalt+S` fragt nach
  dem Namen. `Esc` verwirft (mit Rückfrage, wenn schon etwas geändert wurde).

Aufrufe: `snip-py`, `snip-py --pause`, `snip-py --hotkey`, `snip-py --check`, `snip-py --demo-install`.

Benötigt: Python 3.11+ mit PyGObject (GTK 3), pycairo und python-xlib, dazu ffmpeg, xclip, gifsicle, notify-send.
Für die Texterkennung tesseract mit Deutsch (`tesseract-ocr-deu`); snip bietet die Installation beim ersten Benutzen an.
GTK 3 ist Absicht: GTK 4 kann keine Fenster mehr positionieren, das brauchen Rahmen und Overlay.
