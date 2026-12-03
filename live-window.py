#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["PySide6-Essentials>=6.8,<7", "Pillow>=10"]
# ///
"""Show the microscope's MJPEG stream from stdin in a zoomable Mac window."""
import argparse
import os
import sys
from PySide6.QtCore import QSocketNotifier
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
from microscope import Preview, add_optics_controls, add_view_menu, newest_preview_frame


class LiveWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Motic microscope — connecting…")
        self.resize(1014, 800)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.preview = Preview()
        self.preview.message = "Connecting…"
        layout.addWidget(self.preview, 1)
        self.layers = add_optics_controls(layout, self.preview)
        menu = add_view_menu(layout, self, self.preview)
        menu.addSeparator()
        close = menu.addAction("Close viewer")
        close.setShortcut("Q")
        close.triggered.connect(self.close)
        self.addAction(close)
        self.buffer = bytearray()
        self.input = QSocketNotifier(0, QSocketNotifier.Type.Read, self)
        self.input.activated.connect(self.read_frame)

    def read_frame(self):
        chunk = os.read(0, 128 * 1024)
        if not chunk:
            self.input.setEnabled(False)
            self.close()
            return
        self.buffer.extend(chunk)
        jpeg = newest_preview_frame(self.buffer)
        if len(self.buffer) > 16 * 1024 * 1024:
            self.buffer.clear()
        if jpeg:
            frame = QImage.fromData(jpeg, "JPEG")
            if not frame.isNull():
                if frame.size() != self.preview.image.size():
                    self.setWindowTitle(f"Motic microscope — live — {frame.width()} × {frame.height()}")
                self.preview.image = frame
                self.preview.update()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mask", action="append", default=[], metavar="PNG", help="load a reference mask layer (repeatable)")
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    viewer = LiveWindow()
    viewer.show()
    viewer.layers.add_files(args.mask)
    sys.exit(app.exec())
