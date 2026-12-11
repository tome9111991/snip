"""Einfrieren und Auswählen.

Fotografiert sofort den ganzen Bildschirm (auch offene Kontextmenüs), zeigt das
Bild abgedunkelt als Standbild über allen Monitoren und darüber eine Leiste:

    [ Bild B | MP4 M | GIF G ]  [ Bereich 1 | Fenster 2 | Vollbild 3 ]  (✕)
    darunter ein Hinweis, was als Nächstes zu tun ist

Ziel (Bild/Video) und Art der Auswahl lassen sich frei kombinieren. Im Bereich-
Modus zieht man ein Rechteck auf, im Fenster-Modus klickt man ein Fenster an,
Vollbild wählt sofort aus. Ergebnis ist eine Selection; ausgeschnitten wird aus
dem eingefrorenen Bild, nicht vom echten Bildschirm.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
from typing import Callable

import cairo
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from .util import add_css
from .windows import Rect, visible_windows

# (Schlüssel, Beschriftung, Taste)
TARGETS = [("image", "Bild", "b"), ("mp4", "MP4", "m"), ("gif", "GIF", "g")]
SHAPES = [("area", "Bereich", "1"), ("window", "Fenster", "2"), ("full", "Vollbild", "3")]
# Symbole aus dem Theme; die Arten zeichnen wir selbst (siehe _draw_shape_icon)
TARGET_ICONS = {"image": "camera-photo-symbolic", "mp4": "camera-video-symbolic",
                "gif": "media-playlist-repeat-symbolic"}
HINTS = {"area": "Rechteck aufziehen  ·  Rechtsklick verwirft  ·  Esc bricht ab",
         "window": "Fenster anklicken  ·  Esc bricht ab",
         "full": "Esc bricht ab"}

COLORS = {"image": (0.21, 0.52, 0.89), "mp4": (0.88, 0.11, 0.14), "gif": (0.88, 0.11, 0.14)}
DIM = 0.45          # wie stark alles außerhalb der Auswahl abgedunkelt wird
MIN_SIZE = 5        # kleinere Rechtecke gelten als versehentlicher Klick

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


@dataclass
class Selection:
    target: str         # image | mp4 | gif
    x: int
    y: int
    w: int
    h: int


Done = Callable[[Selection | None, "FreezeOverlay"], None]   # None = abgebrochen


def _send_escape() -> None:
    """Esc an das Fenster schicken, das gerade die Maus festhält (z. B. ein Kontextmenü)."""
    try:
        x11 = ctypes.CDLL("libX11.so.6")
        xtst = ctypes.CDLL("libXtst.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        dpy = ctypes.c_void_p(x11.XOpenDisplay(None))
        keycode = x11.XKeysymToKeycode(dpy, ctypes.c_ulong(0xff1b))
        xtst.XTestFakeKeyEvent(dpy, keycode, True, 0)
        xtst.XTestFakeKeyEvent(dpy, keycode, False, 0)
        x11.XFlush(dpy)
        x11.XCloseDisplay(dpy)
    except OSError:
        pass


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


class FreezeOverlay:
    def __init__(self, on_done: Done, target: str = "image", shape: str = "area"):
        root = Gdk.get_default_root_window()
        self.screen_w, self.screen_h = root.get_width(), root.get_height()
        shot = Gdk.pixbuf_get_from_window(root, 0, 0, self.screen_w, self.screen_h)
        if shot is None:
            raise RuntimeError("Bildschirmfoto fehlgeschlagen")
        self.shot: GdkPixbuf.Pixbuf = shot
        self.on_done = on_done
        self.target, self.shape = target, shape

        self.display = Gdk.Display.get_default()
        self.seat = self.display.get_default_seat()
        self.windows: list[Gtk.Window] = []
        self.areas: list[Gtk.DrawingArea] = []
        self.window_rects: list[Rect] = []
        self.drag_start: tuple[int, int] | None = None
        self.drag_end: tuple[int, int] = (0, 0)
        self.hover: Rect | None = None          # Fenster unter der Maus (Fenster-Modus)
        self.chosen = False

        self.grab_win: Gtk.Window | None = None
        self.grab_tries = 0
        self.esc_sent = 0
        self.esc_until = 0          # bis dahin ist ein Esc unser eigenes, fürs Kontextmenü

        add_css(CSS)
        self._build()
        # Fensterliste erst nach dem Anzeigen holen, damit das Standbild sofort erscheint
        GLib.idle_add(self._load_windows)

    # ------------------------------------------------------------ Fenster aufbauen
    def _build(self) -> None:
        screen = Gdk.Screen.get_default()
        _, px, py = self.seat.get_pointer().get_position()
        toolbar_mon = self.display.get_monitor_at_point(px, py)

        for i in range(self.display.get_n_monitors()):
            mon = self.display.get_monitor(i)
            g = mon.get_geometry()
            win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
            win.set_decorated(False)
            win.set_skip_taskbar_hint(True)
            win.set_skip_pager_hint(True)
            win.move(g.x, g.y)
            win.set_default_size(g.width, g.height)

            surface = Gdk.cairo_surface_create_from_pixbuf(
                self.shot.new_subpixbuf(g.x, g.y, g.width, g.height), 1, None)
            area = Gtk.DrawingArea()
            area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                            | Gdk.EventMask.POINTER_MOTION_MASK)
            area.connect("draw", self._draw, g, surface)
            area.connect("button-press-event", self._on_press)
            area.connect("button-release-event", self._on_release)
            area.connect("motion-notify-event", self._on_motion)
            area.connect("realize", lambda a: a.get_window().set_cursor(
                Gdk.Cursor.new_from_name(self.display, "crosshair")))
            self.areas.append(area)

            overlay = Gtk.Overlay()
            overlay.add(area)
            if mon == toolbar_mon:
                overlay.add_overlay(self._build_toolbar())
                win.connect("map-event", self._on_map)

            win.add(overlay)
            win.connect("key-press-event", self._on_key)
            win.connect("delete-event", lambda *_: True)
            win.show_all()
            win.fullscreen_on_monitor(screen, i)
            if mon == toolbar_mon:
                win.present()
            self.windows.append(win)

    def _build_toolbar(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.get_style_context().add_class("snip-toolbar")
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.START)
        box.set_margin_top(16)
        row = Gtk.Box(spacing=8)

        def radio_group(items: list[tuple[str, str, str]], active: str,
                        on_toggle: Callable[[str], None],
                        icon: Callable[[str], Gtk.Widget]) -> dict[str, Gtk.RadioButton]:
            seg = Gtk.Box(spacing=2)
            seg.get_style_context().add_class("snip-seg")
            buttons: dict[str, Gtk.RadioButton] = {}
            group = None
            for key, label, shortcut in items:
                b = Gtk.RadioButton.new_from_widget(group)
                group = group or b
                b.set_mode(False)               # wie ein Knopf aussehen, nicht wie ein Kreis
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

        def target_icon(key: str) -> Gtk.Widget:
            return Gtk.Image.new_from_icon_name(TARGET_ICONS[key], Gtk.IconSize.MENU)

        def shape_icon(key: str) -> Gtk.Widget:
            area = Gtk.DrawingArea(valign=Gtk.Align.CENTER)
            area.set_size_request(16, 16)
            area.connect("draw", _draw_shape_icon, key)
            return area

        self.target_buttons = radio_group(TARGETS, self.target, self._set_target, target_icon)
        self.target_buttons["image"].get_style_context().add_class("photo")
        for key in ("mp4", "gif"):
            self.target_buttons[key].get_style_context().add_class("rec")
        self.shape_buttons = radio_group(SHAPES, self.shape, self._set_shape, shape_icon)

        close = Gtk.Button(image=Gtk.Image.new_from_icon_name("window-close-symbolic",
                                                              Gtk.IconSize.MENU),
                           valign=Gtk.Align.CENTER, can_focus=False,
                           tooltip_text="Abbrechen (Esc)")
        close.get_style_context().add_class("snip-close")
        close.connect("clicked", lambda *_: self._cancel())
        row.pack_start(close, False, False, 0)

        self.hint = Gtk.Label(label=HINTS[self.shape])
        self.hint.get_style_context().add_class("snip-hint")
        box.pack_start(row, False, False, 0)
        box.pack_start(self.hint, False, False, 0)
        return box

    def _load_windows(self) -> bool:
        self.window_rects = visible_windows()
        return False

    def close(self) -> None:
        for win in self.windows:
            win.destroy()
        self.windows.clear()
        self.areas.clear()

    # ------------------------------------------------------------ Modus
    def _set_target(self, target: str) -> None:
        self.target = target
        self._redraw()

    def _set_shape(self, shape: str) -> None:
        self.shape = shape
        self.drag_start = None
        self.hover = None
        self.hint.set_label(HINTS[shape])
        if shape == "full":
            self._select_full()
        self._redraw()

    def _select_full(self) -> None:
        if self.target == "image":              # Bild: alle Monitore
            self._finish((0, 0, self.screen_w, self.screen_h))
        else:                                   # Video: der Monitor mit der Maus
            _, px, py = self.seat.get_pointer().get_position()
            g = self.display.get_monitor_at_point(px, py).get_geometry()
            self._finish((g.x, g.y, g.width, g.height))

    # ------------------------------------------------------------ Auswahl
    def _clip(self, rect: Rect) -> Rect | None:
        x, y, w, h = rect
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.screen_w, x + w), min(self.screen_h, y + h)
        return (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None

    def _drag_rect(self) -> Rect | None:
        if self.drag_start is None:
            return None
        (ax, ay), (bx, by) = self.drag_start, self.drag_end
        return self._clip((min(ax, bx), min(ay, by), abs(bx - ax), abs(by - ay)))

    def _window_at(self, px: int, py: int) -> Rect | None:
        for x, y, w, h in self.window_rects:    # oberstes zuerst
            if x <= px < x + w and y <= py < y + h:
                return self._clip((x, y, w, h))
        return None

    def _current_rect(self) -> Rect | None:
        if self.drag_start is not None:
            return self._drag_rect()
        if self.shape == "window":
            return self.hover
        return None

    def _finish(self, rect: Rect | None) -> None:
        if self.chosen or rect is None:
            return
        self.chosen = True
        self.seat.ungrab()
        self.display.flush()
        self.on_done(Selection(self.target, *rect), self)

    def _cancel(self) -> None:
        if self.chosen:
            return
        self.chosen = True
        self.seat.ungrab()
        self.on_done(None, self)

    # ------------------------------------------------------------ Maus
    def _on_press(self, _area: Gtk.Widget, ev: Gdk.EventButton) -> bool:
        if self.chosen:
            return True
        if ev.button == 3:                      # Rechtsklick bricht das Aufziehen ab
            self.drag_start = None
            self._redraw()
        elif ev.button == 1:
            p = (int(ev.x_root), int(ev.y_root))
            if self.shape == "window":
                self._finish(self._window_at(*p))
            else:
                self.drag_start = self.drag_end = p
                self._redraw()
        return True

    def _on_motion(self, _area: Gtk.Widget, ev: Gdk.EventMotion) -> bool:
        p = (int(ev.x_root), int(ev.y_root))
        if self.drag_start is not None:
            self.drag_end = p
            self._redraw()
        elif self.shape == "window":
            hover = self._window_at(*p)
            if hover != self.hover:
                self.hover = hover
                self._redraw()
        return True

    def _on_release(self, _area: Gtk.Widget, ev: Gdk.EventButton) -> bool:
        if ev.button != 1 or self.drag_start is None:
            return True
        self.drag_end = (int(ev.x_root), int(ev.y_root))
        rect = self._drag_rect()
        self.drag_start = None
        if rect and rect[2] >= MIN_SIZE and rect[3] >= MIN_SIZE:
            self._finish(rect)
        else:
            self._redraw()
        return True

    # ------------------------------------------------------------ Tastatur
    def _on_key(self, _win: Gtk.Window, ev: Gdk.EventKey) -> bool:
        key = Gdk.keyval_name(ev.keyval) or ""
        if key == "Escape":
            if not self.chosen and GLib.get_monotonic_time() < self.esc_until:
                return True                     # unser eigenes Esc fürs Kontextmenü
            if self.drag_start is not None:
                self.drag_start = None
                self._redraw()
            else:
                self._cancel()
            return True
        if self.chosen:
            return True
        key = key.removeprefix("KP_").lower()
        for name, _, k in TARGETS:
            if key == k:
                self.target_buttons[name].set_active(True)
                return True
        for name, _, k in SHAPES:
            if key == k:
                if name == "full" and self.shape_buttons[name].get_active():
                    self._select_full()         # Vollbild war schon gewählt
                else:
                    self.shape_buttons[name].set_active(True)
                return True
        return False

    # ------------------------------------------------------------ Zeichnen
    def _redraw(self) -> None:
        for area in self.areas:
            area.queue_draw()

    def _draw(self, _area: Gtk.DrawingArea, cr: cairo.Context, g: Gdk.Rectangle,
              surface: cairo.Surface) -> bool:
        cr.set_source_surface(surface, 0, 0)
        cr.paint()

        rect = self._current_rect()
        cr.set_source_rgba(0, 0, 0, DIM)
        cr.rectangle(0, 0, g.width, g.height)
        if rect:                                # Auswahl ausstanzen: bleibt hell
            x, y, w, h = rect[0] - g.x, rect[1] - g.y, rect[2], rect[3]
            cr.rectangle(x, y, w, h)
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.fill()
        if not rect:
            return True

        cr.set_source_rgb(*COLORS[self.target])
        cr.set_line_width(2)
        cr.rectangle(x - 1, y - 1, w + 2, h + 2)  # Rahmen außen, nicht über dem Inhalt
        cr.stroke()

        text = f"{w} × {h}"
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(13)
        ext = cr.text_extents(text)
        pad = 6
        lw, lh = ext.width + 2 * pad, 13 + 2 * pad
        lx = min(max(x, 0), g.width - lw)
        ly = y - lh - 6 if y - lh - 6 >= 0 else y + 6
        cr.set_source_rgba(0, 0, 0, 0.75)
        cr.rectangle(lx, ly, lw, lh)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.move_to(lx + pad - ext.x_bearing, ly + pad + 13 - 2)
        cr.show_text(text)
        return True

    # ------------------------------------------------------------ Maus + Tastatur festhalten
    # Damit schon der erste Klick zählt. Hält noch ein Kontextmenü die Maus fest
    # (es ist ja schon im Bild), bekommt es ein Esc.
    def _on_map(self, win: Gtk.Window, _event: Gdk.Event) -> bool:
        self.grab_win = win
        GLib.timeout_add(50, self._grab_loop)
        return False

    def _grab_loop(self) -> bool:
        if self.chosen or self.grab_win is None:
            return False
        gdk_win = self.grab_win.get_window()
        status = self.seat.grab(gdk_win, Gdk.SeatCapabilities.POINTER, True,
                                None, None, None, None)
        if status == Gdk.GrabStatus.ALREADY_GRABBED:     # fremdes Menü hält die Maus
            if self.grab_tries % 6 == 0 and self.esc_sent < 3:
                self.esc_until = GLib.get_monotonic_time() + 500_000
                _send_escape()
                self.esc_sent += 1
        elif status == Gdk.GrabStatus.SUCCESS:
            self.seat.ungrab()
            status = self.seat.grab(gdk_win, Gdk.SeatCapabilities.ALL, True,
                                    None, None, None, None)
            if status == Gdk.GrabStatus.SUCCESS:
                self.grab_win.present_with_time(Gdk.CURRENT_TIME)
                return False
        self.grab_tries += 1
        return self.grab_tries < 60                     # höchstens ca. 3 s versuchen
