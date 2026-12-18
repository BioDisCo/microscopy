# BioDisCo microscope camera

Capture images and videos on a headless Raspberry Pi and view the microscope live on a Mac. Tested on a Raspberry Pi 4 running 64-bit Raspberry Pi OS Trixie with an IMX477 camera.

## What runs where

The desktop client is tested on macOS. Its GUI uses Qt, and its launchers use SSH, Bash and Zsh. Linux and Windows clients have not been verified.

| Where it runs | Command | Purpose |
| --- | --- | --- |
| Mac | `./microscope.py` | Open the recorder GUI to control the Pi over SSH. |
| Mac | `./live-microscope.sh` | Open the focusing view, or attach to a running time-lapse. Use `--watch` to watch only. |
| Mac | `./timelapse.sh` | Start a detached recording on the Pi. The Mac can leave once the first frame is confirmed. |
| Pi | `microscope-capture` | Access the camera, save captures, and serve live frames. From the Mac, use `ssh pi-motic microscope-capture --help`. |

The three Mac commands above each accept `--help`. Their implementation is split as follows:

- `client/recorder.py` and `client/preview.py` are imported libraries for the recorder window and shared preview widgets.
- `client/live-window.py` is a helper program. The live launcher starts it on the Mac and sends JPEG frames to its standard input.
- `pi/microscope-capture` is the standalone Python program installed on the Pi. The original source paths `Camera_recorder.py` and `live-window.py` remain as compatibility links.
- `recovery/make-user-data.py` is a standalone provisioning script. Run it on the computer preparing a replacement SD card. The Pi consumes its generated configuration at first boot.

## Setup

For a replacement Pi or a failed card, follow the [headless recovery guide](recovery/README.md). It also covers SSH access for a new researcher and package updates through a Mac.

On the Mac, verify that `ssh pi-motic hostname` works with your SSH key. The examples use `pi-motic` as the SSH destination. Substitute your own hostname or SSH alias if needed.

The Pi uses the Raspberry Pi OS packages `python3-picamera2` and `rpicam-apps-core`. On the Pi, run `rpicam-hello --list-cameras` to check that the IMX477 is detected. To install the recorder, run the following from this checkout on the Mac:

