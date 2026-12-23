#!/usr/bin/env bash
# ws_gather.sh up|down — move EVERY window of the focused workspace into the
# paired workspace on the other screen, so the pair stays in sync.
#
#   up    -> into the pair's "top" workspace    (HDMI-1)
#   down  -> into the pair's "bottom" workspace (DP-1)
#
# Does nothing when you are already on that screen, or when the focused
# workspace is not part of a pair. Target names are read from
# configs/00-workspaces.conf, so the icons only live in one place.
set -euo pipefail

dir="${1:?usage: ws_gather.sh up|down}"
case "$dir" in
    up)   target_side=top;    target_out=HDMI-1 ;;
    down) target_side=bottom; target_out=DP-1 ;;
    *)    echo "usage: ws_gather.sh up|down" >&2; exit 2 ;;
esac

conf="${I3_WORKSPACES_CONF:-$HOME/.config/i3/configs/00-workspaces.conf}"
[ "$(i3-msg -t get_outputs | jq '[.[] | select(.active)] | length')" -lt 2 ] && exit 0
ws=$(i3-msg -t get_workspaces | jq -r '.[] | select(.focused) | .name')

# "3: <icon> top" -> number 3, side top
case "$ws" in
    *" top")    side=top ;;
    *" bottom") side=bottom ;;
    *) exit 0 ;;
esac
num="${ws%%:*}"

[ "$side" = "$target_side" ] && exit 0

suffix=$([ "$target_side" = top ] && echo t || echo b)
target=$(sed -n "s/^set[[:space:]]*\\\$ws${num}${suffix}[[:space:]]*\"\(.*\)\"[[:space:]]*\$/\1/p" "$conf")

if [ -z "$target" ]; then
    echo "ws_gather: no \$ws${num}${suffix} in $conf" >&2
    exit 1
fi

# criteria apply only to the first command: move all windows, then show the target
i3-msg "[workspace=\"$ws\"] move container to workspace \"$target\"; focus output $target_out; workspace \"$target\"" >/dev/null
