"""PyInstaller entry point (the package's __main__ uses relative imports)."""

import sys

from tobii_adapt.__main__ import main

sys.exit(main())
