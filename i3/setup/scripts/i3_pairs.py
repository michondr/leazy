#!/usr/bin/env -S python3 -B
"""Shared i3 IPC client and dual-monitor workspace-pair helpers (stdlib only)."""

from __future__ import annotations

import glob
import json
import os
import re
import socket
import struct
import subprocess
from dataclasses import dataclass
from typing import Any

I3_MAGIC = b"i3-ipc"
HDR_STRUCT = struct.Struct("<6sII")

MSG_RUN_COMMAND = 0
MSG_GET_WORKSPACES = 1
MSG_SUBSCRIBE = 2
MSG_GET_OUTPUTS = 3
MSG_GET_TREE = 4


@dataclass
class PairConfig:
    top_out: str
    lower_out: str
    # pair_num -> {"top": "1:  top", "bottom": "1:  bottom"}
    pairs: dict[int, dict[str, str]]
    # pair_num -> unified i3bar label, e.g. "1:  " or "3: "
    button_name: dict[int, str]
    # unified i3bar label -> pair_num
    synthetic_to_num: dict[str, int]
    # full ws name -> (pair_num, "top"|"bottom")
    ws_to_pair: dict[str, tuple[int, str]]


def default_workspaces_conf() -> str:
    return os.environ.get(
        "I3_WORKSPACES_CONF",
        os.path.expanduser("~/.config/i3/configs/00-workspaces.conf"),
    )


def _extract_icon(ws_name: str, side: str) -> str:
    # "1:  top" -> ""
    body = ws_name.split(":", 1)[1] if ":" in ws_name else ws_name
    suffix = f" {side}"
    if body.endswith(suffix):
        body = body[: -len(suffix)]
    return body.strip()


def load_pair_config(conf_path: str | None = None) -> PairConfig:
    path = conf_path or default_workspaces_conf()
    top_out = "HDMI-1"
    lower_out = "DP-1"
    pairs: dict[int, dict[str, str]] = {}

    set_out_re = re.compile(r"^\s*set\s+\$(top|lower)\s+(\S+)\s*$")
    set_ws_re = re.compile(r'^\s*set\s+\$ws(\d+)(t|b)\s+"([^"]+)"\s*$')

    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            m_out = set_out_re.match(line)
            if m_out:
                if m_out.group(1) == "top":
                    top_out = m_out.group(2)
                else:
                    lower_out = m_out.group(2)
                continue
            m_ws = set_ws_re.match(line)
            if m_ws:
                num = int(m_ws.group(1))
                side = "top" if m_ws.group(2) == "t" else "bottom"
                pairs.setdefault(num, {})[side] = m_ws.group(3)

    button_name: dict[int, str] = {}
    synthetic_to_num: dict[str, int] = {}
    ws_to_pair: dict[str, tuple[int, str]] = {}

    for num in sorted(pairs):
        entry = pairs[num]
        top_ws = entry.get("top", f"{num}: top")
        bot_ws = entry.get("bottom", f"{num}: bottom")
        ws_to_pair[top_ws] = (num, "top")
        ws_to_pair[bot_ws] = (num, "bottom")

        top_icon = _extract_icon(top_ws, "top")
        bot_icon = _extract_icon(bot_ws, "bottom")
        if top_icon and bot_icon and top_icon != bot_icon:
            label = f"{num}: {top_icon} {bot_icon}"
        elif bot_icon or top_icon:
            label = f"{num}: {bot_icon or top_icon}"
        else:
            label = str(num)
        button_name[num] = label
        synthetic_to_num[label] = num

    return PairConfig(
        top_out=top_out,
        lower_out=lower_out,
        pairs=pairs,
        button_name=button_name,
        synthetic_to_num=synthetic_to_num,
        ws_to_pair=ws_to_pair,
    )


def get_i3_socket_path() -> str:
    env_sock = os.environ.get("I3SOCK")
    if env_sock and os.path.exists(env_sock):
        return env_sock

    uid = os.getuid()
    candidates = sorted(
        glob.glob(f"/run/user/{uid}/i3/ipc-socket.*"),
        key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0,
        reverse=True,
    )
    for cand in candidates:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(cand)
            return cand
        except OSError:
            pass
        finally:
            s.close()

    return subprocess.check_output(["i3", "--get-socketpath"], text=True).strip()


