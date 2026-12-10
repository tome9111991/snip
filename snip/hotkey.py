"""Druck-Taste überwachen und snip starten, auch wenn ein Menü offen ist.

Ein offenes Kontextmenü (z. B. Rechtsklick auf den Desktop) hält die ganze
Tastatur fest. Ein normales Tastenkürzel von Cinnamon kommt dann nicht an, die
Druck-Taste bleibt wirkungslos. Rohe Tastenereignisse von XInput 2 (ab 2.1)
bekommt man dagegen immer, auch während ein anderes Programm die Tastatur hält.

Dieser kleine Hintergrunddienst lauscht darauf und startet bei Druck (ohne
Umschalt/Strg/Alt/Super) snip-py. Zusätzlich belegt er die Taste selbst, damit
der Tastendruck nicht noch im gerade aktiven Programm landet. Ist die Taste
schon belegt (Cinnamon-Tastenkürzel noch eingerichtet oder der Dienst läuft
schon), beendet er sich mit einer Meldung: sonst würde snip doppelt starten.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
from typing import Callable

from Xlib import X, XK, display as xdisplay, error
from Xlib.ext import xinput
from Xlib.protocol import rq

STARTER = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "snip-py")

# Rohes Tastenereignis (XIRawEvent); python-xlib kennt es nicht von sich aus.
# Gebraucht wird nur detail = Tastencode, der Rest steht für die richtige Länge da.
RawEventData = rq.Struct(
    rq.Card16("deviceid"),
    rq.Card32("time"),
    rq.Card32("detail"),
    rq.Card16("sourceid"),
    rq.Card16("valuators_len"),
    rq.Card32("flags"),
    rq.Pad(4),
)


def _keycodes(dpy, keysym: int) -> set[int]:
    """Alle Tastencodes, die ohne Umschalten dieses Zeichen liefern (Print hat oft zwei)."""
    lo, hi = dpy.display.info.min_keycode, dpy.display.info.max_keycode
    return {kc for kc in range(lo, hi + 1) if dpy.keycode_to_keysym(kc, 0) == keysym}


def _modifier_keycodes(dpy) -> set[int]:
    """Tastencodes von Umschalt, Strg, Alt (Mod1) und Super (Mod4)."""
    mapping = dpy.get_modifier_mapping()
    return {kc for i in (X.ShiftMapIndex, X.ControlMapIndex, X.Mod1MapIndex, X.Mod4MapIndex)
            for kc in mapping[i] if kc}


def _modifier_held(dpy, mods: set[int]) -> bool:
    keymap = dpy.query_keymap()            # 32 Bytes, ein Bit je Tastencode
    return any(keymap[kc // 8] & (1 << (kc % 8)) for kc in mods)


def _lock_masks(dpy) -> list[int]:
    """Feststell- und Num-Taste dürfen an sein: Belegung für alle Kombinationen."""
    num = 0
    mapping = dpy.get_modifier_mapping()
    numlock = set(_keycodes(dpy, XK.string_to_keysym("Num_Lock")))
    for i in range(8):
        if numlock & set(mapping[i]):
            num = 1 << i
    return sorted({0, X.LockMask, num, X.LockMask | num})


def _grab(dpy, root, keycodes: set[int]) -> bool:
    """Taste selbst belegen. False, wenn schon jemand anderes sie belegt hat."""
    catch = error.CatchError(error.BadAccess)
    for kc in keycodes:
        for mask in _lock_masks(dpy):
            root.grab_key(kc, mask, True, X.GrabModeAsync, X.GrabModeAsync, onerror=catch)
    dpy.sync()
    if catch.get_error():
        for kc in keycodes:
            root.ungrab_key(kc, X.AnyModifier)
        dpy.sync()
        return False
    return True


def listen(on_press: Callable[[], None], keysym: int = XK.XK_Print, grab: bool = True) -> int:
    dpy = xdisplay.Display()
    if not dpy.has_extension("XInputExtension"):
        print("snip: XInput fehlt, Tastenwächter läuft nicht", file=sys.stderr)
        return 1
    # Ausdrücklich 2.2 melden: erst ab 2.1 kommen rohe Ereignisse auch während eines
    # fremden Grabs an. python-xlibs xinput_query_version meldet nur 2.0.
    opcode = dpy.display.get_extension_major(xinput.extname)
    ver = xinput.XIQueryVersion(display=dpy.display, opcode=opcode, major_version=2, minor_version=2)
    if (ver.major_version, ver.minor_version) < (2, 1):
        print("snip: XInput 2.1 fehlt, Tastenwächter läuft nicht", file=sys.stderr)
        return 1
    dpy.ge_add_event_data(opcode, xinput.RawKeyPress, RawEventData)

    root = dpy.screen().root
    keys = _keycodes(dpy, keysym)
    mods = _modifier_keycodes(dpy)
    if grab and not _grab(dpy, root, keys):
        from .util import notify
        notify("Die Druck-Taste ist schon belegt. snip-Tastenwächter läuft schon, oder das "
               "Cinnamon-Tastenkürzel für snip ist noch eingerichtet (dann bitte entfernen).",
               "dialog-error")
        return 1
    # Rohe Ereignisse wiederholen sich beim Gedrückthalten nicht: ein Druck, ein Start
    root.xinput_select_events([(xinput.AllMasterDevices, xinput.RawKeyPressMask)])
    dpy.flush()

    while True:
        ev = dpy.next_event()
        if ev.type == X.MappingNotify:      # Tastaturbelegung geändert
            dpy.refresh_keyboard_mapping(ev)
            if grab:
                for kc in keys:
                    root.ungrab_key(kc, X.AnyModifier)
            keys, mods = _keycodes(dpy, keysym), _modifier_keycodes(dpy)
            if grab:
                _grab(dpy, root, keys)
            continue
        if getattr(ev, "extension", None) != opcode:
            continue                        # z. B. KeyPress aus der eigenen Belegung
        if (ev.evtype == xinput.RawKeyPress and ev.data.detail in keys
                and not _modifier_held(dpy, mods)):
            on_press()


def _start_snip() -> None:
    subprocess.Popen([sys.executable, STARTER], stdin=subprocess.DEVNULL,
                     start_new_session=True)


def main() -> int:
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)   # beendete snip-Aufrufe nicht aufheben
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    return listen(_start_snip)
