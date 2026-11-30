#!/usr/bin/env python3
"""Actualizaciones pendientes (apt o pacman) para waybar y rolight.

    updates.py waybar   # JSON (si no hay nada, no imprime: waybar oculta el bloque)
    updates.py json
    updates.py text
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

DIM = "alpha='45%'"
AMBER = "#F9E2AF"


def _run(cmd, timeout=60):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def list_updates():
    out = []
    if shutil.which("pacman"):
        for line in _run(["checkupdates"]).splitlines():
            parts = line.split()
            if len(parts) >= 4:
                out.append({"name": parts[0], "old": parts[1], "new": parts[3]})
        for helper in ("yay", "paru"):
            if shutil.which(helper):
                for line in _run([helper, "-Qua"]).splitlines():
                    parts = line.split()
                    if len(parts) >= 4:
                        out.append({"name": parts[0], "old": parts[1], "new": parts[3]})
                break
        return out
    if shutil.which("apt"):
        txt = _run(["bash", "-lc", "LC_ALL=C apt list --upgradable 2>/dev/null"])
        pat = re.compile(r"^(\S+?)/\S+\s+(\S+)\s+\S+\s+\[upgradable from: ([^\]]+)\]")
        for line in txt.splitlines():
            m = pat.match(line)
            if m:
                out.append({"name": m.group(1), "new": m.group(2), "old": m.group(3)})
    return out


def waybar(items=None):
    items = list_updates() if items is None else items
    n = len(items)
    if n == 0:
        return None
    lines = [f"<b>{n} actualizaciones</b> <span {DIM}>· click para el detalle</span>"]
    for p in items[:10]:
        lines.append(f"<b>{_esc(p['name'])}</b> <span {DIM}>{p['old']} → {p['new']}</span>")
    if n > 10:
        lines.append(f"<span {DIM}>… y {n - 10} más</span>")
    return {"text": f"<b>{n}</b>", "tooltip": "\n".join(lines), "class": "updates"}


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def card_markup(items):
    lines = [f"<b>Actualizaciones</b>  <span {DIM}>{len(items)} pendientes</span>"]
    if not items:
        lines.append("<span alpha='45%'>El sistema está al día.</span>")
    for p in items[:18]:
        lines.append(f"<b>{_esc(p['name'])}</b>  <span {DIM}>{p['old']} → {p['new']}</span>")
    if len(items) > 18:
        lines.append(f"<span {DIM}>… y {len(items) - 18} más</span>")
    return "\n".join(lines)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "waybar"
    items = list_updates()
    if cmd == "waybar":
        res = waybar(items)
        if res:
            print(json.dumps(res, ensure_ascii=False))
    elif cmd == "json":
        print(json.dumps({"items": items, "count": len(items)}, ensure_ascii=False))
    elif cmd == "text":
        print(f"{len(items)} actualizaciones")
        for p in items:
            print(f"  {p['name']} {p['old']} -> {p['new']}")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
