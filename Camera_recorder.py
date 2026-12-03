#!/usr/bin/python3
"""Save a microscope still or timed video on the Raspberry Pi."""

import argparse
import csv
import fcntl
import io
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import select
import sys
import time
from shutil import disk_usage
import subprocess
from tempfile import NamedTemporaryFile, mkdtemp
from threading import Event
from time import monotonic, sleep


RECORDINGS = "microscope-recordings"


def config_file():
    return Path.home() / ".config" / "microscope" / "storage.json"


def configured_drive():
    try:
        config = json.loads(config_file().read_text())
    except FileNotFoundError:
        return None
    if not isinstance(config, dict) or not isinstance(config.get("drive"), str):
        raise ValueError(f"invalid storage configuration: {config_file()}")
    drive = Path(config["drive"])
    if not drive.is_absolute() or drive == Path("/"):
        raise ValueError(f"invalid drive mount point: {drive}")
    return drive


def recording_folder(drive):
    return (drive or Path.home()) / RECORDINGS


def enter_recordings(drive):
    # Anchor all writes to the selected filesystem, even if its mount path changes.
    base = drive or Path.home()
    if drive and not drive.is_mount():
        raise ValueError(f"drive is not mounted at {drive}")
    os.chdir(base)
    if drive and (drive == Path("/") or not drive.is_mount() or not Path(".").samefile(drive)):
        raise ValueError(f"drive is not mounted at {drive}")
    if Path(RECORDINGS).is_symlink():
        raise ValueError(f"recording folder may not be a symlink: {base / RECORDINGS}")
    folder = Path.cwd() / RECORDINGS
    if any((p / ".git").exists() for p in (folder, *folder.parents)):
        raise ValueError("the recording folder is inside a source checkout")
    Path(RECORDINGS).mkdir(exist_ok=True)
    os.chdir(RECORDINGS)
    return recording_folder(drive)


def configure_storage(drive):
    if drive is not None:
        if not drive.is_absolute() or drive.is_symlink() or drive != drive.resolve():
            raise ValueError("supply the absolute mount point of the drive")
    enter_recordings(drive)
    config = config_file()
    if drive is None:
        config.unlink(missing_ok=True)
    else:
        config.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", dir=config.parent, delete=False) as tmp:
            try:
                json.dump({"drive": str(drive)}, tmp)
                tmp.flush()
                os.replace(tmp.name, config)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    print(recording_folder(drive))


def check_space(required):
    free = disk_usage(".").free
    if free < required:
        raise ValueError(f"estimated capture needs {required / 1e9:.2f} GB; "
                         f"only {free / 1e9:.2f} GB free in {Path.cwd()}")


def preview_directory():
    # tmpfs survives SSH logout and does not write preview frames to either drive.
    path = Path("/dev/shm") / f"microscope-{os.getuid()}"
    path.mkdir(mode=0o700, exist_ok=True)
    stat = path.lstat()
    if path.is_symlink() or stat.st_uid != os.getuid() or stat.st_mode & 0o077:
        raise RuntimeError(f"unsafe preview directory: {path}")
    return path


class PreviewOutput(io.BufferedIOBase):
    def __init__(self, directory):
        super().__init__()
        self.pending = directory / "next.jpg"
        self.latest = directory / "live.jpg"

    def write(self, frame):
        # Viewers read only complete frames. A slow or absent viewer never blocks the encoder.
        try:
            self.pending.write_bytes(frame)
            self.pending.replace(self.latest)
        except OSError:
            pass  # A preview failure must not interrupt acquisition on the recording drive.
        return len(frame)


def watch_time_lapse(keypress=False):
    directory = preview_directory()
    latest = directory / "live.jpg"
    with (directory / "run.lock").open("a") as lock:
        previous = None
        received = False
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                pass  # Only the acquisition process holds an exclusive lock.
            else:
                if not received:
                    print("No active time-lapse to watch.", file=sys.stderr)
                    return 3
                return 0
            if not received:
                print("Watching active time-lapse", file=sys.stderr, flush=True)
                received = True
            try:
                with latest.open("rb") as frame:
                    stamp = os.fstat(frame.fileno()).st_mtime_ns
                    if stamp != previous:
                        sys.stdout.buffer.write(frame.read())
                        sys.stdout.buffer.flush()
                        previous = stamp
            except FileNotFoundError:
                pass  # The first preview frame is still being prepared.
            except BrokenPipeError:
                return 0
            if keypress:
                if select.select([sys.stdin], [], [], 0.1)[0]:
                    if sys.stdin.buffer.readline().strip().lower() in (b"", b"x"):
                        return 0
            else:
                sleep(0.1)


