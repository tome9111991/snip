"""Startleiste über dem eingefrorenen Bildschirm.

    [ Bild B | MP4 M | GIF G ]  [ Bereich 1 | Fenster 2 | Vollbild 3 ]  (✕)
    darunter ein Hinweis, was als Nächstes zu tun ist

Die Leiste meldet nur, was gewählt wurde; was daraus folgt, entscheidet freeze.py.
An jeder freien Stelle lässt sie sich anfassen und innerhalb ihres Monitors verschieben.
"""
from __future__ import annotations

from typing import Callable

import cairo
from gi.repository import Gdk, Gtk

from .util import add_css

# (Schlüssel, Beschriftung, Taste)
TARGETS = [("image", "Bild", "b"), ("mp4", "MP4", "m"), ("gif", "GIF", "g")]
SHAPES = [("area", "Bereich", "1"), ("window", "Fenster", "2"), ("full", "Vollbild", "3")]
# Symbole aus dem Theme; die Arten zeichnen wir selbst (siehe _draw_shape_icon)
TARGET_ICONS = {"image": "camera-photo-symbolic", "mp4": "camera-video-symbolic",
                "gif": "media-playlist-repeat-symbolic"}
HINTS = {"area": "Rechteck aufziehen  ·  Rechtsklick verwirft  ·  Esc bricht ab",
         "window": "Fenster anklicken  ·  Esc bricht ab",
         "full": "Esc bricht ab"}

CSS = b"""
.snip-toolbar {
    background-color: rgba(30,30,34,0.97);
    border: 1px solid rgba(255,255,255,0.10);
    border-radius: 14px; padding: 8px 8px 6px 8px;
    box-shadow: 0 8px 28px rgba(0,0,0,0.5);
}
.snip-seg { background-color: rgba(255,255,255,0.05); border-radius: 10px; padding: 3px; }

.snip-toolbar button {
    background-image: none; background-color: transparent;
    border: none; border-radius: 8px; box-shadow: none;
    text-shadow: none; -gtk-icon-shadow: none; outline-color: transparent;
    color: rgba(255,255,255,0.78); padding: 5px 9px 5px 10px;
    transition: background-color 120ms ease-out, color 120ms ease-out;
}
.snip-toolbar button label         { color: inherit; }
.snip-toolbar button:hover         { background-color: rgba(255,255,255,0.10); color: #ffffff; }
.snip-toolbar button:checked       { background-color: rgba(255,255,255,0.18); color: #ffffff; }
.snip-toolbar button.photo:checked { background-color: #3584e4; }
.snip-toolbar button.rec:checked   { background-color: #e01b24; }

.snip-kbd {
    font-size: 8pt; font-weight: bold;
    color: rgba(255,255,255,0.45); background-color: rgba(255,255,255,0.08);
    border-radius: 4px; padding: 0 5px;
}
.snip-toolbar button:checked .snip-kbd { color: #ffffff; background-color: rgba(255,255,255,0.22); }

.snip-toolbar button.snip-close { border-radius: 999px; min-width: 34px; min-height: 34px; padding: 0; }
.snip-toolbar button.snip-close:hover { background-color: rgba(224,27,36,0.9); }

.snip-hint { color: rgba(255,255,255,0.5); font-size: 9pt; }
"""


def _draw_shape_icon(area: Gtk.DrawingArea, cr: cairo.Context, shape: str) -> bool:
    """Kleine Symbole für Bereich, Fenster und Vollbild in der Textfarbe des Knopfs."""
    style = area.get_style_context()
    c = style.get_color(style.get_state())
    cr.set_source_rgba(c.red, c.green, c.blue, c.alpha)
    cr.set_line_width(1.5)
    if shape == "area":                         # gestricheltes Rechteck
        cr.set_dash([2.5, 2])
        cr.rectangle(1.75, 3.25, 12.5, 9.5)
        cr.stroke()
    elif shape == "window":                     # Fenster mit Titelleiste
        cr.rectangle(1.75, 2.75, 12.5, 10.5)
        cr.stroke()
        cr.rectangle(1.75, 2.75, 12.5, 3)
        cr.fill()
    else:                                       # vier Ecken: ganzer Bildschirm
        for x, y, dx, dy in ((1.75, 2.75, 1, 1), (14.25, 2.75, -1, 1),
                             (1.75, 13.25, 1, -1), (14.25, 13.25, -1, -1)):
            cr.move_to(x, y + 4 * dy)
            cr.line_to(x, y)
            cr.line_to(x + 4 * dx, y)
        cr.stroke()
    return True


