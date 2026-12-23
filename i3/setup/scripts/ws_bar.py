#!/usr/bin/env -S python3 -B
"""i3 4.23 workspace_command feed for unified dual-monitor workspace pair buttons on HDMI-1."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from i3_pairs import (
    I3Socket,
    MSG_GET_OUTPUTS,
    MSG_GET_TREE,
    MSG_GET_WORKSPACES,
    MSG_RUN_COMMAND,
    MSG_SUBSCRIBE,
    PairConfig,
    compute_switch_command,
    extract_ws_focus_origin,
    load_pair_config,
)


def build_buttons(
    workspaces: list[dict[str, Any]],
    outputs: list[dict[str, Any]],
    cfg: PairConfig,
) -> list[dict[str, Any]]:
    active_outs = [o.get("name") for o in outputs if o.get("active")]
    bar_out = (
        cfg.top_out
        if cfg.top_out in active_outs
        else (active_outs[0] if active_outs else cfg.top_out)
    )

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
    try:
        sub_sock.request(MSG_SUBSCRIBE, json.dumps(["workspace", "output"]))
        emit_snapshot(cmd_sock, cfg)

        while True:
            msg_type, event = sub_sock.recv()
            # Event type 0 (0x80000000) == workspace event
            if (msg_type & 0x7FFFFFFF) == 0 and event.get("change") == "focus":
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

            emit_snapshot(cmd_sock, cfg)
    except (EOFError, BrokenPipeError, KeyboardInterrupt):
        return 0
    finally:
        sub_sock.close()
        cmd_sock.close()


if __name__ == "__main__":
    sys.exit(main())
