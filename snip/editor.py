"""Bearbeiten: Screenshot beschriften, zuschneiden und danach ablegen.

    [✏️ 🖍️ ↗ ▭ ◯ ⬛ ⌫ ✂️ 🔤]  |  Farben  |  Stärke  |  ↶ ↷
    (nur beim Text-Werkzeug:  N Wörter …  [Alles kopieren] [Auswahl kopieren] [Schwärzen])
    ─────────────────────── Bild ───────────────────────
    [Verwerfen]          [Speichern unter …] [Beides] [Speichern] [Kopieren]

Beim Zuschneiden ist das ganze Bild zu sehen, das Weggeschnittene abgedunkelt; der
gestrichelte Rahmen lässt sich an Ecken und Kanten ziehen oder als Ganzes verschieben.

Das Text-Werkzeug erkennt den Text im aktuellen Bild (ocr.py), hebt die Wörter hervor
und lässt sie durch Ziehen markieren und kopieren; E-Mail-Adressen, Telefonnummern und
IBANs lassen sich mit einem Klick schwärzen.

Striche sind Objekte über dem unveränderten Bild. Jeder Schritt ergibt einen neuen
Zustand (Striche + Zuschnitt), daraus folgen Rückgängig und Wiederholen; der
Radierer löscht ganze Striche, Zuschneiden lässt sich ebenfalls zurücknehmen.
Erst beim Ablegen wird das fertige Bild berechnet.
"""
from __future__ import annotations

import math
import subprocess
from dataclasses import dataclass, field
from typing import Callable

import cairo
from gi.repository import Gdk, GdkPixbuf, Gtk

from . import deps, ocr, output
from .config import Config
from .util import add_css
from .widgets import ask

Point = tuple[float, float]
Crop = tuple[int, int, int, int]        # x, y, Breite, Höhe im Originalbild
Edges = tuple[float, float, float, float]   # links, oben, rechts, unten
RGB = tuple[float, float, float]

# (Schlüssel, Zeichen, Name, Taste)
TOOLS = [
    ("pen", "✏️", "Stift", "1"),
    ("marker", "🖍️", "Textmarker", "2"),
    ("arrow", "↗", "Pfeil", "3"),
    ("rect", "▭", "Rechteck", "4"),
    ("ellipse", "◯", "Ellipse", "5"),
    ("redact", "⬛", "Schwärzen", "6"),
    ("eraser", "⌫", "Radierer (löscht ganze Striche)", "7"),
    ("crop", "✂️", "Zuschneiden – Rahmen ziehen oder anpassen, Enter: fertig", "8"),
    ("text", "🔤", "Text erkennen – zum Markieren über den Text ziehen", "9"),
]
COLORS: list[tuple[str, RGB]] = [
    ("Rot", (0.88, 0.11, 0.14)), ("Orange", (1.0, 0.47, 0.0)), ("Gelb", (0.96, 0.83, 0.18)),
    ("Grün", (0.2, 0.82, 0.48)), ("Blau", (0.21, 0.52, 0.89)), ("Lila", (0.57, 0.25, 0.67)),
    ("Schwarz", (0.0, 0.0, 0.0)), ("Weiß", (1.0, 1.0, 1.0)),
]
# Strichstärke in Bildpixeln: dünn, mittel, dick
SIZES = {"pen": (2, 4, 8), "marker": (12, 20, 32), "arrow": (3, 5, 9),
         "rect": (2, 4, 8), "ellipse": (2, 4, 8)}
SIZE_NAMES = ("Dünn", "Mittel", "Dick")
FREEHAND = ("pen", "marker")
PAD = 16            # Rand um das Bild im Fenster
MIN_CROP = 4        # kleinere Zuschnitte gelten als versehentlicher Klick
HANDLE = 9          # Größe der Anfasser am Zuschnitt-Rahmen (Bildschirmpixel)
GRAB = 8            # so nah muss man an Kante oder Ecke sein, um sie zu greifen
CROP_CURSORS = {"n": "n-resize", "s": "s-resize", "w": "w-resize", "e": "e-resize",
                "nw": "nw-resize", "ne": "ne-resize", "sw": "sw-resize", "se": "se-resize",
                "move": "move", "new": "crosshair"}

CSS = b"""
.snip-tool label { font-size: 13pt; }
.snip-editor-bar button { padding: 3px 7px; }
"""


# ------------------------------------------------------------------ Striche
@dataclass
class Item:
    kind: str               # ein Schlüssel aus TOOLS außer eraser und crop
    color: RGB
    width: float
    points: list[Point] = field(default_factory=list)


def _box(p: Point, q: Point) -> tuple[float, float, float, float]:
    return min(p[0], q[0]), min(p[1], q[1]), abs(q[0] - p[0]), abs(q[1] - p[1])