class I3Socket:
    """Minimal synchronous i3 IPC UNIX socket wrapper."""

    def __init__(self, sock_path: str | None = None) -> None:
        self.path = sock_path or get_i3_socket_path()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(self.path)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def _recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise EOFError("i3 IPC socket closed")
            buf.extend(chunk)
        return bytes(buf)

    def send(self, msg_type: int, payload: str = "") -> None:
        raw = payload.encode("utf-8")
        self.sock.sendall(HDR_STRUCT.pack(I3_MAGIC, len(raw), msg_type) + raw)

    def recv(self) -> tuple[int, Any]:
        hdr = self._recv_exact(HDR_STRUCT.size)
        magic, length, msg_type = HDR_STRUCT.unpack(hdr)
        if magic != I3_MAGIC:
            raise ValueError(f"Bad i3 IPC magic: {magic!r}")
        body = self._recv_exact(length)
        return msg_type, json.loads(body.decode("utf-8"))

    def request(self, msg_type: int, payload: str = "") -> Any:
        self.send(msg_type, payload)
        _, data = self.recv()
        return data


def _rect_center_norm(leaf_rect: dict[str, int], ws_rect: dict[str, int]) -> tuple[float, float]:
    w = max(ws_rect.get("width", 1), 1)
    h = max(ws_rect.get("height", 1), 1)
    cx = leaf_rect.get("x", 0) + leaf_rect.get("width", 0) / 2.0
    cy = leaf_rect.get("y", 0) + leaf_rect.get("height", 0) / 2.0
    rx = min(max((cx - ws_rect.get("x", 0)) / w, 0.01), 0.99)
    ry = min(max((cy - ws_rect.get("y", 0)) / h, 0.01), 0.99)
    return rx, ry


def extract_ws_focus_origin(
    ws_node: dict[str, Any], cfg: PairConfig
) -> tuple[str, int | None, float, float]:
    """Extract (side, pair_num, rx, ry) from a workspace subtree (live tree or event.old)."""
    out_name = ws_node.get("output", "")
    ws_name = ws_node.get("name", "")
    pair_info = cfg.ws_to_pair.get(ws_name)
    if pair_info:
        pair_num, side = pair_info
    else:
        m = re.match(r"^(\d+):", ws_name)
        pair_num = int(m.group(1)) if m else None
        side = "top" if out_name == cfg.top_out else "bottom"

    ws_rect = ws_node.get("rect") or {"x": 0, "y": 0, "width": 3840, "height": 1600}

    # Follow the focus stack inside ws_node down to the focused leaf window
    cur = ws_node
    while True:
        focus_ids = cur.get("focus") or []
        if not focus_ids:
            break
        target_id = focus_ids[0]
        children = (cur.get("nodes") or []) + (cur.get("floating_nodes") or [])
        nxt = next((c for c in children if c.get("id") == target_id), None)
        if nxt is None:
            break
        cur = nxt

    if cur is not ws_node and cur.get("rect"):
        rx, ry = _rect_center_norm(cur["rect"], ws_rect)
    else:
        rx, ry = 0.5, 0.5

    return side, pair_num, rx, ry


