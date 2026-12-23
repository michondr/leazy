#!/usr/bin/env -S python3 -B
"""Launch startup browsers onto their initial workspaces once at login, without permanent assign."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
from typing import Any

from i3_pairs import (
    I3Socket,
    MSG_GET_OUTPUTS,
    MSG_GET_TREE,
    MSG_RUN_COMMAND,
    MSG_SUBSCRIBE,
    load_pair_config,
    single_monitor_side,
)


def existing_classes(node: dict[str, Any], found: set[str]) -> None:
    wprops = node.get("window_properties") or {}
    wclass = wprops.get("class")
    if wclass:
        found.add(wclass)
    for child in (node.get("nodes") or []) + (node.get("floating_nodes") or []):
        existing_classes(child, found)


def quote_ws(name: str) -> str:
    escaped = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def main() -> int:
    cfg = load_pair_config()

    cmd_sock = I3Socket()
    sub_sock = I3Socket(cmd_sock.path)
    try:
        outputs = cmd_sock.request(MSG_GET_OUTPUTS)
        single = single_monitor_side(outputs, cfg)
        initial_side = single[2] if single is not None else "bottom"
        ff_ws = cfg.pairs[1][initial_side]
        chrome_ws = cfg.pairs[3][initial_side]

        # Subscribe BEFORE spawning browsers so fast window maps cannot race past us
        sub_sock.request(MSG_SUBSCRIBE, json.dumps(["window"]))

        present: set[str] = set()
        existing_classes(cmd_sock.request(MSG_GET_TREE), present)

        expected: set[str] = set()
        if not ({"firefox_firefox", "firefox", "Firefox"} & present):
            subprocess.Popen(["firefox"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            expected.add("firefox")

        if "Google-chrome" not in present:
            subprocess.Popen(["google-chrome"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            expected.add("chrome")

        if not expected:
            return 0

        seen: set[str] = set()
        last_map_ts: float | None = None
        deadline = time.monotonic() + 25.0
        sub_sock.sock.settimeout(0.5)

        while time.monotonic() < deadline:
            if expected.issubset(seen) and last_map_ts is not None:
                # Give multi-window session restore 3s of quiet time after the last startup window
                if time.monotonic() - last_map_ts >= 3.0:
                    break

            try:
                msg_type, event = sub_sock.recv()
            except socket.timeout:
                continue

            # Event type 3 (0x80000003) == window event
            if (msg_type & 0x7FFFFFFF) != 3 or event.get("change") != "new":
                continue

            con = event.get("container") or {}
            con_id = con.get("id")
            wclass = ((con.get("window_properties") or {}).get("class") or "")
            if con_id is None:
                continue

            if wclass in ("firefox_firefox", "firefox", "Firefox") and "firefox" in expected:
                cmd_sock.request(
                    MSG_RUN_COMMAND,
                    f"[con_id={con_id}] move container to workspace {quote_ws(ff_ws)}",
                )
                seen.add("firefox")
                last_map_ts = time.monotonic()
            elif wclass == "Google-chrome" and "chrome" in expected:
                cmd_sock.request(
                    MSG_RUN_COMMAND,
                    f"[con_id={con_id}] move container to workspace {quote_ws(chrome_ws)}",
                )
                seen.add("chrome")
                last_map_ts = time.monotonic()

        return 0
    finally:
        sub_sock.close()
        cmd_sock.close()


if __name__ == "__main__":
    sys.exit(main())
