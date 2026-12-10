"""Einstieg:  python3 -m snip [--pause | --check | --demo-install]

    snip              Bildschirm einfrieren und auswählen; läuft eine Aufnahme, wird sie beendet
    snip --pause      laufende Aufnahme pausieren / fortsetzen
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
