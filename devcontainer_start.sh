#!/bin/sh
set -eu

workspace=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
script_dir="$workspace/.devcontainer"
detected_os=$(uname -s)
case "$detected_os" in
    Linux) default=linux ;;
    Darwin) default=macos ;;
    *) default= ;;
esac

available=
for host_os in linux macos; do
    if [ -f "$script_dir/$host_os/devcontainer.json" ]; then
        available="${available:+$available }$host_os"
    fi
done
if [ -z "$available" ]; then
    printf '%s\n' 'No platform configurations found. Run configure-devcontainer first.' >&2
    exit 1
fi
if [ -z "$default" ] || [ ! -f "$script_dir/$default/devcontainer.json" ]; then
    case "$available" in
        linux|macos) default=$available ;;
        *) default= ;;
    esac
fi

printf 'Detected host OS: %s\nAvailable configurations: %s\n' "$detected_os" "$available"
while :; do
    printf 'Configuration to start (linux or macos)%s: ' "${default:+ [$default]}"
    if ! IFS= read -r choice; then
        printf '\n%s\n' 'No selection received; cancelled.' >&2
        exit 1
    fi
    choice=${choice:-$default}
    case "$choice" in
        linux|macos)
            if [ -f "$script_dir/$choice/devcontainer.json" ]; then
                break
            fi
            printf 'No %s configuration exists. Run configure-devcontainer to create it.\n' "$choice" >&2
            ;;
        *) printf '%s\n' 'Choose linux or macos.' >&2 ;;
    esac
done

if ! command -v devcontainer >/dev/null 2>&1; then
    printf '%s\n' 'The Dev Container CLI is required. Install it with: npm install -g @devcontainers/cli' >&2
    exit 1
fi
exec devcontainer up --workspace-folder "$workspace" --config "$script_dir/$choice/devcontainer.json" "$@"
