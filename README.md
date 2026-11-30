# BioDisCo microscope camera

Capture images and videos on a headless Raspberry Pi and view the microscope live on a Mac. Tested on a Raspberry Pi 4 running 64-bit Raspberry Pi OS Trixie with an IMX477 camera.

## Setup

For a replacement Pi or a failed card, follow the [headless recovery guide](recovery/README.md). It also covers SSH access for a new researcher and package updates through a Mac.

On the Mac, verify that `ssh pi-motic hostname` works with your SSH key. The examples use `pi-motic` as the SSH destination. Substitute your own hostname or SSH alias if needed.

The Pi uses the Raspberry Pi OS packages `python3-picamera2` and `rpicam-apps-core`. On the Pi, run `rpicam-hello --list-cameras` to check that the IMX477 is detected. To install the recorder, run the following from this checkout on the Mac:

```sh
ssh pi-motic 'sudo install -m 755 /dev/stdin /usr/local/bin/microscope-capture' < Camera_recorder.py
```

## Recording storage

Photos, videos, and time-lapses all use one folder on the Pi. Internal storage defaults to `~/microscope-recordings/`. On a mounted USB drive they go in `microscope-recordings/` directly under its mount point. Each time-lapse gets its own dated subfolder. Live preview writes no recordings.

Use **Change storage** in the Mac recorder window, or run these commands from the Mac. Replace `/mnt/labdrive` with the drive's actual mount point on the Pi. The selection is saved on the Pi and applies to subsequent captures from both the GUI and the scripts.

```sh
ssh pi-motic microscope-capture --use-drive /mnt/labdrive
ssh pi-motic microscope-capture --show-folder
```

To switch back, run `ssh pi-motic microscope-capture --use-internal`. If the selected mount is missing, capture stops. The recorder checks estimated space before capture. The time-lapse estimate initially uses 3 MB per frame and is checked again after the first JPEG.

## Recorder window on the Mac

Run `./microscope.py` from Terminal. The script uses `uv` to load Qt for Python on the Mac. Install `uv` with `brew install uv` if needed. Install the Pi recorder using the command above.

Enter the Pi's SSH host and choose **Connect**. The preview shows the full camera field. Choose a capture mode below the image:

- **Photo** saves a full-resolution JPEG or PNG.
- **Video** records an MP4 for the selected number of seconds.
- **Time-lapse** starts `timelapse.sh` with the selected duration and interval, initially 72 hours and 60 seconds. The window shows the commands for checking storage and reading the log. You can close the window once the Pi accepts the run.

The window displays the Pi recording folder and the saved path. For photos and videos the preview resumes automatically. **Copy last to Mac…** exports the last capture for this host to an explicitly chosen Mac folder. For a time-lapse, wait until the run finishes. Earlier captures remain in the displayed Pi folder. Run `./microscope.py --help` for command-line options.

## Live view on the Mac

Run `./live-microscope.sh` on the Mac. It streams the IMX477's full field over SSH using its 2028 × 1520 binned mode at a requested 12 frames per second. Press **Q** in the viewer to stop streaming and release the camera. The Mac needs `ffplay`, available through `brew install ffmpeg-full`.

To choose a different SSH destination, run `./live-microscope.sh user@hostname`.

## Time-lapse on the Pi

Focus in the live viewer, then press **Q** to release the camera. Run `./timelapse.sh` on the Mac for 3 days at one frame per minute. To set the duration in minutes and interval in seconds, pass them in that order. This example records for two hours at one frame every 30 seconds.

```sh
./timelapse.sh 120 30
```

The launcher uses `rpicam-still` on the Pi. Each run gets a new folder of numbered JPEGs in the selected recording folder. The Mac can disconnect after launch. The launcher prints commands to check the capture log and storage estimate. Wait for `Finished with … frames.` in the log before exporting. To use another SSH destination, supply it as the third argument.

Both scripts accept `-h` or `--help`. The time-lapse script reports immediate capture failures in Terminal. If a capture stops later, check the printed log command for the camera's error message.

The default run produces about 4,320 full-resolution JPEGs (4056 × 3040). At 3 MB per JPEG the sequence takes about 13 GB. Compression depends on the scene. After the first frame, the Pi writes its measured size and the projected total to `size-estimate.txt`. The launcher prints the command to read it.

To make a movie, run this inside the copied folder on the Mac with FFmpeg installed. It plays 10 captured frames per second.

```sh
ffmpeg -framerate 10 -i 'frame-%06d.jpg' -vf scale=1920:-2 -c:v libx264 -pix_fmt yuv420p timelapse.mp4
```

## Capture on the Pi

Close the live viewer first so the recorder can use the camera. Run these commands on the Mac:

```sh
ssh pi-motic 'microscope-capture calibration.jpg'
ssh pi-motic 'microscope-capture sample.mp4 --seconds 10'
```

The recorder saves JPEG or PNG stills at the sensor's full resolution (4056 × 3040 on the IMX477) and H.264 video at 1920 × 1080 and a requested 30 frames per second. Use a new filename for each capture. For spatial calibration, focus a stage micrometer in the live view, then measure the known spacing in a saved full-resolution still. The on-screen preview scale changes when the window is resized.

The original desktop recorder was developed by Jessica Vipin, Kevin Awoufack and Elias Pinter in 2023. [Original recorder](https://github.com/BioDisCo/microscopy/blob/55459537d960d75c9607a95f5a62515ae24814ef/Camera_recorder.py)
