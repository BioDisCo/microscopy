# BioDisCo microscope camera

Capture images and videos on a headless Raspberry Pi and view the microscope live on a Mac. Tested on a Raspberry Pi 4 running 64-bit Raspberry Pi OS Trixie with an IMX477 camera.

## Setup

For a replacement Pi or a failed card, follow the [headless recovery guide](recovery/README.md). It also covers SSH access for a new researcher and package updates through a Mac.

On the Mac, verify that `ssh pi-motic hostname` works with your SSH key. The examples use `pi-motic` as the SSH destination. Substitute your own hostname or SSH alias if needed.

The Pi uses the Raspberry Pi OS packages `python3-picamera2` and `rpicam-apps-core`. On the Pi, run `rpicam-hello --list-cameras` to check that the IMX477 is detected. To install the recorder, run the following from this checkout on the Mac:

```sh
ssh pi-motic 'sudo install -m 755 /dev/stdin /usr/local/bin/microscope-capture' < Camera_recorder.py
```

## Live view on the Mac

Double-click **Live microscope.command** in Finder. It streams the IMX477's full field over SSH using its 2028 × 1520 binned mode at a requested 12 frames per second. Press **Q** in the viewer to stop streaming and release the camera. The Mac needs `ffplay`, available through `brew install ffmpeg-full`.

To choose a different SSH destination, run `./"Live microscope.command" user@hostname` from Terminal.

## Capture on the Pi

Close the live viewer first so the recorder can use the camera. Run these commands on the Mac:

```sh
ssh pi-motic 'microscope-capture calibration.jpg'
ssh pi-motic 'microscope-capture sample.mp4 --seconds 10'
scp pi-motic:calibration.jpg pi-motic:sample.mp4 .
```

The recorder saves JPEG or PNG stills at the sensor's full resolution (4056 × 3040 on the IMX477) and H.264 video at 1920 × 1080 and a requested 30 frames per second. Use a new filename for each capture. For spatial calibration, focus a stage micrometer in the live view, then measure the known spacing in a saved full-resolution still. The on-screen preview scale changes when the window is resized.

The original desktop recorder was developed by Jessica Vipin, Kevin Awoufack and Elias Pinter in 2023. [Original recorder](https://github.com/BioDisCo/microscopy/blob/55459537d960d75c9607a95f5a62515ae24814ef/Camera_recorder.py)
