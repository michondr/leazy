#!/usr/bin/env -S python3 -B
"""Switch both monitors to workspace pair N (or prev/next), keeping spatial focus."""

from __future__ import annotations

import argparse
import sys

from i3_pairs import (
    I3Socket,
    MSG_GET_OUTPUTS,
    MSG_GET_TREE,
    MSG_GET_WORKSPACES,
    MSG_RUN_COMMAND,
    compute_switch_command,
    load_pair_config,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Spatial dual-monitor workspace pair switcher")
    parser.add_argument("target", help="Pair number (1..10) or prev|next")
    parser.add_argument("--dry-run", action="store_true", help="Print i3 command without executing")
    args = parser.parse_args()

    cfg = load_pair_config()
    ipc = I3Socket()
    try:
        tree = ipc.request(MSG_GET_TREE)
        workspaces = ipc.request(MSG_GET_WORKSPACES)
        outputs = ipc.request(MSG_GET_OUTPUTS)
        cmd = compute_switch_command(tree, workspaces, outputs, cfg, args.target)
        if not cmd:
            return 0
        if args.dry_run:
            print(cmd)
            return 0
        ipc.request(MSG_RUN_COMMAND, cmd)
        return 0
    finally:
        ipc.close()


if __name__ == "__main__":
    sys.exit(main())
