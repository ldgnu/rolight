#!/usr/bin/env python3
"""Monitor del sistema para waybar.

    system.py waybar     # JSON con CPU, RAM, temperatura y disco
    system.py text       # resumen legible

En la barra muestra solo lo crítico (CPU, RAM y temperatura con color); el
tooltip trae el detalle completo y el click abre el modo Sistema de rolight.
Stdlib pura, igual que usage.py.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time

GREEN, AMBER, ORANGE, RED = "#A6E3A1", "#F9E2AF", "#F5A97F", "#F8747E"
DIM = "alpha='45%'"


def _read(path, default=""):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:
        return default


def _sev(pct, high=85, mid=70):
    if pct >= high:
        return "critical"
    if pct >= mid:
        return "high"
    return "low"


def _color(pct, high=85, mid=70):
    return {"low": GREEN, "high": ORANGE, "critical": RED}[_sev(pct, high, mid)]


def _bar(pct, width=14):
    pct = max(0.0, min(100.0, float(pct or 0)))
    full = round(pct / 100 * width)
    c = _color(pct) if pct >= 70 else GREEN
    return (f"<span font_family='SF Mono' foreground='{c}'>{'█' * full}</span>"
            f"<span font_family='SF Mono' {DIM}>{'█' * (width - full)}</span>")


def _gb(b):
    return f"{b / 1024 ** 3:.1f} GB"


def _rate(b):
    return f"{b / 1024 ** 2:.1f} MB/s" if b >= 1024 ** 2 else f"{b / 1024:.0f} KB/s"


def _cpu_pct(sample=0.15):
    def snap():
        f = [int(x) for x in _read("/proc/stat").splitlines()[0].split()[1:]]
        return sum(f), f[3] + f[4]
    t0, i0 = snap()
    time.sleep(sample)
    t1, i1 = snap()
    return 100 * (1 - (i1 - i0) / (t1 - t0)) if t1 > t0 else 0.0


def _mem():
    mi = dict((k, int(v)) for k, v in re.findall(r"(\w+):\s+(\d+)", _read("/proc/meminfo")))
    total = mi.get("MemTotal", 0) * 1024
    avail = mi.get("MemAvailable", 0) * 1024
    swap_t = mi.get("SwapTotal", 0) * 1024
    swap_f = mi.get("SwapFree", 0) * 1024
    return total, total - avail, swap_t, swap_t - swap_f


def _temps():
    out = {}
    for d in sorted(os.listdir("/sys/class/hwmon")) if os.path.isdir("/sys/class/hwmon") else []:
        p = os.path.join("/sys/class/hwmon", d)
        name = _read(os.path.join(p, "name"))
        if not name:
            continue
        for f in os.listdir(p):
            if f.startswith("temp") and f.endswith("_input"):
                v = _read(os.path.join(p, f))
                if v and v.lstrip("-").isdigit():
                    t = int(v) / 1000
                    if 0 < t < 150:
                        out[f"{name}:{f}"] = t
    return out


def _disk():
    st = os.statvfs("/")
    total = st.f_blocks * st.f_frsize
    free = st.f_bfree * st.f_frsize
    return total, total - free, free


def _battery():
    base = "/sys/class/power_supply/BAT0"
    if not os.path.isdir(base):
        return None
    cap = _read(f"{base}/capacity")
    status = _read(f"{base}/status")
    power = _read(f"{base}/power_now")
    return {"cap": int(cap) if cap.isdigit() else None, "status": status,
            "power": int(power) / 1e6 if power.isdigit() else 0}


def _uptime():
    try:
        return int(float(_read("/proc/uptime").split()[0]))
    except Exception:
        return 0


def _top_procs(n=3):
    total = _mem()[0] or 1
    procs = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        st = _read(f"/proc/{pid}/stat")
        if not st:
            continue
        name = st[st.find("(") + 1:st.rfind(")")]
        try:
            rss = int(st[st.rfind(")") + 2:].split()[21]) * 4096
        except Exception:
            continue
        procs.append((rss, name))
    procs.sort(reverse=True)
    return [(n, 100 * r / total) for r, n in procs[:n]]


def snapshot():
    total, used, swap_t, swap_u = _mem()
    disk_t, disk_u, disk_f = _disk()
    temps = _temps()
    pkg = next((v for k, v in temps.items() if "coretemp" in k and "Package" in k), None) \
        or next((v for k, v in temps.items() if "coretemp" in k and k.endswith("temp1_input")), None) \
        or (max(temps.values()) if temps else None)
    return {
        "cpu": _cpu_pct(), "load": os.getloadavg(), "temp": pkg,
        "temps": temps, "mem_total": total, "mem_used": used,
        "swap_total": swap_t, "swap_used": swap_u,
        "disk_total": disk_t, "disk_used": disk_u, "disk_free": disk_f,
        "bat": _battery(), "uptime": _uptime(), "top": _top_procs(),
        "at": time.time(),
    }


def waybar(d=None):
    d = d or snapshot()
    cpu = d["cpu"]
    mem = 100 * d["mem_used"] / d["mem_total"] if d["mem_total"] else 0
    temp = d["temp"]
    parts = [
        f"<span {DIM}>cpu</span> <b><span foreground='{_color(cpu)}'>{cpu:.0f}%</span></b>",
        f"<span {DIM}>ram</span> <b><span foreground='{_color(mem)}'>{mem:.0f}%</span></b>",
    ]
    if temp is not None:
        parts.append(f"<b><span foreground='{_color(temp, 85, 75)}'>{temp:.0f}°</span></b>")
    text = "󰍛  " + "  ".join(parts)

    lines = ["<b>󰍛 Sistema</b>"]
    lines.append(f"CPU     {_bar(cpu)}  <b>{cpu:3.0f}%</b>  "
                 f"<span {DIM}>carga {d['load'][0]:.2f} {d['load'][1]:.2f} {d['load'][2]:.2f}</span>")
    lines.append(f"RAM     {_bar(mem)}  <b>{mem:3.0f}%</b>  "
                 f"<span {DIM}>{_gb(d['mem_used'])} de {_gb(d['mem_total'])}</span>")
    if d["swap_total"]:
        sp = 100 * d["swap_used"] / d["swap_total"]
        lines.append(f"Swap    {_bar(sp)}  <b>{sp:3.0f}%</b>  "
                     f"<span {DIM}>{_gb(d['swap_used'])} de {_gb(d['swap_total'])}</span>")
    dp = 100 * d["disk_used"] / d["disk_total"] if d["disk_total"] else 0
    lines.append(f"Disco   {_bar(dp)}  <b>{dp:3.0f}%</b>  "
                 f"<span {DIM}>{_gb(d['disk_free'])} libres de {_gb(d['disk_total'])}</span>")
    if d["temps"]:
        parts = []
        for k, v in d["temps"].items():
            label = "Micro" if "coretemp" in k else "SSD" if "nvme" in k else k.split(":")[0]
            parts.append(f"{label} <b><span foreground='{_color(v, 90, 80)}'>{v:.0f}°</span></b>")
        lines.append(f"Temp    <span {DIM}>" + " · ".join(parts[:4]) + "</span>")
    b = d["bat"]
    if b and b["cap"] is not None:
        est = {"Charging": "cargando", "Discharging": "con batería", "Full": "llena",
               "Not charging": "enchufada"}.get(b["status"], b["status"])
        w = f" · {b['power']:.1f} W" if b["power"] else ""
        lines.append(f"Batería <b>{b['cap']}%</b> {est}{w}")
    up = d["uptime"]
    lines.append(f"<span {DIM}>encendida hace {up // 86400}d {up % 86400 // 3600}h {up % 3600 // 60}m</span>")
    if d["top"]:
        lines.append(f"<span {DIM}>más RAM: " +
                     ", ".join(f"{n} {p:.0f}%" for n, p in d["top"]) + "</span>")
    lines.append(f"<span {DIM}>click: detalle en rolight</span>")

    worst = max(cpu, mem, temp or 0)
    cls = _sev(worst)
    return {"text": text, "tooltip": "\n".join(lines), "class": cls}


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "waybar"
    d = snapshot()
    if cmd == "waybar":
        print(json.dumps(waybar(d), ensure_ascii=False))
        return 0
    if cmd == "text":
        print(waybar(d)["tooltip"].replace("<span alpha='45%'>", "").replace("</span>", "")
              .replace("<b>", "").replace("</b>", "").replace("<span foreground='#A6E3A1'>", "")
              .replace("<span font_family='SF Mono' foreground='#A6E3A1'>", ""))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
