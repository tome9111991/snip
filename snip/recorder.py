"""Videoaufnahme eines Bildschirmbereichs.

Startet ffmpeg, zeigt einen roten Rahmen um den Bereich (außerhalb, also nicht im
Video) und ein Feld mit Laufzeit, Pause- und Stopp-Knopf. Pause beendet das
aktuelle Teilstück, Weiter beginnt ein neues; beim Stoppen bekommt der Aufrufer
die Liste der Teilstücke zum Zusammenfügen.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
from typing import Callable

import gi
from gi.repository import Gdk, GLib, Gtk

from .util import add_css

CSS = b"""
.snip-border        { background-color: #e01b24; }
.snip-border.paused { background-color: #e5a50a; }
.snip-panel { background-color: rgba(25,25,25,0.92); }
.snip-dot   { color: #ff3b30; font-size: 13pt; }
.snip-dim   { color: rgba(255,59,48,0.25); }
.snip-pdot  { color: #e5a50a; font-size: 13pt; }
.snip-time  { color: #ffffff; font-family: monospace; font-size: 12pt; font-weight: bold; }
.snip-btn   { padding: 1px 10px; }
"""

B, GAP = 3, 6        # Rahmenbreite, Abstand des Steuerfelds zum Rahmen

Stopped = Callable[[list[str], str], None]   # (Teilstücke, Ordner der Teilstücke)


def _fmt(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}"


def _popup(x: int, y: int, w: int, h: int, css_class: str) -> Gtk.Window:
    win = Gtk.Window(type=Gtk.WindowType.POPUP)
    win.get_style_context().add_class(css_class)
    win.set_default_size(w, h)
    win.move(x, y)
    return win


class Recorder:
    def __init__(self, x: int, y: int, w: int, h: int, fps: int, on_stopped: Stopped):
        self.x, self.y, self.w, self.h, self.fps = x, y, w, h, fps
        self.on_stopped = on_stopped
        self.display = os.environ.get("DISPLAY", ":0")
        self.segdir = tempfile.mkdtemp(prefix="snip-")
        self.segments: list[str] = []
        self.proc: subprocess.Popen | None = None

        self.elapsed = 0.0
        self.seg_start = time.monotonic()
        self.paused = False
        self.stopping = False
        self.blink = True

        add_css(CSS)
        self._build_borders()
        self._build_panel()
        self._build_tray()

        self._start_segment()
        GLib.timeout_add(500, self._tick)

    # ------------------------------------------------------------ ffmpeg-Teilstücke
    def _start_segment(self) -> None:
        seg = os.path.join(self.segdir, f"teil_{len(self.segments):03d}.mp4")
        self.segments.append(seg)
        self.proc = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-nostdin", "-y", "-f", "x11grab",
             "-draw_mouse", "1", "-framerate", str(self.fps),
             "-video_size", f"{self.w}x{self.h}", "-i", f"{self.display}+{self.x},{self.y}",
             "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p", seg],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _end_segment(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()       # SIGTERM: ffmpeg schreibt die Datei sauber fertig
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    # ------------------------------------------------------------ Rahmen, Feld, Leiste
    def _build_borders(self) -> None:
        x, y, w, h = self.x, self.y, self.w, self.h
        self.borders = [_popup(bx, by, bw, bh, "snip-border") for bx, by, bw, bh in
                        ((x - B, y - B, w + 2 * B, B), (x - B, y + h, w + 2 * B, B),
                         (x - B, y, B, h), (x + w, y, B, h))]
        for border in self.borders:
            border.show_all()

    def _build_panel(self) -> None:
        self.panel = _popup(0, 0, 1, 1, "snip-panel")
        box = Gtk.Box(spacing=8, margin=6)
        self.dot = Gtk.Label(label="●")
        self.dot.get_style_context().add_class("snip-dot")
        self.status = Gtk.Label(label="REC")
        self.status.get_style_context().add_class("snip-time")
        self.clock = Gtk.Label(label="00:00")
        self.clock.get_style_context().add_class("snip-time")
        self.pause_btn = Gtk.Button(label="⏸ Pause")
        self.pause_btn.get_style_context().add_class("snip-btn")
        self.pause_btn.connect("clicked", lambda *_: self.toggle_pause())
        stop_btn = Gtk.Button(label="■ Stopp")
        stop_btn.get_style_context().add_class("snip-btn")
        stop_btn.connect("clicked", lambda *_: self.stop())
        for widget in (self.dot, self.status, self.clock, self.pause_btn, stop_btn):
            box.pack_start(widget, False, False, 0)
        self.panel.add(box)

        # Feld so platzieren, dass es NICHT im aufgenommenen Bereich liegt und auch
        # nicht auf der Taskleiste (dort kämen Klicks nicht an): bevorzugt unter,
        # über, rechts oder links neben dem Bereich, sonst in eine freie Ecke. Ist
        # nirgends Platz (z. B. Vollbild), bleibt nur das Symbol in der Leiste.
        box.show_all()
        size = box.get_preferred_size()[1]
        pw, ph = size.width, size.height
        x, y, w, h = self.x, self.y, self.w, self.h
        gdk_display = Gdk.Display.get_default()
        mon = gdk_display.get_monitor_at_point(x + w // 2, y + h // 2) or gdk_display.get_monitor(0)
        wa = mon.get_workarea()                         # Bildschirm ohne Leisten
        m = B + GAP

        def fits(px: int, py: int) -> bool:
            inside = (wa.x <= px and px + pw <= wa.x + wa.width
                      and wa.y <= py and py + ph <= wa.y + wa.height)
            overlaps = px < x + w + B and px + pw > x - B and py < y + h + B and py + ph > y - B
            return inside and not overlaps

        def clamp_x(v: int) -> int:
            return max(wa.x, min(v, wa.x + wa.width - pw))

        def clamp_y(v: int) -> int:
            return max(wa.y, min(v, wa.y + wa.height - ph))

        candidates = [(clamp_x(x + w - pw), y + h + m), (clamp_x(x + w - pw), y - m - ph),
                      (x + w + m, clamp_y(y + h - ph)), (x - m - pw, clamp_y(y + h - ph)),
                      (wa.x + wa.width - pw - GAP, wa.y + wa.height - ph - GAP),
                      (wa.x + GAP, wa.y + wa.height - ph - GAP),
                      (wa.x + wa.width - pw - GAP, wa.y + GAP), (wa.x + GAP, wa.y + GAP)]
        for px, py in candidates:
            if fits(px, py):
                self.panel.resize(pw, ph)
                self.panel.move(px, py)
                self.panel.show_all()
                break

    def _build_tray(self) -> None:
        """Symbol mit Laufzeit in der Leiste (Cinnamon/XApp); Klick öffnet Pause/Stopp."""
        self.tray = self.tray_pause = None
        try:
            gi.require_version("XApp", "1.0")
            from gi.repository import XApp
        except (ImportError, ValueError):
            return
        self.tray = XApp.StatusIcon()
        self.tray.set_icon_name("media-record")
        self.tray.set_label("00:00")
        self.tray.set_tooltip_text("snip: Aufnahme läuft")
        menu = Gtk.Menu()
        self.tray_pause = Gtk.MenuItem(label="⏸ Pause")
        self.tray_pause.connect("activate", lambda *_: self.toggle_pause())
        tray_stop = Gtk.MenuItem(label="■ Stopp")
        tray_stop.connect("activate", lambda *_: self.stop())
        menu.append(self.tray_pause)
        menu.append(tray_stop)
        menu.show_all()
        self.tray.set_primary_menu(menu)
        self.tray.set_secondary_menu(menu)

    # ------------------------------------------------------------ Steuerung
    def toggle_pause(self) -> None:
        if self.stopping:
            return
        self.paused = not self.paused
        if self.paused:
            self._end_segment()
            self.elapsed += time.monotonic() - self.seg_start
        else:
            self._start_segment()
            self.seg_start = time.monotonic()

        label = "▶ Weiter" if self.paused else "⏸ Pause"
        self.pause_btn.set_label(label)
        if self.tray_pause:
            self.tray_pause.set_label(label)
        self.status.set_label("PAUSE" if self.paused else "REC")
        style = self.dot.get_style_context()
        for cls in ("snip-dim", "snip-dot", "snip-pdot"):
            style.remove_class(cls)
        style.add_class("snip-pdot" if self.paused else "snip-dot")
        for border in self.borders:
            if self.paused:
                border.get_style_context().add_class("paused")
            else:
                border.get_style_context().remove_class("paused")
        if self.tray:
            self.tray.set_icon_name("media-playback-pause" if self.paused else "media-record")
            self.tray.set_tooltip_text("snip: Aufnahme pausiert" if self.paused
                                       else "snip: Aufnahme läuft")

    def stop(self) -> None:
        if self.stopping:
            return
        self.stopping = True
        self._end_segment()
        for win in self.borders + [self.panel]:
            win.destroy()
        if self.tray:
            self.tray.set_visible(False)
            self.tray = None
        parts = [s for s in self.segments if os.path.exists(s) and os.path.getsize(s) > 0]
        self.on_stopped(parts, self.segdir)

    def _tick(self) -> bool:
        if self.stopping:
            return False
        if not self.paused and self.proc and self.proc.poll() is not None:   # ffmpeg abgestürzt
            self.stop()
            return False
        t = self.elapsed + (0 if self.paused else time.monotonic() - self.seg_start)
        self.clock.set_label(_fmt(t))
        if self.tray:
            self.tray.set_label(("⏸ " if self.paused else "") + _fmt(t))
        if not self.paused:
            self.blink = not self.blink
            style = self.dot.get_style_context()
            if self.blink:
                style.remove_class("snip-dim")
            else:
                style.add_class("snip-dim")
        return True
