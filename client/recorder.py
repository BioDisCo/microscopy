"""Desktop recorder window and SSH capture controls."""

from datetime import datetime
from math import log2
from pathlib import Path, PurePosixPath
import shlex
from tempfile import TemporaryDirectory

from PySide6.QtCore import QDir, QProcess, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QInputDialog, QHBoxLayout, QLabel, QLineEdit,
    QMenu, QMessageBox, QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from .preview import Preview, add_optics_controls, add_view_menu, newest_preview_frame

HERE = Path(__file__).resolve().parents[1]
SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
               "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3"]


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
        self.meter_preview = False
        self.restart_preview = False
        self.meter_version = 0
        self.meter_settings = None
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

        self.meter_bar = QWidget()
        meter = QHBoxLayout(self.meter_bar)
        meter.setContentsMargins(0, 0, 0, 0)
        meter.addWidget(QLabel("Exposure"))
        scale = QVBoxLayout()
        scale.setSpacing(0)
        self.ev = QSlider(Qt.Orientation.Horizontal)
        self.ev.setRange(-6, 6)
        self.ev.setPageStep(3)
        self.ev.setTickInterval(3)
        self.ev.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.ev.setAccessibleName("Exposure offset, in thirds of a stop")
        self.ev.setToolTip("0 is the metered exposure. Each step is ⅓ EV.")
        scale.addWidget(self.ev)
        ticks = QHBoxLayout()
        for value in ("−2", "−1", "0", "+1", "+2"):
            if ticks.count():
                ticks.addStretch()
            ticks.addWidget(QLabel(value))
        scale.addLayout(ticks)
        meter.addLayout(scale, 1)
        self.meter_readout = QLabel("Connect to meter exposure")
        self.meter_readout.setMinimumWidth(200)
        meter.addWidget(self.meter_readout)
        self.remeter = QPushButton("Meter again")
        self.remeter.setToolTip("Measure this field again and use it as 0 EV")
        meter.addWidget(self.remeter)
        self.ev.valueChanged.connect(lambda _: self.adjust_exposure())
        self.remeter.clicked.connect(lambda: self.adjust_exposure(recalibrate=True))
        layout.addWidget(self.meter_bar)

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
        self.hours = self.spinbox(1, 8760, 168, " h", "Time-lapse duration")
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
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.refresh()

    @staticmethod
    def spinbox(minimum, maximum, value, suffix, name):
        box = QSpinBox()
        box.setRange(minimum, maximum)
        box.setValue(value)
        box.setSuffix(suffix)
        box.setAccessibleName(name)
        return box

    def mode_changed(self):
        if (self.stage == "live" and not self.monitoring and
                self.meter_preview != (self.mode.currentText() == "Time-lapse")):
            self.restart_preview = True
            self.stop_preview()
        else:
            self.refresh()

    def reset_meter_slider(self):
        self.ev.blockSignals(True)
        self.ev.setValue(0)
        self.ev.blockSignals(False)

    def adjust_exposure(self, recalibrate=False):
        if self.stage != "live" or not self.meter_preview or self.monitoring:
            return
        if recalibrate:
            self.reset_meter_slider()
        self.meter_settings = None
        self.meter_version += 1
        command = "meter" if recalibrate else "set"
        self.process.write(f"{command} {self.meter_version} {self.ev.value()}\n".encode("ascii"))
        self.meter_readout.setText("Metering…" if recalibrate else f"Setting {self.ev.value()/3:+.2f} EV…")
        self.refresh()

    def read_meter(self, jpeg):
        if not jpeg.startswith(b"\xff\xd8\xff\xfe") or jpeg[6:18] != b"MoticMeter1 ":
            return
        end = 4 + int.from_bytes(jpeg[4:6], "big")
        version, settings = jpeg[18:end].decode("ascii").split()
        if int(version) != self.meter_version or self.meter_settings == settings:
            return
        reference, shutter, gain, _, _ = map(float, settings.split(","))
        offset = log2(shutter / reference)
        limited = abs(offset - self.ev.value()/3) > 0.05
        label = "0.00" if abs(offset) < 0.005 else f"{offset:+.2f}"
        self.meter_readout.setText(f"{label} EV · {shutter/1000:.2f} ms · {gain:.2f}×"
                                  + (" · limit" if limited else ""))
        self.meter_settings = settings
        self.refresh()

    def refresh(self):
        mode = self.mode.currentText()
        photo, video, lapse = (mode == name for name in ("Photo", "Video", "Time-lapse"))
        available = self.stage in ("idle", "live") and not self.next_capture
        self.host.setEnabled(self.stage == "idle")
        self.connect_button.setText("Disconnect" if self.stage == "live" else "Connect")
        self.connect_button.setEnabled(available)
        self.mode.setEnabled(available)
        self.meter_bar.setVisible(lapse and not self.monitoring)
        self.meter_bar.setEnabled(available and self.stage == "live" and self.meter_preview and
                                  not self.preview.image.isNull())
        if self.stage == "idle":
            self.meter_readout.setText("Connect to meter exposure")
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
        self.capture_button.setEnabled(available and self.stage == "live" and not self.monitoring and
                                       not self.preview.image.isNull() and (not lapse or self.meter_settings is not None))
        self.change_folder.setEnabled(available)
        self.copy_button.setEnabled(available and self.last_capture is not None)
        self.location.setText(f"Recording folder on Pi   {self.pi_folder or 'Connect to view'}")

    def restore_last_capture(self):
        key = f"captures/{self.host.text().strip()}"
        path = self.settings.value(f"{key}/last", "")
        self.last_capture = PurePosixPath(path) if path and PurePosixPath(path).is_absolute() else None
        # Older photos were saved without a JSON file.
        self.has_sidecar = self.settings.value(f"{key}/has_sidecar", False, type=bool)

    def remember_capture(self, path):
        self.last_capture = PurePosixPath(path)
        self.has_sidecar = self.last_capture.suffix.lower() in (".jpg", ".jpeg", ".png")
        key = f"captures/{self.host.text().strip()}"
        self.settings.setValue(f"{key}/last", path)
        self.settings.setValue(f"{key}/has_sidecar", self.has_sidecar)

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
        source_root = HERE
        if target == Path.home() or target == source_root or any((p / ".git").exists() for p in (target, *target.parents)):
            self.result.setText("Choose a dedicated data folder outside the source checkout.")
            return
        if (target / self.last_capture.name).exists() or (
                self.has_sidecar and (target / (self.last_capture.name + ".json")).exists()):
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
        source = f"{self.host.text()}:{self.last_capture}"
        sources = [source, source + ".json"] if self.has_sidecar else [source]
        self.run("copy", ["scp", "-r", *SSH_OPTIONS, "--", *sources, self.temp.name])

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
        self.meter_preview = self.mode.currentText() == "Time-lapse"
        self.meter_settings = None
        self.meter_version = 0
        self.reset_meter_slider()
        self.meter_readout.setText("Metering…")
        flags = ["--stream", "--meter"] if self.meter_preview else ["--stream"]
        self.run("live", [str(HERE / "live-microscope.sh"), *flags, self.host.text()])

    def stop_preview(self):
        self.stage = "stopping"
        self.refresh()
        # Wait for the preview process to release the Pi camera before starting capture.
        self.process.write(b"x\n")
        self.process.closeWriteChannel()
        QTimer.singleShot(10000 if self.meter_preview else 3000, self.process, self.process.kill)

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
        first = self.preview.image.isNull()
        if not self.preview.set_frame(jpeg):
            return
        if self.meter_preview and not self.monitoring:
            self.read_meter(jpeg)
        if first:
            frame = self.preview.image
            label = "Watching time-lapse" if self.monitoring else "Live"
            dimensions = f"{frame.width()} × {frame.height()}"
            self.connection_status.setText(f"{label}  ·  {dimensions}")
            self.setWindowTitle(f"Microscope recorder — {label} — {dimensions}")
            self.refresh()

    def request_capture(self):
        if self.stage != "live" or self.next_capture or self.monitoring:
            return
        if self.mode.currentText() == "Time-lapse" and self.meter_settings is None:
            return
        if self.mode.currentText() == "Time-lapse" and self.interval.value() >= self.hours.value() * 3600:
            self.result.setText("Choose a frame interval shorter than the time-lapse duration.")
            return
        self.next_capture = True
        self.capture_optics = ["--optics", f"{self.preview.objective:g}", f"{self.preview.adapter:g}"]
        self.result.clear()
        self.stop_preview()

    def begin_capture(self):
        self.next_capture = False
        host = self.host.text()
        mode = self.mode.currentText()
        if mode == "Time-lapse":
            self.connection_status.setText("Starting time-lapse…")
            self.run("timelapse", [str(HERE / "timelapse.sh"), *self.capture_optics,
                                  "--meter-settings", self.meter_settings,
                                  str(60 * self.hours.value()),
                                  str(self.interval.value()), host])
            return
        suffix = ".mp4" if mode == "Video" else {"JPEG": ".jpg", "PNG": ".png"}[self.format.currentText()]
        self.filename = datetime.now().strftime("microscope-%Y%m%d-%H%M%S-%f") + suffix
        args = ["microscope-capture", self.filename]
        if mode == "Video":
            args.extend(["--seconds", str(self.video_seconds.value())])
            self.connection_status.setText(f"Recording {self.video_seconds.value()} s…")
        else:
            args.extend(self.capture_optics)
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
        if stage == "stopping" and self.restart_preview:
            self.restart_preview = False
            if code == 0:
                self.start_preview()
                return
            self.result.setText(detail or "Could not switch preview modes. Reconnect to retry.")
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
            sidecar = Path(str(destination) + ".json")
            if code or not source.exists():
                self.end_copy(detail or "Copy failed. The original is on the Pi.")
            elif self.has_sidecar and not QDir().rename(str(source) + ".json", str(sidecar)):
                self.end_copy(f"Could not save {sidecar}. The original is on the Pi.")
            elif QDir().rename(str(source), str(destination)):
                self.end_copy(f"Copied to {destination}")
            else:
                if self.has_sidecar:
                    QDir().remove(str(sidecar))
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
