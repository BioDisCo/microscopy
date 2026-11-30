#!/bin/bash
# Start a timed series of JPEGs on the microscope Pi from the Mac.
set -eu

usage() {
    cat <<'HELP'
Usage: timelapse.sh [DURATION_MINUTES INTERVAL_SECONDS [SSH_HOST]]
       timelapse.sh -h | --help

Save numbered JPEGs in the configured Pi recording folder. Close the live viewer with Q first.
With no arguments, record for 3 days at one frame per minute on pi-motic.
At 3 MB per JPEG, this is about 13 GB for 4,320 frames.
The run continues when the Mac disconnects.

Examples:
  ./timelapse.sh
  ./timelapse.sh 120 30             # two hours, one frame every 30 seconds
  ./timelapse.sh 10 5 user@host     # ten minutes on another Pi
HELP
}

usage_error() {
    printf 'Error: %s\nTry ./timelapse.sh --help for examples.\n' "$1" >&2
    exit 2
}

if [[ $# == 1 && ( $1 == --help || $1 == -h ) ]]; then
    usage
    exit 0
elif [[ $# != 0 && $# != 2 && $# != 3 ]]; then
    usage_error "Supply both duration in minutes and interval in seconds, optionally followed by the SSH host."
fi

minutes=${1-4320}
interval=${2-60}
[[ $minutes =~ ^[1-9][0-9]{0,8}$ ]] || usage_error "Duration must be a positive whole number of minutes (up to 9 digits)."
[[ $interval =~ ^[1-9][0-9]{0,8}$ ]] || usage_error "Interval must be a positive whole number of seconds (up to 9 digits)."
duration=$((minutes * 60))
if (( interval >= duration )); then
    usage_error "Interval ($interval seconds) must be shorter than duration ($duration seconds)."
fi

host=${3-pi-motic}
[[ -n $host && $host != -* && $host != *[[:space:]]* ]] || usage_error "Supply an SSH host such as pi-motic or user@hostname."
folder=$(ssh -T -o BatchMode=yes -o ConnectTimeout=10 -- "$host" sh -s -- "$duration" "$interval" <<'REMOTE'
set -eu
command -v rpicam-still >/dev/null || { echo "Missing rpicam-still on the Pi." >&2; exit 1; }
folder=$(microscope-capture --new-time-lapse "$(($1 / $2))")
cd "$folder"
# Run independently of SSH. Keep the selected filesystem as the working directory.
nohup sh -s -- "$1" "$2" >capture.log 2>&1 <<'CAPTURE' &
set -eu
rpicam-still --nopreview --timeout "${1}000" --timelapse "${2}000" \
    --framestart 0 -o frame-%06d.jpg </dev/null &
camera=$!
trap 'kill "$camera" 2>/dev/null || true' 0
# JPEG ends with FF D9. Waiting for that marker also works on USB filesystems
# that cannot create the symbolic link used by rpicam-still --latest.
while kill -0 "$camera" 2>/dev/null; do
    if [ -s frame-000000.jpg ] && [ "$(tail -c 2 frame-000000.jpg | od -An -tx1 | tr -d '[:space:]')" = ffd9 ]; then
        break
    fi
    sleep 1
done
if [ -s frame-000000.jpg ]; then
    bytes=$(wc -c < frame-000000.jpg)
    frames=$(($1 / $2))
    awk -v bytes="$bytes" -v frames="$frames" 'BEGIN {
        printf "First JPEG: %.2f MB. About %.2f GB for %.0f frames at this size.\n", bytes/1e6, bytes*frames/1e9, frames
    }' >size-estimate.txt
    available=$(df -Pk . | awk 'END {print $4}')
    if ! awk -v bytes="$bytes" -v frames="$frames" -v kb="$available" 'BEGIN {exit !(bytes*(frames-1) <= kb*1024)}'; then
        kill "$camera" 2>/dev/null || true
        wait "$camera" || true
        echo "Stopped: the first JPEG projects more data than fits on this recording volume." >&2
        exit 1
    fi
fi
wait "$camera" || { rc=$?; echo "Capture failed (rpicam-still exit $rc)." >&2; exit 1; }
trap - 0
set -- frame-*.jpg
test -s "$1" || { echo "No frames saved." >&2; exit 1; }
echo "Finished with $# frames."
CAPTURE
worker=$!
# Surface immediate camera errors before disconnecting. Later errors go to the log.
sleep 2
if ! kill -0 "$worker" 2>/dev/null && ! wait "$worker"; then
    tail -n 15 capture.log >&2
    echo "Run failed. Full log on the Pi: $PWD/capture.log" >&2
    echo "If the camera is busy, press Q in the live viewer or wait for the active capture to finish." >&2
    exit 1
fi
echo "$folder"
REMOTE
) || {
    rc=$?
    if [[ $rc == 255 ]]; then
        printf 'SSH connection to %s failed. Check the connection with: ssh %q hostname\n' "$host" "$host" >&2
    fi
    exit "$rc"
}

printf 'Recording folder: %s\n' "$folder"
printf 'Requested a %s-minute run with one frame every %s seconds. The Mac can disconnect.\n' "$minutes" "$interval"
# Quote the path for the remote shell, then quote the whole command for the Mac.
printf -v quoted_folder '%q' "$folder"
printf 'After the first JPEG, check projected storage: ssh %q %q\n' "$host" "cat $quoted_folder/size-estimate.txt"
printf 'Check progress or camera errors: ssh %q %q\n' "$host" "tail -n 10 $quoted_folder/capture.log"
