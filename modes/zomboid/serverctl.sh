#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
socket="pz-server-client-$(printf '%s' "$PWD" | cksum | cut -d ' ' -f 1)"
session=pz-server
target="=$session"
stop_timeout=${PZ_STOP_TIMEOUT:-120}

tm() { tmux -L "$socket" -f /dev/null "$@"; }
running() { tm has-session -t "$target" 2>/dev/null; }
fail() { printf '%s\n' "$*" >&2; exit 1; }

# Detect Java already launched directly from this server directory.
unmanaged() {
    local proc name
    for proc in /proc/[0-9]*; do
        if { read -r name < "$proc/comm"; } 2>/dev/null &&
            [[ $name == java && $(readlink "$proc/cwd" 2>/dev/null) == "$PWD" ]]; then
            return 0
        fi
    done
    return 1
}

start() {
    if running; then
        echo 'already running'
        return
    fi
    if unmanaged; then fail 'Java is already running outside the managed tmux session'; fi
    [[ -r start.sh ]] || fail 'start.sh is missing or unreadable'
    # Multiple command arguments tell tmux to execute directly, without a login shell.
    local -a args=()
    if [[ -n ${PZ_PROFILE:-} ]]; then
        [[ $PZ_PROFILE =~ ^[[:alnum:]_.\ -]+$ && $PZ_PROFILE != .* ]] || fail 'Invalid profile'
        [[ -f "${PZ_DATA:-$HOME/Zomboid}/Server/$PZ_PROFILE.ini" ]] || fail 'Profile not found'
        args+=(-servername "$PZ_PROFILE")
    fi
    if [[ -n ${PZ_DATA:-} ]]; then args+=("-cachedir=$PZ_DATA"); fi
    if command -v termux-wake-lock >/dev/null; then
        termux-wake-lock || fail 'Could not acquire the Termux wake lock'
    fi
    tm new-session -d -s "$session" -c "$PWD" "$(command -v bash)" ./start.sh "${args[@]}" 9>&-
    echo 'launch requested'
}

send() {
    # Give tmux command text as data. A trailing semicolon in a command
    # argument would otherwise be parsed as a tmux command separator.
    printf '%s' "$1" | tm load-buffer -b pz-command -
    tm paste-buffer -d -b pz-command -t "$target:" \; send-keys -t "$target:" Enter
}

stop() {
    if ! running; then
        if unmanaged; then fail 'Java is running outside the managed tmux session'; fi
        echo 'already stopped'
        return
    fi
    [[ $stop_timeout =~ ^[1-9][0-9]{0,4}$ ]] || fail 'Invalid PZ_STOP_TIMEOUT'
    send quit
    local second
    for ((second = 0; second < stop_timeout; second++)); do
        if ! running && ! unmanaged; then
            echo 'stopped'
            return
        fi
        sleep 1
    done
    if ! running && ! unmanaged; then
        echo 'stopped'
        return
    fi
    fail 'Stop timed out. The process was left alone so world saving can finish.'
}

follow_logs() (
    command -v tail >/dev/null || fail 'tail is missing from PATH'
    tail -n 100 -F -- "${PZ_DATA:-$HOME/Zomboid}/server-console.txt" &
    tail_pid=$!
    # SSH stdin stays open for the life of the log subscription.
    trap 'kill "$tail_pid" 2>/dev/null || true; wait "$tail_pid" 2>/dev/null || true' EXIT
    trap 'exit 0' HUP INT TERM
    while IFS= read -r _; do :; done
)

[[ $# == 1 ]] || fail 'Usage: serverctl.sh status|logs|logs-live|start|stop|restart|command'
case "$1" in
    status|start|stop|restart|command)
        command -v tmux >/dev/null || fail 'tmux is missing from PATH'
        ;;
esac
case "$1" in
    status)
        if running; then echo running
        elif unmanaged; then echo unmanaged
        else echo stopped
        fi
        ;;
    logs)
        # Follow the name so reconnects and PZ log rotation work.
        exec tail -n 100 -F -- "${PZ_DATA:-$HOME/Zomboid}/server-console.txt"
        ;;
    logs-live)
        follow_logs
        ;;
    start|stop|restart|command)
        if [[ $1 == command ]]; then
            IFS= read -r command || fail 'Expected one command line on stdin'
            [[ -n ${command//[[:space:]]/} && ! $command =~ [[:cntrl:]] ]] ||
                fail 'Expected a nonempty command without control characters'
        fi
        umask 077
        exec 9>.serverctl.lock
        command -v flock >/dev/null || fail 'flock is missing from PATH'
        flock -x -w 8 9 || fail 'Another server operation is in progress. Try again shortly.'
        case "$1" in
            start) start ;;
            stop) stop ;;
            restart) stop && start ;;
            command)
                running || fail 'Managed server is stopped'
                send "$command"
                echo 'command sent'
                ;;
        esac
        ;;
    *) fail 'Unknown action' ;;
esac
