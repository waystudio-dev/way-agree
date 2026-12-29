"""Allow running via `python3 -m way_agree`."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
