#!/usr/bin/env bash
# Stack HDMI-1 (top, primary) over DP-1 (bottom) when both outputs are connected.
# When only one output is connected, mark it primary and select the highest
# refresh rate available at its native (+) resolution.
# Called from ~/.xprofile before i3 starts (keep stderr silent for GDM).

command -v xrandr >/dev/null 2>&1 || exit 0

xr_out=$(xrandr --query 2>/dev/null) || exit 0
if printf '%s\n' "$xr_out" | grep -q '^HDMI-1 connected' && \
   printf '%s\n' "$xr_out" | grep -q '^DP-1 connected'; then
    xrandr \
        --output HDMI-1 --primary --mode 3840x1600 --pos 0x0 --rotate normal \
        --output DP-1 --mode 3840x1600 --pos 0x1600 --rotate normal \
        >/dev/null 2>&1 || true
else
    connected=$(printf '%s\n' "$xr_out" | awk '/ connected/{print $1}')
    if [ "$(printf '%s\n' "$connected" | sed '/^$/d' | wc -l)" -eq 1 ]; then
        parsed=$(
            printf '%s\n' "$xr_out" | awk -v target="$connected" '
                $1 == target && $2 == "connected" {
                    in_out = 1
                    is_prim = ($3 == "primary") ? 1 : 0
                    next
                }
                /^[^ \t]/ { in_out = 0 }
                in_out && /^[ \t]+[0-9]+x[0-9]+ / {
                    mode = $1
                    if (!first_mode) first_mode = mode
                    line = $0
                    sub(/^[ \t]+[0-9]+x[0-9]+[ \t]+/, "", line)
                    gsub(/[ \t]+\+/, "+", line)
                    gsub(/[ \t]+\*/, "*", line)
                    n = split(line, toks, /[ \t]+/)
                    for (i = 1; i <= n; i++) {
                        t = toks[i]
                        if (t == "") continue
                        has_pref = (index(t, "+") > 0)
                        has_cur  = (index(t, "*") > 0)
                        val = t
                        gsub(/[*+]/, "", val)
                        if (val !~ /^[0-9]+(\.[0-9]+)?$/) continue
                        r = val + 0
                        if (has_pref && !pref_mode) pref_mode = mode
                        if (has_cur) { cur_mode = mode; cur_rate = val }
                        if (!(mode in max_r) || r > max_r[mode]) {
                            max_r[mode] = r
                            max_s[mode] = val
                        }
                    }
                }
                END {
                    chosen = pref_mode ? pref_mode : (cur_mode ? cur_mode : first_mode)
                    if (!chosen || !(chosen in max_s)) exit 0
                    active = (is_prim && cur_mode == chosen && (cur_rate + 0) == max_r[chosen]) ? 1 : 0
                    printf "%d %s %s %d\n", is_prim, chosen, max_s[chosen], active
                }
            '
        )
        read -r is_primary best_mode best_rate already_active <<< "$parsed"
        if [ -n "${best_mode:-}" ] && [ -n "${best_rate:-}" ]; then
            if [ "${already_active:-0}" -ne 1 ]; then
                xrandr --output "$connected" --primary --mode "$best_mode" --rate "$best_rate" --pos 0x0 --rotate normal >/dev/null 2>&1 \
                    || xrandr --output "$connected" --primary >/dev/null 2>&1 \
                    || true
            fi
        elif [ "${is_primary:-0}" -ne 1 ]; then
            xrandr --output "$connected" --primary >/dev/null 2>&1 || true
        fi
    fi
fi
