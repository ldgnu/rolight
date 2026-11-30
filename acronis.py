#!/usr/bin/env python3
"""Estado de los backups de Acronis (vía Prometheus de Grafana).

    acronis.py waybar   # JSON para waybar
    acronis.py json
    acronis.py text
    acronis.py open     # abre el dashboard en el navegador

Muestra la cobertura de VMs (OK/total), los fallos, las alertas por tipo y el
estado del último reporte. Sin rojo: verde si está todo bien, ámbar si no.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse

import grafana

CACHE = os.path.join(os.path.expanduser("~"), ".cache", "rolight", "acronis-cache.json")
TTL = 120
DASHBOARD = "acronis-backup-status"

GREEN, AMBER, ORANGE = "#A6E3A1", "#F9E2AF", "#F5A97F"
DIM = "alpha='45%'"


def _q(url, token, uid, expr):
    return grafana._prom_query(url, token, uid, expr)


def _vm_alerts(url, token, uid):
    qs = urllib.parse.urlencode({"query": "acronis_backup_vm_alert == 1"})
    data = grafana._prom_get(url, token, uid, "/api/v1/query?" + qs)
    out = []
    for r in (data.get("data") or {}).get("result") or []:
        m = r.get("metric") or {}
        out.append({
            "vm": m.get("vm") or m.get("plan") or "—",
            "plan": m.get("plan") or "",
            "vcenter": m.get("vcenter") or "",
            "severity": (m.get("severity") or "warning").lower(),
            "type": m.get("alert_type") or "",
            "detail": m.get("detail") or "",
            "fecha": m.get("fecha") or "",
        })
    order = {"critical": 0, "error": 1, "warning": 2}
    out.sort(key=lambda a: (order.get(a["severity"], 3), a["vm"].lower()))
    return out


def _ago(sec):
    sec = max(0, int(sec))
    if sec < 3600:
        return f"{sec // 60} m"
    if sec < 86400:
        return f"{sec // 3600} h {sec % 3600 // 60} m"
    return f"{sec // 86400} d {sec % 86400 // 3600} h"


def fetch(force=False):
    if not force and os.path.exists(CACHE):
        try:
            c = json.load(open(CACHE, encoding="utf-8"))
            if time.time() - c.get("at", 0) < TTL:
                return c
        except Exception:
            pass

    url, token = grafana._conf()
    res = {"ok": False, "url": url, "dashboard": DASHBOARD, "at": time.time(),
           "error": "", "ds": False, "hp": {}, "ep": {}, "ok_total": 0, "total": 0,
           "failed": 0, "critical": 0, "errors": 0, "warnings": 0, "replica": 0,
           "space": 0, "db": 0, "report_ok": False, "report_age": 0,
           "vm_alerts": []}
    uid = grafana._prom_uid(url, token) if url and token else ""
    if not uid:
        res["error"] = "sin Prometheus en Grafana"
        return res

    try:
        hp_ok = _q(url, token, uid, 'acronis_backup_vms_ok{vcenter="HP"}')
        hp_tot = _q(url, token, uid, 'acronis_backup_vms_total{vcenter="HP"}')
        ep_ok = _q(url, token, uid, 'acronis_backup_vms_ok{vcenter="EP"}')
        ep_tot = _q(url, token, uid, 'acronis_backup_vms_total{vcenter="EP"}')
        res.update(
            ok=True, ds=True,
            hp={"ok": int(hp_ok), "total": int(hp_tot)},
            ep={"ok": int(ep_ok), "total": int(ep_tot)},
            ok_total=int(hp_ok + ep_ok), total=int(hp_tot + ep_tot),
            failed=int(hp_tot + ep_tot - hp_ok - ep_ok),
            critical=int(_q(url, token, uid, "acronis_backup_critical")),
            errors=int(_q(url, token, uid, 'sum(acronis_backup_alerts{severity="error"})')),
            warnings=int(_q(url, token, uid, 'sum(acronis_backup_alerts{severity="warning"})')),
            replica=int(_q(url, token, uid, "acronis_replica_alerts")),
            space=int(_q(url, token, uid, "acronis_space_alerts")),
            db=int(_q(url, token, uid, "acronis_db_alerts")),
            report_ok=_q(url, token, uid, "acronis_report_success") >= 1,
        )
        last = _q(url, token, uid, "acronis_report_last_run_timestamp")
        res["report_age"] = time.time() - last if last else 0
        res["vm_alerts"] = _vm_alerts(url, token, uid)
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "code", "")
        res["error"] = f"HTTP {code}" if code else str(e)

    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        json.dump(res, open(CACHE, "w", encoding="utf-8"))
    except Exception:
        pass
    return res


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _bad(res):
    return (res["failed"] > 0 or res["critical"] > 0 or res["errors"] > 0
            or not res["report_ok"] or res["replica"] > 0 or res["space"] > 0 or res["db"] > 0)


def waybar(res=None):
    res = res or fetch()
    if not res.get("ok"):
        return {"text": f"<span {DIM}>—</span>",
                "tooltip": "Acronis: " + (res.get("error") or "sin datos"),
                "class": "error"}

    bad = _bad(res)
    color = AMBER if bad else GREEN
    text = (f"<span foreground='{color}'>󰆓 <b>{res['ok_total']}/{res['total']}</b></span>"
            f"<span {DIM}> backups</span>")

    lines = [f"<b>󰆓 Acronis</b>  <span {DIM}>VMware · HP y EP</span>"]
    lines.append(f"HP  <b>{res['hp']['ok']}/{res['hp']['total']}</b> "
                 f"<span {DIM}>({res['hp']['total'] - res['hp']['ok']} con fallos)</span>  ·  "
                 f"EP  <b>{res['ep']['ok']}/{res['ep']['total']}</b> "
                 f"<span {DIM}>({res['ep']['total'] - res['ep']['ok']} con fallos)</span>")
    lines.append(f"Alertas  <b>{res['errors']}</b> errores · <b>{res['critical']}</b> críticos · "
                 f"<b>{res['warnings']}</b> avisos")
    lines.append(f"<span {DIM}>Réplicas {res['replica']} · Espacio {res['space']} · "
                 f"BBDD {res['db']}</span>")
    rep = "OK" if res["report_ok"] else "falló"
    lines.append(f"Reporte  <b>{rep}</b> <span {DIM}>· hace {_ago(res['report_age'])}</span>")

    alerts = res.get("vm_alerts") or []
    if alerts:
        lines.append(f"<b>VMs con alertas</b> <span {DIM}>({len(alerts)})</span>")
        for a in alerts[:6]:
            c = ORANGE if a["severity"] in ("critical", "error") else AMBER
            lines.append(f"<span foreground='{c}'>●</span> <b>{_esc(a['vm'])}</b> "
                         f"<span {DIM}>{_esc(a['vcenter'])} · {a['severity']} · {_esc(a['fecha'])}</span>")
        if len(alerts) > 6:
            lines.append(f"<span {DIM}>… y {len(alerts) - 6} más</span>")
    lines.append(f"<span {DIM}>click: detalle en rolight · der: abrir dashboard</span>")
    return {"text": text, "tooltip": "\n".join(lines), "class": "warning" if bad else "ok"}


def card_markup(res):
    lines = [f"<b>󰆓 Acronis</b>  <span {DIM}>backups de VMware</span>"]
    if not res.get("ok"):
        lines.append(f"<span foreground='{AMBER}'>{_esc(res.get('error') or 'sin datos')}</span>")
        return "\n".join(lines)

    lines.append(f"HP  <b>{res['hp']['ok']}/{res['hp']['total']}</b>  ·  "
                 f"EP  <b>{res['ep']['ok']}/{res['ep']['total']}</b>  ·  "
                 f"Total <b>{res['ok_total']}/{res['total']}</b>")
    lines.append(f"Alertas  <b>{res['errors']}</b> errores · <b>{res['critical']}</b> críticos · "
                 f"<b>{res['warnings']}</b> avisos · "
                 f"<span {DIM}>réplicas {res['replica']} · espacio {res['space']} · BBDD {res['db']}</span>")
    rep = "OK" if res["report_ok"] else "falló"
    lines.append(f"Reporte  <b>{rep}</b>  <span {DIM}>hace {_ago(res['report_age'])}</span>")
    alerts = res.get("vm_alerts") or []
    if alerts:
        lines.append("")
        lines.append(f"<b>VMs con alertas</b>  <span {DIM}>{len(alerts)}</span>")
        for a in alerts[:10]:
            c = ORANGE if a["severity"] in ("critical", "error") else AMBER
            lines.append(f"<span foreground='{c}'>●</span> <b>{_esc(a['vm'])}</b>  "
                         f"<span {DIM}>{_esc(a['plan'])} · {_esc(a['vcenter'])} · "
                         f"{a['severity']} · {_esc(a['fecha'])}</span>")
        if len(alerts) > 12:
            lines.append(f"<span {DIM}>… y {len(alerts) - 10} más</span>")
    stamp = time.strftime("%H:%M", time.localtime(res.get("at") or time.time()))
    lines.append(f"\n<span {DIM}>actualizado {stamp}</span>")
    return "\n".join(lines)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "waybar"
    if cmd == "waybar":
        print(json.dumps(waybar(), ensure_ascii=False))
    elif cmd == "json":
        print(json.dumps(fetch(), ensure_ascii=False))
    elif cmd == "text":
        r = fetch()
        print(f"Acronis: {r['ok_total']}/{r['total']} VMs OK · {r['failed']} con fallos")
        for a in r["vm_alerts"]:
            print(f"  [{a['severity']}] {a['vm']} ({a['vcenter']}) {a['fecha']}")
    elif cmd == "open":
        url, _ = grafana._conf()
        import subprocess
        subprocess.Popen(["xdg-open", f"{url.rstrip('/')}/d/{DASHBOARD}"])
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv))
