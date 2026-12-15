#!/usr/bin/env bash
set -euo pipefail

check_mode() (
    title=$1
    shift
    echo "Checking: $*"
    log=$(mktemp)
    QT_DEBUG_PLUGINS=1 "$@" >"$log" 2>&1 &
    pid=$!
    trap 'kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; rm -f -- "$log"' EXIT
    for attempt in {1..30}; do
        if ! kill -0 "$pid" 2>/dev/null; then
            tail -80 "$log" >&2
            exit 1
        fi
        if xdotool search --onlyvisible --name "^${title}( - ServerDeck)?$" >/dev/null 2>&1; then
            echo "Launched: $* ($title)"
            return
        fi
        sleep 1
    done
    tail -80 "$log" >&2
    echo "Missing visible window: $title" >&2
    exit 1
)

if [[ ${1:-} == --check-mode ]]; then
    shift
    check_mode "$@"
    exit
fi

flatpak_cmd=(flatpak run --user io.github.Egorik27rum.GameServerClient)
for game in minecraft zomboid; do
    title='ServerDeck · Minecraft'
    if [[ $game == zomboid ]]; then title='ServerDeck · Project Zomboid'; fi
    xvfb-run -a bash "$0" --check-mode "$title" dist/linux/ServerDeck-x86_64.AppImage --game "$game" --demo
    xvfb-run -a bash "$0" --check-mode "$title" "${flatpak_cmd[@]}" --game "$game" --demo
done
