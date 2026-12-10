"""Einfrieren: fotografiert sofort den ganzen Bildschirm (auch offene Kontextmenüs),
zeigt das Bild als Standbild über allen Monitoren und das Auswahlmenü darüber.

Bei "Bereich" bleibt das Standbild stehen, bis der Aufrufer close() aufruft –
so fotografiert Flameshot das eingefrorene Bild statt des echten Bildschirms.
"""
from __future__ import annotations

import ctypes
from typing import Callable

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from .util import add_css

ITEMS = [("area", "📷  Bereich (mit Zeichenwerkzeugen)"),
         ("full", "🖥️  Vollbild"),
         ("mp4", "🎬  Video vom Bereich → MP4"),
         ("gif", "🎞️  Video vom Bereich → GIF")]

CSS = b"""
.snip-frozen { border: 3px solid rgba(230,60,60,.9); }
.snip-menu   { background: rgba(32,32,36,.96); border-radius: 12px; padding: 14px;
               border: 1px solid rgba(255,255,255,.12); }
.snip-menu label.title { color: #eee; font-weight: bold; margin-bottom: 6px; }
.snip-menu label.hint  { color: #999; font-size: small; margin-top: 6px; }
.snip-menu button { background: rgba(255,255,255,.06); color: #eee; border: none;
                    padding: 8px 14px; border-radius: 8px; box-shadow: none; }
.snip-menu button:hover { background: rgba(80,140,255,.45); }
.snip-menu button label { color: #eee; }
"""

Choice = Callable[[str, "FreezeOverlay"], None]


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


class FreezeOverlay:
    """on_choice(wahl, overlay) bekommt 'area', 'full', 'mp4', 'gif' oder 'cancel'."""

    def __init__(self, on_choice: Choice):
        root = Gdk.get_default_root_window()
        shot = Gdk.pixbuf_get_from_window(root, 0, 0, root.get_width(), root.get_height())
        if shot is None:
            raise RuntimeError("Bildschirmfoto fehlgeschlagen")
        self.shot: GdkPixbuf.Pixbuf = shot
        self.on_choice = on_choice

        self.display = Gdk.Display.get_default()
        self.seat = self.display.get_default_seat()
        self.windows: list[Gtk.Window] = []
        self.decorations: list[Gtk.Widget] = []
        self.chosen = False
        self.grab_win: Gtk.Window | None = None
        self.grab_tries = 0
        self.esc_sent = 0
        self.esc_until = 0          # bis dahin ist ein Esc unser eigenes, fürs Kontextmenü

        add_css(CSS)
        self._build()

    # ------------------------------------------------------------ Fenster
    def _build(self) -> None:
        screen = Gdk.Screen.get_default()
        _, px, py = self.seat.get_pointer().get_position()
        menu_mon = self.display.get_monitor_at_point(px, py)

        for i in range(self.display.get_n_monitors()):
            mon = self.display.get_monitor(i)
            g = mon.get_geometry()
            win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
            win.set_decorated(False)
            win.set_skip_taskbar_hint(True)
            win.set_skip_pager_hint(True)
            win.move(g.x, g.y)
            win.set_default_size(g.width, g.height)

            overlay = Gtk.Overlay()
            overlay.add(Gtk.Image.new_from_pixbuf(
                self.shot.new_subpixbuf(g.x, g.y, g.width, g.height)))
            frame = Gtk.Box()
            frame.get_style_context().add_class("snip-frozen")
            overlay.add_overlay(frame)
            self.decorations.append(frame)

            if mon == menu_mon:
                menu = self._build_menu()
                overlay.add_overlay(menu)
                self.decorations.append(menu)
                win.connect("map-event", self._on_map)

            win.add(overlay)
            win.connect("key-press-event", self._on_key)
            win.connect("delete-event", lambda *_: True)
            win.show_all()
            win.fullscreen_on_monitor(screen, i)
            if mon == menu_mon:
                win.present()
            self.windows.append(win)

    def _build_menu(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.get_style_context().add_class("snip-menu")
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.CENTER)

        title = Gtk.Label(label="❄  Bild eingefroren – was möchtest du aufnehmen?")
        title.get_style_context().add_class("title")
        box.pack_start(title, False, False, 0)
        for n, (choice, text) in enumerate(ITEMS, 1):
            button = Gtk.Button(label=f"{n}   {text}")
            button.get_child().set_xalign(0)
            button.connect("clicked", lambda _b, c=choice: self._choose(c))
            box.pack_start(button, False, False, 0)
        hint = Gtk.Label(label="Tasten 1–4 · Esc = Abbrechen")
        hint.get_style_context().add_class("hint")
        box.pack_start(hint, False, False, 0)
        return box

    def close(self) -> None:
        for win in self.windows:
            win.destroy()
        self.windows.clear()

    # ------------------------------------------------------------ Maus + Tastatur
    # Maus und Tastatur übernehmen, damit schon der erste Klick zählt. Hält noch ein
    # Kontextmenü die Maus fest (es ist ja schon im Bild), bekommt es ein Esc.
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

    def _on_key(self, _win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = Gdk.keyval_name(event.keyval)
        if key == "Escape":
            if not self.chosen and GLib.get_monotonic_time() < self.esc_until:
                return True                             # unser eigenes Esc fürs Kontextmenü
            if not self.chosen:
                self.chosen = True
                self.seat.ungrab()
                self.on_choice("cancel", self)
            return True
        if not self.chosen and key in ("1", "2", "3", "4", "KP_1", "KP_2", "KP_3", "KP_4"):
            self._choose(ITEMS[int(key[-1]) - 1][0])
            return True
        return False

    def _choose(self, choice: str) -> None:
        if self.chosen:
            return
        self.chosen = True
        self.seat.ungrab()                              # Flameshot und slop brauchen die Maus
        self.display.flush()
        if choice != "area":
            self.on_choice(choice, self)
            return
        # Menü und Rahmen weg, neu zeichnen lassen, dann erst Flameshot starten
        for widget in self.decorations:
            widget.hide()
        GLib.timeout_add(150, lambda: (self.on_choice("area", self), False)[1])