class StartBar(Gtk.EventBox):
    """Gehört als Overlay über das Standbild. Die EventBox bekommt alle Klicks,
    die kein Knopf annimmt, und dient so als Griff zum Verschieben."""

    def __init__(self, target: str, shape: str, *,
                 on_target: Callable[[str], None], on_shape: Callable[[str], None],
                 on_cancel: Callable[[], None]):
        super().__init__(visible_window=False, halign=Gtk.Align.CENTER,
                         valign=Gtk.Align.START, margin_top=16)
        add_css(CSS)
        self.on_target, self.on_shape = on_target, on_shape
        self.drag: tuple[int, int, int, int] | None = None   # Maus- und Leistenposition beim Anfassen

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.get_style_context().add_class("snip-toolbar")
        row = Gtk.Box(spacing=8)
        self.hint = Gtk.Label(label=HINTS[shape])
        self.hint.get_style_context().add_class("snip-hint")

        self.target_buttons = self._radio_group(row, TARGETS, target, on_target,
                                                self._target_icon)
        self.target_buttons["image"].get_style_context().add_class("photo")
        for key in ("mp4", "gif"):
            self.target_buttons[key].get_style_context().add_class("rec")
        self.shape_buttons = self._radio_group(row, SHAPES, shape, self._shape_toggled,
                                               self._shape_icon)

        close = Gtk.Button(image=Gtk.Image.new_from_icon_name("window-close-symbolic",
                                                              Gtk.IconSize.MENU),
                           valign=Gtk.Align.CENTER, can_focus=False,
                           tooltip_text="Abbrechen (Esc)")
        close.get_style_context().add_class("snip-close")
        close.connect("clicked", lambda *_: on_cancel())
        row.pack_start(close, False, False, 0)

        box.pack_start(row, False, False, 0)
        box.pack_start(self.hint, False, False, 0)
        self.add(box)

        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.POINTER_MOTION_MASK)
        self.connect("realize", lambda *_: self._set_cursor("grab"))
        self.connect("button-press-event", self._on_press)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("button-release-event", self._on_release)

    # ------------------------------------------------------------ Aufbau
    @staticmethod
    def _radio_group(row: Gtk.Box, items: list[tuple[str, str, str]], active: str,
                     on_toggle: Callable[[str], None],
                     icon: Callable[[str], Gtk.Widget]) -> dict[str, Gtk.RadioButton]:
        seg = Gtk.Box(spacing=2)
        seg.get_style_context().add_class("snip-seg")
        buttons: dict[str, Gtk.RadioButton] = {}
        group = None
        for key, label, shortcut in items:
            b = Gtk.RadioButton.new_from_widget(group)
            group = group or b
            b.set_mode(False)                   # wie ein Knopf aussehen, nicht wie ein Kreis
            b.set_can_focus(False)
            inner = Gtk.Box(spacing=7)
            inner.pack_start(icon(key), False, False, 0)
            inner.pack_start(Gtk.Label(label=label), False, False, 0)
            kbd = Gtk.Label(label=shortcut.upper(), valign=Gtk.Align.CENTER)
            kbd.get_style_context().add_class("snip-kbd")
            inner.pack_start(kbd, False, False, 2)
            b.add(inner)
            b.set_active(key == active)
            b.connect("toggled", lambda btn, k=key: btn.get_active() and on_toggle(k))
            seg.pack_start(b, False, False, 0)
            buttons[key] = b
        row.pack_start(seg, False, False, 0)
        return buttons

    @staticmethod
    def _target_icon(key: str) -> Gtk.Widget:
        return Gtk.Image.new_from_icon_name(TARGET_ICONS[key], Gtk.IconSize.MENU)

    @staticmethod
    def _shape_icon(key: str) -> Gtk.Widget:
        area = Gtk.DrawingArea(valign=Gtk.Align.CENTER)
        area.set_size_request(16, 16)
        area.connect("draw", _draw_shape_icon, key)
        return area

    # ------------------------------------------------------------ Auswahl
    def _shape_toggled(self, shape: str) -> None:
        self.hint.set_label(HINTS[shape])
        self.on_shape(shape)

    def handle_key(self, key: str) -> bool:
        """Tastenkürzel (B/M/G, 1/2/3) wie einen Klick behandeln. Ist der Knopf schon
        gewählt, wird die Wahl trotzdem gemeldet, etwa für ein zweites Vollbild."""
        for items, buttons, notify in ((TARGETS, self.target_buttons, self.on_target),
                                       (SHAPES, self.shape_buttons, self.on_shape)):
            for name, _, k in items:
                if key == k:
                    if buttons[name].get_active():
                        notify(name)
                    else:
                        buttons[name].set_active(True)
                    return True
        return False

    # ------------------------------------------------------------ Verschieben
    def _set_cursor(self, name: str) -> None:
        if gdk_win := self.get_window():
            gdk_win.set_cursor(Gdk.Cursor.new_from_name(self.get_display(), name))

    def _on_press(self, _w: Gtk.Widget, ev: Gdk.EventButton) -> bool:
        if ev.button != 1 or ev.type != Gdk.EventType.BUTTON_PRESS:
            return True
        x, y = self.translate_coordinates(self.get_parent(), 0, 0)
        # ab jetzt an fester Stelle statt mittig, damit sie der Maus folgen kann
        self.set_halign(Gtk.Align.START)
        self.set_margin_start(x)
        self.set_margin_top(y)
        self.drag = (int(ev.x_root), int(ev.y_root), x, y)
        self.grab_add()                         # Bewegungen auch außerhalb der Leiste
        self._set_cursor("grabbing")
        return True

    def _on_motion(self, _w: Gtk.Widget, ev: Gdk.EventMotion) -> bool:
        if self.drag is None:
            return False
        mx, my, x, y = self.drag
        parent = self.get_parent()
        max_x = parent.get_allocated_width() - self.get_allocated_width()
        max_y = parent.get_allocated_height() - self.get_allocated_height()
        self.set_margin_start(max(0, min(x + int(ev.x_root) - mx, max_x)))
        self.set_margin_top(max(0, min(y + int(ev.y_root) - my, max_y)))
        return True

    def _on_release(self, _w: Gtk.Widget, ev: Gdk.EventButton) -> bool:
        if ev.button != 1 or self.drag is None:
            return False
        self.drag = None
        self.grab_remove()
        self._set_cursor("grab")
        return True
