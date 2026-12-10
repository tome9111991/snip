"""Texterkennung mit tesseract: Wörter samt Position, Text zum Kopieren, Persönliches finden.

tesseract läuft im Hintergrund auf einer doppelt so großen Kopie des Bildes (Bildschirm-
schrift ist für tesseract sonst zu klein) und liefert eine Tabelle (TSV): ein Wort pro
Zeile mit Position, Sicherheit und Block/Absatz/Zeile. Daraus entstehen hier Wörter in
Bildkoordinaten, in der Reihenfolge, in der man sie liest.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Callable

from gi.repository import GdkPixbuf, GLib

from .util import run_async

WANTED = ("deu", "eng")         # Sprachen, sofern installiert
MIN_CONF = 25                   # unsicherere "Wörter" sind meist Symbole oder Rauschen
MAX_UPSCALE_PIXELS = 4_000_000  # größere Bilder nicht mehr vergrößern

Box = tuple[float, float, float, float]     # links, oben, rechts, unten


@dataclass
class Word:
    text: str
    x: float
    y: float
    w: float
    h: float
    line: tuple[int, int, int]  # Block, Absatz, Zeile


def languages() -> set[str]:
    if not shutil.which("tesseract"):
        return set()
    try:
        out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True,
                             timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    # erste Zeile ist eine Überschrift, danach ein Sprachkürzel pro Zeile
    return {line.strip() for line in out.splitlines()[1:] if line.strip()}


def available() -> bool:
    return "deu" in languages()


def recognize(pixbuf: GdkPixbuf.Pixbuf, done: Callable[[list[Word] | None], None]) -> None:
    """Erkennt den Text im Hintergrund; danach done(Wörter) bzw. done(None) bei Fehler."""
    w, h = pixbuf.get_width(), pixbuf.get_height()
    scale = 2 if w * h <= MAX_UPSCALE_PIXELS else 1
    image = pixbuf.scale_simple(w * scale, h * scale, GdkPixbuf.InterpType.BILINEAR) \
        if scale > 1 else pixbuf
    fd, path = tempfile.mkstemp(prefix="snip-ocr-", suffix=".png")
    os.close(fd)
    try:
        image.savev(path, "png", [], [])
    except GLib.Error:
        os.unlink(path)
        done(None)
        return
    langs = "+".join(lang for lang in WANTED if lang in languages()) or "eng"

    def finished(ok: bool, out: bytes | None) -> None:
        try:
            os.unlink(path)
        except OSError:
            pass
        done(parse_tsv(out.decode("utf-8", "replace"), scale) if ok and out is not None else None)

    run_async(["tesseract", path, "stdout", "-l", langs, "--dpi", str(96 * scale), "tsv"],
              finished, stdout=True)


def parse_tsv(tsv: str, scale: float = 1) -> list[Word]:
    words = []
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5":           # Ebene 5 = einzelnes Wort
            continue
        text = cols[11].strip()
        try:
            conf = float(cols[10])
            block, par, line = int(cols[2]), int(cols[3]), int(cols[4])
            left, top, width, height = (int(c) / scale for c in cols[6:10])
        except ValueError:
            continue
        if text and conf >= MIN_CONF:
            words.append(Word(text, left, top, width, height, (block, par, line)))
    return words


def mostly_covered(w: Word, rects: list[tuple[float, float, float, float]],
                   share: float = 0.3) -> bool:
    """Liegt das Wort zu mindestens share unter einem der Rechtecke (x, y, Breite, Höhe)?"""
    area = max(w.w * w.h, 1)
    for x, y, rw, rh in rects:
        ox = min(w.x + w.w, x + rw) - max(w.x, x)
        oy = min(w.y + w.h, y + rh) - max(w.y, y)
        if ox > 0 and oy > 0 and ox * oy >= share * area:
            return True
    return False


def text_of(words: list[Word]) -> str:
    """Wörter als Text: Leerzeichen in der Zeile, Zeilenumbruch, Leerzeile zwischen Blöcken."""
    parts: list[str] = []
    prev: Word | None = None
    for w in words:
        if prev is not None:
            if w.line == prev.line:
                parts.append(" ")
            else:
                parts.append("\n\n" if w.line[0] != prev.line[0] else "\n")
        parts.append(w.text)
        prev = w
    return "".join(parts)


# ------------------------------------------------------------------ Persönliches
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Telefon: beginnt mit + oder 0 (auch "(0"), dann Ziffern mit Leerzeichen ( ) / -
PHONE = re.compile(r"(?<![\w+])(?:\+|\(?0)[\d ()/\-]{5,}\d(?!\w)")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")


def _lines(words: list[Word]) -> list[list[Word]]:
    lines: list[list[Word]] = []
    for w in words:
        if lines and lines[-1][-1].line == w.line:
            lines[-1].append(w)
        else:
            lines.append([w])
    return lines


def private_boxes(words: list[Word]) -> list[Box]:
    """Flächen mit E-Mail-Adressen, Telefonnummern und IBANs, je Fund ein Rechteck."""
    boxes: list[Box] = []
    for line in _lines(words):
        text, spans = "", []
        for w in line:
            if text:
                text += " "
            spans.append((len(text), len(text) + len(w.text)))
            text += w.text
        taken: list[tuple[int, int]] = []      # schon gefunden: nicht doppelt zählen
        for rx in (EMAIL, IBAN, PHONE):         # IBAN vor Telefon, sonst passt ein Teil davon
            for m in rx.finditer(text):
                if rx is PHONE and sum(c.isdigit() for c in m.group()) < 7:
                    continue
                if any(m.start() < e and m.end() > a for a, e in taken):
                    continue
                taken.append(m.span())
                hit = [w for w, (a, b) in zip(line, spans) if a < m.end() and b > m.start()]
                if hit:
                    boxes.append((min(w.x for w in hit), min(w.y for w in hit),
                                  max(w.x + w.w for w in hit), max(w.y + w.h for w in hit)))
    return boxes