def _path(cr: cairo.Context, it: Item) -> None:
    pts = it.points
    if it.kind in FREEHAND:
        cr.move_to(*pts[0])
        for p in pts[1:] or pts:            # ein einzelner Punkt wird ein Tupfer
            cr.line_to(*p)
    elif it.kind == "arrow":
        cr.move_to(*pts[0])
        cr.line_to(*pts[-1])
    elif it.kind in ("rect", "redact"):
        cr.rectangle(*_box(pts[0], pts[-1]))
    elif it.kind == "ellipse":
        x, y, w, h = _box(pts[0], pts[-1])
        cr.save()
        cr.translate(x + w / 2, y + h / 2)
        cr.scale(max(w / 2, 0.5), max(h / 2, 0.5))
        cr.new_sub_path()
        cr.arc(0, 0, 1, 0, 2 * math.pi)
        cr.restore()                        # Pfad bleibt, Strichstärke wieder unverzerrt


def draw_item(cr: cairo.Context, it: Item) -> None:
    if it.kind not in FREEHAND and len(it.points) < 2:
        return
    cr.save()
    cr.new_path()
    if it.kind == "redact":
        _path(cr, it)
        cr.set_source_rgb(0, 0, 0)
        cr.fill()
    elif it.kind == "arrow":
        (x0, y0), (x1, y1) = it.points[0], it.points[-1]
        ang = math.atan2(y1 - y0, x1 - x0)
        head = min(max(12.0, it.width * 4), max(math.hypot(x1 - x0, y1 - y0), 1.0))
        cr.set_source_rgb(*it.color)
        cr.set_line_width(it.width)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.move_to(x0, y0)                  # Schaft endet in der Spitze, nicht davor heraus
        cr.line_to(x1 - head * 0.8 * math.cos(ang), y1 - head * 0.8 * math.sin(ang))
        cr.stroke()
        cr.move_to(x1, y1)
        for a in (ang - 0.45, ang + 0.45):
            cr.line_to(x1 - head * math.cos(a), y1 - head * math.sin(a))
        cr.close_path()
        cr.fill()
    else:
        if it.kind == "marker":             # wie ein echter Textmarker: Schrift bleibt dunkel
            cr.set_operator(cairo.OPERATOR_MULTIPLY)
        cr.set_source_rgb(*it.color)
        cr.set_line_width(it.width)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_MITER if it.kind == "rect" else cairo.LINE_JOIN_ROUND)
        _path(cr, it)
        cr.stroke()
    cr.restore()


_probe = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1))


def hits(it: Item, p: Point, tolerance: float) -> bool:
    """Liegt p auf dem Strich (bzw. in der geschwärzten Fläche)?"""
    _probe.new_path()
    _path(_probe, it)
    _probe.set_line_width(it.width + 2 * tolerance)
    hit = _probe.in_stroke(*p) or (it.kind == "redact" and _probe.in_fill(*p))
    _probe.new_path()
    return hit


def _constrain(start: Point, p: Point, kind: str) -> Point:
    """Mit Umschalt: Pfeil in 45°-Schritten, Rechteck und Ellipse gleich breit wie hoch."""
    dx, dy = p[0] - start[0], p[1] - start[1]
    if kind == "arrow":
        step = math.pi / 4
        ang = round(math.atan2(dy, dx) / step) * step
        r = math.hypot(dx, dy)
        return start[0] + r * math.cos(ang), start[1] + r * math.sin(ang)
    d = max(abs(dx), abs(dy))
    return start[0] + math.copysign(d, dx), start[1] + math.copysign(d, dy)


