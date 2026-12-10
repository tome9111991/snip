"""Kleine Helfer: Benachrichtigungen, Zeitstempel, Programme im Hintergrund starten."""
from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk


def stamp() -> str:
    return time.strftime("%Y-%m-%d_%H-%M-%S")


def notify(text: str, icon: str = "camera-photo") -> None:
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "snip", "-i", icon, "snip", text],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    else:
        print(f"snip: {text}", file=sys.stderr)


def open_folder(path: Path) -> None:
    subprocess.Popen(["xdg-open", str(path)], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def run_async(argv: list[str], done: Callable[[bool, bytes | None], None],
              *, stdout: bool = False) -> None:
    """Startet argv, ohne die Oberfläche zu blockieren.

    Danach wird done(erfolgreich, ausgabe) aufgerufen; ausgabe nur mit stdout=True.
    """
    flags = Gio.SubprocessFlags.STDERR_SILENCE
    flags |= Gio.SubprocessFlags.STDOUT_PIPE if stdout else Gio.SubprocessFlags.STDOUT_SILENCE
    try:
        proc = Gio.Subprocess.new(argv, flags)
    except GLib.Error:
        done(False, None)
        return

    def finished(p: Gio.Subprocess, res: Gio.AsyncResult) -> None:
        try:
            _, out, _ = p.communicate_finish(res)
        except GLib.Error:
            done(False, None)
            return
        done(p.get_successful(), out.get_data() if out is not None else None)

    proc.communicate_async(None, None, finished)


def pixbuf_from_png(data: bytes) -> GdkPixbuf.Pixbuf | None:
    try:
        loader = GdkPixbuf.PixbufLoader.new_with_type("png")
        loader.write(data)
        loader.close()
        return loader.get_pixbuf()
    except GLib.Error:
        return None


_css_loaded: set[bytes] = set()


def add_css(data: bytes) -> None:
    """Stylesheet einmalig für den ganzen Bildschirm laden."""
    if data in _css_loaded:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(data)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _css_loaded.add(data)
