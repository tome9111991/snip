"""Einstellungen: Standardwerte, auf Wunsch überschrieben durch ~/.config/snip/config.toml.

Eine Vorlage mit allen Werten liegt neben dem Programm: config.example.toml
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from gi.repository import GLib

from .util import notify

CONFIG_FILE = Path(GLib.get_user_config_dir()) / "snip" / "config.toml"


def _special_dir(kind: GLib.UserDirectory, fallback: str) -> Path:
    path = GLib.get_user_special_dir(kind)
    return Path(path) if path else Path.home() / fallback


@dataclass
class Config:
    pictures: Path              # Ordner für Screenshots
    videos: Path                # Ordner für Aufnahmen
    fps: int = 30               # Bildrate der Videoaufnahme
    countdown: int = 3          # Sekunden Countdown vor MP4/GIF (0 = sofort)
    gif_fps: int = 12           # GIF: Bilder pro Sekunde
    gif_max_width: int = 800    # GIF: maximale Breite, größere werden verkleinert
    gif_colors: int = 128       # GIF: Anzahl Farben (2–256)
    gif_lossy: int = 60         # GIF: verlustbehaftete Kompression mit gifsicle (0 = aus)


# Abschnitt.Schlüssel in der TOML-Datei  →  Feld in Config
_KEYS = {
    ("paths", "pictures"): "pictures",
    ("paths", "videos"): "videos",
    ("video", "fps"): "fps",
    ("video", "countdown"): "countdown",
    ("gif", "fps"): "gif_fps",
    ("gif", "max_width"): "gif_max_width",
    ("gif", "colors"): "gif_colors",
    ("gif", "lossy"): "gif_lossy",
}


def load() -> Config:
    cfg = Config(
        pictures=_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES, "Bilder") / "Screenshots",
        videos=_special_dir(GLib.UserDirectory.DIRECTORY_VIDEOS, "Videos") / "Aufnahmen",
    )
    try:
        data = tomllib.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return cfg
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        notify(f"Einstellungen nicht lesbar, nutze Standardwerte:\n{CONFIG_FILE}\n{e}",
               "dialog-warning")
        return cfg

    problems = []
    for (section, key), field in _KEYS.items():
        value = data.get(section, {}).get(key)
        if value is None:
            continue
        if field in ("pictures", "videos"):
            if isinstance(value, str) and value:
                setattr(cfg, field, Path(value).expanduser())
            else:
                problems.append(f"{section}.{key}")
        elif isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            setattr(cfg, field, value)
        else:
            problems.append(f"{section}.{key}")
    if problems:
        notify(f"Ungültige Werte in {CONFIG_FILE} ignoriert: {', '.join(problems)}",
               "dialog-warning")
    return cfg