def find_focused_origin_in_tree(
    tree: dict[str, Any], cfg: PairConfig
) -> tuple[str, int | None, float, float]:
    """Walk full GET_TREE to find the currently focused workspace & window position."""

    def walk(
        node: dict[str, Any],
        cur_out: str | None = None,
        cur_ws: dict[str, Any] | None = None,
    ) -> tuple[str | None, dict[str, Any] | None, dict[str, Any] | None]:
        ntype = node.get("type")
        if ntype == "output" and node.get("name") != "__i3":
            cur_out = node.get("name")
        elif ntype == "workspace" and cur_out != "__i3":
            cur_ws = node

        if node.get("focused") and cur_out != "__i3":
            return cur_out, cur_ws, node

        for child in (node.get("nodes") or []) + (node.get("floating_nodes") or []):
            res = walk(child, cur_out, cur_ws)
            if res[2] is not None:
                return res
        return None, None, None

    out_name, ws_node, focused_node = walk(tree)
    if ws_node is None:
        return "bottom", 1, 0.5, 0.5

    ws_name = ws_node.get("name", "")
    pair_info = cfg.ws_to_pair.get(ws_name)
    if pair_info:
        pair_num, side = pair_info
    else:
        m = re.match(r"^(\d+):", ws_name)
        pair_num = int(m.group(1)) if m else None
        side = "top" if out_name == cfg.top_out else "bottom"

    ws_rect = ws_node.get("rect") or {"x": 0, "y": 0, "width": 3840, "height": 1600}
    if focused_node is not None and focused_node is not ws_node and focused_node.get("rect"):
        rx, ry = _rect_center_norm(focused_node["rect"], ws_rect)
    else:
        rx, ry = 0.5, 0.5

    return side, pair_num, rx, ry


def find_workspace_node(tree: dict[str, Any], ws_name: str) -> dict[str, Any] | None:
    if tree.get("type") == "workspace" and tree.get("name") == ws_name:
        return tree
    for child in tree.get("nodes") or []:
        if child.get("name") == "__i3":
            continue
        found = find_workspace_node(child, ws_name)
        if found is not None:
            return found
    return None


def _find_fullscreen_leaf(node: dict[str, Any]) -> int | None:
    if node.get("fullscreen_mode") in (1, 2) and node.get("type") != "workspace":
        # Descend focus stack if it's a container holding fullscreen
        cur = node
        while cur.get("nodes"):
            focus_ids = cur.get("focus") or []
            nxt = (
                next((c for c in cur["nodes"] if c.get("id") == focus_ids[0]), None)
                if focus_ids
                else None
            )
            cur = nxt or cur["nodes"][0]
        return cur.get("id")
    for child in (node.get("nodes") or []) + (node.get("floating_nodes") or []):
        fs_id = _find_fullscreen_leaf(child)
        if fs_id is not None:
            return fs_id
    return None


def _collect_visible_tiled_leaves(node: dict[str, Any], out: list[dict[str, Any]]) -> None:
    nodes = node.get("nodes") or []
    if not nodes:
        if node.get("type") == "con" and node.get("window") is not None:
            out.append(node)
        return

    layout = node.get("layout")
    if layout in ("stacked", "tabbed"):
        focus_ids = node.get("focus") or []
        active = (
            next((c for c in nodes if c.get("id") == focus_ids[0]), None)
            if focus_ids
            else None
        )
        _collect_visible_tiled_leaves(active or nodes[0], out)
    else:
        for child in nodes:
            _collect_visible_tiled_leaves(child, out)


