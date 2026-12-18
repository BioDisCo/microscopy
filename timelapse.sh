#!/bin/bash
# Start a timed series of JPEGs on the microscope Pi from the Mac.
set -eu

usage() {
    cat <<'HELP'
Usage: timelapse.sh [--optics OBJECTIVE ADAPTER] [DURATION_MINUTES INTERVAL_SECONDS [SSH_HOST]]
       timelapse.sh -h | --help

Save numbered JPEGs in the configured Pi recording folder. Close the standalone focus viewer with Q before starting.
With no arguments, record for 7 days at one frame per minute on pi-motic.
At 3 MB per JPEG, this is about 30 GB for 10,080 frames.
The run continues when the Mac disconnects.
Supply both magnifications to include the estimated field size in optics.json.

Examples:
  ./timelapse.sh
  ./timelapse.sh --optics 40 0.5 120 30
  ./timelapse.sh 120 30             # two hours, one frame every 30 seconds
  ./timelapse.sh 10 5 user@host     # ten minutes on another Pi
HELP
}

usage_error() {
    printf 'Error: %s\nTry ./timelapse.sh --help for examples.\n' "$1" >&2
    exit 2
}

objective=
if [[ ${1:-} == --optics ]]; then
    for value in "${2:-}" "${3:-}"; do
        [[ $value =~ ^[0-9]+([.][0-9]+)?$ && $value =~ [1-9] ]] || usage_error "Supply positive objective and adapter magnifications, e.g. --optics 40 0.5."
    done
    objective=$2
    adapter=$3
    shift 3
fi

# The desktop recorder passes the settings confirmed by the displayed live frame.
meter_settings=
if [[ ${1:-} == --meter-settings ]]; then
    [[ ${2:-} =~ ^[0-9]+,[0-9]+,[0-9.eE+-]+,[0-9.eE+-]+,[0-9.eE+-]+$ ]] || usage_error "Invalid live meter settings."
    meter_settings=$2
    shift 2
fi

if [[ $# == 1 && ( $1 == --help || $1 == -h ) ]]; then
    usage
    exit 0
elif [[ $# != 0 && $# != 2 && $# != 3 ]]; then
    usage_error "Supply both duration in minutes and interval in seconds, optionally followed by the SSH host."
fi

minutes=${1-10080}
interval=${2-60}
[[ $minutes =~ ^[1-9][0-9]{0,8}$ ]] || usage_error "Duration must be a positive whole number of minutes (up to 9 digits)."
[[ $interval =~ ^[1-9][0-9]{0,8}$ ]] || usage_error "Interval must be a positive whole number of seconds (up to 9 digits)."
duration=$((minutes * 60))
if (( interval >= duration )); then
    usage_error "Interval ($interval seconds) must be shorter than duration ($duration seconds)."
fi

host=${3-pi-motic}
[[ -n $host && $host != -* && $host != *[[:space:]]* ]] || usage_error "Supply an SSH host such as pi-motic or user@hostname."
set -- "$duration" "$interval"
if [[ -n $objective ]]; then set -- "$@" --optics "$objective" "$adapter"; fi
if [[ -n $meter_settings ]]; then set -- "$@" --meter-settings "$meter_settings"; fi
folder=$(ssh -T -o BatchMode=yes -o ConnectTimeout=10 -- "$host" sh -s -- "$@" <<'REMOTE'
set -eu
folder=$(microscope-capture --new-time-lapse "$((($1 + $2 - 1) / $2))")
cd "$folder"
duration=$1 interval=$2
shift 2
nohup microscope-capture "$@" --record-time-lapse "$duration" "$interval" </dev/null >capture.log 2>&1 &
worker=$!
# Confirm an actual saved frame before telling the user they can disconnect.
while ! grep -Fxq 'Recording started.' capture.log; do
    if ! kill -0 "$worker" 2>/dev/null; then
        tail -n 15 capture.log >&2
        echo "Time-lapse failed to start. Log: $folder/capture.log" >&2
        exit 1
    fi
    sleep 0.25
done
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
printf 'Watch from any new laptop session: ./live-microscope.sh --watch %q\n' "$host"
printf 'After the first JPEG, check projected storage: ssh %q %q\n' "$host" "cat $quoted_folder/size-estimate.txt"
printf 'Check progress or camera errors: ssh %q %q\n' "$host" "tail -n 10 $quoted_folder/capture.log"
