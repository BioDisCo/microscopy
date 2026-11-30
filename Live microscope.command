#!/bin/zsh
# Use the IMX477 full-field 2x2-binned sensor mode for alignment and focus.
set -o pipefail
path+=(/opt/homebrew/opt/ffmpeg-full/bin /usr/local/opt/ffmpeg-full/bin)
if ! command -v ffplay >/dev/null; then
    print -u2 'Live view needs ffplay. Install it with: brew install ffmpeg-full'
    exit 1
fi
ssh -T -o BatchMode=yes -o ServerAliveInterval=10 -o ServerAliveCountMax=3 -- "${1:-pi-motic}" \
    'exec rpicam-vid --nopreview --timeout 0 --mode 2028:1520:12:P --width 2028 --height 1520 --framerate 12 --codec mjpeg --quality 80 --flush --output -' |
    ffplay -hide_banner -loglevel warning -autoexit \
        -window_title "Motic microscope — live" -x 1014 -y 760 \
        -fflags nobuffer -flags low_delay -framedrop -threads 1 \
        -probesize 32 -analyzeduration 0 -f mjpeg -framerate 12 -i pipe:0
