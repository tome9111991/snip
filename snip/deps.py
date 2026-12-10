"""Prüft, ob alle benötigten Programme da sind, und installiert fehlende nach Rückfrage."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import threading
import time
from typing import Callable

from gi.repository import GLib

from .util import notify
from .widgets import ProgressWindow, ask, show_text

# Programme, die snip aufruft, und Python-Module (Präfix "py:"), die es importiert.
# Python mit GTK prüft schon der Starter.
REQUIRED = ["ffmpeg", "xclip", "gifsicle", "notify-send", "py:Xlib", "py:cairo"]
# Erst beim Benutzen nachinstalliert: "ocr" = tesseract mit deutscher Sprache
OPTIONAL = ["ocr"]


def present(item: str) -> bool:
    if item == "ocr":
        from . import ocr
        return ocr.available()
    if item.startswith("py:"):
        return importlib.util.find_spec(item[3:]) is not None
    return shutil.which(item) is not None


def missing() -> list[str]:
    return [item for item in REQUIRED if not present(item)]


def _names(items: list[str]) -> str:
    """Für Meldungen: "py:Xlib" → "Python-Modul Xlib"."""
    def name(i: str) -> str:
        if i == "ocr":
            return "Texterkennung (tesseract mit Deutsch)"
        return f"Python-Modul {i[3:]}" if i.startswith("py:") else i
    return ", ".join(name(i) for i in items)


def package_manager() -> str | None:
    return next((pm for pm in ("apt-get", "dnf", "pacman", "zypper") if shutil.which(pm)), None)


def package_names(cmd: str, pm: str) -> list[str]:
    if cmd == "notify-send":
        return {"apt-get": ["libnotify-bin"], "zypper": ["libnotify-tools"]}.get(pm, ["libnotify"])
    if cmd == "py:Xlib":
        return {"pacman": ["python-xlib"], "zypper": ["python3-python-xlib"]}.get(pm, ["python3-xlib"])
    if cmd == "ocr":
        return {"apt-get": ["tesseract-ocr", "tesseract-ocr-deu"],
                "dnf": ["tesseract", "tesseract-langpack-deu"],
                "pacman": ["tesseract", "tesseract-data-deu", "tesseract-data-eng"],
                "zypper": ["tesseract-ocr", "tesseract-ocr-traineddata-german"]}[pm]
    if cmd == "py:cairo":   # GTK-Anbindung für Cairo, bringt pycairo mit
        return {"apt-get": ["python3-gi-cairo"], "pacman": ["python-cairo"],
                "zypper": ["python3-cairo"]}.get(pm, ["python3-gobject-cairo"])
    return [cmd]


def install_command(pm: str, pkgs: list[str], *, progress: bool = False) -> list[str]:
    base = {
        "apt-get": ["apt-get", "install", "-y"],
        "dnf": ["dnf", "install", "-y"],
        "pacman": ["pacman", "-S", "--needed", "--noconfirm"],
        "zypper": ["zypper", "--non-interactive", "install"],
    }[pm]
    if progress and pm == "apt-get":   # apt-get meldet dann echte Prozentwerte
        base += ["-o", "APT::Status-Fd=1", "-o", "Dpkg::Use-Pty=0"]
    return base + pkgs


def parse_line(line: str) -> tuple[float | None, str | None]:
    """Eine Zeile Installer-Ausgabe → (Fortschritt 0–1 oder None, Beschreibung oder None).

    apt-get liefert mit APT::Status-Fd Zeilen wie "dlstatus:1:42.5:Lade …" (Download,
    erste Hälfte des Balkens) und "pmstatus:paket:80:Installiere …" (zweite Hälfte).
    """
    parts = line.split(":", 3)
    if len(parts) == 4 and parts[0] in ("dlstatus", "pmstatus"):
        try:
            pct = float(parts[2])
        except ValueError:
            pass
        else:
            half = 0.0 if parts[0] == "dlstatus" else 0.5
            return half + pct / 200, parts[3].strip() or None
    return None, line.strip() or None


def _run_with_progress(pulsate: bool, produce: Callable[[Callable[[str], None]], int],
                       finished: Callable[[int, str], None]) -> None:
    """produce(emit) läuft in einem Thread, meldet Zeilen über emit und gibt den Exit-Code zurück."""
    win = ProgressWindow("snip – Installation", "Warte auf Passwort …", pulsate=pulsate, width=480)
    log: list[str] = []

    def show(line: str) -> bool:
        log.append(line)
        fraction, text = parse_line(line)
        if fraction is not None:
            win.set_fraction(fraction)
        if text:
            win.set_text(text)
        return False

    def done(rc: int) -> bool:
        win.finish()
        finished(rc, "\n".join(log))
        return False

    def worker() -> None:
        rc = produce(lambda line: GLib.idle_add(show, line))
        GLib.idle_add(done, rc)

    threading.Thread(target=worker, daemon=True).start()


def install(cmds: list[str], done: Callable[[bool], None], purpose: str = "snip") -> None:
    """Fragt nach und installiert die fehlenden Programme; danach done(alles_da).

    purpose steht in der Rückfrage: "Für <purpose> fehlen folgende Pakete".
    """
    pm = package_manager()
    if pm is None:
        notify(f"Fehlende Programme: {_names(cmds)}\nBitte über den Paketmanager installieren.",
               "dialog-error")
        done(False)
        return
    pkgs = [p for c in cmds for p in package_names(c, pm)]
    manual = "sudo " + " ".join(install_command(pm, pkgs))

    if not ask(f"Für {purpose} fehlen folgende Pakete:\n\n    {' '.join(pkgs)}\n\nJetzt installieren?"):
        notify(f"Abgebrochen. Manuell installieren mit:\n{manual}", "dialog-error")
        done(False)
        return
    if not shutil.which("pkexec"):
        notify(f"Bitte im Terminal ausführen:\n{manual}", "dialog-error")
        done(False)
        return

    argv = ["pkexec", *install_command(pm, pkgs, progress=True)]

    def produce(emit: Callable[[str], None]) -> int:
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except OSError:
            return 127
        assert proc.stdout is not None
        for raw in proc.stdout:
            emit(raw.decode(errors="replace").rstrip("\n"))
        return proc.wait()

    def finished(rc: int, log: str) -> None:
        if rc in (126, 127):
            notify("Installation abgebrochen (kein Passwort eingegeben).", "dialog-error")
            done(False)
        elif rc:
            show_text(f"snip – Installation fehlgeschlagen (Code {rc})", log)
            done(False)
        elif still := [c for c in cmds if not present(c)]:
            notify(f"Installation unvollständig, es fehlt noch: {_names(still)}", "dialog-error")
            done(False)
        else:
            notify("Alle Pakete installiert – snip ist startklar.", "emblem-default")
            done(True)

    _run_with_progress(pm != "apt-get", produce, finished)


def check_cli() -> int:
    """snip --check: Ergebnis im Terminal ausgeben."""
    if extra := [c for c in OPTIONAL if not present(c)]:
        print(f"snip: optional, wird bei Bedarf nachinstalliert: {_names(extra)}")
    need = missing()
    if not need:
        print("snip: alle Abhängigkeiten vorhanden.")
        return 0
    print(f"snip: es fehlen: {_names(need)}")
    if pm := package_manager():
        pkgs = [p for c in need for p in package_names(c, pm)]
        print(f"Installieren mit:\n  sudo {' '.join(install_command(pm, pkgs))}")
    return 1


def demo() -> int:
    """snip --demo-install: Installationsfenster mit ausgedachter apt-get-Ausgabe."""
    def produce(emit: Callable[[str], None]) -> int:
        for line, pause in (("Paketlisten werden gelesen …", 1), ("Abhängigkeitsbaum wird aufgebaut …", 1)):
            emit(line)
            time.sleep(pause)
        for i in range(0, 101, 10):
            emit(f"dlstatus:1:{i}:Lade demo-paket herunter")
            time.sleep(0.3)
        for pkg in ("demo-lib", "demo-paket"):
            for i in (0, 25, 50, 75, 100):
                emit(f"pmstatus:{pkg}:{i}:Installiere {pkg}")
                time.sleep(0.4)
        return 0

    loop = GLib.MainLoop()
    _run_with_progress(False, produce, lambda rc, log: loop.quit())
    loop.run()
    return 0
