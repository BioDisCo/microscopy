#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["PySide6-Essentials>=6.8,<7", "Pillow>=10"]
# ///
"""Control the microscope Pi from a Mac."""

import argparse
import math
from datetime import datetime
from pathlib import Path, PurePosixPath
import shlex
import sys
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops, ImageFilter
from PySide6.QtCore import QDir, QPointF, QRectF, QProcess, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QImage, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QInputDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QMenuBar, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

HERE = Path(__file__).resolve().parent
SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
               "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3"]


def newest_preview_frame(buffer):
    """Consume complete baseline MJPEG frames, skipping metadata such as EXIF thumbnails."""
    latest = None
    while True:
        start = buffer.find(b"\xff\xd8")
        if start < 0:
            del buffer[:-1]  # The first marker byte may straddle two reads.
            break
        del buffer[:start]
        offset = 2
        while offset + 4 <= len(buffer):
            marker = buffer[offset + 1]
            length = int.from_bytes(buffer[offset + 2:offset + 4], "big")
            if buffer[offset] != 0xff or length < 2:
                del buffer[:2]
                break
            offset += 2 + length
            if marker == 0xda:  # Start of scan, after the JPEG header and thumbnail.
                end = buffer.find(b"\xff\xd9", offset)
                if end < 0:
                    return latest
                latest = bytes(buffer[:end + 2])
                del buffer[:end + 2]
                break
        else:
            return latest
    return latest


