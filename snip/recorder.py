"""Videoaufnahme eines Bildschirmbereichs.

Zählt auf Wunsch erst herunter (große Zahl mitten im Bereich), startet dann
ffmpeg und zeigt einen roten Rahmen um den Bereich (außerhalb, also nicht im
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

import cairo
import gi
from gi.repository import Gdk, GLib, Gtk

from .util import add_css

CSS = b"""
.snip-border        { background-color: #e01b24; }
.snip-border.paused { background-color: #e5a50a; }
.snip-countdown { background-color: transparent; }

window.snip-panel       { background-color: transparent; }
window.snip-panel.solid { background-color: #1c1c1e; }
.snip-pill {
    background-color: rgba(28,28,30,0.94);
    border: 1px solid rgba(255,255,255,0.10);
    border-radius: 999px;
    padding: 5px 5px 5px 14px;
}
.snip-panel.solid .snip-pill { border-radius: 0; border-width: 0; }

.snip-dot {
    min-width: 10px; min-height: 10px; border-radius: 999px;
    background-color: #ff3b30; box-shadow: 0 0 6px 1px rgba(255,59,48,0.75);
    transition: background-color 450ms ease-in-out, box-shadow 450ms ease-in-out;
}
.snip-dot.dim     { background-color: rgba(255,59,48,0.30); box-shadow: none; }
.snip-dot.paused  { background-color: #f6b73c; box-shadow: none; }
.snip-dot.waiting { background-color: rgba(255,255,255,0.35); box-shadow: none; }

.snip-time        { color: #ffffff; font-family: monospace; font-size: 14pt; font-weight: bold; }
.snip-time.paused { color: #f6b73c; }
.snip-status         { color: #ff6b63; font-size: 7.5pt; font-weight: bold; }
.snip-status.paused  { color: #f6b73c; }
.snip-status.waiting { color: rgba(255,255,255,0.55); }
.snip-sep { background-color: rgba(255,255,255,0.12); min-width: 1px; margin: 6px 4px; }

button.snip-round {
    background-image: none; background-color: rgba(255,255,255,0.10);
    border: none; box-shadow: none; text-shadow: none; -gtk-icon-shadow: none;
    border-radius: 999px; min-width: 32px; min-height: 32px; padding: 0;
    color: #ffffff; outline-color: transparent;
    transition: background-color 150ms ease-out;
}
button.snip-round:hover    { background-color: rgba(255,255,255,0.20); }
button.snip-round:active   { background-color: rgba(255,255,255,0.28); }
button.snip-round:disabled { background-color: rgba(255,255,255,0.04); color: rgba(255,255,255,0.25); }
button.snip-round.snip-stop        { background-color: #e01b24; }
button.snip-round.snip-stop:hover  { background-color: #f0323a; }
button.snip-round.snip-stop:active { background-color: #b5161d; }
"""

B, GAP = 3, 6        # Rahmenbreite, Abstand des Steuerfelds zum Rahmen
CD_SIZE = 150        # Kantenlänge der Countdown-Anzeige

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
    def __init__(self, x: int, y: int, w: int, h: int, fps: int, countdown: int,
                 on_stopped: Stopped):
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
        self.cancelled = False      # während des Countdowns abgebrochen
        self.blink = True
        self.remaining = countdown
        self.countdown_win: Gtk.Window | None = None

        add_css(CSS)
        self._build_borders()
        self._build_panel()
        self._build_tray()

        if self.remaining > 0:
            self._show_countdown()
            GLib.timeout_add(1000, self._count)
        else:
            self._begin()
        GLib.timeout_add(500, self._tick)

    # ------------------------------------------------------------ Countdown
    @property
    def counting(self) -> bool:
        return self.proc is None and not self.segments

    def _show_countdown(self) -> None:
        """Große Zahl mitten im Bereich; verschwindet, bevor die Aufnahme beginnt."""
        win = _popup(self.x + (self.w - CD_SIZE) // 2, self.y + (self.h - CD_SIZE) // 2,
                     CD_SIZE, CD_SIZE, "snip-countdown")
        visual = win.get_screen().get_rgba_visual()
        if visual and win.get_screen().is_composited():
            win.set_visual(visual)              # runde Scheibe statt Quadrat
        win.set_app_paintable(True)
        win.connect("draw", self._draw_countdown)
        win.show_all()
        self.countdown_win = win
        self._set_state("waiting")
        self._update_countdown()

    def _draw_countdown(self, _win: Gtk.Window, cr: cairo.Context) -> bool:
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        r = CD_SIZE / 2
        cr.arc(r, r, r - 2, 0, 6.2832)
        cr.set_source_rgba(0.1, 0.1, 0.1, 0.85)
        cr.fill_preserve()
        cr.set_source_rgb(0.88, 0.11, 0.14)
        cr.set_line_width(4)
        cr.stroke()
        text = str(self.remaining)
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(CD_SIZE * 0.55)
        ext = cr.text_extents(text)
        cr.move_to(r - ext.x_bearing - ext.width / 2, r - ext.y_bearing - ext.height / 2)
        cr.set_source_rgb(1, 1, 1)
        cr.show_text(text)
        return True

    def _update_countdown(self) -> None:
        self.clock.set_label(f"0:{self.remaining:02d}")
        if self.tray:
            self.tray.set_label(f"Start in {self.remaining}")
        if self.countdown_win:
            self.countdown_win.queue_draw()

    def _count(self) -> bool:
        if self.stopping:
            return False
        self.remaining -= 1
        if self.remaining > 0:
            self._update_countdown()
            return True
        # Anzeige weg und kurz warten, bis sie wirklich vom Bildschirm ist,
        # sonst landet sie im ersten Bild des Videos.
        self.countdown_win.destroy()
        self.countdown_win = None
        GLib.timeout_add(200, self._begin)
        return False

    def _begin(self) -> bool:
        if self.stopping:
            return False
        self._start_segment()
        self.seg_start = time.monotonic()
        self.clock.set_label("00:00")
        if self.tray:
            self.tray.set_label("00:00")
        self._set_state("rec")
        return False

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
        # Abgerundete „Pille“: ● 00:12 REC | (⏸) (■)
        self.panel = _popup(0, 0, 1, 1, "snip-panel")
        screen = self.panel.get_screen()
        if screen.get_rgba_visual() and screen.is_composited():
            self.panel.set_visual(screen.get_rgba_visual())    # runde Ecken
        else:
            self.panel.get_style_context().add_class("solid")
        box = Gtk.Box(spacing=10)
        box.get_style_context().add_class("snip-pill")

        self.dot = Gtk.Box(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        self.clock = Gtk.Label(label="00:00", width_chars=5, xalign=1)
        self.status = Gtk.Label(label="REC", valign=Gtk.Align.CENTER, xalign=0)
        sep = Gtk.Box()
        self.pause_icon = Gtk.Image()
        self.pause_btn = Gtk.Button(image=self.pause_icon, valign=Gtk.Align.CENTER,
                                    relief=Gtk.ReliefStyle.NONE, can_focus=False)
        self.pause_btn.connect("clicked", lambda *_: self.toggle_pause())
        stop_btn = Gtk.Button(image=Gtk.Image.new_from_icon_name(
                                  "media-playback-stop-symbolic", Gtk.IconSize.BUTTON),
                              valign=Gtk.Align.CENTER, relief=Gtk.ReliefStyle.NONE,
                              can_focus=False, tooltip_text="Aufnahme beenden")
        stop_btn.connect("clicked", lambda *_: self.stop())
        self.stop_btn = stop_btn
        for widget, cls in ((self.dot, "snip-dot"), (self.clock, "snip-time"),
                            (self.status, "snip-status"), (sep, "snip-sep"),
                            (self.pause_btn, "snip-round"), (stop_btn, "snip-round")):
            widget.get_style_context().add_class(cls)
            box.pack_start(widget, False, False, 0)
        stop_btn.get_style_context().add_class("snip-stop")
        box.set_spacing(8)
        self.panel.add(box)
        # Breite des Status-Texts festlegen, damit die Pille nicht hin- und herspringt
        widths = []
        for text in ("START", "REC", "PAUSE"):
            self.status.set_label(text)
            widths.append(self.status.get_preferred_width()[1])
        self.status.set_size_request(max(widths), -1)
        self._set_state("rec")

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
        if self.stopping or self.counting:
            return
        self.paused = not self.paused
        if self.paused:
            self._end_segment()
            self.elapsed += time.monotonic() - self.seg_start
        else:
            self._start_segment()
            self.seg_start = time.monotonic()

        self._set_state("paused" if self.paused else "rec")

    def _set_state(self, state: str) -> None:
        """Aussehen für waiting (Countdown), rec oder paused."""
        texts = {"waiting": "START", "rec": "REC", "paused": "PAUSE"}
        self.status.set_label(texts[state])
        for widget in (self.dot, self.clock, self.status):
            style = widget.get_style_context()
            for cls in ("dim", "paused", "waiting"):
                style.remove_class(cls)
            if state != "rec":
                style.add_class(state)

        icon = "media-playback-start-symbolic" if state == "paused" else "media-playback-pause-symbolic"
        self.pause_icon.set_from_icon_name(icon, Gtk.IconSize.BUTTON)
        self.pause_btn.set_tooltip_text("Weiter aufnehmen" if state == "paused" else "Pause")
        self.pause_btn.set_sensitive(state != "waiting")
        self.stop_btn.set_tooltip_text("Abbrechen" if state == "waiting" else "Aufnahme beenden")

        for border in self.borders:
            if state == "paused":
                border.get_style_context().add_class("paused")
            else:
                border.get_style_context().remove_class("paused")

        tray = getattr(self, "tray", None)
        if tray:
            self.tray_pause.set_label("▶ Weiter" if state == "paused" else "⏸ Pause")
            self.tray_pause.set_sensitive(state != "waiting")
            tray.set_icon_name("media-playback-pause" if state == "paused" else "media-record")
            tray.set_tooltip_text({"waiting": "snip: Aufnahme startet gleich",
                                   "rec": "snip: Aufnahme läuft",
                                   "paused": "snip: Aufnahme pausiert"}[state])

    def stop(self) -> None:
        if self.stopping:
            return
        self.stopping = True
        self.cancelled = self.counting
        self._end_segment()
        for win in self.borders + [self.panel, self.countdown_win]:
            if win:
                win.destroy()
        if self.tray:
            self.tray.set_visible(False)
            self.tray = None
        parts = [s for s in self.segments if os.path.exists(s) and os.path.getsize(s) > 0]
        self.on_stopped(parts, self.segdir)

    def _tick(self) -> bool:
        if self.stopping:
            return False
        if self.counting:
            return True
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
                style.remove_class("dim")
            else:
                style.add_class("dim")
        return True
