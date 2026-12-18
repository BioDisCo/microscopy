"""Exercise the standalone Pi recorder without a camera or a mounted drive."""

from contextlib import chdir
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

loader = SourceFileLoader("recorder", str(Path(__file__).resolve().parents[1] / "pi/microscope-capture"))
recorder = module_from_spec(spec_from_loader(loader.name, loader))
loader.exec_module(recorder)


class OpticsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.enterContext(chdir(self.root))
        picamera = MagicMock()
        self.enterContext(patch.dict(sys.modules, {
            "picamera2": picamera,
            "picamera2.encoders": picamera.encoders,
            "picamera2.outputs": picamera.outputs,
        }))
        self.camera = picamera.Picamera2.return_value.__enter__.return_value
        self.camera.camera_properties = {"Model": "imx477"}
        self.camera.sensor_resolution = (4056, 3040)
        self.enterContext(patch.object(recorder, "sleep"))

    def check_scale(self, path):
        data = json.loads(path.read_text())
        self.assertEqual((data["width_px"], data["height_px"]), (4056, 3040))
        self.assertEqual((data["objective_x"], data["camera_adapter_x"]), (40, 0.5))
        self.assertAlmostEqual(data["estimated_um_per_pixel"], 0.0775)
        self.assertAlmostEqual(data["estimated_field_width_um"], 314.34)
        self.assertAlmostEqual(data["estimated_field_height_um"], 235.6)

    def test_photos(self):
        self.camera.capture_file.side_effect = lambda name: Path(name).write_bytes(b"camera output")

        def move(command, check):
            source, target = map(Path, command[-2:])
            if not target.exists():
                source.rename(target)

        with patch.object(recorder.subprocess, "run", side_effect=move):
            for name in ("sample.jpg", "sample.png"):
                recorder.capture(Path(name), None, (40, 0.5))
                self.assertEqual(Path(name).read_bytes(), b"camera output")
                self.check_scale(Path(name + ".json"))
            with self.assertRaises(FileExistsError):
                recorder.capture(Path("sample.jpg"), None, (4, 1))
            self.check_scale(Path("sample.jpg.json"))

    def test_time_lapse(self):
        run = self.root / "timelapse-test"
        run.mkdir()
        request = self.camera.captured_request.return_value.__enter__.return_value
        request.get_metadata.return_value = {"SensorTimestamp": 1000, "FrameWallClock": 1000}
        request.save.side_effect = lambda stream, name: Path(name).write_bytes(stream.encode())
        with (chdir(run), patch.object(recorder, "configured_drive", return_value=None),
              patch.object(recorder, "recording_folder", return_value=self.root),
              patch.object(recorder, "preview_directory", return_value=self.root),
              patch.object(recorder, "lock_time_lapse_controls"),
              patch.object(recorder, "monotonic", return_value=0)):
            recorder.record_time_lapse(2, 1, optics=(40, 0.5))
            self.check_scale(Path("optics.json"))
            self.assertEqual([p.read_bytes() for p in run.glob("*.jpg")], [b"main", b"main"])
            self.assertEqual(list(run.glob("*.json")), [run / "optics.json"])

    def test_unknown_optics_or_camera(self):
        self.assertIsNone(recorder.optics_metadata(self.camera, None)["estimated_um_per_pixel"])
        self.camera.camera_properties = {"Model": "other"}
        self.assertIsNone(recorder.optics_metadata(self.camera, (40, 0.5))["estimated_field_width_um"])
