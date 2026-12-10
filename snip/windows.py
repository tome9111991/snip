"""Sichtbare Fenster der aktuellen Arbeitsfläche mit ihrer Position (X11).

Wird beim Einfrieren einmal abgefragt, damit der Fenster-Modus weiß, wo welches
Fenster liegt. Gezählt wird das Fenster so, wie man es sieht: mit dem Rahmen des
Fenstermanagers, aber ohne den unsichtbaren Schatten von GTK-Fenstern.
"""
from __future__ import annotations

import os

Rect = tuple[int, int, int, int]       # x, y, Breite, Höhe


def visible_windows() -> list[Rect]:
    """Rechtecke der sichtbaren Fenster, oberstes zuerst; leer, wenn nicht ermittelbar."""
    try:
        from Xlib import display as xdisplay
    except ImportError:
        return []
    try:
        dpy = xdisplay.Display()
    except Exception:                   # kein X11
        return []
    try:
        return _collect(dpy)
    except Exception:
        return []
    finally:
        dpy.close()


def _collect(dpy) -> list[Rect]:
    from Xlib import X
    from Xlib.error import XError

    root = dpy.screen().root
    atom = dpy.intern_atom

    def prop(win, name: str) -> list[int]:
        p = win.get_full_property(atom(name), X.AnyPropertyType)
        return list(p.value) if p else []

    skip_types = {atom("_NET_WM_WINDOW_TYPE_DESKTOP"), atom("_NET_WM_WINDOW_TYPE_DOCK")}
    hidden = atom("_NET_WM_STATE_HIDDEN")
    current = (prop(root, "_NET_CURRENT_DESKTOP") or [0])[0]
    own_pid = os.getpid()

    rects: list[Rect] = []
    for wid in reversed(prop(root, "_NET_CLIENT_LIST_STACKING")):   # oberstes zuerst
        win = dpy.create_resource_object("window", wid)
        try:
            # snips eigene Fenster überspringen – vor allem das Standbild selbst, das
            # über dem ganzen Bildschirm liegt und sonst jeden Klick abfangen würde
            if prop(win, "_NET_WM_PID") == [own_pid]:
                continue
            if skip_types & set(prop(win, "_NET_WM_WINDOW_TYPE")):
                continue
            if hidden in prop(win, "_NET_WM_STATE"):                 # minimiert
                continue
            desktop = prop(win, "_NET_WM_DESKTOP")
            if desktop and desktop[0] not in (current, 0xFFFFFFFF):  # andere Arbeitsfläche
                continue
            geo = win.get_geometry()
            pos = root.translate_coords(win, 0, 0)
            x, y, w, h = pos.x, pos.y, geo.width, geo.height
            if len(gtk := prop(win, "_GTK_FRAME_EXTENTS")) == 4:     # GTK-Schatten abziehen
                left, right, top, bottom = gtk
                x, y, w, h = x + left, y + top, w - left - right, h - top - bottom
            elif len(net := prop(win, "_NET_FRAME_EXTENTS")) == 4:   # Rahmen dazurechnen
                left, right, top, bottom = net
                x, y, w, h = x - left, y - top, w + left + right, h + top + bottom
        except XError:                  # Fenster inzwischen geschlossen
            continue
        if w > 0 and h > 0:
            rects.append((x, y, w, h))
    return rects
