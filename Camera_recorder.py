#!/usr/bin/python3
"""Save a microscope still or timed video on the Raspberry Pi."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
from shutil import disk_usage
import subprocess
from tempfile import NamedTemporaryFile, mkdtemp
from threading import Event
from time import sleep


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
    parser.add_argument("--seconds", type=int, help="record video for this many seconds")
    args = parser.parse_args()
    if args.seconds is not None and not args.output:
        parser.error("--seconds applies only to MP4 recordings")
    try:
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