def pick_spatial_leaf(ws_node: dict[str, Any] | None, rx: float, ry: float) -> int | None:
    """Pick the visible window on ws_node covering normalized (rx, ry), or None if empty."""
    if ws_node is None:
        return None

    # Respect fullscreen window on target workspace
    fs_id = _find_fullscreen_leaf(ws_node)
    if fs_id is not None:
        return fs_id

    ws_rect = ws_node.get("rect") or {"x": 0, "y": 0, "width": 3840, "height": 1600}
    tx = ws_rect.get("x", 0) + rx * max(ws_rect.get("width", 1), 1)
    ty = ws_rect.get("y", 0) + ry * max(ws_rect.get("height", 1), 1)

    # If the most recently focused item on target workspace is floating and covers (tx, ty), allow it
    focus_ids = ws_node.get("focus") or []
    floating = ws_node.get("floating_nodes") or []
    if focus_ids and floating:
        top_float = next((f for f in floating if f.get("id") == focus_ids[0]), None)
        if top_float is not None:
            r = top_float.get("rect") or {}
            if (
                r.get("x", 0) <= tx <= r.get("x", 0) + r.get("width", 0)
                and r.get("y", 0) <= ty <= r.get("y", 0) + r.get("height", 0)
            ):
                # Drill down to leaf inside floating_con
                cur = top_float
                while cur.get("nodes"):
                    cur = cur["nodes"][0]
                if cur.get("id") is not None:
                    return int(cur["id"])

    leaves: list[dict[str, Any]] = []
    _collect_visible_tiled_leaves(ws_node, leaves)
    if len(leaves) <= 1:
        # 0 leaves -> empty workspace; 1 leaf -> i3 focuses it automatically on workspace switch
        return leaves[0]["id"] if len(leaves) == 1 else None

    def score(leaf: dict[str, Any]) -> tuple[float, float]:
        r = leaf.get("rect") or {}
        lx = r.get("x", 0)
        ly = r.get("y", 0)
        lw = max(r.get("width", 1), 1)
        lh = max(r.get("height", 1), 1)
        clamped_x = min(max(tx, lx), lx + lw)
        clamped_y = min(max(ty, ly), ly + lh)
        outside_d2 = (tx - clamped_x) ** 2 + (ty - clamped_y) ** 2
        center_d2 = (tx - (lx + lw / 2.0)) ** 2 + (ty - (ly + lh / 2.0)) ** 2
        return (outside_d2, center_d2)

    best = min(leaves, key=score)
    return int(best["id"])


def active_pair_numbers(workspaces: list[dict[str, Any]], cfg: PairConfig) -> list[int]:
    nums: set[int] = set()
    for ws in workspaces:
        name = ws.get("name", "")
        if name in cfg.ws_to_pair:
            nums.add(cfg.ws_to_pair[name][0])
        elif name in cfg.synthetic_to_num:
            nums.add(cfg.synthetic_to_num[name])
    return sorted(nums)


def _quote_ws(name: str) -> str:
    escaped = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def single_monitor_side(
    outputs: list[dict[str, Any]], cfg: PairConfig
) -> tuple[str, dict[str, Any], str] | None:
    """When exactly 1 monitor is active, return (output_name, output_obj, canonical_side)."""
    active = [o for o in outputs if o.get("active")]
    if len(active) != 1:
        return None
    sole = active[0]
    out_name = sole.get("name", "")
    keep_side = "bottom" if out_name == cfg.lower_out else "top"
    return out_name, sole, keep_side


def workspace_window_con_ids(ws_node: dict[str, Any] | None) -> list[int]:
    """Collect all leaf X11 window container IDs (tiled and floating) on ws_node."""
    if ws_node is None:
        return []
    out: list[int] = []

    def walk(node: dict[str, Any]) -> None:
        if node.get("window") is not None and node.get("id") is not None:
            out.append(int(node["id"]))
            return
        for child in (node.get("nodes") or []) + (node.get("floating_nodes") or []):
            walk(child)

    walk(ws_node)
    return out


def coalesce_single_monitor_moves(
    tree: dict[str, Any],
    outputs: list[dict[str, Any]],
    cfg: PairConfig,
) -> tuple[list[str], tuple[int, ...], str | None]:
    """Build i3 move commands merging stray pair members onto one workspace per number in 1-monitor mode."""
    single = single_monitor_side(outputs, cfg)
    if single is None:
        return [], (), None

    _, sole_out, keep_side = single
    stray_side = "bottom" if keep_side == "top" else "top"
    cur_ws = sole_out.get("current_workspace", "")

    move_cmds: list[str] = []
    moved_ids: list[int] = []
    redirect_ws: str | None = None

    for num in sorted(cfg.pairs):
        keep_ws = cfg.pairs[num][keep_side]
        stray_ws = cfg.pairs[num][stray_side]
        cids = workspace_window_con_ids(find_workspace_node(tree, stray_ws))
        for cid in cids:
            move_cmds.append(f"[con_id={cid}] move container to workspace {_quote_ws(keep_ws)}")
            moved_ids.append(cid)
        if cur_ws == stray_ws:
            redirect_ws = keep_ws

    return move_cmds, tuple(moved_ids), redirect_ws


