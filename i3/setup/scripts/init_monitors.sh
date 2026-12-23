#!/usr/bin/env bash
# Stack HDMI-1 (top, primary) over DP-1 (bottom) when both outputs are connected.
# Called from ~/.xprofile before i3 starts so workspace-to-output pins and feh
# see the 3840x3200 vertical stack from frame 1.

command -v xrandr >/dev/null 2>&1 || exit 0

xr_out=$(xrandr --query 2>/dev/null) || exit 0
if printf '%s\n' "$xr_out" | grep -q '^HDMI-1 connected' && \
   printf '%s\n' "$xr_out" | grep -q '^DP-1 connected'; then
    xrandr \
        --output HDMI-1 --primary --mode 3840x1600 --pos 0x0 --rotate normal \
        --output DP-1 --mode 3840x1600 --pos 0x1600 --rotate normal \
        >/dev/null 2>&1 || true
fi
