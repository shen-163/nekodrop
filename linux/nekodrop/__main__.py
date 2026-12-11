# SPDX-License-Identifier: GPL-2.0-only
"""`python3 -m nekodrop` and `python3 path/to/linux` both land here."""
import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
