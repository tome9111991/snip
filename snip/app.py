"""Ablauf: Druck-Taste → Einfrieren + Menü → Screenshot oder Aufnahme.

snip läuft nur einmal. Ein weiterer Aufruf (erneuter Druck auf die Taste) landet
über D-Bus bei der laufenden Instanz: läuft eine Aufnahme, wird sie beendet,
bzw. mit --pause pausiert. Das ersetzt PID-Datei und Signale der Bash-Version.
"""
from __future__ import annotations

import os
import signal

from gi.repository import Gio, GLib, Gtk

from . import config, deps
from .freeze import FreezeOverlay
from .output import deliver_screenshot, finish_recording
from .recorder import Recorder
from .util import notify, pixbuf_from_png, run_async, stamp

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
            FreezeOverlay(self._on_choice)
        except RuntimeError:
            notify("Der Bildschirm konnte nicht aufgenommen werden.", "dialog-error")
            self._end()
        return False

    def _on_choice(self, choice: str, overlay: FreezeOverlay) -> None:
        if choice == "full":                # Bild wurde schon beim Drücken aufgenommen
            overlay.close()
            GLib.idle_add(self._deliver, overlay.shot)
        elif choice == "area":
            def captured(_ok: bool, data: bytes | None) -> None:
                overlay.close()
                pixbuf = pixbuf_from_png(data) if data else None
                if pixbuf:
                    self._deliver(pixbuf)
                else:                       # in Flameshot abgebrochen
                    self._end()
            # Das Standbild bleibt stehen, Flameshot fotografiert es.
            run_async(["flameshot", "gui", "--raw"], captured, stdout=True)
        elif choice in ("mp4", "gif"):
            overlay.close()
            self._select_region(choice)
        else:
            overlay.close()
            self._end()

    def _deliver(self, pixbuf) -> bool:
        deliver_screenshot(self.cfg, pixbuf, self._end)
        return False

    def _select_region(self, mode: str) -> None:
        def selected(ok: bool, data: bytes | None) -> None:
            try:
                x, y, w, h = map(int, (data or b"").split())
            except ValueError:              # Esc in slop
                self._end()
                return
            w -= w % 2                      # H.264 braucht gerade Maße
            h -= h % 2
            if not ok or w <= 0 or h <= 0:
                self._end()
                return
            out = self.cfg.videos / f"Aufnahme_{stamp()}.{mode}"
            try:
                out.parent.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                notify(f"Ordner kann nicht angelegt werden:\n{e}", "dialog-error")
                self._end()
                return
            self.recorder = Recorder(
                x, y, w, h, self.cfg.fps,
                lambda parts, segdir: self._recorded(mode, out, parts, segdir))

        run_async(["slop", "-f", "%x %y %w %h", "-b", "2", "-c", "0.9,0.2,0.2,0.8"],
                  selected, stdout=True)

    def _recorded(self, mode: str, out, parts: list[str], segdir: str) -> None:
        self.recorder = None
        finish_recording(self.cfg, mode, parts, segdir, out, self._end)
