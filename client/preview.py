"""Shared desktop widgets and frame decoding for the recorder and live viewer."""

import math
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter
from PySide6.QtCore import QPointF, QRectF, QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QImage, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMenuBar, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)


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


def duration_text(seconds):
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if days:
        return f"{days}d {hours:02}h {minutes:02}m"
    if hours:
        return f"{hours}h {minutes:02}m"
    return f"{minutes}m {seconds:02}s"


class Preview(QWidget):
    def __init__(self):
        super().__init__()
        self.image = QImage()
        self.layers = {}
        self.message = "Connect to see the live field."
        self.recording_text = ""
        self.feed_timeout = QTimer(self)
        self.feed_timeout.setSingleShot(True)
        self.feed_timeout.timeout.connect(self.feed_stale)
        self.setMinimumSize(420, 260)
        self.setAccessibleName("Microscope live preview")

        self.objective = 4.0
        self.adapter = 0.5
        self.zoom = 1.0
        self.offset = QPointF()
        self.drag = None
        self.setToolTip("Scroll over a border to zoom. Drag to pan. Double-click to fit.")

    def set_frame(self, jpeg):
        frame = QImage.fromData(jpeg, "JPEG")
        if frame.isNull():
            return False
        self.image = frame
        self.recording_text = ""
        if jpeg.startswith(b"\xff\xd8\xff\xfe") and jpeg[6:15] == b"MoticRec1":
            end = 4 + int.from_bytes(jpeg[4:6], "big")
            fields = jpeg[15:end].split()
            self.recording_text = "Awaiting save confirmation"
            if len(fields) in (4, 5) and all(field.isdigit() and len(field) <= 12 for field in fields):
                saved, remaining, interval, age = map(int, fields[:4])
                state = "REC" if age <= interval + 5 else "Save overdue"
                last_save = f"{age} s ago"
                if len(fields) == 5 and len(fields[4]) <= 10:
                    clock = datetime.fromtimestamp(int(fields[4])).strftime("%H:%M:%S")
                    last_save = f"{clock} ({last_save})"
                self.recording_text = (f"{state}  ·  Every {interval} s\n"
                                       f"Running {duration_text(saved + age)} (≈ {duration_text(remaining)} left)\n"
                                       f"Last save {last_save}")
            self.feed_timeout.start(5000)
        else:
            self.feed_timeout.stop()
        self.update()
        return True

    def feed_stale(self):
        self.recording_text = "Live feed stale · recording status unknown"
        self.update()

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
            visible = image_rect.intersected(QRectF(self.rect()))
            text = f"Zoom {self.zoom:.2f}".rstrip("0").rstrip(".") + "×"
            metrics = painter.fontMetrics()
            box = QRectF(visible.left()+12, visible.bottom()-metrics.height()-20,
                         metrics.horizontalAdvance(text)+16, metrics.height()+8)
            painter.fillRect(box, QColor(0, 0, 0, 170))
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            if self.recording_text:
                lines = self.recording_text.splitlines()
                metrics = painter.fontMetrics()
                box = QRectF(visible.left()+12, visible.top()+12,
                             max(metrics.horizontalAdvance(line) for line in lines)+16,
                             metrics.lineSpacing()*len(lines)+10)
                painter.fillRect(box, QColor(0, 0, 0, 175))
                painter.setPen(Qt.GlobalColor.white)
                painter.drawText(box.adjusted(8, 3, -8, -3), Qt.AlignmentFlag.AlignVCenter, self.recording_text)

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
