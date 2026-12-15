import multiprocessing

from .application import main

# Garde indispensable : les processus d'encodage (import Sysipap) réimportent
# ce module sous le nom __mp_main__ et ne doivent pas relancer l'interface.
if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