def record_time_lapse(duration, interval):
    from picamera2 import Picamera2
    from picamera2.encoders import JpegEncoder
    from picamera2.outputs import FileOutput

    run = Path.cwd()
    if run.parent != recording_folder(configured_drive()) or not run.name.startswith("timelapse-"):
        raise ValueError("start the run with timelapse.sh in the configured recording folder")
    if any(run.glob("frame-*.jpg")):
        raise ValueError("time-lapse directory already contains frames")

    directory = preview_directory()
    preview = PreviewOutput(directory)
    with (directory / "run.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("another time-lapse is already running") from error
        preview.latest.unlink(missing_ok=True)
        try:
            with Picamera2() as camera:
                config = camera.create_still_configuration(
                    main={"size": camera.sensor_resolution, "format": "BGR888"},
                    lores={"size": (2028, 1520), "format": "YUV420"},
                    controls={"FrameRate": 6}, buffer_count=3,
                )
                camera.configure(config)
                camera.options["quality"] = 93
                camera.start_encoder(JpegEncoder(num_threads=2, q=80), FileOutput(preview), name="lores")
                camera.start()
                sleep(2)
                start = monotonic()
                count = 0
                expected = (duration + interval - 1) // interval
                with Path("frames.csv").open("x", newline="") as manifest:
                    rows = csv.writer(manifest)
                    rows.writerow(["filename", "capture_utc", "elapsed_ms", "exposure_us", "analogue_gain", "digital_gain"])
                    for offset in range(0, duration, interval):
                        delay = start + offset - monotonic()
                        if delay <= -interval:
                            continue  # A storage stall must not cause a burst of catch-up frames.
                        sleep(max(0, delay))
                        with camera.captured_request() as request:
                            metadata = request.get_metadata()
                            sensor = metadata["SensorTimestamp"]
                            wall = metadata.get("FrameWallClock")
                            if wall is None:
                                wall = time.time_ns() - time.clock_gettime_ns(time.CLOCK_BOOTTIME) + sensor
                            request.save("main", ".pending.jpg")
                        filename = Path(f"frame-{count:06d}.jpg")
                        Path(".pending.jpg").replace(filename)
                        if count == 0:
                            first_sensor = sensor
                        utc = datetime.fromtimestamp(wall / 1e9, timezone.utc).isoformat(timespec="milliseconds")
                        rows.writerow([filename.name, utc.replace("+00:00", "Z"), round((sensor-first_sensor)/1e6),
                                       metadata.get("ExposureTime"), metadata.get("AnalogueGain"), metadata.get("DigitalGain")])
                        manifest.flush()
                        count += 1
                        if count == 1:
                            size = filename.stat().st_size
                            check_space(size * (expected - 1))
                            Path("size-estimate.txt").write_text(
                                f"First JPEG: {size / 1e6:.2f} MB. About {size * expected / 1e9:.2f} GB "
                                f"for {expected} frames at this size.\n")
                            print("Recording started.", flush=True)
                sleep(max(0, start + duration - monotonic()))
            print(f"Finished with {count} frames.", flush=True)
        finally:
            preview.latest.unlink(missing_ok=True)
            preview.pending.unlink(missing_ok=True)
            Path(".pending.jpg").unlink(missing_ok=True)


def record_video(camera, filename, seconds):
    import av
    from picamera2.encoders import H264Encoder
    from picamera2.outputs import PyavOutput

    output = PyavOutput(filename)
    failed = Event()
    errors = []

    def report_error(error):
        errors.append(error)
        failed.set()

    output.error_callback = report_error
    camera.start_encoder(H264Encoder(), output)
    try:
        failed.wait(seconds)
    finally:
        camera.stop_encoder()
    if errors:
        raise RuntimeError(f"video write failed: {errors[0]}") from errors[0]

    # PyavOutput can suppress errors when closing the MP4 container.
    with av.open(filename) as recording:
        if not recording.streams.video or next(recording.decode(video=0), None) is None:
            raise RuntimeError("the saved MP4 contains no readable video frame")


def capture(destination, seconds):
    from picamera2 import Picamera2

    if not Picamera2.global_camera_info():
        raise RuntimeError("no camera detected; check the Pi with rpicam-hello --list-cameras")
    suffix = destination.suffix.lower()
    with NamedTemporaryFile(dir=destination.parent, suffix=suffix, delete=False) as tmp:
        temporary = destination.parent / Path(tmp.name).name
    try:
        with Picamera2() as camera:
            if seconds is None:
                config = camera.create_still_configuration(main={"size": camera.sensor_resolution})
            else:
                config = camera.create_video_configuration(
                    main={"size": (1920, 1080)}, controls={"FrameRate": 30}
                )
            camera.configure(config)
            camera.start()
            sleep(2)  # Let exposure and white balance settle before capture.
            if seconds is None:
                camera.capture_file(str(temporary))
            else:
                record_video(camera, str(temporary), seconds)
        if temporary.stat().st_size == 0:
            raise RuntimeError("the camera produced an empty file")
        # GNU mv uses a same-filesystem, no-clobber rename, including on exFAT.
        subprocess.run(["mv", "-nT", "--", str(temporary), str(destination)], check=True)
        if temporary.exists():
            raise FileExistsError(f"output file already exists: {destination}")
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples on the Pi:
  microscope-capture calibration.jpg
  microscope-capture sample.mp4 --seconds 10

  microscope-capture --use-drive /mnt/labdrive
  microscope-capture --use-internal
  microscope-capture --show-folder

All captures use the selected Pi storage. Press Q in the live viewer before capture.""",
    )
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("output", nargs="?", help="new .jpg, .png or .mp4 filename")
    actions.add_argument("--use-drive", type=Path, metavar="MOUNT", help="select a mounted drive for all captures")
    actions.add_argument("--use-internal", action="store_true", help="select the Pi account's dedicated recording folder")
    actions.add_argument("--show-folder", action="store_true", help="print the configured Pi recording folder")
    actions.add_argument("--new-time-lapse", type=int, metavar="FRAMES", help="prepare a run directory for timelapse.sh")
    actions.add_argument("--watch", action="store_true", help="read the current time-lapse preview over stdout")
    actions.add_argument("--record-time-lapse", type=int, nargs=2, metavar=("SECONDS", "INTERVAL"),
                         help=argparse.SUPPRESS)
    parser.add_argument("--keypress", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--seconds", type=int, help="record video for this many seconds")
    args = parser.parse_args()
    if args.seconds is not None and not args.output:
        parser.error("--seconds applies only to MP4 recordings")
    try:
        if args.watch:
            sys.exit(watch_time_lapse(args.keypress))
        if args.record_time_lapse:
            duration, interval = args.record_time_lapse
            if not 0 < interval < duration:
                parser.error("interval must be positive and shorter than duration")
            record_time_lapse(duration, interval)
            return
        if args.use_drive is not None or args.use_internal:
            configure_storage(args.use_drive)
            return
        drive = configured_drive()
        if args.show_folder:
            print(recording_folder(drive))
            return
        if args.new_time_lapse is not None:
            if args.new_time_lapse < 1:
                parser.error("time-lapse needs at least one frame")
            root = enter_recordings(drive)
            check_space(args.new_time_lapse * 3_000_000)
            run = mkdtemp(prefix=datetime.now().strftime("timelapse-%Y%m%d-%H%M%S-"), dir=".")
            print(root / Path(run).name)
            return
        name = Path(args.output)
        if args.output != name.name or name.suffix.lower() not in {".jpg", ".jpeg", ".png", ".mp4"}:
            parser.error("supply just a JPEG, PNG or MP4 filename in the configured recording folder")
        video = name.suffix.lower() == ".mp4"
        if video and (args.seconds is None or args.seconds < 1):
            parser.error("MP4 recording needs --seconds with a positive duration")
        if not video and args.seconds is not None:
            parser.error("--seconds applies only to MP4 recordings")
        root = enter_recordings(drive)
        if name.exists() or name.is_symlink():
            parser.error(f"output file already exists: {root / name}")
        if video:
            check_space(args.seconds * 1_500_000)
        else:
            check_space(40_000_000 if name.suffix.lower() == ".png" else 3_000_000)
        capture(name, args.seconds)
    except ImportError as error:
        parser.exit(1, f"Missing camera dependency: {error}. Run on the Pi with its system Python.\n")
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Microscope recorder: {error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Capture interrupted.\n")
    print(root / name)


if __name__ == "__main__":
    main()
