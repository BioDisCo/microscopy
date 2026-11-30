#!/usr/bin/python3
"""Capture a microscope image or a timed video over SSH using Picamera2."""

import argparse
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new .jpg, .png or .mp4 file")
    parser.add_argument("--seconds", type=int, help="record video for this many seconds")
    args = parser.parse_args()
    suffix = args.output.suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".mp4"}:
        parser.error("choose a JPEG, PNG or MP4 output file")
    video = suffix == ".mp4"
    if video and (args.seconds is None or args.seconds < 1):
        parser.error("MP4 recording needs --seconds with a positive duration")
    if not video and args.seconds is not None:
        parser.error("--seconds applies to MP4 recordings")
    if args.output.exists():
        parser.error(f"output file already exists: {args.output}")

    from picamera2 import Picamera2
    from picamera2.encoders import H264Encoder
    from picamera2.outputs import PyavOutput

    with Picamera2() as camera, NamedTemporaryFile(dir=args.output.parent, suffix=suffix) as tmp:
        if video:
            config = camera.create_video_configuration(
                main={"size": (1920, 1080)}, controls={"FrameRate": 30}
            )
        else:
            config = camera.create_still_configuration(main={"size": camera.sensor_resolution})
        camera.configure(config)
        camera.start()
        sleep(2)  # Let exposure and white balance settle before capture.
        if video:
            output = PyavOutput(tmp.name)
            errors = []
            output.error_callback = errors.append
            camera.start_encoder(H264Encoder(), output)
            try:
                sleep(args.seconds)
            finally:
                camera.stop_encoder()
            if errors:
                raise RuntimeError("could not write microscope video") from errors[0]
        else:
            camera.capture_file(tmp.name)
        if Path(tmp.name).stat().st_size == 0:
            raise RuntimeError("the camera produced an empty file")
        args.output.hardlink_to(tmp.name)
    print(args.output)


if __name__ == "__main__":
    main()