# ------------------------------------------------------------------ Fenster
class Editor(Gtk.Window):
    def __init__(self, cfg: Config, pixbuf: GdkPixbuf.Pixbuf, done: Callable[[], None]):
        super().__init__(title="snip – Screenshot bearbeiten")
        self.cfg, self.done = cfg, done
        self.base = Gdk.cairo_surface_create_from_pixbuf(pixbuf, 1, None)
        iw, ih = pixbuf.get_width(), pixbuf.get_height()

        # Verlauf: jeder Zustand ist (Striche, Zuschnitt); pos zeigt auf den aktuellen
        self.states: list[tuple[tuple[Item, ...], Crop]] = [((), (0, 0, iw, ih))]
        self.pos = 0

        self.tool = "pen"
        # Textmarker hat eigene Farbe und Stärke, alle anderen Werkzeuge teilen sich eine
        self.color = {"ink": 0, "marker": 2}
        self.size = {"ink": 1, "marker": 1}
        self.syncing = False

        self.last_tool = "pen"              # wohin Enter aus Zuschneiden/Text zurückkehrt
        self.full: Crop = (0, 0, iw, ih)

        self.current: Item | None = None            # Strich, der gerade entsteht
        self.erased: list[Item] | None = None       # Striche, während radiert wird
        # Zuschneiden: Rahmen, während er gezogen wird (Kanten x0, y0, x1, y1), der
        # angefasste Teil (Ecke/Kante wie "nw" oder "e", "move") und wo es losging
        self.crop_edit: Edges | None = None
        self.crop_grab = ""
        self.grab_from: Point = (0, 0)
        self.grab_rect: Edges = (0, 0, 0, 0)
        self.cursor_name = ""

        # Texterkennung: Wörter gehören zu genau einem Zustand (words_key), solange
        # tesseract läuft, steht dessen Zustand in ocr_running
        self.words: list[ocr.Word] = []
        self.words_key: object = None
        self.ocr_running: object = None
        self.ocr_failed = False
        self.sel: tuple[int, int] | None = None     # markierte Wörter (erstes, letztes)
        self.sel_anchor: int | None = None          # wo das Markieren begann (None: fertig)
        self.text_note = ""                         # Rückmeldung in der Textleiste
        self.closed = False

        add_css(CSS)
        self._build(iw, ih)
        self._select_tool("pen")
        self._update_history()
        self.show_all()
        self.present()

    # ------------------------------------------------------------ Aufbau
    def _build(self, iw: int, ih: int) -> None:
        self.set_icon_name("camera-photo")
        display = Gdk.Display.get_default()
        _, px, py = display.get_default_seat().get_pointer().get_position()
        wa = display.get_monitor_at_point(px, py).get_workarea()
        self.set_default_size(min(max(iw + 2 * PAD, 760), int(wa.width * 0.9)),
                              min(max(ih + 2 * PAD + 110, 460), int(wa.height * 0.9)))
        self.set_position(Gtk.WindowPosition.CENTER)
        # Anfangs über allem, damit es nicht hinter anderen Fenstern aufgeht
        self.set_keep_above(True)
        self._focus_id = self.connect("focus-in-event", self._on_first_focus)
        self.connect("key-press-event", self._on_key)
        self.connect("delete-event", lambda *_: self._discard() or True)
        self.connect("destroy", self._on_destroy)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vbox.pack_start(self._build_toolbar(), False, False, 0)
        vbox.pack_start(self._build_text_bar(), False, False, 0)
        vbox.pack_start(Gtk.Separator(), False, False, 0)

        self.canvas = Gtk.DrawingArea(hexpand=True, vexpand=True)
        self.canvas.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                               | Gdk.EventMask.POINTER_MOTION_MASK)
        self.canvas.connect("draw", self._draw)
        self.canvas.connect("button-press-event", self._on_press)
        self.canvas.connect("motion-notify-event", self._on_motion)
        self.canvas.connect("button-release-event", self._on_release)
        self.canvas.connect("realize", lambda *_: self._set_cursor("crosshair"))
        vbox.pack_start(self.canvas, True, True, 0)

        vbox.pack_start(Gtk.Separator(), False, False, 0)
        vbox.pack_start(self._build_actions(), False, False, 0)
        self.add(vbox)

    def _radio(self, bar: Gtk.Box, group: Gtk.RadioButton | None, child: Gtk.Widget,
               tooltip: str) -> Gtk.RadioButton:
        b = Gtk.RadioButton.new_from_widget(group)
        b.set_mode(False)               # wie ein Knopf aussehen, nicht wie ein Kreis
        b.set_can_focus(False)          # Tasten gehen ans Fenster, nicht an den Knopf
        b.set_tooltip_text(tooltip)
        b.add(child)
        bar.pack_start(b, False, False, 0)
        return b

    def _build_toolbar(self) -> Gtk.Box:
        bar = Gtk.Box(spacing=3, margin=6)
        bar.get_style_context().add_class("snip-editor-bar")

        self.tool_buttons: dict[str, Gtk.RadioButton] = {}
        group = None
        for key, glyph, name, k in TOOLS:
            b = self._radio(bar, group, Gtk.Label(label=glyph), f"{name}  ({k})")
            b.get_style_context().add_class("snip-tool")
            b.connect("toggled", lambda btn, t=key: btn.get_active() and self._select_tool(t))
            group = group or b
            self.tool_buttons[key] = b

        bar.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 6)
        self.color_buttons: list[Gtk.RadioButton] = []
        group = None
        for i, (name, rgb) in enumerate(COLORS):
            dot = Gtk.DrawingArea()
            dot.set_size_request(18, 18)
            dot.connect("draw", self._draw_swatch, rgb)
            b = self._radio(bar, group, dot, name)
            b.connect("toggled", lambda btn, n=i: btn.get_active() and self._set_style("color", n))
            group = group or b
            self.color_buttons.append(b)

        bar.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 6)
        self.size_buttons: list[Gtk.RadioButton] = []
        group = None
        for i, name in enumerate(SIZE_NAMES):
            line = Gtk.DrawingArea()
            line.set_size_request(18, 18)
            line.connect("draw", self._draw_size, (2, 4, 7)[i])
            b = self._radio(bar, group, line, name)
            b.connect("toggled", lambda btn, n=i: btn.get_active() and self._set_style("size", n))
            group = group or b
            self.size_buttons.append(b)

        bar.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 6)
        self.undo_button = Gtk.Button.new_from_icon_name("edit-undo-symbolic", Gtk.IconSize.BUTTON)
        self.undo_button.set_tooltip_text("Rückgängig  (Strg+Z)")
        self.undo_button.connect("clicked", lambda *_: self._undo())
        self.redo_button = Gtk.Button.new_from_icon_name("edit-redo-symbolic", Gtk.IconSize.BUTTON)
        self.redo_button.set_tooltip_text("Wiederholen  (Strg+Y)")
        self.redo_button.connect("clicked", lambda *_: self._redo())
        for b in (self.undo_button, self.redo_button):
            b.set_can_focus(False)
            bar.pack_start(b, False, False, 0)
        return bar

    def _build_text_bar(self) -> Gtk.Revealer:
        box = Gtk.Box(spacing=6, margin=6, margin_top=0)
        self.text_spinner = Gtk.Spinner()
        self.text_label = Gtk.Label(xalign=0)
        box.pack_start(self.text_spinner, False, False, 0)
        box.pack_start(self.text_label, True, True, 0)
        self.text_buttons: dict[str, Gtk.Button] = {}
        for key, label, tip, handler in (
                ("redact", "⬛ Persönliches schwärzen", "E-Mail-Adressen, Telefonnummern und IBANs",
                 self._redact_private),
                ("selection", "Auswahl kopieren", "Strg+C", lambda: self._copy_text(True)),
                ("all", "Alles kopieren", "Strg+C, wenn nichts markiert ist",
                 lambda: self._copy_text(False))):
            b = Gtk.Button(label=label)
            b.set_can_focus(False)
            b.set_tooltip_text(tip)
            b.connect("clicked", lambda _b, h=handler: h())
            box.pack_end(b, False, False, 0)
            self.text_buttons[key] = b
        self.text_bar = Gtk.Revealer()
        self.text_bar.add(box)
        return self.text_bar

    def _on_destroy(self, *_args: object) -> None:
        self.closed = True              # tesseract kann noch laufen: Ergebnis dann verwerfen
        self.done()

    def _build_actions(self) -> Gtk.Box:
        box = Gtk.Box(spacing=6, margin=8)
        discard = Gtk.Button(label="Verwerfen")
        discard.set_tooltip_text("Esc")
        discard.connect("clicked", lambda *_: self._discard())
        discard.set_can_focus(False)
        box.pack_start(discard, False, False, 0)
        # von rechts nach links
        for label, action, tip in (("📋 Kopieren", output.CLIPBOARD, "Enter oder Strg+C"),
                                   ("💾 Speichern", output.SAVE, "Strg+S"),
                                   ("📋+💾 Beides", output.BOTH, None),
                                   ("Speichern unter …", output.SAVE_AS, "Strg+Umschalt+S")):
            b = Gtk.Button(label=label)
            b.set_can_focus(False)
            if tip:
                b.set_tooltip_text(tip)
            b.connect("clicked", lambda _b, a=action: self._finish(a))
            if action == output.CLIPBOARD:
                b.get_style_context().add_class("suggested-action")
            box.pack_end(b, False, False, 0)
        return box

    def _draw_swatch(self, area: Gtk.DrawingArea, cr: cairo.Context, rgb: RGB) -> bool:
        w, h = area.get_allocated_width(), area.get_allocated_height()
        cr.arc(w / 2, h / 2, min(w, h) / 2 - 1, 0, 2 * math.pi)
        cr.set_source_rgb(*rgb)
        cr.fill_preserve()
        cr.set_source_rgba(0.5, 0.5, 0.5, 0.9)
        cr.set_line_width(1)
        cr.stroke()
        return True

    def _draw_size(self, area: Gtk.DrawingArea, cr: cairo.Context, width: int) -> bool:
        w, h = area.get_allocated_width(), area.get_allocated_height()
        ctx = area.get_style_context()
        Gdk.cairo_set_source_rgba(cr, ctx.get_color(ctx.get_state()))
        cr.set_line_width(width)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.move_to(width / 2 + 1, h / 2)
        cr.line_to(w - width / 2 - 1, h / 2)
        cr.stroke()
        return True

    def _on_first_focus(self, *_args: object) -> bool:
        self.set_keep_above(False)      # danach ein ganz normales Fenster
        self.disconnect(self._focus_id)
        return False

    # ------------------------------------------------------------ Werkzeug, Farbe, Stärke
    @staticmethod
    def _slot(tool: str) -> str:
        return "marker" if tool == "marker" else "ink"

    def _select_tool(self, tool: str) -> None:
        self._cancel_drag()
        if tool not in ("crop", "text"):
            self.last_tool = tool
        self.tool = tool
        styled = tool in SIZES
        if styled:
            self.syncing = True
            self.color_buttons[self.color[self._slot(tool)]].set_active(True)
            self.size_buttons[self.size[self._slot(tool)]].set_active(True)
            self.syncing = False
        for b in self.color_buttons + self.size_buttons:
            b.set_sensitive(styled)
        self._set_cursor("default" if tool == "text" else "crosshair")
        self.text_bar.set_reveal_child(tool == "text")
        if tool == "text":
            self._start_ocr()
        self.canvas.queue_draw()            # beim Zuschneiden ist das ganze Bild zu sehen

    def _set_style(self, what: str, index: int) -> None:
        if not self.syncing and self.tool in SIZES:
            getattr(self, what)[self._slot(self.tool)] = index

    # ------------------------------------------------------------ Verlauf
    @property
    def items(self) -> tuple[Item, ...]:
        return self.states[self.pos][0]

    @property
    def crop(self) -> Crop:
        return self.states[self.pos][1]

    def _commit(self, items: tuple[Item, ...], crop: Crop) -> None:
        del self.states[self.pos + 1:]
        self.states.append((items, crop))
        self.pos += 1
        self._update_history()

    def _undo(self) -> None:
        self._cancel_drag()
        self.text_note = ""
        if self.pos > 0:
            self.pos -= 1
            self._update_history()

    def _redo(self) -> None:
        self._cancel_drag()
        self.text_note = ""
        if self.pos < len(self.states) - 1:
            self.pos += 1
            self._update_history()

    def _update_history(self) -> None:
        self.undo_button.set_sensitive(self.pos > 0)
        self.redo_button.set_sensitive(self.pos < len(self.states) - 1)
        if self.tool == "text":             # anderes Bild: Text neu erkennen
            self._start_ocr()
        self.canvas.queue_draw()

    # ------------------------------------------------------------ Ansicht
    def _shown(self) -> Crop:
        """Der sichtbare Teil des Bildes: beim Zuschneiden alles, sonst der Zuschnitt."""
        return self.full if self.tool == "crop" else self.crop

    def _view(self) -> tuple[float, float, float]:
        """Verschiebung und Maßstab, mit denen der sichtbare Teil im Fenster steht."""
        aw, ah = self.canvas.get_allocated_width(), self.canvas.get_allocated_height()
        _, _, cw, ch = self._shown()
        s = max(0.05, min(1.0, (aw - 2 * PAD) / cw, (ah - 2 * PAD) / ch))
        return round((aw - cw * s) / 2), round((ah - ch * s) / 2), s

    def _to_image(self, ev: Gdk.EventButton | Gdk.EventMotion) -> Point:
        ox, oy, s = self._view()
        cx, cy, _, _ = self._shown()
        return cx + (ev.x - ox) / s, cy + (ev.y - oy) / s

    def _clamp(self, p: Point) -> Point:
        cx, cy, cw, ch = self._shown()
        return min(max(p[0], cx), cx + cw), min(max(p[1], cy), cy + ch)

    def _set_cursor(self, name: str) -> None:
        window = self.canvas.get_window()
        if window and name != self.cursor_name:
            window.set_cursor(Gdk.Cursor.new_from_name(self.canvas.get_display(), name))
            self.cursor_name = name

    def _shown_items(self) -> list[Item]:
        items = list(self.items) if self.erased is None else list(self.erased)
        return items + [self.current] if self.current else items

    def _paint(self, cr: cairo.Context, items: list[Item]) -> None:
        cr.set_source_surface(self.base, 0, 0)
        cr.paint()
        for it in items:
            draw_item(cr, it)

    def _draw(self, _area: Gtk.DrawingArea, cr: cairo.Context) -> bool:
        cr.set_source_rgb(0.17, 0.17, 0.18)
        cr.paint()
        ox, oy, s = self._view()
        vx, vy, vw, vh = self._shown()

        cr.save()
        cr.translate(ox, oy)
        cr.scale(s, s)
        cr.translate(-vx, -vy)
        cr.rectangle(vx, vy, vw, vh)
        cr.clip()
        self._paint(cr, self._shown_items())
        if self.tool == "crop":
            self._draw_crop_frame(cr, s)
        elif self.tool == "text":
            self._draw_words(cr, s)
        cr.restore()
        return True

    def _draw_crop_frame(self, cr: cairo.Context, s: float) -> None:
        """Weggeschnittenes abdunkeln, Auswahl gestrichelt umrahmen, Anfasser zeichnen."""
        x0, y0, x1, y1 = self._crop_edges()
        cr.rectangle(*self.full)
        cr.rectangle(x0, y0, x1 - x0, y1 - y0)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.set_source_rgba(0, 0, 0, 0.55)
        cr.fill()

        cr.set_line_width(1.5 / s)          # schwarz unterlegt: auch auf Weiß gut zu sehen
        cr.rectangle(x0, y0, x1 - x0, y1 - y0)
        cr.set_source_rgb(0, 0, 0)
        cr.stroke_preserve()
        cr.set_dash([6 / s, 4 / s])
        cr.set_source_rgb(1, 1, 1)
        cr.stroke()
        cr.set_dash([])

        half = HANDLE / 2 / s
        xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
        for hx, hy in ((x0, y0), (xm, y0), (x1, y0), (x1, ym),
                       (x1, y1), (xm, y1), (x0, y1), (x0, ym)):
            cr.rectangle(hx - half, hy - half, 2 * half, 2 * half)
        cr.set_source_rgb(1, 1, 1)
        cr.fill_preserve()
        cr.set_source_rgb(0.2, 0.2, 0.2)
        cr.set_line_width(1 / s)
        cr.stroke()

        text = f"{round(x1 - x0)} × {round(y1 - y0)}"     # Größe unter dem Rahmen
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(12 / s)
        ext = cr.text_extents(text)
        pad = 5 / s
        lw, lh = ext.width + 2 * pad, 12 / s + 2 * pad
        lx = min(max(xm - lw / 2, self.full[0]), self.full[2] - lw)
        ly = y1 + half + 4 / s
        if ly + lh > self.full[3]:
            ly = y1 - half - 4 / s - lh     # passt nicht drunter: innen an die Unterkante
        cr.set_source_rgba(0, 0, 0, 0.75)
        cr.rectangle(lx, ly, lw, lh)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.move_to(lx + pad - ext.x_bearing, ly + pad + 12 / s - 2 / s)
        cr.show_text(text)

    def _draw_words(self, cr: cairo.Context, s: float) -> None:
        """Erkannte Wörter hell hinterlegen, markierte kräftig."""
        if not self._words_valid():
            return
        pad = 2 / s
        lo, hi = self.sel if self.sel else (-1, -2)
        for alpha, chosen in ((0.18, False), (0.45, True)):
            for i, w in enumerate(self.words):
                if (lo <= i <= hi) == chosen:
                    cr.rectangle(w.x - pad, w.y - pad, w.w + 2 * pad, w.h + 2 * pad)
            cr.set_source_rgba(0.21, 0.52, 0.89, alpha)
            cr.fill()

    # ------------------------------------------------------------ Zuschneiden
    def _crop_edges(self) -> Edges:
        """Der Zuschnitt-Rahmen als Kanten, sortiert (auch wenn eine Kante umgeklappt ist)."""
        if self.crop_edit:
            x0, y0, x1, y1 = self.crop_edit
            return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
        x, y, w, h = self.crop
        return x, y, x + w, y + h

    def _crop_part(self, p: Point) -> str:
        """Welcher Teil des Rahmens liegt unter p: Ecke ("nw" …), Kante ("n" …), "move" oder "new"."""
        x0, y0, x1, y1 = self._crop_edges()
        tol = GRAB / self._view()[2]
        px, py = p
        on_x = x0 - tol <= px <= x1 + tol
        on_y = y0 - tol <= py <= y1 + tol
        v = h = ""
        if on_x:
            dn, ds = abs(py - y0), abs(py - y1)
            v = "n" if dn <= tol and dn <= ds else "s" if ds <= tol else ""
        if on_y:
            dw, de = abs(px - x0), abs(px - x1)
            h = "w" if dw <= tol and dw <= de else "e" if de <= tol else ""
        if v or h:
            return v + h
        # Rahmen über dem ganzen Bild lässt sich nicht verschieben: dann neu aufziehen
        whole = self.crop_edit is None and self.crop == self.full
        return "move" if x0 < px < x1 and y0 < py < y1 and not whole else "new"

    def _crop_press(self, p: Point) -> None:
        part = self._crop_part(p)
        if part == "new":                   # neuen Rahmen aufziehen: Startpunkt bleibt fest
            p = self._clamp(p)
            self.grab_rect = (p[0], p[1], p[0], p[1])
            part = "se"
        else:
            self.grab_rect = self._crop_edges()
        self.crop_grab, self.grab_from, self.crop_edit = part, p, self.grab_rect
        self._set_cursor(CROP_CURSORS[part])

    def _crop_motion(self, p: Point) -> None:
        x0, y0, x1, y1 = self.grab_rect
        fx, fy, fw, fh = self.full
        if self.crop_grab == "move":        # ganzer Rahmen, bleibt innerhalb des Bildes
            w, h = x1 - x0, y1 - y0
            nx = min(max(x0 + p[0] - self.grab_from[0], fx), fx + fw - w)
            ny = min(max(y0 + p[1] - self.grab_from[1], fy), fy + fh - h)
            self.crop_edit = (nx, ny, nx + w, ny + h)
            return
        px, py = self._clamp(p)
        if "w" in self.crop_grab:
            x0 = px
        if "e" in self.crop_grab:
            x1 = px
        if "n" in self.crop_grab:
            y0 = py
        if "s" in self.crop_grab:
            y1 = py
        self.crop_edit = (x0, y0, x1, y1)

    def _crop_release(self) -> None:
        x0, y0, x1, y1 = (round(v) for v in self._crop_edges())
        self.crop_edit, self.crop_grab = None, ""
        new = (x0, y0, x1 - x0, y1 - y0)
        if new[2] >= MIN_CROP and new[3] >= MIN_CROP and new != self.crop:
            self._commit(self.items, new)

    # ------------------------------------------------------------ Maus
    def _on_press(self, _area: Gtk.Widget, ev: Gdk.EventButton) -> bool:
        if ev.type != Gdk.EventType.BUTTON_PRESS:       # Doppelklick-Ereignisse übergehen
            return True
        if ev.button == 3:                              # Rechtsklick bricht den Strich ab
            self._cancel_drag()
            return True
        if ev.button != 1:
            return True
        p = self._to_image(ev)
        if self.tool == "crop":
            self._crop_press(p)
        elif self.tool == "text":
            self._text_press(p)
        elif self.tool == "eraser":
            self.erased = list(self.items)
            self._erase_at(p)
        elif self.tool == "redact":
            self.current = Item("redact", (0, 0, 0), 0, [p])
        else:
            slot = self._slot(self.tool)
            self.current = Item(self.tool, COLORS[self.color[slot]][1],
                                SIZES[self.tool][self.size[slot]], [p])
        self.canvas.queue_draw()
        return True

    def _on_motion(self, _area: Gtk.Widget, ev: Gdk.EventMotion) -> bool:
        p = self._to_image(ev)
        if self.current:
            it = self.current
            if it.kind in FREEHAND:
                if math.dist(p, it.points[-1]) * self._view()[2] >= 1:
                    it.points.append(p)
            else:
                if ev.state & Gdk.ModifierType.SHIFT_MASK and it.kind != "redact":
                    p = _constrain(it.points[0], p, it.kind)
                it.points[1:] = [p]
        elif self.erased is not None:
            self._erase_at(p)
        elif self.crop_grab:
            self._crop_motion(p)
        elif self.sel_anchor is not None:
            self._text_motion(p)
        else:
            if self.tool == "crop":                     # Mauszeiger zeigt, was man greift
                self._set_cursor(CROP_CURSORS[self._crop_part(p)])
            elif self.tool == "text":
                self._set_cursor("text" if self._word_at(p) is not None else "default")
            return True
        self.canvas.queue_draw()
        return True

    def _on_release(self, _area: Gtk.Widget, ev: Gdk.EventButton) -> bool:
        if ev.button != 1:
            return True
        if self.current:
            it, self.current = self.current, None
            if it.kind in FREEHAND or (len(it.points) >= 2
                                       and math.dist(it.points[0], it.points[-1]) >= 3):
                self._commit((*self.items, it), self.crop)
        elif self.erased is not None:
            erased, self.erased = self.erased, None
            if len(erased) != len(self.items):
                self._commit(tuple(erased), self.crop)
        elif self.crop_grab:
            self._crop_release()
            self._set_cursor(CROP_CURSORS[self._crop_part(self._to_image(ev))])
        self.sel_anchor = None
        self.canvas.queue_draw()
        return True

    def _erase_at(self, p: Point) -> None:
        assert self.erased is not None
        tolerance = 4 / self._view()[2]                 # 4 Bildschirmpixel
        for i in range(len(self.erased) - 1, -1, -1):   # oberster Strich zuerst
            if hits(self.erased[i], p, tolerance):
                del self.erased[i]
                self.canvas.queue_draw()
                return

    def _cancel_drag(self) -> bool:
        """Laufenden Strich, Radiervorgang oder Zuschnitt verwerfen; True, wenn es einen gab."""
        busy = bool(self.current or self.erased is not None or self.crop_grab)
        self.current, self.erased = None, None
        self.crop_edit, self.crop_grab = None, ""
        self.sel_anchor = None
        if busy:
            self.canvas.queue_draw()
        return busy

    # ------------------------------------------------------------ Tastatur
    def _on_key(self, _win: Gtk.Window, ev: Gdk.EventKey) -> bool:
        name = Gdk.keyval_name(ev.keyval) or ""
        low = name.lower()
        if ev.state & Gdk.ModifierType.CONTROL_MASK:
            shift = bool(ev.state & Gdk.ModifierType.SHIFT_MASK)
            if low == "z":
                self._redo() if shift else self._undo()
            elif low == "y":
                self._redo()
            elif low == "c" and self.tool == "text":
                self._copy_text(self.sel is not None)
            elif low == "a" and self.tool == "text":
                if self._words_valid() and self.words:
                    self._set_selection((0, len(self.words) - 1))
            elif low == "c":
                self._finish(output.CLIPBOARD)
            elif low == "s":
                self._finish(output.SAVE_AS if shift else output.SAVE)
            else:
                return False
            return True
        if name == "Escape":
            if self._cancel_drag():
                pass
            elif self.tool == "text" and self.sel:
                self._set_selection(None)
            else:
                self._discard()
            return True
        if name in ("Return", "KP_Enter"):
            if self.tool in ("crop", "text"):   # fertig: zurück zum Zeichnen
                self.tool_buttons[self.last_tool].set_active(True)
            else:
                self._finish(output.CLIPBOARD)
            return True
        key = name.removeprefix("KP_")
        for tool, _, _, k in TOOLS:
            if key == k:
                self.tool_buttons[tool].set_active(True)
                return True
        return False

    # ------------------------------------------------------------ Texterkennung
    def _words_valid(self) -> bool:
        return self.words_key is self.states[self.pos]

    def _start_ocr(self) -> None:
        key = self.states[self.pos]
        if self._words_valid() or self.ocr_running is key:
            self._update_text_bar()
            return
        if not deps.present("ocr"):
            self._update_text_bar()

            def installed(ok: bool) -> None:
                if self.closed:
                    return
                if ok and self.tool == "text":
                    self._start_ocr()
                elif self.tool == "text":
                    self.tool_buttons[self.last_tool].set_active(True)

            deps.install(["ocr"], installed, purpose="die Texterkennung")
            return
        self.ocr_running, self.ocr_failed, self.sel = key, False, None
        self._update_text_bar()
        cx, cy = self.crop[:2]

        def recognized(words: list[ocr.Word] | None) -> None:
            if self.closed:
                return
            if self.ocr_running is key:
                self.ocr_running = None
            if self.states[self.pos] is not key:    # Bild hat sich inzwischen geändert
                if self.tool == "text":
                    self._start_ocr()
                return
            for w in words or []:                   # vom Zuschnitt aufs ganze Bild
                w.x += cx
                w.y += cy
            # Erkannt wurde ohne Schwärzungen (sonst liest tesseract die Balken als Wörter);
            # was darunter liegt, fällt hier heraus und kommt nie in die Zwischenablage
            hidden = [_box(it.points[0], it.points[-1]) for it in key[0]
                      if it.kind == "redact" and len(it.points) >= 2]
            self.ocr_failed = words is None
            self.words = [w for w in words or [] if not ocr.mostly_covered(w, hidden)]
            self.words_key = key
            self._update_text_bar()
            self.canvas.queue_draw()

        ocr.recognize(self.render(redactions=False), recognized)

    def _update_text_bar(self) -> None:
        running = self.ocr_running is not None and self.ocr_running is self.states[self.pos]
        valid = self._words_valid()
        self.text_spinner.set_visible(running)
        if running:
            self.text_spinner.start()
            text = "Text wird erkannt …"
        else:
            self.text_spinner.stop()
            if self.text_note:
                text = self.text_note
            elif not valid:
                text = "Texterkennung ist nicht installiert."
            elif self.ocr_failed:
                text = "Die Texterkennung ist fehlgeschlagen."
            elif not self.words:
                text = "Kein Text gefunden."
            elif self.sel:
                text = f"{self.sel[1] - self.sel[0] + 1} von {len(self.words)} Wörtern markiert"
            else:
                text = f"{len(self.words)} Wörter erkannt – zum Markieren über den Text ziehen"
        self.text_label.set_text(text)
        has_words = valid and bool(self.words) and not running
        self.text_buttons["all"].set_sensitive(has_words)
        self.text_buttons["redact"].set_sensitive(has_words)
        self.text_buttons["selection"].set_sensitive(has_words and self.sel is not None)

    def _word_at(self, p: Point, nearest: bool = False) -> int | None:
        """Wort unter p; mit nearest das nächstgelegene (zeilentreu: Höhe zählt doppelt)."""
        if not self._words_valid() or not self.words:
            return None
        tol = 3 / self._view()[2]
        best, best_d = None, math.inf
        for i, w in enumerate(self.words):
            dx = max(w.x - p[0], 0, p[0] - (w.x + w.w))
            dy = max(w.y - p[1], 0, p[1] - (w.y + w.h))
            if dx <= tol and dy <= tol:
                return i
            d = math.hypot(dx, 2 * dy)
            if d < best_d:
                best, best_d = i, d
        return best if nearest else None

    def _set_selection(self, sel: tuple[int, int] | None) -> None:
        if sel != self.sel:
            self.sel, self.text_note = sel, ""
            self._update_text_bar()
            self.canvas.queue_draw()

    def _text_press(self, p: Point) -> None:
        i = self._word_at(p)
        self.sel_anchor = i
        self._set_selection(None if i is None else (i, i))

    def _text_motion(self, p: Point) -> None:
        assert self.sel_anchor is not None
        i = self._word_at(p, nearest=True)
        if i is not None:
            self._set_selection((min(self.sel_anchor, i), max(self.sel_anchor, i)))

    def _copy_text(self, selection: bool) -> None:
        if not self._words_valid() or not self.words:
            return
        lo, hi = self.sel if selection and self.sel else (0, len(self.words) - 1)
        text = ocr.text_of(self.words[lo:hi + 1])
        try:
            output.copy_text(text)
        except (OSError, subprocess.CalledProcessError) as e:
            self.text_note = f"Kopieren fehlgeschlagen: {e}"
        else:
            n = hi - lo + 1
            self.text_note = f"{n} {'Wort' if n == 1 else 'Wörter'} in die Zwischenablage kopiert."
        self._update_text_bar()

    def _redact_private(self) -> None:
        if not self._words_valid():
            return
        boxes = ocr.private_boxes(self.words)
        if not boxes:
            self.text_note = "Nichts gefunden (E-Mail-Adressen, Telefonnummern, IBANs)."
            self._update_text_bar()
            return
        self.text_note = (f"{len(boxes)} {'Stelle' if len(boxes) == 1 else 'Stellen'} "
                          "geschwärzt – Strg+Z nimmt es zurück.")
        new = tuple(Item("redact", (0, 0, 0), 0, [(x0 - 2, y0 - 2), (x1 + 2, y1 + 2)])
                    for x0, y0, x1, y1 in boxes)
        self._commit((*self.items, *new), self.crop)      # erkennt danach neu

    # ------------------------------------------------------------ Ablegen
    def render(self, redactions: bool = True) -> GdkPixbuf.Pixbuf:
        """Das fertige Bild: Zuschnitt aus dem Original, Striche darüber."""
        cx, cy, cw, ch = self.crop
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, cw, ch)
        cr = cairo.Context(surface)
        cr.translate(-cx, -cy)
        self._paint(cr, [it for it in self.items if redactions or it.kind != "redact"])
        surface.flush()
        return Gdk.pixbuf_get_from_surface(surface, 0, 0, cw, ch)

    def _finish(self, action: int) -> None:
        self._cancel_drag()
        if output.store(self.cfg, self.render(), action, self):
            self.destroy()

    def _discard(self) -> None:
        if self.pos > 0 and not ask("Screenshot mit allen Änderungen verwerfen?"):
            return
        self.destroy()