class Preview(QWidget):
    def __init__(self):
        super().__init__()
        self.image = QImage()
        self.layers = {}
        self.message = "Connect to see the live field."
        self.setMinimumSize(420, 260)
        self.setAccessibleName("Microscope live preview")

        self.objective = 4.0
        self.adapter = 0.5
        self.zoom = 1.0
        self.offset = QPointF()
        self.drag = None
        self.setToolTip("Scroll over a border to zoom. Drag to pan. Double-click to fit.")

    def image_rect(self):
        scale = min(self.width() / self.image.width(), self.height() / self.image.height()) * self.zoom
        w, h = self.image.width() * scale, self.image.height() * scale
        limit_x, limit_y = max(0, (w-self.width())/2), max(0, (h-self.height())/2)
        self.offset = QPointF(max(-limit_x, min(limit_x, self.offset.x())),
                              max(-limit_y, min(limit_y, self.offset.y())))
        return QRectF((self.width()-w)/2 + self.offset.x(), (self.height()-h)/2 + self.offset.y(), w, h)

    def set_zoom(self, value, anchor=None):
        value = min(16.0, max(1.0, value))
        center = QPointF(self.width()/2, self.height()/2)
        point = anchor if anchor is not None else center
        self.offset = (point-center) + (self.offset-(point-center)) * (value/self.zoom)
        self.zoom = value
        if value == 1:
            self.offset = QPointF()
        self.setCursor(Qt.CursorShape.OpenHandCursor if value > 1 else Qt.CursorShape.ArrowCursor)
        if not self.image.isNull():
            self.image_rect()
        self.update()

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if delta:
            self.set_zoom(self.zoom * 2**(max(-240, min(delta, 240))/240), event.position())
            event.accept()

    def mousePressEvent(self, event):
        if self.zoom > 1 and event.button() == Qt.MouseButton.LeftButton:
            self.drag = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            self.offset += event.position() - self.drag
            self.drag = event.position()
            self.update()

    def mouseReleaseEvent(self, event):
        self.drag = None
        self.setCursor(Qt.CursorShape.OpenHandCursor if self.zoom > 1 else Qt.CursorShape.ArrowCursor)

    def mouseDoubleClickEvent(self, event):
        self.drag = None
        self.set_zoom(1)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#192024"))
        if self.image.isNull():
            painter.setPen(QColor("#cdd5d8"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)
        else:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            image_rect = self.image_rect()
            painter.drawImage(image_rect, self.image)
            for item, outline in self.layers.values():
                if item.checkState() == Qt.CheckState.Checked:
                    painter.drawImage(image_rect, outline)
            self.draw_scale(painter, image_rect)

    def draw_scale(self, painter, image_rect):
        # Both preview modes cover the full IMX477 width (4056 pixels at 1.55 µm).
        um_per_point = 4056 * 1.55 / (self.objective * self.adapter * image_rect.width())
        visible = image_rect.intersected(QRectF(self.rect()))
        target_um = min(170, visible.width() * 0.24) * um_per_point
        decade = 10 ** math.floor(math.log10(target_um))
        length_um = max(k * decade for k in (1, 2, 5) if k * decade <= target_um)
        width = length_um / um_per_point
        unit = f"{length_um / 1000:g} mm" if length_um >= 1000 else f"{length_um:g} µm"
        text = f"≈ {unit}"
        metrics = painter.fontMetrics()
        box_w = max(width, metrics.horizontalAdvance(text)) + 20
        box_h = metrics.height() + 19
        box = QRectF(visible.right()-box_w-12, visible.bottom()-box_h-12, box_w, box_h)
        painter.fillRect(box, QColor(0, 0, 0, 170))
        painter.setPen(QPen(Qt.GlobalColor.white, 2))
        painter.drawText(box.adjusted(0, 2, 0, -12), Qt.AlignmentFlag.AlignCenter, text)
        x, y = box.center().x() - width/2, box.bottom() - 9
        painter.drawLine(QPointF(x, y), QPointF(x+width, y))
        for end in (x, x+width):
            painter.drawLine(QPointF(end, y-3), QPointF(end, y+3))


def load_outline(path, color):
    with Image.open(path, formats=["PNG"]) as source:
        width, height = source.size
        if not math.isclose(width / height, 4056 / 3040, rel_tol=0.0015):
            raise ValueError(f"{width} × {height} does not match the full microscope field. Export an uncropped mask.")
        if width * height > 25_000_000:
            raise ValueError("Export the mask at the camera or preview resolution.")
        alpha = None
        if "A" in source.getbands() or "transparency" in source.info:
            alpha = source.convert("RGBA").getchannel("A")
            if alpha.getextrema()[0] == 255:
                # Binary masks are sometimes exported as fully opaque RGBA.
                alpha = None
        if alpha is None:
            gray = source.convert("L")
            values = gray.getcolors(3)
            if values is None or any(v not in (0, 1, 255) for _, v in values):
                raise ValueError("Use a transparent outline PNG or a binary mask with a white region on black.")
            region = gray.point(lambda v: 255 if v else 0)
            radius = max(1, round(width / 1014))
            alpha = ImageChops.subtract(region, region.filter(ImageFilter.MinFilter(2 * radius + 1)))
        if alpha.getbbox() is None:
            raise ValueError("This mask contains no visible outline.")
        # Keep the cached overlay at the live stream resolution, including thin lines.
        alpha.thumbnail((2028, 1520), Image.Resampling.LANCZOS)
        data = alpha.tobytes()
        channel = QImage(data, alpha.width, alpha.height, alpha.width, QImage.Format.Format_Alpha8)
        outline = QImage(channel.size(), QImage.Format.Format_ARGB32_Premultiplied)
        outline.fill(color)
        outline.setAlphaChannel(channel)
        return outline


class MaskLayers(QWidget):
    colors = ("#00f6c4", "#ffae42", "#cf90ff", "#59baff", "#ff8699")

    def __init__(self, preview, button):
        super().__init__()
        self.preview = preview
        self.button = button
        self.next_color = 0
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 0, 8, 4)
        self.list = QListWidget()
        self.list.setAccessibleName("Reference mask layers")
        self.list.setFixedHeight(72)
        self.list.itemChanged.connect(lambda _: preview.update())
        row.addWidget(self.list, 1)
        buttons = QVBoxLayout()
        add = QPushButton("Add masks…")
        add.clicked.connect(self.choose)
        buttons.addWidget(add)
        self.remove = QPushButton("Remove")
        self.remove.setEnabled(False)
        self.remove.clicked.connect(self.remove_selected)
        self.list.currentRowChanged.connect(lambda i: self.remove.setEnabled(i >= 0))
        buttons.addWidget(self.remove)
        row.addLayout(buttons)
        button.toggled.connect(self.setVisible)
        self.hide()

    def choose(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add reference masks", "", "PNG masks (*.png)")
        self.add_files(paths)

    def add_files(self, paths):
        errors = []
        for name in paths:
            path = Path(name).resolve()
            if path in self.preview.layers:
                item, _ = self.preview.layers[path]
            else:
                color = QColor(self.colors[self.next_color % len(self.colors)])
                try:
                    outline = load_outline(path, color)
                except (OSError, ValueError, Image.DecompressionBombError) as error:
                    errors.append(f"{path.name} — {error}")
                    continue
                item = QListWidgetItem(path.name)
                item.setData(Qt.ItemDataRole.UserRole, str(path))
                item.setData(Qt.ItemDataRole.DecorationRole, color)
                item.setToolTip(str(path))
                self.preview.layers[path] = item, outline
                self.list.insertItem(0, item)
                self.next_color += 1
            item.setCheckState(Qt.CheckState.Checked)
            self.list.setCurrentItem(item)
            self.button.setChecked(True)
        self.refresh()
        if errors:
            QMessageBox.warning(self, "Could not load mask", "\n".join(errors))

    def remove_selected(self):
        item = self.list.currentItem()
        if item is not None:
            del self.preview.layers[Path(item.data(Qt.ItemDataRole.UserRole))]
            self.list.takeItem(self.list.currentRow())
            self.refresh()

    def refresh(self):
        self.button.setText(f"Layers ({len(self.preview.layers)})")
        self.preview.update()


def add_optics_controls(layout, preview):
    settings = QSettings("BioDisCo", "Microscope")
    row = QHBoxLayout()
    row.setContentsMargins(8, 2, 8, 2)
    for label, key, values, default in (
        ("Objective", "objective", (2, 4, 10, 20, 40, 60, 100), 4),
        ("Camera adapter", "adapter", (0.35, 0.5, 0.65, 1, 1.5), 0.5),
    ):
        combo = QComboBox()
        for value in values:
            combo.addItem(f"{value:g}×", value)
        stored = settings.value(f"optics/{key}", default, type=float)
        selected = stored if stored in values else default
        combo.setCurrentIndex(values.index(selected))
        setattr(preview, key, selected)
        def changed(index, box=combo, attr=key):
            value = box.itemData(index)
            setattr(preview, attr, value)
            settings.setValue(f"optics/{attr}", value)
            preview.update()
        combo.currentIndexChanged.connect(changed)
        combo.setAccessibleName(label)
        row.addWidget(QLabel(label))
        row.addWidget(combo)
        row.addSpacing(8)
    row.addStretch()
    button = QPushButton("Layers (0)")
    button.setCheckable(True)
    row.addWidget(button)
    layout.addLayout(row)
    layers = MaskLayers(preview, button)
    layout.addWidget(layers)
    return layers


def add_view_menu(layout, window, preview):
    bar = QMenuBar(window)
    bar.setNativeMenuBar(False)
    menu = bar.addMenu("View")
    commands = [
        ("Zoom in", ["+", "="], lambda: preview.set_zoom(preview.zoom * 2**0.5)),
        ("Zoom out", ["-"], lambda: preview.set_zoom(preview.zoom / 2**0.5)),
        ("Reset zoom (fit image)", ["0"], lambda: preview.set_zoom(1)),
        ("Full screen", ["F"], lambda: window.showNormal() if window.isFullScreen() else window.showFullScreen()),
    ]
    for label, shortcuts, callback in commands:
        action = QAction(label, window)
        action.setShortcuts([QKeySequence(key) for key in shortcuts])
        action.triggered.connect(callback)
        menu.addAction(action)
        window.addAction(action)
    layout.setMenuBar(bar)
    return menu


class Recorder(QWidget):
    def __init__(self, host, folder):
        super().__init__()
        self.settings = QSettings("BioDisCo", "Microscope")
        self.export_folder = folder or Path(self.settings.value("export_folder", str(Path.home() / "Pictures" / "Microscopy")))
        self.pi_folder = ""
        self.last_capture = None
        self.pending_storage = None
        self.pending_copy = False
        self.resume_preview = False
        self.setWindowTitle("Microscope recorder")
        self.resize(QSize(900, 760))
        self.process = None
        self.stage = "idle"
        self.monitoring = False
        self.next_capture = False
        self.temp = None
        self.buffer = bytearray()
        self.diagnostic = bytearray()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)
        connection = QHBoxLayout()
        connection.addWidget(QLabel("Microscope"))
        self.host = QLineEdit(host or self.settings.value("host", "pi-motic"))
        self.restore_last_capture()
        self.host.setAccessibleName("Microscope SSH host")
        self.host.setMaximumWidth(260)
        connection.addWidget(self.host)
        self.connect_button = QPushButton("Connect")
        self.connect_button.clicked.connect(self.toggle_connection)
        self.host.returnPressed.connect(self.toggle_connection)
        connection.addWidget(self.connect_button)
        connection.addStretch()
        self.connection_status = QLabel("Disconnected")
        connection.addWidget(self.connection_status)
        layout.addLayout(connection)
        self.preview = Preview()
        add_view_menu(layout, self, self.preview)
        layout.addWidget(self.preview, 1)
        self.layers = add_optics_controls(layout, self.preview)

        controls = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(["Photo", "Video", "Time-lapse"])
        self.mode.setAccessibleName("Capture mode")
        controls.addWidget(self.mode)
        self.format = QComboBox()
        self.format.addItems(["JPEG", "PNG"])
        self.format.setAccessibleName("Photo format")
        controls.addWidget(self.format)
        self.video_seconds = self.spinbox(1, 86400, 10, " s", "Video duration")
        self.hours = self.spinbox(1, 8760, 72, " h", "Time-lapse duration")
        self.interval = self.spinbox(1, 86400, 60, " s", "Time-lapse interval")
        self.duration_label = QLabel("Duration")
        self.interval_label = QLabel("Every")
        for widget in (self.duration_label, self.video_seconds, self.hours, self.interval_label, self.interval):
            controls.addWidget(widget)
        controls.addStretch()
        self.capture_button = QPushButton()
        self.capture_button.clicked.connect(self.request_capture)
        controls.addWidget(self.capture_button)
        layout.addLayout(controls)

        destination = QHBoxLayout()
        self.location = QLabel()
        self.location.setWordWrap(True)
        destination.addWidget(self.location, 1)
        self.change_folder = QPushButton("Change storage")
        storage_menu = QMenu(self.change_folder)
        storage_menu.addAction("Use internal storage", lambda: self.choose_folder(False))
        storage_menu.addAction("Use mounted drive…", lambda: self.choose_folder(True))
        self.change_folder.setMenu(storage_menu)
        destination.addWidget(self.change_folder)
        self.copy_button = QPushButton("Copy last to Mac…")
        self.copy_button.clicked.connect(self.copy_capture)
        destination.addWidget(self.copy_button)
        layout.addLayout(destination)
        self.result = QLabel()
        self.result.setWordWrap(True)
        self.result.setTextFormat(Qt.TextFormat.PlainText)
        self.result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.result)
        self.host.textEdited.connect(self.host_changed)
        self.mode.currentIndexChanged.connect(self.refresh)
        self.refresh()

    @staticmethod
    def spinbox(minimum, maximum, value, suffix, name):
        box = QSpinBox()
        box.setRange(minimum, maximum)
        box.setValue(value)
        box.setSuffix(suffix)
        box.setAccessibleName(name)
        return box

    def refresh(self):
        mode = self.mode.currentText()
        photo, video, lapse = (mode == name for name in ("Photo", "Video", "Time-lapse"))
        available = self.stage in ("idle", "live") and not self.next_capture
        self.host.setEnabled(self.stage == "idle")
        self.connect_button.setText("Disconnect" if self.stage == "live" else "Connect")
        self.connect_button.setEnabled(available)
        self.mode.setEnabled(available)
        self.format.setVisible(photo)
        self.duration_label.setVisible(not photo)
        self.video_seconds.setVisible(video)
        self.hours.setVisible(lapse)
        self.interval_label.setVisible(lapse)
        self.interval.setVisible(lapse)
        for widget in (self.format, self.video_seconds, self.hours, self.interval):
            widget.setEnabled(available)
        self.capture_button.setText({"Photo": "Take photo", "Video": "Record video",
                                     "Time-lapse": "Start time-lapse"}[mode])
        self.capture_button.setEnabled(available and self.stage == "live" and not self.monitoring and not self.preview.image.isNull())
        self.change_folder.setEnabled(available)
        self.copy_button.setEnabled(available and self.last_capture is not None)
        self.location.setText(f"Recording folder on Pi   {self.pi_folder or 'Connect to view'}")

    def restore_last_capture(self):
        path = self.settings.value(f"captures/{self.host.text().strip()}/last", "")
        self.last_capture = PurePosixPath(path) if path and PurePosixPath(path).is_absolute() else None

    def remember_capture(self, path):
        self.last_capture = PurePosixPath(path)
        self.settings.setValue(f"captures/{self.host.text().strip()}/last", path)

    def host_changed(self):
        self.pi_folder = ""
        self.restore_last_capture()
        self.refresh()

    def remote(self, *args):
        return ["ssh", "-T", *SSH_OPTIONS, "--", self.host.text().strip(), shlex.join(args)]

    def choose_folder(self, external):
        if not self.host.text().strip():
            self.result.setText("Enter the Pi SSH host first.")
            return
        if external:
            mount, ok = QInputDialog.getText(self, "Use mounted drive", "Drive mount point on the Pi (for example /mnt/labdrive)")
            if not ok:
                return
            if not PurePosixPath(mount).is_absolute():
                self.result.setText("Enter an absolute mount point on the Pi.")
                return
            self.pending_storage = ["--use-drive", mount]
        else:
            self.pending_storage = ["--use-internal"]
        self.resume_preview = self.stage == "live"
        if self.resume_preview:
            self.stop_preview()
        else:
            self.apply_storage()

    def apply_storage(self):
        args = self.pending_storage
        self.pending_storage = None
        self.run("storage", self.remote("microscope-capture", *args))

    def copy_capture(self):
        folder = QFileDialog.getExistingDirectory(self, "Copy capture to Mac folder", str(self.export_folder))
        if not folder:
            return
        target = Path(folder).resolve()
        source_root = Path(__file__).resolve().parent
        if target == Path.home() or target == source_root or any((p / ".git").exists() for p in (target, *target.parents)):
            self.result.setText("Choose a dedicated data folder outside the source checkout.")
            return
        if (target / self.last_capture.name).exists():
            self.result.setText("A capture with that name already exists in the selected folder.")
            return
        self.export_folder = target
        self.settings.setValue("export_folder", folder)
        self.resume_preview = self.stage == "live"
        if self.resume_preview:
            self.pending_copy = True
            self.stop_preview()
        else:
            self.begin_copy()

    def begin_copy(self):
        if self.last_capture.suffix:
            self.transfer()
        else:
            self.run("check-run", self.remote("tail", "-n", "1", str(self.last_capture / "capture.log")))

    def transfer(self):
        try:
            self.temp = TemporaryDirectory(dir=self.export_folder)
        except OSError as error:
            self.end_copy(str(error))
            return
        self.connection_status.setText("Copying to Mac…")
        self.run("copy", ["scp", "-r", *SSH_OPTIONS, "--",
                          f"{self.host.text()}:{self.last_capture}", self.temp.name])

    def end_copy(self, message):
        self.result.setText(message)
        if self.temp:
            self.temp.cleanup()
            self.temp = None
        if self.resume_preview:
            self.start_preview()
        else:
            self.connection_status.setText("Preview stopped")
            self.refresh()

    def toggle_connection(self):
        if self.stage == "live":
            self.stop_preview()
        elif self.stage == "idle":
            host = self.host.text().strip()
            if not host or host.startswith("-") or any(c.isspace() for c in host):
                self.result.setText("Enter an SSH host such as pi-motic or user@hostname.")
                return
            self.host.setText(host)
            self.settings.setValue("host", host)
            self.connection_status.setText("Checking recording folder…")
            self.run("folder", self.remote("microscope-capture", "--show-folder"))

    def start_preview(self):
        self.monitoring = False
        self.buffer.clear()
        self.preview.image = QImage()
        self.preview.message = "Connecting…"
        self.preview.update()
        self.connection_status.setText("Connecting…")
        self.run("live", [str(HERE / "live-microscope.sh"), "--stream", self.host.text()])

    def stop_preview(self):
        self.stage = "stopping"
        self.refresh()
        # rpicam-vid releases the camera before SSH exits and capture starts.
        self.process.write(b"x\n")
        self.process.closeWriteChannel()
        QTimer.singleShot(3000, self.process, self.process.kill)

    def run(self, stage, command):
        self.stage = stage
        self.setWindowTitle("Microscope recorder")
        self.diagnostic.clear()
        proc = QProcess(self)
        self.process = proc
        proc.readyReadStandardOutput.connect(self.read_stdout)
        proc.readyReadStandardError.connect(self.read_stderr)
        proc.finished.connect(self.finished)
        proc.errorOccurred.connect(self.process_error)
        self.refresh()
        proc.start(command[0], command[1:])

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.diagnostic.extend(self.process.errorString().encode())
            self.finished(1)

    def read_stderr(self):
        self.diagnostic.extend(bytes(self.process.readAllStandardError()))
        del self.diagnostic[:-8192]
        if self.stage == "live" and b"Watching active time-lapse" in self.diagnostic:
            self.monitoring = True
            self.connection_status.setText("Watching time-lapse")
            self.refresh()

    def read_stdout(self):
        chunk = bytes(self.process.readAllStandardOutput())
        if self.stage == "stopping":
            return
        if self.stage != "live":
            self.buffer.extend(chunk)
            return
        self.buffer.extend(chunk)
        jpeg = newest_preview_frame(self.buffer)
        if len(self.buffer) > 16 * 1024 * 1024:
            self.buffer.clear()
        if jpeg is None:
            return
        frame = QImage.fromData(jpeg, "JPEG")
        if not frame.isNull():
            first = self.preview.image.isNull()
            self.preview.image = frame
            self.preview.update()
            if first:
                label = "Watching time-lapse" if self.monitoring else "Live"
                dimensions = f"{frame.width()} × {frame.height()}"
                self.connection_status.setText(f"{label}  ·  {dimensions}")
                self.setWindowTitle(f"Microscope recorder — {label} — {dimensions}")
                self.refresh()

    def request_capture(self):
        if self.stage != "live" or self.next_capture or self.monitoring:
            return
        if self.mode.currentText() == "Time-lapse" and self.interval.value() >= self.hours.value() * 3600:
            self.result.setText("Choose a frame interval shorter than the time-lapse duration.")
            return
        self.next_capture = True
        self.result.clear()
        self.stop_preview()

    def begin_capture(self):
        self.next_capture = False
        host = self.host.text()
        mode = self.mode.currentText()
        if mode == "Time-lapse":
            self.connection_status.setText("Starting time-lapse…")
            self.run("timelapse", [str(HERE / "timelapse.sh"), str(60 * self.hours.value()),
                                  str(self.interval.value()), host])
            return
        suffix = ".mp4" if mode == "Video" else {"JPEG": ".jpg", "PNG": ".png"}[self.format.currentText()]
        self.filename = datetime.now().strftime("microscope-%Y%m%d-%H%M%S-%f") + suffix
        args = ["microscope-capture", self.filename]
        if mode == "Video":
            args.extend(["--seconds", str(self.video_seconds.value())])
            self.connection_status.setText(f"Recording {self.video_seconds.value()} s…")
        else:
            self.connection_status.setText("Taking photo…")
        self.run("capture", self.remote(*args))

    def finished(self, code, *_):
        self.read_stdout()
        self.read_stderr()
        stage = self.stage
        detail = self.diagnostic.decode(errors="replace").strip()
        output = self.buffer.decode(errors="replace").strip() if stage not in ("live", "stopping") else ""
        self.buffer.clear()
        self.process.deleteLater()
        self.process = None
        self.stage = "idle"
        if stage == "stopping" and self.pending_storage is not None and code == 0:
            self.apply_storage()
            return
        if stage == "stopping" and self.pending_copy and code == 0:
            self.pending_copy = False
            self.begin_copy()
            return
        if stage in ("folder", "storage"):
            if code == 0 and output.startswith("/"):
                self.pi_folder = output
                if stage == "folder" or self.resume_preview:
                    self.start_preview()
                    return
            else:
                self.result.setText(detail or "Could not read the recording folder. Check the Pi recorder installation.")
            self.setWindowTitle("Microscope recorder")
            self.connection_status.setText("Disconnected")
            self.preview.image = QImage()
            self.preview.message = "Connect to see the live field."
            self.preview.update()
            self.refresh()
            return
        if stage == "check-run":
            if code == 0 and output.startswith("Finished with "):
                self.transfer()
            else:
                self.end_copy(detail or "Time-lapse has not finished successfully. Check capture.log on the Pi.")
            return
        if stage == "copy":
            destination = self.export_folder / self.last_capture.name
            source = Path(self.temp.name) / self.last_capture.name
            if code or not source.exists():
                self.end_copy(detail or "Copy failed. The original is on the Pi.")
            elif QDir().rename(str(source), str(destination)):
                self.end_copy(f"Copied to {destination}")
            else:
                self.end_copy(f"Could not save {destination}. The original is on the Pi.")
            return
        if stage == "stopping" and self.next_capture and code == 0:
            self.begin_capture()
            return
        if stage in ("live", "stopping"):
            self.pending_copy = False
            self.pending_storage = None
            if self.next_capture:
                self.result.setText(detail or "Could not release the preview camera cleanly. Reconnect and retry.")
                self.next_capture = False
            self.preview.image = QImage()
            self.preview.message = "Connect to see the live field."
            self.preview.update()
            self.setWindowTitle("Microscope recorder")
            self.connection_status.setText("Disconnected")
            if stage == "live":
                self.result.setText("Time-lapse preview ended." if self.monitoring and code == 0 else detail or "Live stream ended. Check the Pi connection and reconnect.")
        elif stage == "timelapse":
            self.preview.image = QImage()
            self.preview.message = "Time-lapse on the Pi" if code == 0 else "Preview stopped"
            self.preview.update()
            self.connection_status.setText("Preview stopped")
            if code == 0 and output.startswith("Recording folder: "):
                self.remember_capture(output.splitlines()[0].removeprefix("Recording folder: "))
            self.result.setText(output if code == 0 else detail or "Time-lapse launch failed.")
        elif stage == "capture":
            if code == 0 and output.startswith("/"):
                self.remember_capture(output)
                self.pi_folder = str(self.last_capture.parent)
                self.result.setText(f"Saved on Pi: {output}")
            else:
                self.result.setText(detail or "Capture failed. Check the Pi recorder installation.")
            self.start_preview()
            return
        self.refresh()

    def closeEvent(self, event):
        if self.stage not in ("idle", "live"):
            choice = QMessageBox.question(self, "Close recorder?", "A capture or transfer is in progress. Close the recorder?")
            if choice != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if self.process:
            self.process.blockSignals(True)
            if self.stage == "live":
                self.process.write(b"x\n")
                self.process.closeWriteChannel()
            if self.stage != "live" or not self.process.waitForFinished(1500):
                self.process.kill()
                self.process.waitForFinished(2000)
        if self.temp:
            self.temp.cleanup()
        event.accept()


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
