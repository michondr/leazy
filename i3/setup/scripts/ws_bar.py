#!/usr/bin/env -S python3 -B
"""i3 4.23 workspace_command feed for unified dual-monitor workspace pair buttons on HDMI-1."""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

from i3_pairs import (
    I3Socket,
    MSG_GET_OUTPUTS,
    MSG_GET_TREE,
    MSG_GET_WORKSPACES,
    MSG_RUN_COMMAND,
    MSG_SUBSCRIBE,
    PairConfig,
    coalesce_single_monitor_command,
    compute_switch_command,
    extract_ws_focus_origin,
    load_pair_config,
    single_monitor_side,
)


def pick_bar_output(outputs: list[dict[str, Any]], cfg: PairConfig) -> str:
    active = [o for o in outputs if o.get("active")]
    for o in active:
        if o.get("primary") and o.get("name"):
            return str(o["name"])
    active_names = [str(o["name"]) for o in active if o.get("name")]
    if cfg.top_out in active_names:
        return cfg.top_out
    return active_names[0] if active_names else cfg.top_out


def build_buttons(
    workspaces: list[dict[str, Any]],
    outputs: list[dict[str, Any]],
    cfg: PairConfig,
) -> list[dict[str, Any]]:
    bar_out = pick_bar_output(outputs, cfg)

    by_pair: dict[int, list[dict[str, Any]]] = {}
    extras: list[dict[str, Any]] = []

    for ws in workspaces:
        name = ws.get("name", "")
        if name in cfg.ws_to_pair:
            num, _ = cfg.ws_to_pair[name]
            by_pair.setdefault(num, []).append(ws)
        elif name in cfg.synthetic_to_num:
            num = cfg.synthetic_to_num[name]
            by_pair.setdefault(num, []).append(ws)
        else:
            extras.append(ws)

    buttons: list[dict[str, Any]] = []
    for num in sorted(by_pair):
        members = by_pair[num]
        buttons.append(
            {
                "num": num,
                "name": cfg.button_name[num],
                "output": bar_out,
                "visible": any(m.get("visible") for m in members),
                "focused": any(m.get("focused") for m in members),
                "urgent": any(m.get("urgent") for m in members),
            }
        )

    for ws in extras:
        buttons.append(
            {
                "id": ws.get("id"),
                "num": ws.get("num", -1),
                "name": ws.get("name", ""),
                "output": bar_out,
                "visible": bool(ws.get("visible")),
                "focused": bool(ws.get("focused")),
                "urgent": bool(ws.get("urgent")),
            }
        )

    return buttons


def emit_snapshot(cmd_sock: I3Socket, cfg: PairConfig) -> None:
    workspaces = cmd_sock.request(MSG_GET_WORKSPACES)
    outputs = cmd_sock.request(MSG_GET_OUTPUTS)
    print(json.dumps(build_buttons(workspaces, outputs, cfg), ensure_ascii=False), flush=True)


def maybe_coalesce_single_monitor(
    cmd_sock: I3Socket,
    cfg: PairConfig,
    last_guard: dict[str, Any],
) -> bool:
    outputs = cmd_sock.request(MSG_GET_OUTPUTS)
    if single_monitor_side(outputs, cfg) is None:
        return False
    tree = cmd_sock.request(MSG_GET_TREE)
    cmd, moved_ids = coalesce_single_monitor_command(tree, outputs, cfg)
    if not cmd:
        return False
    now = time.monotonic()
    if moved_ids and moved_ids == last_guard.get("ids") and now - last_guard.get("ts", 0.0) < 1.0:
        return False
    last_guard["ids"] = moved_ids
    last_guard["ts"] = now
    cmd_sock.request(MSG_RUN_COMMAND, cmd)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Unified workspace_command for i3bar")
    parser.add_argument("--once", action="store_true", help="Print one JSON snapshot and exit")
    args = parser.parse_args()

    cfg = load_pair_config()
    cmd_sock = I3Socket()

    if args.once:
        try:
            emit_snapshot(cmd_sock, cfg)
            return 0
        finally:
            cmd_sock.close()

    sub_sock = I3Socket(cmd_sock.path)
    last_guard: dict[str, Any] = {"ids": (), "ts": 0.0}
    try:
        sub_sock.request(MSG_SUBSCRIBE, json.dumps(["workspace", "output", "window"]))
        maybe_coalesce_single_monitor(cmd_sock, cfg, last_guard)
        emit_snapshot(cmd_sock, cfg)

        while True:
            msg_type, event = sub_sock.recv()
            ev_kind = msg_type & 0x7FFFFFFF

            # Event type 3 == window event: ignore high-frequency title/focus changes
            if ev_kind == 3:
                change = event.get("change")
                if change in ("new", "move"):
                    if maybe_coalesce_single_monitor(cmd_sock, cfg, last_guard):
                        emit_snapshot(cmd_sock, cfg)
                elif change == "urgent":
                    emit_snapshot(cmd_sock, cfg)
                continue

            # Event type 0 == workspace event
            if ev_kind == 0 and event.get("change") == "focus":
                cur = event.get("current") or {}
                cur_name = cur.get("name", "")
                # Left-clicking a unified bar button creates/focuses its synthetic label;
                # redirect immediately to the full workspace pair preserving spatial focus.
                if cur_name in cfg.synthetic_to_num:
                    target_num = cfg.synthetic_to_num[cur_name]
                    old_ws = event.get("old")
                    origin = (
                        extract_ws_focus_origin(old_ws, cfg)
                        if isinstance(old_ws, dict)
                        else None
                    )
                    tree = cmd_sock.request(MSG_GET_TREE)
                    workspaces = cmd_sock.request(MSG_GET_WORKSPACES)
                    outputs = cmd_sock.request(MSG_GET_OUTPUTS)
                    cmd = compute_switch_command(
                        tree,
                        workspaces,
                        outputs,
                        cfg,
                        str(target_num),
                        override_origin=origin,
                    )
                    if cmd:
                        cmd_sock.request(MSG_RUN_COMMAND, cmd)
                else:
                    maybe_coalesce_single_monitor(cmd_sock, cfg, last_guard)
            elif ev_kind == 1:
                # Output hotplug/unplug event
                maybe_coalesce_single_monitor(cmd_sock, cfg, last_guard)

            emit_snapshot(cmd_sock, cfg)
    except (EOFError, BrokenPipeError, KeyboardInterrupt):
        return 0
    finally:
        sub_sock.close()
        cmd_sock.close()


if __name__ == "__main__":
    sys.exit(main())
