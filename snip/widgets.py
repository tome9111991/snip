"""Einfache Fenster: Fortschritt, Ja/Nein-Frage, Textanzeige."""
from __future__ import annotations

from gi.repository import GLib, Gtk, Pango


class ProgressWindow(Gtk.Window):
    """Fortschrittsfenster ohne Abbrechen-Knopf; mit pulsate=True ohne Prozentangabe."""

    def __init__(self, title: str, text: str, *, pulsate: bool = False, width: int = 420):
        super().__init__(title=title)
        self.set_default_size(width, -1)
        self.set_resizable(False)
        self.set_deletable(False)
        self.set_keep_above(True)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.connect("delete-event", lambda *_: True)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=16)
        self.label = Gtk.Label(label=text, xalign=0)
        self.label.set_ellipsize(Pango.EllipsizeMode.END)
        self.label.set_max_width_chars(60)
        self.bar = Gtk.ProgressBar()
        box.pack_start(self.label, False, False, 0)
        box.pack_start(self.bar, False, False, 0)
        self.add(box)

        self._pulse = GLib.timeout_add(100, self._tick) if pulsate else 0
        self.show_all()

    def _tick(self) -> bool:
        self.bar.pulse()
        return True

    def set_text(self, text: str) -> None:
        self.label.set_text(text)

    def set_fraction(self, fraction: float) -> None:
        self.bar.set_fraction(max(0.0, min(1.0, fraction)))

    def finish(self) -> None:
        if self._pulse:
            GLib.source_remove(self._pulse)
            self._pulse = 0
        self.destroy()


def ask(text: str) -> bool:
    dialog = Gtk.MessageDialog(message_type=Gtk.MessageType.QUESTION,
                               buttons=Gtk.ButtonsType.YES_NO, text="snip")
    dialog.format_secondary_text(text)
    dialog.set_keep_above(True)
    answer = dialog.run()
    dialog.destroy()
    return answer == Gtk.ResponseType.YES


def show_text(title: str, text: str) -> None:
    dialog = Gtk.Dialog(title=title)
    dialog.add_button("Schließen", Gtk.ResponseType.CLOSE)
    dialog.set_default_size(700, 450)
    view = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
    view.get_buffer().set_text(text)
    scroll = Gtk.ScrolledWindow(vexpand=True)
    scroll.add(view)
    dialog.get_content_area().pack_start(scroll, True, True, 0)
    dialog.show_all()
    dialog.run()
    dialog.destroy()
