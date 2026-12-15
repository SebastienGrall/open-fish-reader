from __future__ import annotations

import multiprocessing

from open_fish_reader.application import main

if __name__ == "__main__":
    # Processus d'encodage (import Sysipap) : l'exécutable se relance lui-même.
    multiprocessing.freeze_support()
    raise SystemExit(main())
