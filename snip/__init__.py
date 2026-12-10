"""snip – Screenshots und Bildschirmaufnahmen für die Druck-Taste."""
import os

# Echte Pixel statt HiDPI-Hochrechnung: slop, ffmpeg und flameshot rechnen ebenfalls
# in echten Pixeln, so passen Rahmen, Auswahl und Aufnahme immer aufeinander.
os.environ["GDK_SCALE"] = "1"

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Pango", "1.0")
