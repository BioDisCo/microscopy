#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["PySide6-Essentials>=6.8,<7", "Pillow>=10"]
# ///
"""Control the microscope Pi from a Mac."""

import argparse
from pathlib import Path
import sys

from PySide6.QtWidgets import QApplication

from client.recorder import Recorder


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", help="SSH host (default: last host or pi-motic)")
    parser.add_argument("--folder", type=Path, help="initial destination for optional Copy to Mac exports")
    parser.add_argument("--mask", action="append", default=[], metavar="PNG", help="load a reference mask layer (repeatable)")
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    window = Recorder(args.host, args.folder)
    window.show()
    window.layers.add_files(args.mask)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
