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


def _prom_uid(url, token):
    """UID del datasource Prometheus que usa Grafana."""
    try:
        for d in _get(url, token, "/api/datasources"):
            if d.get("type") == "prometheus" and d.get("uid"):
                return d["uid"]
    except Exception:
        pass
    return ""


def _prom_get(url, token, uid, path, timeout=15):
    return _get(url, token, f"/api/datasources/proxy/uid/{uid}{path}", timeout=timeout)


def _prom_query(url, token, uid, expr):
    import urllib.parse
    data = _prom_get(url, token, uid, "/api/v1/query?" + urllib.parse.urlencode({"query": expr}))
    res = (data.get("data") or {}).get("result") or []
    return float(res[0]["value"][1]) if res else 0.0


def fetch(force=False):
    if not force and os.path.exists(CACHE):
        try:
            c = json.load(open(CACHE, encoding="utf-8"))
            if time.time() - c.get("at", 0) < TTL:
                return c
        except Exception:
            pass
    url, token = _conf()
    res = {"ok": False, "url": url, "alerts": [], "count": 0, "critical": 0, "warning": 0,
           "info": 0, "down": 0, "targets": 0, "certs": 0, "source": "",
           "at": time.time(), "error": ""}
    if not url or not token:
        res["error"] = "falta ~/.config/rolight/grafana.env"
        return res

    uid = _prom_uid(url, token)
    res["ds"] = {"ok": False, "status": "sin datasource", "message": "no hay Prometheus"}
    if uid:
        try:
            h = _get(url, token, f"/api/datasources/uid/{uid}/health", timeout=8)
            res["ds"] = {"ok": h.get("status") == "OK", "status": h.get("status", ""),
                         "message": h.get("message", "")}
        except Exception as e:  # noqa: BLE001
            res["ds"] = {"ok": False, "status": "error", "message": str(e)}
    try:
        if uid:
            # Prometheus es la fuente real de las reglas de alerta de este Grafana.
            raw = _prom_get(url, token, uid, "/api/v1/alerts")
            raw_alerts = (raw.get("data") or {}).get("alerts") or []
            res["source"] = "prometheus"
        else:
            raw_alerts = _get(url, token, "/api/alertmanager/grafana/api/v2/alerts")
            res["source"] = "alertmanager"
            raw_alerts = [{"labels": a.get("labels"), "annotations": a.get("annotations"),
                           "startsAt": a.get("startsAt"), "state": "firing"} for a in raw_alerts or []]

        alerts = []
        for a in raw_alerts or []:
            if (a.get("state") or "firing") not in ("firing",):
                continue
            labels = a.get("labels") or {}
            sev = (labels.get("severity") or "info").lower()
            alerts.append({
                "name": labels.get("alertname") or "Alerta",
                "severity": sev if sev in ("critical", "warning", "info") else "info",
                "instance": labels.get("instance") or labels.get("url") or labels.get("job") or "",
                "summary": (a.get("annotations") or {}).get("summary") or "",
                "since": a.get("activeAt") or a.get("startsAt") or "",
                "ago": _ago(a.get("activeAt") or a.get("startsAt")),
            })
        alerts.sort(key=lambda x: ({"critical": 0, "warning": 1, "info": 2}[x["severity"]],
                                   x["name"].lower()))
        res.update(ok=True, alerts=alerts, count=len(alerts),
                   critical=sum(1 for a in alerts if a["severity"] == "critical"),
                   warning=sum(1 for a in alerts if a["severity"] == "warning"),
                   info=sum(1 for a in alerts if a["severity"] == "info"))

        if uid:
            try:
                res["history7"] = _prom_range(url, token, uid,
                                              'sum(ALERTS{alertstate="firing"})', 7)
                res["history30"] = _prom_range(url, token, uid,
                                               'sum(ALERTS{alertstate="firing"})', 30)
            except Exception:
                pass
            try:
                res["targets"] = int(_prom_query(url, token, uid, "count(up)"))
                res["down"] = int(_prom_query(url, token, uid, "count(up==0)"))
                res["certs"] = int(_prom_query(
                    url, token, uid, "count(probe_ssl_earliest_cert_expiry - time() < 86400*7)"))
            except Exception:
                pass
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
    ds = res.get("ds") or {}
    if not ds.get("ok", True):
        msg = res.get("error") or ds.get("message") or ds.get("status") or ""
        return {"text": f"<span foreground='{AMBER}'>sin datos</span>",
                "tooltip": (f"<b>Grafana</b> <span {DIM}>· {host}</span>\n"
                            f"<span foreground='{AMBER}'>Prometheus no responde</span>\n"
                            f"<span {DIM}>{_esc(msg)}</span>\n"
                            f"<span {DIM}>click: detalle en rolight</span>"),
                "class": "warning"}
    if not res.get("ok"):
        return {"text": f"<span {DIM}>—</span>",
                "tooltip": "Grafana: " + (res.get("error") or "sin datos"),
                "class": "error"}
    down = res.get("down") or 0
    crit = [a for a in res.get("alerts", []) if a["severity"] == "critical"
            and _within(a["since"], 48)]
    n = len(crit)
    if n == 0 and down == 0:
        text = f"<span foreground='{GREEN}'><b>OK</b></span>"
        lines = [f"<b>Grafana</b> <span {DIM}>· {host}</span>",
                 f"<span foreground='{GREEN}'>Sin alertas críticas</span>"]
        cls = "ok"
    elif n == 0:
        text = f"<b><span foreground='{AMBER}'>{down}</span></b> <span {DIM}>caídos</span>"
        lines = [f"<b>Grafana</b> <span {DIM}>· {host}</span>",
                 f"<b><span foreground='{AMBER}'>{down} targets caídos</span></b> "
                 f"<span {DIM}>de {res.get('targets', 0)}</span>"]
        cls = "warning"
    else:
        text = f"<b><span foreground='{AMBER}'>{n}</span></b> <span {DIM}>críticas 48h</span>"
        lines = [f"<b>Grafana</b> <span {DIM}>· {host}</span>",
                 f"<b><span foreground='{AMBER}'>{n} críticas en las últimas 48 h</span></b> "
                 f"<span {DIM}>· {res['warning']} avisos no se muestran</span>"]
        grupos = _grouped(crit)
        for g in grupos[:8]:
            veces = f" ×{g['count']}" if g["count"] > 1 else ""
            inst = f" · {_esc(g['instance'])}" if g["instance"] else ""
            lines.append(f"<span foreground='{AMBER}'>●</span> <b>{_esc(g['name'])}{veces}</b> "
                         f"<span {DIM}>{inst.lstrip(' · ')}</span>")
        if len(grupos) > 8:
            lines.append(f"<span {DIM}>… y {len(grupos) - 8} tipos más</span>")
        cls = "warning"
    if res.get("history7"):
        lines.append(f"<span {DIM}>alertas/día {_spark(res['history7'])}</span>")
    if res.get("targets"):
        extra = f"targets {res['targets']} · {down} caídos"
        if res.get("certs"):
            extra += f" · {res['certs']} certs ≤ 7 días"
        lines.append(f"<span {DIM}>{extra}</span>")
    lines.append(f"<span {DIM}>click: detalle en rolight · der: abrir Grafana</span>")
    return {"text": text, "tooltip": "\n".join(lines), "class": cls}


