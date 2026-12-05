#!/usr/bin/env python3
"""python -m pi_mode.media <project> <command>"""

import sys

from pi_mode.media.cli import main

if __name__ == "__main__":
    sys.exit(main())
