#!/bin/zsh
# Use the IMX477 full-field 2x2-binned sensor mode for alignment and focus.
set -o pipefail
if [[ $# == 1 && ( $1 == -h || $1 == --help ) ]]; then
    print 'Usage: live-microscope.sh [--watch] [--mask PNG ... | --stream] [SSH_HOST]'
    print 'Stream the microscope camera from pi-motic or the supplied SSH host.'
    print 'Press Q in the viewer to stop and release the camera.'
    print 'Use --watch to attach read-only to a running time-lapse. Q only closes the viewer.'
    print 'The viewer loads PNG layers from the active run’s masks folder by default.'
    print 'Use --stream to write the MJPEG stream to standard output.'
    print 'Use --mask FILE for a local PNG reference layer. Repeat for multiple masks.'
    exit 0
fi
stream=false
watch_only=false
meter=false
mask_args=()
while [[ ${1:-} == --stream || ${1:-} == --watch || ${1:-} == --mask || ${1:-} == --meter ]]; do
    case "$1" in
        --stream) stream=true ;;
        --meter) meter=true ;;
        --watch) watch_only=true ;;
        --mask)
            if [[ $# -lt 2 || ! -f $2 || ! -r $2 ]]; then
                print -u2 'Expected a readable local PNG file after --mask.'
                exit 2
            fi
            mask_args+=(--mask "$2")
            shift ;;
    esac
    shift
done
if $stream && (( ${#mask_args} )); then
    print -u2 '--mask requires the viewer. Remove --stream to display mask layers.'
    exit 2
fi
if (( $# > 1 )) || [[ $# == 1 && ( -z $1 || $1 == -* || $1 == *[[:space:]]* ) ]]; then
    print -u2 'Expected one optional SSH host. Run ./live-microscope.sh --help for usage.'
    exit 2
fi
watch_cmd='microscope-capture --watch'
focus_cmd='exec rpicam-vid --signal --nopreview --timeout 0 --mode 2028:1520:12:P --width 2028 --height 1520 --framerate 12 --codec mjpeg --quality 80 --flush --output -'
if $stream; then
    watch_cmd+=' --keypress'
    focus_cmd+=' --keypress'
fi
if $meter; then
    if ! $stream || $watch_only; then
        print -u2 '--meter requires the interactive recorder stream.'
        exit 2
    fi
    focus_cmd='exec microscope-capture --meter-preview'
fi
if $watch_only; then
    command_on_pi="exec $watch_cmd"
else
    # Only open a focus session if the recorder explicitly reports no active run.
    command_on_pi="$watch_cmd; rc=\$?; if [ \"\$rc\" -eq 3 ]; then $focus_cmd; else exit \"\$rc\"; fi"
fi
host=${1:-pi-motic}
ssh_options=(-o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=10 -o ServerAliveCountMax=3)
remote=(ssh -T "${ssh_options[@]}" -- "$host")
if $stream; then
    exec "${remote[@]}" "$command_on_pi"
fi
if $watch_only && (( ${#mask_args} == 0 )); then
    # Identify the writer, including recordings started before the viewer was installed.
    # Pin downloads to its PID so directories from earlier experiments are never selected.
    mask_pid=$("${remote[@]}" sh -s <<'REMOTE'
lock=/dev/shm/microscope-$(id -u)/run.lock
pid=$(lslocks -rn -o PID,PATH,MODE | awk -v lock="$lock" '$2 == lock && $3 == "WRITE" { print $1; exit }')
[ -n "$pid" ] || exit 0
for file in /proc/"$pid"/cwd/masks/*.png; do
    if [ -f "$file" ]; then echo "$pid"; break; fi
done
REMOTE
    ) || exit $?
    if [[ -n $mask_pid ]]; then
        [[ $mask_pid == <-> ]] || { print -u2 'Unexpected recorder PID from Pi.'; exit 1; }
        mask_dir=$(mktemp -d "${TMPDIR:-/tmp}/microscope-masks.XXXXXXXX") || exit 1
        trap 'rm -rf -- "$mask_dir"' EXIT
        if scp -q "${ssh_options[@]}" -- "$host:/proc/$mask_pid/cwd/masks/*.png" "$mask_dir/"; then
            for file in "$mask_dir"/*.png(N); do mask_args+=(--mask "$file"); done
        else
            print -u2 'Could not load experiment masks. Opening the live image without layers.'
        fi
        command_on_pi="if [ -d /proc/$mask_pid/cwd ]; then $command_on_pi; else echo 'Experiment ended. Reopen the viewer.' >&2; exit 3; fi"
    fi
fi
"${remote[@]}" "$command_on_pi" | uv run --script "${0:A:h}/client/live-window.py" "${mask_args[@]}"