def _prom_range(url, token, uid, expr, days):
    import urllib.parse
    end = int(time.time())
    start = end - days * 86400
    q = urllib.parse.urlencode({"query": expr, "start": start, "end": end, "step": 86400})
    data = _prom_get(url, token, uid, "/api/v1/query_range?" + q, timeout=25)
    res = (data.get("data") or {}).get("result") or []
    vals = [float(v[1]) for v in (res[0].get("values") or [])] if res else []
    if not vals:
        return [0] * days
    return [int(round(v)) for v in vals[-days:]]


def _spark(vals):
    chars = "▁▂▃▄▅▆▇█"
    vals = [max(0, int(v)) for v in vals] or [0]
    mx = max(vals) or 1
    return "".join(chars[min(7, int(v / mx * 7))] for v in vals)


def _within(iso, hours=48):
    """¿La alerta empezó dentro de las últimas `hours` horas?"""
    try:
        when = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return (dt.datetime.now(dt.timezone.utc) - when).total_seconds() <= hours * 3600
    except Exception:
        return False


def _grouped(alerts):
    """Agrupa por alertname+severidad: «ExporterWindowsSinMetricas ×8»."""
    g = {}
    for a in alerts:
        k = (a["severity"], a["name"])
        item = g.setdefault(k, {"name": a["name"], "severity": a["severity"],
                                "count": 0, "instance": a["instance"], "ago": a["ago"]})
        item["count"] += 1
    order = {"critical": 0, "warning": 1, "info": 2}
    return sorted(g.values(), key=lambda x: (order[x["severity"]], -x["count"], x["name"].lower()))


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
        crit = [a for a in res["alerts"] if a["severity"] == "critical"
                and _within(a["since"], 48)]
        lines.append(f"<b><span foreground='{AMBER}'>{len(crit)} críticas · últimas 48 h</span></b>  "
                     f"<span {DIM}>{res['warning']} avisos no se muestran</span>")
        grupos = _grouped(crit)
        for g in grupos[:14]:
            veces = f" ×{g['count']}" if g["count"] > 1 else ""
            extra = f" · {_esc(g['instance'])}" if g["instance"] else ""
            lines.append(f"<span foreground='{AMBER}'>●</span> <b>{_esc(g['name'])}{veces}</b>  "
                         f"<span {DIM}>{extra.lstrip(' · ')} · hace {g['ago']}</span>")
        if len(grupos) > 14:
            lines.append(f"<span {DIM}>… y {len(grupos) - 14} tipos más</span>")
    if res.get("history7"):
        lines.append("")
        lines.append(f"<b>Alertas por día</b>  <span {DIM}>7 d</span>  "
                     f"<span foreground='{AMBER}' font_family='SF Mono'>{_spark(res['history7'])}</span>")
    if res.get("history30"):
        lines.append(f"<span {DIM}>30 d</span>  "
                     f"<span foreground='{AMBER}' font_family='SF Mono'>{_spark(res['history30'])}</span>")
    if res.get("targets"):
        lines.append(f"<span {DIM}>targets {res['targets']} · {res.get('down', 0)} caídos · "
                     f"{res.get('certs', 0)} certs ≤ 7 días</span>")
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
