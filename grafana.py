#!/usr/bin/env python3
"""Estado de Grafana para waybar y rolight.

Lee la URL y un token de solo lectura de `~/.config/rolight/grafana.env`
(GRAFANA_URL=… / GRAFANA_TOKEN=…), o de las variables de entorno. Muestra lo
más importante: las alertas que están sonando.

    grafana.py waybar    # JSON para waybar
    grafana.py text
    grafana.py json
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import time
import urllib.request

HOME = os.path.expanduser("~")
CONF = os.path.join(HOME, ".config", "rolight", "grafana.env")
CACHE = os.path.join(HOME, ".cache", "rolight", "grafana-cache.json")
TTL = 60

GREEN, AMBER, ORANGE, RED = "#A6E3A1", "#F9E2AF", "#F5A97F", "#F8747E"
DIM = "alpha='45%'"


def _conf():
    url = os.environ.get("GRAFANA_URL", "")
    token = os.environ.get("GRAFANA_TOKEN", "")
    if (not url or not token) and os.path.exists(CONF):
        try:
            for line in open(CONF, encoding="utf-8"):
                if line.startswith("GRAFANA_URL="):
                    url = line.split("=", 1)[1].strip().strip('"\'')
                elif line.startswith("GRAFANA_TOKEN="):
                    token = line.split("=", 1)[1].strip().strip('"\'')
        except Exception:
            pass
    return url.rstrip("/"), token


def _get(url, token, path, timeout=8):
    req = urllib.request.Request(url + path, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
        "User-Agent": "rolight-grafana",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _ago(iso):
    try:
        when = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        sec = (dt.datetime.now(dt.timezone.utc) - when).total_seconds()
    except Exception:
        return ""
    if sec < 60:
        return "recién"
    if sec < 3600:
        return f"{int(sec // 60)} m"
    if sec < 86400:
        return f"{int(sec // 3600)} h"
    return f"{int(sec // 86400)} d"


def fetch(force=False):
    if not force and os.path.exists(CACHE):
        try:
            c = json.load(open(CACHE, encoding="utf-8"))
            if time.time() - c.get("at", 0) < TTL:
                return c
        except Exception:
            pass
    url, token = _conf()
    res = {"ok": False, "url": url, "alerts": [], "count": 0,
           "critical": 0, "warning": 0, "info": 0, "at": time.time(), "error": ""}
    if not url or not token:
        res["error"] = "falta ~/.config/rolight/grafana.env"
        return res
    try:
        raw = _get(url, token, "/api/alertmanager/grafana/api/v2/alerts")
        alerts = []
        for a in raw or []:
            labels = a.get("labels") or {}
            status = (a.get("status") or {}).get("state", "active")
            if status != "active":
                continue
            sev = (labels.get("severity") or "info").lower()
            alerts.append({
                "name": labels.get("alertname") or "Alerta",
                "severity": sev if sev in ("critical", "warning", "info") else "info",
                "instance": labels.get("instance") or labels.get("job") or "",
                "summary": (a.get("annotations") or {}).get("summary") or "",
                "since": a.get("startsAt") or "",
                "ago": _ago(a.get("startsAt")),
            })
        alerts.sort(key=lambda x: ({"critical": 0, "warning": 1, "info": 2}[x["severity"]],
                                   x["name"].lower()))
        res.update(ok=True, alerts=alerts, count=len(alerts),
                   critical=sum(1 for a in alerts if a["severity"] == "critical"),
                   warning=sum(1 for a in alerts if a["severity"] == "warning"),
                   info=sum(1 for a in alerts if a["severity"] == "info"))
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "code", "")
        res["error"] = f"HTTP {code}" if code else str(e)
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        json.dump(res, open(CACHE, "w", encoding="utf-8"))
    except Exception:
        pass
    return res


def waybar(res=None):
    res = res or fetch()
    host = res.get("url", "").replace("http://", "").replace("https://", "")
    if not res.get("ok"):
        return {"text": f"<span {DIM}>—</span>",
                "tooltip": "Grafana: " + (res.get("error") or "sin datos"),
                "class": "error"}
    n = res["count"]
    if n == 0:
        text = f"<span foreground='{GREEN}'><b>OK</b></span>"
        lines = [f"<b>Grafana</b> <span {DIM}>· {host}</span>",
                 f"<span foreground='{GREEN}'>Sin alertas activas</span>"]
        cls = "ok"
    else:
        color = RED if res["critical"] else ORANGE if res["warning"] else AMBER
        text = f"<b><span foreground='{color}'>{n}</span></b> <span {DIM}>alertas</span>"
        lines = [f"<b>Grafana</b> <span {DIM}>· {host}</span>",
                 f"<span foreground='{color}'><b>{n} alertas activas</b></span> "
                 f"<span {DIM}>· {res['critical']} críticas · {res['warning']} avisos</span>"]
        for a in res["alerts"][:8]:
            c = RED if a["severity"] == "critical" else AMBER if a["severity"] == "warning" else ORANGE
            lines.append(f"<span foreground='{c}'>●</span> <b>{_esc(a['name'])}</b> "
                         f"<span {DIM}>{a['severity']} · {a['ago']}{' · ' + _esc(a['instance']) if a['instance'] else ''}</span>")
        if n > 8:
            lines.append(f"<span {DIM}>… y {n - 8} más</span>")
        cls = "critical" if res["critical"] else "warning"
    lines.append(f"<span {DIM}>click: detalle en rolight · der: abrir Grafana</span>")
    return {"text": text, "tooltip": "\n".join(lines), "class": cls}


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def card_markup(res):
    host = res.get("url", "")
    lines = [f"<b>Grafana</b>  <span {DIM}>{_esc(host)}</span>"]
    if not res.get("ok"):
        lines.append(f"<span foreground='{RED}'>{_esc(res.get('error') or 'sin datos')}</span>")
    elif not res["count"]:
        lines.append(f"<span foreground='{GREEN}'><b>Sin alertas activas</b></span>")
    else:
        lines.append(f"<b>{res['count']} alertas activas</b>  "
                     f"<span {DIM}>{res['critical']} críticas · {res['warning']} avisos · {res['info']} info</span>")
        for a in res["alerts"][:14]:
            c = RED if a["severity"] == "critical" else AMBER if a["severity"] == "warning" else ORANGE
            extra = f" · {_esc(a['instance'])}" if a["instance"] else ""
            lines.append(f"<span foreground='{c}'>●</span> <b>{_esc(a['name'])}</b>  "
                         f"<span {DIM}>{a['severity']}{extra} · hace {a['ago']}</span>")
        if res["count"] > 14:
            lines.append(f"<span {DIM}>… y {res['count'] - 14} más</span>")
    stamp = dt.datetime.fromtimestamp(res.get("at") or time.time()).strftime("%H:%M")
    lines.append(f"\n<span {DIM}>actualizado {stamp}</span>")
    return "\n".join(lines)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "waybar"
    if cmd == "waybar":
        print(json.dumps(waybar(), ensure_ascii=False))
    elif cmd == "json":
        print(json.dumps(fetch(), ensure_ascii=False))
    elif cmd == "open":
        url, _ = _conf()
        path = argv[2] if len(argv) > 2 else "/alerting/list"
        subprocess.Popen(["xdg-open", url + path])
    elif cmd == "text":
        r = fetch()
        print(f"Grafana {r['url']}: {r['count']} alertas activas")
        for a in r["alerts"]:
            print(f"  [{a['severity']}] {a['name']} ({a['instance']}) hace {a['ago']}")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv))