def coalesce_single_monitor_command(
    tree: dict[str, Any],
    outputs: list[dict[str, Any]],
    cfg: PairConfig,
) -> tuple[str | None, tuple[int, ...]]:
    """Return atomic i3 command + moved con_ids to coalesce stray pair workspaces when on 1 monitor."""
    move_cmds, moved_ids, redirect_ws = coalesce_single_monitor_moves(tree, outputs, cfg)
    parts = list(move_cmds)
    if redirect_ws is not None:
        parts.append(f"workspace {_quote_ws(redirect_ws)}")
    if not parts:
        return None, ()
    return "; ".join(parts), moved_ids


def compute_switch_command(
    tree: dict[str, Any],
    workspaces: list[dict[str, Any]],
    outputs: list[dict[str, Any]],
    cfg: PairConfig,
    target_spec: str,
    override_origin: tuple[str, int | None, float, float] | None = None,
) -> str | None:
    """Build single atomic i3 RUN_COMMAND string to switch workspace pair with spatial focus."""
    side, cur_num, rx, ry = (
        override_origin
        if override_origin is not None
        else find_focused_origin_in_tree(tree, cfg)
    )

    if target_spec in ("prev", "next"):
        nums = active_pair_numbers(workspaces, cfg)
        if not nums:
            return None
        if cur_num is None or cur_num not in nums:
            target_num = nums[0]
        else:
            idx = nums.index(cur_num)
            if target_spec == "prev":
                if idx == 0:
                    return None
                target_num = nums[idx - 1]
            else:
                if idx >= len(nums) - 1:
                    return None
                target_num = nums[idx + 1]
    else:
        target_num = int(target_spec)

    if target_num not in cfg.pairs:
        return None

    top_ws = cfg.pairs[target_num]["top"]
    bot_ws = cfg.pairs[target_num]["bottom"]

    # Single-monitor mode: merge stray top/bottom siblings onto one workspace per number
    single = single_monitor_side(outputs, cfg)
    if single is not None:
        _, sole_out, keep_side = single
        stray_side = "bottom" if keep_side == "top" else "top"
        keep_ws = cfg.pairs[target_num][keep_side]
        stray_ws = cfg.pairs[target_num][stray_side]

        move_cmds, _, _ = coalesce_single_monitor_moves(tree, outputs, cfg)
        if sole_out.get("current_workspace") == keep_ws:
            return "; ".join(move_cmds) if move_cmds else None

        stray_had_windows = bool(workspace_window_con_ids(find_workspace_node(tree, stray_ws)))
        leaf_id = (
            None
            if stray_had_windows
            else pick_spatial_leaf(find_workspace_node(tree, keep_ws), rx, ry)
        )
        parts = list(move_cmds) + [f"workspace {_quote_ws(keep_ws)}"]
        if leaf_id is not None:
            parts.append(f"[con_id={leaf_id}] focus")
        return "; ".join(parts)

    active_outs = {o.get("name"): o for o in outputs if o.get("active")}

    # Dual-monitor active: skip only if BOTH screens already display this exact pair
    if (
        override_origin is None
        and active_outs.get(cfg.top_out, {}).get("current_workspace") == top_ws
        and active_outs.get(cfg.lower_out, {}).get("current_workspace") == bot_ws
    ):
        return None

    if side == "top":
        other_out, other_ws = cfg.lower_out, bot_ws
        cur_out, cur_ws = cfg.top_out, top_ws
    else:
        other_out, other_ws = cfg.top_out, top_ws
        cur_out, cur_ws = cfg.lower_out, bot_ws

    leaf_id = pick_spatial_leaf(find_workspace_node(tree, cur_ws), rx, ry)

    parts = [
        f"focus output {other_out}",
        f"workspace {_quote_ws(other_ws)}",
        f"focus output {cur_out}",
        f"workspace {_quote_ws(cur_ws)}",
    ]
    if leaf_id is not None:
        parts.append(f"[con_id={leaf_id}] focus")
    return "; ".join(parts)
