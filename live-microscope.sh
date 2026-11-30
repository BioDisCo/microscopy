#!/bin/zsh
# Use the IMX477 full-field 2x2-binned sensor mode for alignment and focus.
set -o pipefail
if [[ $# == 1 && ( $1 == -h || $1 == --help ) ]]; then
    print 'Usage: live-microscope.sh [--stream] [SSH_HOST]'
    print 'Stream the microscope camera from pi-motic or the supplied SSH host.'
    print 'Press Q in the viewer to stop and release the camera.'
    print 'Use --stream to write the MJPEG stream to standard output.'
    exit 0
fi
stream=false
if [[ ${1:-} == --stream ]]; then
    stream=true
    shift
fi
if (( $# > 1 )) || [[ $# == 1 && ( -z $1 || $1 == -* || $1 == *[[:space:]]* ) ]]; then
    print -u2 'Expected one optional SSH host. Run ./live-microscope.sh --help for usage.'
    exit 2
fi
remote=(ssh -T -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 -- "${1:-pi-motic}"
    'exec rpicam-vid --signal --nopreview --timeout 0 --mode 2028:1520:12:P --width 2028 --height 1520 --framerate 12 --codec mjpeg --quality 80 --flush --output -')
if $stream; then
    exec "${remote[@]}" --keypress
fi
path+=(/opt/homebrew/opt/ffmpeg-full/bin /usr/local/opt/ffmpeg-full/bin)
if ! command -v ffplay >/dev/null; then
    print -u2 'Live view needs ffplay. Install it with: brew install ffmpeg-full'
    exit 1
fi
"${remote[@]}" |
    ffplay -hide_banner -loglevel warning -autoexit \
        -window_title "Motic microscope — live" -x 1014 -y 760 \
        -fflags nobuffer -flags low_delay -framedrop -threads 1 \
        -probesize 32 -analyzeduration 0 -f mjpeg -framerate 12 -i pipe:0
