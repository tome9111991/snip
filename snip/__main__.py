"""Einstieg:  python3 -m snip [--pause | --hotkey | --check | --demo-install]

    snip              Bildschirm einfrieren und auswählen; läuft eine Aufnahme, wird sie beendet
    snip --pause      laufende Aufnahme pausieren / fortsetzen
    snip --hotkey     im Hintergrund auf die Druck-Taste warten (auch bei offenem Menü)
    snip --check      prüfen, ob alle benötigten Programme installiert sind
    snip --demo-install   Installationsfenster ansehen, ohne etwas zu installieren
"""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    args = argv[1:]

    if "--check" in args:
        from . import deps
        return deps.check_cli()
    if "--hotkey" in args:
        from . import hotkey
        return hotkey.main()
    if "--demo-install" in args:
        from . import deps
        return deps.demo()
    if "-h" in args or "--help" in args:
        print(__doc__.split("\n", 1)[1].strip("\n"))
        return 0

    from .app import SnipApp
    return SnipApp().run(argv)


if __name__ == "__main__":
    sys.exit(main())
