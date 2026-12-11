"""Ablauf: Druck-Taste → Einfrieren + Auswahl → Bearbeiten und Ablegen oder Aufnahme.

snip läuft nur einmal. Ein weiterer Aufruf (erneuter Druck auf die Taste) landet
über D-Bus bei der laufenden Instanz: läuft eine Aufnahme, wird sie beendet,
bzw. mit --pause pausiert. Das ersetzt PID-Datei und Signale der Bash-Version.
"""
from __future__ import annotations

import os
import shutil
import signal

from gi.repository import Gio, GLib, Gtk

from . import config, deps
from .editor import Editor
from .freeze import FreezeOverlay, Selection
from .output import finish_recording
from .recorder import Recorder
from .util import notify, stamp

APP_ID = "local.snip.Snip"


class SnipApp(Gtk.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        GLib.set_prgname("snip")
        self.cfg = config.load()
        self.recorder: Recorder | None = None
        self.busy = False

    # ------------------------------------------------------------ Lebensdauer
    # Solange ein Ablauf läuft (Menü, Dialog, Aufnahme, GIF), hält er die Anwendung
    # mit hold() am Leben; _end() gibt sie wieder frei, danach beendet sich snip.
    def _begin(self) -> None:
        self.busy = True
        self.hold()

    def _end(self, *_args: object) -> None:
        if self.busy:
            self.busy = False
            self.release()

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._on_signal)

    def _on_signal(self) -> bool:
        if self.recorder:
            self.recorder.stop()            # Aufnahme sauber speichern statt verwerfen
        else:
            self.quit()
        return True

    def do_command_line(self, cmdline: Gio.ApplicationCommandLine) -> int:
        args = cmdline.get_arguments()[1:]
        if self.recorder:
            if "--pause" in args:
                self.recorder.toggle_pause()
            else:
                self.recorder.stop()
        elif not self.busy and "--pause" not in args:
            self._begin()
            GLib.idle_add(self._start)
        return 0

    # ------------------------------------------------------------ Ablauf
    def _start(self) -> bool:
        self.cfg = config.load()
        if os.environ.get("XDG_SESSION_TYPE") == "wayland":
            notify("snip funktioniert bisher nur unter X11, nicht unter Wayland.", "dialog-error")
            self._end()
            return False
        if need := deps.missing():
            deps.install(need, self._end)
            return False
        try:
            FreezeOverlay(self._on_selection)
        except RuntimeError:
            notify("Der Bildschirm konnte nicht aufgenommen werden.", "dialog-error")
            self._end()
        return False

    def _on_selection(self, sel: Selection | None, overlay: FreezeOverlay) -> None:
        overlay.close()
        if sel is None:
            self._end()
        elif sel.target == "image":
            # Aus dem eingefrorenen Bild ausschneiden (copy: vom großen Bild lösen)
            pixbuf = overlay.shot.new_subpixbuf(sel.x, sel.y, sel.w, sel.h).copy()
            GLib.idle_add(self._deliver, pixbuf)
        else:
            # Kurz warten, bis das Standbild vom Bildschirm verschwunden ist,
            # sonst landen seine letzten Bilder im Video.
            GLib.timeout_add(200, self._start_recording, sel)

    def _deliver(self, pixbuf) -> bool:
        Editor(self.cfg, pixbuf, self._end)      # ruft _end, sobald das Fenster zu ist
        return False

    def _start_recording(self, sel: Selection) -> bool:
        w, h = sel.w - sel.w % 2, sel.h - sel.h % 2     # H.264 braucht gerade Maße
        if w <= 0 or h <= 0:
            self._end()
            return False
        out = self.cfg.videos / f"Aufnahme_{stamp()}.{sel.target}"
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            notify(f"Ordner kann nicht angelegt werden:\n{e}", "dialog-error")
            self._end()
            return False
        self.recorder = Recorder(
            sel.x, sel.y, w, h, self.cfg.fps, self.cfg.countdown,
            lambda parts, segdir: self._recorded(sel.target, out, parts, segdir))
        return False

    def _recorded(self, mode: str, out, parts: list[str], segdir: str) -> None:
        cancelled = self.recorder is not None and self.recorder.cancelled
        self.recorder = None
        if cancelled:                   # schon im Countdown abgebrochen: nichts zu melden
            shutil.rmtree(segdir, ignore_errors=True)
            self._end()
            return
        finish_recording(self.cfg, mode, parts, segdir, out, self._end)
