"""Was nach der Aufnahme passiert: Screenshot ablegen, Video bzw. GIF fertigstellen."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Callable

from gi.repository import GdkPixbuf, GLib, Gtk

from .config import Config
from .util import notify, open_folder, run_async, stamp
from .widgets import ProgressWindow

# ------------------------------------------------------------------ Screenshot
CLIPBOARD, SAVE, BOTH, SAVE_AS = 1, 2, 3, 4


def _preview(pixbuf: GdkPixbuf.Pixbuf, max_w: int = 420, max_h: int = 260) -> GdkPixbuf.Pixbuf:
    w, h = pixbuf.get_width(), pixbuf.get_height()
    scale = min(1.0, max_w / w, max_h / h)
    return pixbuf.scale_simple(max(1, int(w * scale)), max(1, int(h * scale)),
                               GdkPixbuf.InterpType.BILINEAR)


def _copy_to_clipboard(pixbuf: GdkPixbuf.Pixbuf) -> None:
    # xclip bleibt im Hintergrund und hält das Bild bereit, auch nachdem snip beendet ist.
    _, data = pixbuf.save_to_bufferv("png", [], [])
    subprocess.run(["xclip", "-selection", "clipboard", "-t", "image/png"], input=data,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def _ask_filename(suggestion: Path) -> Path | None:
    dialog = Gtk.FileChooserDialog(title="Screenshot speichern", action=Gtk.FileChooserAction.SAVE)
    dialog.add_buttons("Abbrechen", Gtk.ResponseType.CANCEL, "Speichern", Gtk.ResponseType.ACCEPT)
    dialog.set_default_response(Gtk.ResponseType.ACCEPT)
    dialog.set_do_overwrite_confirmation(True)
    dialog.set_keep_above(True)
    if suggestion.parent.is_dir():
        dialog.set_current_folder(str(suggestion.parent))
    dialog.set_current_name(suggestion.name)
    png = Gtk.FileFilter()
    png.set_name("PNG")
    png.add_pattern("*.png")
    dialog.add_filter(png)
    answer = dialog.run()
    name = dialog.get_filename()
    dialog.destroy()
    return Path(name) if answer == Gtk.ResponseType.ACCEPT and name else None


def deliver_screenshot(cfg: Config, pixbuf: GdkPixbuf.Pixbuf, done: Callable[[], None]) -> None:
    """Fragt, wohin mit dem Screenshot (Zwischenablage, Datei, beides …)."""
    dialog = Gtk.Dialog(title="snip")
    dialog.set_keep_above(True)
    dialog.set_position(Gtk.WindowPosition.CENTER)
    dialog.set_resizable(False)
    area = dialog.get_content_area()
    area.set_spacing(10)
    area.set_border_width(12)
    area.pack_start(Gtk.Image.new_from_pixbuf(_preview(pixbuf)), False, False, 0)
    area.pack_start(Gtk.Label(label="Screenshot aufgenommen. Wohin damit?"), False, False, 0)
    for label, response in (("Verwerfen", Gtk.ResponseType.CANCEL),
                            ("Speichern unter …", SAVE_AS),
                            ("📋+💾 Beides", BOTH),
                            ("💾 Speichern", SAVE),
                            ("📋 Zwischenspeicher", CLIPBOARD)):
        dialog.add_button(label, response)
    dialog.set_default_response(CLIPBOARD)
    dialog.show_all()
    dialog.present()
    answer = dialog.run()
    dialog.destroy()

    file: Path | None = cfg.pictures / f"Screenshot_{stamp()}.png"
    try:
        if answer in (CLIPBOARD, BOTH):
            _copy_to_clipboard(pixbuf)
        if answer == SAVE_AS:
            cfg.pictures.mkdir(parents=True, exist_ok=True)
            file = _ask_filename(file)
        if file and answer in (SAVE, BOTH, SAVE_AS):
            file.parent.mkdir(parents=True, exist_ok=True)
            pixbuf.savev(str(file), "png", [], [])
    except (OSError, GLib.Error, subprocess.CalledProcessError) as e:
        notify(f"Fehler beim Ablegen des Screenshots:\n{e}", "dialog-error")
    else:
        if answer == CLIPBOARD:
            notify("In den Zwischenspeicher kopiert.", "edit-copy")
        elif answer == BOTH:
            notify(f"Im Zwischenspeicher und gespeichert:\n{file}")
        elif answer in (SAVE, SAVE_AS) and file:
            notify(f"Gespeichert:\n{file}")
    done()


# ------------------------------------------------------------------ Video / GIF
def _nonempty(path: Path) -> bool:
    try:
        return path.stat().st_size > 0
    except OSError:
        return False


def finish_recording(cfg: Config, mode: str, parts: list[str], segdir: str, out: Path,
                     done: Callable[[], None]) -> None:
    """Teilstücke zusammenfügen, bei GIF umwandeln, Ergebnis melden."""
    video = out if mode == "mp4" else out.with_name(out.stem + ".tmp.mp4")

    def joined(_ok: bool = True, _data: bytes | None = None) -> None:
        shutil.rmtree(segdir, ignore_errors=True)
        if mode == "gif" and _nonempty(video):
            _make_gif(cfg, video, out, lambda: _report(out, done, leftover=video))
        else:
            _report(out, done)

    if not parts:
        joined()
    elif len(parts) == 1:
        shutil.move(parts[0], video)
        joined()
    else:
        listing = Path(segdir) / "liste.txt"
        listing.write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
        run_async(["ffmpeg", "-loglevel", "error", "-nostdin", "-y", "-f", "concat",
                   "-safe", "0", "-i", str(listing), "-c", "copy", str(video)], joined)


def _make_gif(cfg: Config, video: Path, out: Path, then: Callable[[], None]) -> None:
    win = ProgressWindow("snip", "Erstelle GIF …", pulsate=True, width=320)
    vf = (f"fps={cfg.gif_fps},scale='min(iw,{cfg.gif_max_width})':-1:flags=lanczos,"
          f"split[a][b];[a]palettegen=max_colors={cfg.gif_colors}:stats_mode=diff[p];"
          f"[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle")

    def shrunk(_ok: bool, _data: bytes | None) -> None:
        win.finish()
        then()

    def converted(ok: bool, _data: bytes | None) -> None:
        if not (ok and _nonempty(out)):
            out.unlink(missing_ok=True)     # halbfertiges GIF weg, Video bleibt liegen
            win.finish()
            then()
            return
        video.unlink(missing_ok=True)
        if cfg.gif_lossy and shutil.which("gifsicle"):
            win.set_text("Verkleinere GIF …")
            run_async(["gifsicle", "-O3", f"--lossy={cfg.gif_lossy}", "-b", str(out)], shrunk)
        else:
            shrunk(True, None)

    run_async(["ffmpeg", "-loglevel", "error", "-nostdin", "-y", "-i", str(video),
               "-vf", vf, str(out)], converted)


def _report(out: Path, done: Callable[[], None], leftover: Path | None = None) -> None:
    if _nonempty(out):
        size = GLib.format_size(out.stat().st_size)
        notify(f"Gespeichert ({size}):\n{out}", "video-x-generic")
        open_folder(out.parent)
    elif leftover and _nonempty(leftover):
        notify(f"GIF konnte nicht erstellt werden. Das Video liegt hier:\n{leftover}",
               "dialog-error")
    else:
        notify("Aufnahme fehlgeschlagen.", "dialog-error")
    done()
