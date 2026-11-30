#!/usr/bin/env python3
"""Consumo de las suscripciones de IA (Claude Code y OpenCode).

Sirve a dos frentes con la misma lógica:

    usage.py waybar claude      # JSON para waybar (texto, tooltip, clase)
    usage.py waybar opencode
    usage.py json               # todo, para el modo «Consumo IA» de rolight
    usage.py text               # resumen legible en la terminal

Claude usa el mismo endpoint que la orden /usage de Claude Code (no oficial y
con límite de peticiones estricto: se cachea 4 minutos y ante un 429 se
devuelve lo último bueno). OpenCode usa el endpoint de las suscripciones Go
si hay una clave viva; si no, cae a los tokens que registró la propia CLI en
su base local.

Stdlib pura: urllib, sqlite3 y datetime.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

HOME = os.path.expanduser("~")
CACHE_DIR = os.path.join(HOME, ".cache", "rolight")
CACHE_FILE = os.path.join(CACHE_DIR, "usage.json")

CLAUDE_CREDS = os.path.join(HOME, ".claude", ".credentials.json")
OPENCODE_AUTH = os.path.join(HOME, ".local", "share", "opencode", "auth.json")
OPENCODE_ACCOUNT = os.path.join(HOME, ".local", "share", "opencode", "account.json")
OPENCODE_DB = os.path.join(HOME, ".local", "share", "opencode", "opencode.db")

CLAUDE_URL = "https://api.anthropic.com/api/oauth/usage"
GO_URL = "https://opencode.ai/zen/go/v1/usage"

# El endpoint de Claude devuelve 429 si se lo consulta seguido. claudebar usa
# 300 s; nosotros cacheamos 4 min y waybar consulta cada 5.
TTL = 240

GREEN, AMBER, ORANGE, RED = "#A6E3A1", "#F9E2AF", "#F5A97F", "#F8747E"
DIM = "alpha='45%'"
DAYS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")


# ── utilidades ───────────────────────────────────────────────────────

def _now() -> float:
    return time.time()


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _write_cache(cache):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f)
        os.replace(tmp, CACHE_FILE)
    except Exception:
        pass


def _http_json(url, headers, timeout=15):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _parse_iso(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def _fmt_left(iso):
    """Tiempo hasta el reinicio, corto: «2 h 12 m», «3 d 4 h», «ya»."""
    when = _parse_iso(iso)
    if not when:
        return ""
    now = dt.datetime.now(dt.timezone.utc)
    sec = (when - now).total_seconds()
    if sec <= 0:
        return "ya"
    m = int(sec // 60)
    if m < 60:
        return f"{m} m"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} h {m:02d} m" if m else f"{h} h"
    d, h = divmod(h, 24)
    return f"{d} d {h} h" if h else f"{d} d"


def _fmt_when(iso):
    """Hora local del reinicio: «21:40» o «mar 09:00»."""
    when = _parse_iso(iso)
    if not when:
        return ""
    local = when.astimezone()
    now = dt.datetime.now().astimezone()
    if local.date() == now.date():
        return local.strftime("%H:%M")
    return f"{DAYS[local.weekday()]} {local.day} {local.strftime('%H:%M')}"


def _fmt_tokens(n):
    n = float(n or 0)
    for unit, size in (("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if n >= size:
            val = n / size
            return f"{val:.1f}{unit}" if val < 100 else f"{val:.0f}{unit}"
    return str(int(n))


def _ses(n):
    n = int(n or 0)
    return f"{n} sesión" if n == 1 else f"{n} sesiones"


def _sev(pct):
    if pct >= 90:
        return "critical"
    if pct >= 75:
        return "high"
    if pct >= 50:
        return "mid"
    return "low"


def _color(pct):
    return {"low": GREEN, "mid": AMBER, "high": ORANGE, "critical": RED}[_sev(pct)]


def _gauge(pct, width=12):
    pct = max(0.0, min(100.0, float(pct or 0)))
    full = round(pct / 100 * width)
    return (f"<span font_family='SF Mono' foreground='{_color(pct)}'>{'█' * full}</span>"
            f"<span font_family='SF Mono' {DIM}>{'█' * (width - full)}</span>")


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


# ── Claude Code ──────────────────────────────────────────────────────

def _claude_token():
    creds = _read_json(CLAUDE_CREDS) or {}
    oauth = creds.get("claudeAiOauth") or {}
    return oauth.get("accessToken"), oauth.get("subscriptionType") or ""


def _claude_windows(raw):
    """Prefiere limits[] (trae los límites por modelo); si no, las claves viejas."""
    wins = []
    limits = raw.get("limits")
    if isinstance(limits, list) and limits:
        for lim in limits:
            kind = lim.get("kind")
            if kind == "session":
                label, short = "Sesión (5 h)", "5h"
            elif kind == "weekly_all":
                label, short = "Semana", "7d"
            elif kind == "weekly_scoped":
                model = ((lim.get("scope") or {}).get("model") or {}).get("display_name") or "Modelo"
                label, short = f"Semana · {model}", "7d"
            else:
                continue
            wins.append({"label": label, "short": short, "percent": lim.get("percent"),
                         "resets_at": lim.get("resets_at"), "severity": lim.get("severity")})
        if wins:
            return wins
    for key, label, short in (("five_hour", "Sesión (5 h)", "5h"),
                              ("seven_day", "Semana", "7d"),
                              ("seven_day_opus", "Semana · Opus", "opus")):
        w = raw.get(key)
        if isinstance(w, dict) and w.get("utilization") is not None:
            wins.append({"label": label, "short": short, "percent": w["utilization"],
                         "resets_at": w.get("resets_at"), "severity": None})
    return wins


def fetch_claude(force=False):
    cached = (_read_json(CACHE_FILE) or {}).get("claude") or {}
    if not force and cached and _now() - cached.get("at", 0) < TTL:
        return cached

    token, plan = _claude_token()
    if not token:
        return {"provider": "claude", "ok": False, "windows": [], "plan": plan,
                "error": "Sin sesión de Claude Code", "at": _now()}

    headers = {
        "Authorization": "Bearer " + token,
        "anthropic-beta": "oauth-2025-04-20",
        "User-Agent": "claude-code/2.1.332",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    try:
        raw = _http_json(CLAUDE_URL, headers)
        wins = _claude_windows(raw)
        extra = raw.get("extra_usage") or {}
        res = {"provider": "claude", "ok": bool(wins), "windows": wins, "plan": plan,
               "extra": {"enabled": bool(extra.get("is_enabled")),
                         "used": extra.get("used_credits"),
                         "limit": extra.get("monthly_limit")},
               "at": _now(), "stale": False}
    except Exception as e:  # 429, token vencido, red…
        code = getattr(e, "code", "")
        reason = f"HTTP {code}" if code else str(e)
        if cached:
            res = dict(cached, stale=True, error=reason)
        else:
            res = {"provider": "claude", "ok": False, "windows": [], "plan": plan,
                   "error": reason, "at": _now(), "stale": False}

    cache = _read_json(CACHE_FILE) or {}
    cache["claude"] = res
    _write_cache(cache)
    return res


# ── OpenCode Go / tokens locales ─────────────────────────────────────

def _opencode_keys():
    """Claves candidatas de opencode-go.

    La app guarda la credencial activa en la tabla `credential` de su base
    (`oc_sk_…`); `auth.json` y `account.json` son formatos viejos y sus claves
    suelen estar vencidas, así que van después como respaldo.
    """
    keys = []

    if os.path.exists(OPENCODE_DB):
        try:
            con = sqlite3.connect("file:%s?mode=ro" % OPENCODE_DB, uri=True)
            try:
                rows = con.execute(
                    "select value from credential where integration_id='opencode-go'"
                    " order by coalesce(active,0) desc, time_updated desc").fetchall()
            finally:
                con.close()
            for (value,) in rows:
                try:
                    cred = json.loads(value)
                except Exception:
                    continue
                if cred.get("key"):
                    keys.append(cred["key"])
        except Exception:
            pass

    auth = _read_json(OPENCODE_AUTH) or {}
    go = auth.get("opencode-go") or {}
    if go.get("key"):
        keys.append(go["key"])

    account = _read_json(OPENCODE_ACCOUNT) or {}
    for acc in (account.get("accounts") or {}).values():
        if acc.get("serviceID") == "opencode-go":
            cred = acc.get("credential") or {}
            if cred.get("key"):
                keys.append(cred["key"])

    out, seen = [], set()
    for k in keys:
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def _go_windows(raw):
    # La respuesta es {"usage": {...}} en algunos despliegues y plana en otros.
    body = raw.get("usage") if isinstance(raw.get("usage"), dict) else raw
    wins = []
    for key, label, short in (("rolling", "Rodante (5 h)", "5h"),
                              ("weekly", "Semana", "7d"),
                              ("monthly", "Mes", "mes")):
        w = body.get(key)
        if isinstance(w, dict) and w.get("percent") is not None:
            wins.append({"label": label, "short": short,
                         "percent": w.get("percent"),
                         "resets_at": w.get("resetsAt") or w.get("resets_at"),
                         "status": w.get("status")})
    return wins


def _local_stats():
    """Tokens que la CLI de OpenCode registró en su base (session_v2)."""
    if not os.path.exists(OPENCODE_DB):
        return None
    now = dt.datetime.now()
    month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = today - dt.timedelta(days=now.weekday())

    def ms(d):
        return int(d.timestamp() * 1000)

    def agg(since):
        con = sqlite3.connect("file:%s?mode=ro" % OPENCODE_DB, uri=True)
        try:
            row = con.execute(
                "select count(*), coalesce(sum(tokens_input),0), coalesce(sum(tokens_output),0),"
                " coalesce(sum(tokens_cache_read),0), coalesce(sum(tokens_cache_write),0),"
                " coalesce(sum(cost),0) from session_v2 where time_created >= ?",
                (ms(since),)).fetchone()
        finally:
            con.close()
        sessions, inp, out, cr, cw, cost = row
        return {"sessions": sessions, "input": inp, "output": out, "cache_read": cr,
                "cache_write": cw, "cost": cost, "tokens": inp + out + cr + cw}

    try:
        return {"today": agg(today), "week": agg(week), "month": agg(month)}
    except Exception:
        return None


def fetch_opencode(force=False):
    cached = (_read_json(CACHE_FILE) or {}).get("opencode") or {}
    if not force and cached and _now() - cached.get("at", 0) < TTL:
        return cached

    res = None
    last_error = ""
    for key in _opencode_keys():
        try:
            raw = _http_json(GO_URL, {
                "Authorization": "Bearer " + key,
                "Accept": "application/json",
                "User-Agent": "rolight-usage",
            }, timeout=12)
            wins = _go_windows(raw)
            if wins:
                res = {"provider": "opencode", "ok": True, "source": "go",
                       "windows": wins, "stats": _local_stats(), "at": _now(), "stale": False,
                       "plan": "OpenCode Go", "error": ""}
                break
        except urllib.error.HTTPError as e:
            last_error = "HTTP %s" % e.code
        except Exception as e:  # noqa: BLE001
            last_error = str(e)

    if res is None:
        local = _local_stats()
        if local:
            res = {"provider": "opencode", "ok": True, "source": "local",
                   "windows": [], "stats": local, "plan": "OpenCode",
                   "at": _now(), "stale": False,
                   "error": last_error}
        else:
            res = {"provider": "opencode", "ok": False, "source": "none",
                   "windows": [], "plan": "OpenCode", "at": _now(),
                   "stale": False, "error": last_error or "Sin datos de OpenCode"}

    cache = _read_json(CACHE_FILE) or {}
    cache["opencode"] = res
    _write_cache(cache)
    return res


# ── salida para waybar ───────────────────────────────────────────────

def _window(res, short):
    for w in res.get("windows") or []:
        if w.get("short") == short:
            return w
    return None


def _pct_span(pct, bold=True):
    txt = f"{float(pct):.0f}%"
    return f"<span foreground='{_color(pct)}'><b>{txt}</b></span>" if bold \
        else f"<span foreground='{_color(pct)}'>{txt}</span>"


def _worst(res):
    pcts = [w.get("percent") or 0 for w in res.get("windows") or [] if w.get("percent") is not None]
    if not pcts:
        return None
    return max(pcts)


def _label(short):
    return f"<span {DIM}>{short}</span> "


def waybar_claude(res=None):
    res = res or fetch_claude()
    if not res.get("ok"):
        tooltip = _esc("Claude Code: " + (res.get("error") or "sin datos"))
        return {"text": f"<span {DIM}>—</span>", "tooltip": tooltip, "class": "error"}

    session = _window(res, "5h")
    weekly = _window(res, "7d")
    parts = []
    if session and session.get("percent") is not None:
        parts.append(_label("5h") + _pct_span(session["percent"]))
    if weekly and weekly.get("percent") is not None:
        parts.append(_label("7d") + _pct_span(weekly["percent"]))
    text = "  ".join(parts) if parts else f"<span {DIM}>—</span>"

    lines = [f"<b>Claude Code</b> <span {DIM}>· {_esc((res.get('plan') or '').title() or 'plan')}</span>"]
    for w in res.get("windows") or []:
        pct = w.get("percent") or 0
        lines.append(f"{_esc(w['label']):<14} {_gauge(pct, 10)} "
                     f"<b><span foreground='{_color(pct)}'>{pct:4.0f}%</span></b>  "
                     f"<span {DIM}>reinicia {_fmt_when(w.get('resets_at'))} "
                     f"({_fmt_left(w.get('resets_at'))})</span>")
    if res.get("stale"):
        lines.append(f"<span foreground='{AMBER}'>sin actualizar: {_esc(res.get('error',''))}</span>")
    extra = res.get("extra") or {}
    if extra.get("enabled") and extra.get("limit"):
        lines.append(f"<span {DIM}>Extra: {extra.get('used') or 0:.2f} de {extra.get('limit')} USD</span>")
    lines.append(f"<span {DIM}>click: detalle en rolight</span>")
    worst = _worst(res)
    return {"text": text, "tooltip": "\n".join(lines),
            "class": _sev(worst) if worst is not None else "low"}


def waybar_opencode(res=None):
    res = res or fetch_opencode()
    if not res.get("ok"):
        return {"text": f"<span {DIM}>󰆍 —</span>",
                "tooltip": _esc("OpenCode: " + (res.get("error") or "sin datos")),
                "class": "error"}

    if res.get("source") == "go":
        parts = []
        for short in ("5h", "7d", "mes"):
            w = _window(res, short)
            if w and w.get("percent") is not None:
                parts.append(_label(short) + _pct_span(w["percent"]))
        text = "  ".join(parts) if parts else f"<span {DIM}>—</span>"
        lines = [f"<b>OpenCode Go</b> <span {DIM}>· suscripción</span>"]
        for w in res.get("windows") or []:
            pct = w.get("percent") or 0
            notes = []
            if w.get("status") == "rate-limited":
                notes.append(f"<span foreground='{RED}'>limitado</span>")
            notes.append(f"<span {DIM}>reinicia {_fmt_when(w.get('resets_at'))} "
                         f"({_fmt_left(w.get('resets_at'))})</span>")
            lines.append(f"{_esc(w['label']):<14} {_gauge(pct, 10)} "
                         f"<b><span foreground='{_color(pct)}'>{pct:4.0f}%</span></b>  "
                         + "  ".join(notes))
        st = (res.get("stats") or {}).get("month") or {}
        if st.get("tokens"):
            lines.append(f"<span {DIM}>tokens locales este mes: <b>{_fmt_tokens(st.get('tokens'))}</b> "
                         f"· hoy {_fmt_tokens(((res.get('stats') or {}).get('today') or {}).get('tokens'))}</span>")
        worst = _worst(res)
        cls = _sev(worst) if worst is not None else "low"
    else:
        month = (res.get("stats") or {}).get("month") or {}
        today = (res.get("stats") or {}).get("today") or {}
        text = f"<b>{_fmt_tokens(month.get('tokens'))}</b><span {DIM}> tok/mes</span>"
        lines = ["<b>OpenCode</b> <span " + DIM + ">· tokens locales</span>",
                 f"Hoy      <b>{_fmt_tokens(today.get('tokens'))}</b> tokens "
                 f"<span {DIM}>· {_ses(today.get('sessions'))}</span>",
                 f"Semana   <b>{_fmt_tokens((res.get('stats') or {}).get('week', {}).get('tokens'))}</b> tokens",
                 f"Mes      <b>{_fmt_tokens(month.get('tokens'))}</b> tokens "
                 f"<span {DIM}>· {_ses(month.get('sessions'))}</span>",
                 f"<span {DIM}>entrada {_fmt_tokens(month.get('input'))} · salida "
                 f"{_fmt_tokens(month.get('output'))} · caché {_fmt_tokens(month.get('cache_read'))}</span>"]
        if res.get("error"):
            lines.append(f"<span {DIM}>Go sin credencial válida ({_esc(res['error'])}): "
                         f"mostrando lo registrado localmente</span>")
        lines.append(f"<span {DIM}>click: detalle en rolight</span>")
        cls = "low"

    return {"text": text, "tooltip": "\n".join(lines), "class": cls}


# ── resumen para rolight / terminal ──────────────────────────────────

def report(force=False):
    return {"claude": fetch_claude(force), "opencode": fetch_opencode(force),
            "at": _now()}


def card_markup(rep):
    """Tarjeta de rolight: una sección por proveedor, con barras y reinicios."""
    lines = []
    claude = rep.get("claude") or {}
    lines.append(f"<b>󰚩 Claude Code</b>  <span {DIM}>"
                 f"{(claude.get('plan') or 'plan').title()}"
                 f"{' · sin actualizar' if claude.get('stale') else ''}</span>")
    if claude.get("ok"):
        for w in claude.get("windows") or []:
            pct = w.get("percent") or 0
            lines.append(f"{_esc(w['label']):<15} {_gauge(pct, 14)} "
                         f"<b><span foreground='{_color(pct)}'>{pct:4.0f}%</span></b>  "
                         f"<span {DIM}>{_fmt_left(w.get('resets_at'))} "
                         f"({_fmt_when(w.get('resets_at'))})</span>")
    else:
        lines.append(f"<span foreground='{RED}'>  {_esc(claude.get('error') or 'sin datos')}</span>")

    lines.append("")
    oc = rep.get("opencode") or {}
    if oc.get("source") == "go":
        lines.append(f"<b>󰆍 OpenCode Go</b>  <span {DIM}>suscripción</span>")
        for w in oc.get("windows") or []:
            pct = w.get("percent") or 0
            extra = " · limitado" if w.get("status") == "rate-limited" else ""
            lines.append(f"{_esc(w['label']):<15} {_gauge(pct, 14)} "
                         f"<b><span foreground='{_color(pct)}'>{pct:4.0f}%</span></b>  "
                         f"<span {DIM}>{_fmt_left(w.get('resets_at'))}{extra}</span>")
        st = (oc.get("stats") or {}).get("month") or {}
        if st.get("tokens"):
            lines.append(f"<span {DIM}>tokens locales: hoy "
                         f"{_fmt_tokens(((oc.get('stats') or {}).get('today') or {}).get('tokens'))} · "
                         f"mes {_fmt_tokens(st.get('tokens'))} ({_ses(st.get('sessions'))})</span>")
    elif oc.get("stats"):
        st = oc["stats"]
        lines.append(f"<b>󰆍 OpenCode</b>  <span {DIM}>tokens registrados</span>")
        for label, key in (("Hoy", "today"), ("Semana", "week"), ("Mes", "month")):
            d = st.get(key) or {}
            lines.append(f"{label:<15} <b>{_fmt_tokens(d.get('tokens'))}</b> tokens  "
                         f"<span {DIM}>{_ses(d.get('sessions'))} · "
                         f"entrada {_fmt_tokens(d.get('input'))} · salida {_fmt_tokens(d.get('output'))}</span>")
        if oc.get("error"):
            lines.append(f"<span {DIM}>Go sin credencial válida ({_esc(oc['error'])}); "
                         f"se muestran los tokens locales.</span>")
    else:
        lines.append(f"<span foreground='{RED}'>󰆍 OpenCode: {_esc(oc.get('error') or 'sin datos')}</span>")

    stamp = dt.datetime.fromtimestamp(rep.get("at") or _now()).strftime("%H:%M")
    lines.append(f"\n<span {DIM}>actualizado {stamp}</span>")
    return "\n".join(lines)


def text_summary(rep):
    out = []
    claude = rep.get("claude") or {}
    out.append(f"Claude Code ({(claude.get('plan') or 'plan').title()}):")
    if claude.get("ok"):
        for w in claude.get("windows") or []:
            out.append(f"  {w['label']:<16} {w.get('percent', 0):.0f}%  "
                       f"reinicia {_fmt_when(w.get('resets_at'))} ({_fmt_left(w.get('resets_at'))})")
    else:
        out.append(f"  error: {claude.get('error')}")
    oc = rep.get("opencode") or {}
    out.append("OpenCode:")
    if oc.get("source") == "go":
        for w in oc.get("windows") or []:
            out.append(f"  {w['label']:<16} {w.get('percent', 0):.0f}%  "
                       f"reinicia {_fmt_when(w.get('resets_at'))} ({_fmt_left(w.get('resets_at'))})")
    elif oc.get("stats"):
        st = oc["stats"]
        out.append(f"  hoy    {_fmt_tokens(st['today']['tokens'])} tokens")
        out.append(f"  semana {_fmt_tokens(st['week']['tokens'])} tokens")
        out.append(f"  mes    {_fmt_tokens(st['month']['tokens'])} tokens")
    else:
        out.append(f"  error: {oc.get('error')}")
    return "\n".join(out)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "json"
    if cmd == "waybar":
        which = argv[2] if len(argv) > 2 else "claude"
        data = waybar_claude() if which == "claude" else waybar_opencode()
        print(json.dumps(data, ensure_ascii=False))
        return 0
    if cmd == "json":
        print(json.dumps(report(), ensure_ascii=False))
        return 0
    if cmd == "text":
        print(text_summary(report()))
        return 0
    if cmd == "refresh":
        report(force=True)
        print("ok")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