```sh
ssh pi-motic 'sudo install -m 755 /dev/stdin /usr/local/bin/microscope-capture' < pi/microscope-capture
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
- **Time-lapse** starts `timelapse.sh` with the selected duration and interval, initially 168 hours and 60 seconds. The window shows the commands for checking storage and reading the log. You can close the window once the Pi accepts the run.

In **Time-lapse** mode the live view meters the current field. The exposure slider adjusts the shutter in one-third stops, from −2 to +2 EV around that reference. The readout shows the applied offset, exposure time and analogue gain. A limit indicator appears if the shutter reaches its range. Choose **Meter again** to measure a new reference. **Start time-lapse** uses the settings from the confirmed preview frame, including its white balance.

The window displays the Pi recording folder and the saved path. For photos and videos the preview resumes automatically. **Copy last to Mac…** exports the last capture for this host to an explicitly chosen Mac folder. For a time-lapse, wait until the run finishes. Earlier captures remain in the displayed Pi folder. Run `./microscope.py --help` for command-line options.

## Image scale and metadata

Update the Pi recorder using the [setup command](#setup) before using the updated Mac client. Check **Objective** and **Camera adapter** in the recorder window before taking a photo or starting a time-lapse. The values come from the dropdowns and are saved when you click the capture button. Keep the optics fixed for a time-lapse. Changing the live view later leaves the recorded values unchanged.

Each photo has a separate JSON file, for example `sample.jpg.json`. A time-lapse has one `optics.json` for all frames in its folder. **Copy last to Mac…** includes the JSON file. The scale bar, zoom and mask layers appear only in the live view. They never cover pixels in the saved images.

The JSON records the image dimensions in pixels and the selected magnifications. For the IMX477, the recorder divides the nominal sensor pixel pitch of 1.55 µm by both magnifications to estimate the specimen length per pixel. With a 40× objective and 0.5× adapter, `estimated_um_per_pixel` is 0.0775. For a 4056 × 3040 image, `estimated_field_width_um` is 314.34 and `estimated_field_height_um` is 235.6. Verify these estimates with a stage micrometer before using them for measurements.

For command-line captures, supply the objective and adapter explicitly. Without `--optics`, the magnifications and estimates are `null`. Estimates are also `null` for an unrecognized camera model.

```sh
./timelapse.sh --optics 40 0.5 120 30
ssh pi-motic 'microscope-capture sample.jpg --optics 40 0.5'
```

## Live view on the Mac

Run `./live-microscope.sh` on the Mac. It streams the IMX477's full field over SSH using its 2028 × 1520 binned mode at a requested 12 frames per second. Press **Q** in the viewer to stop streaming and release the camera. The Mac viewer uses `uv` and Qt, like the recorder window. Scroll over a feature to zoom, then drag to pan. The **View** menu lists zoom in/out (**+**/**−**), reset to fit (**0**), and full screen (**F**). Double-click also resets zoom. The bottom-left corner shows the current display zoom relative to the fitted image (1×). These controls affect only the Mac display. Set **Objective** and **Camera adapter** below the image to match the physical optics. The scale bar follows preview zoom and is marked ≈ because it uses the nominal 1.55 µm IMX477 pixel pitch and optical magnifications. Verify the scale with a stage micrometer for measurements.

To choose a different SSH destination, run `./live-microscope.sh user@hostname`.

Run `./live-microscope.sh --watch` to open the live image with the PNG layers saved in the active experiment’s `masks/` folder on the Pi. Each layer has its own color and visibility checkbox. Use **Layers → Add masks…** to add local outlines and **Remove** to take the selected layer out of the viewer. To start with specific local files instead:

```sh
./live-microscope.sh --watch --mask frame-000014-outline.png --mask later-outline.png
```

Export each mask as an uncropped PNG of the same field and orientation as the camera. Use a transparent background with an opaque line, or a binary mask with the region white (1 or 255) and background black (0). The viewer outlines binary regions. Layers follow display zoom and pan and stay fixed in camera coordinates across frames. Moving the stage or changing optics changes the alignment. The Pi saves the original camera images.

## Checking a running experiment

Once `timelapse.sh` prints the recording folder, you can disconnect the Mac, close its lid, or leave the lab. Keep the Pi and the recording drive powered. When you return to its network, run:

```sh
./live-microscope.sh --watch
```

In the upper-left corner, **REC** and **Every** show that the Pi recorder holds the camera lock and has recently saved a frame at the indicated capture interval. **Last save** shows the timestamp of the most recently confirmed JPEG in the viewer’s local time and its age. **Running** is time since the experiment began. **Left** estimates time until the scheduled stop, including a scheduled continuation when configured. The Pi supplies these values with the preview. The viewer reports an overdue save or stale feed if confirmation stops. Reopen the watch view at a handoff if the first stream closes.

This shows a continuous 2028 × 1520 color preview (requested 6 frames/s) from the same camera session that saves the full-resolution JPEGs. Press **Q** to leave and repeat the command whenever you return. Watch mode exits if there is no active experiment. The GUI's **Connect** button also attaches to an active run. The window title shows the received preview dimensions. The recorder selects the preview size when a run starts. During a run the Pi keeps only the latest preview in shared memory. The laptop can drop frames or disconnect without blocking or stopping acquisition.

## Time-lapse on the Pi

Focus in the live viewer, then press **Q** to release the camera. Run `./timelapse.sh` on the Mac for 7 days at one frame per minute. To set the duration in minutes and interval in seconds, pass them in that order. This example records for two hours at one frame every 30 seconds.

```sh
./timelapse.sh 120 30
```

The launcher starts the Picamera2 recorder as a detached process on the Pi. Each run gets a new folder of numbered JPEGs in the selected recording folder. The Mac can disconnect after launch. The launcher prints commands to check the capture log and storage estimate. Wait for `Finished with … frames.` in the log before exporting. To use another SSH destination, supply it as the third argument.

Both scripts accept `-h` or `--help`. The time-lapse script reports immediate capture failures in Terminal. If a capture stops later, check the printed log command for the camera's error message.

The default run produces about 10,080 full-resolution JPEGs (4056 × 3040). At 3 MB per JPEG the sequence takes about 30 GB. Compression depends on the scene. After the first frame, the Pi writes its measured size and the projected total to `size-estimate.txt`. The launcher prints the command to read it.

Set the lamp and microscope diaphragm before starting and keep them fixed when comparing brightness across frames. The desktop recorder uses the exposure and white balance selected in its live view. A command-line time-lapse uses automatic exposure and white balance during warm-up. It then fixes the exposure time, analogue gain, and red and blue white-balance gains for the run. The recorder checks the applied settings before saving the first JPEG and writes them to `capture.log`. Digital gain is reported by the camera for each frame.

Each new run includes `frames.csv` with one row per saved JPEG. `capture_utc` is the exposure timestamp from the Pi clock in ISO 8601 UTC to milliseconds. `elapsed_ms` is the difference between that frame’s sensor timestamp and the first frame’s sensor timestamp, rounded to the nearest millisecond. Use these measured intervals for analysis. The requested interval controls scheduling, and clock drift matters over long runs. The other columns give exposure time in microseconds, analogue gain, digital gain, and the red and blue white-balance gains reported for each saved frame. `colour_temperature_k` is the camera-reported colour temperature in kelvin when available.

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
