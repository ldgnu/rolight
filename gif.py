#!/usr/bin/env python3
"""Buscador de GIFs (Giphy) para rolight.

La clave va en `~/.config/rolight/giphy.env` (GIPHY_API_KEY=…) o en la variable
de entorno. Se saca gratis en https://developers.giphy.com/dashboard/ (las claves
nuevas son «beta»: 100 llamadas por hora, de sobra para un buscador personal).

    gif.py search gatos      # JSON con los resultados
    gif.py trending
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
import urllib.parse
import urllib.request

HOME = os.path.expanduser("~")
CONF = os.path.join(HOME, ".config", "rolight", "giphy.env")
CACHE = os.path.join(HOME, ".cache", "rolight", "gif")
STATE = os.path.join(HOME, ".local", "state", "rolight", "gif-history.json")
API = "https://api.giphy.com/v1/gifs"
UA = "rolight-gif/1.0"


def api_key():
    key = os.environ.get("GIPHY_API_KEY", "")
    if not key and os.path.exists(CONF):
        try:
            for line in open(CONF, encoding="utf-8"):
                if line.startswith("GIPHY_API_KEY="):
                    key = line.split("=", 1)[1].strip().strip('"\'')
        except OSError:
            pass
    return key


def _get(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _parse(data):
    out = []
    for g in data.get("data", []):
        im = g.get("images", {})
        # miniatura animada chica para la lista; original para pegar
        # vista previa: primer cuadro (estático, ~70 KB) en vez del GIF entero (~1,6 MB)
        thumb = (im.get("downsized_still") or im.get("fixed_width_still") or {}).get("url", "")
        # para copiar: 200 px y ~170 KB, nada de los 480 px / 6 MB del original
        orig = (im.get("fixed_width_downsampled") or im.get("fixed_width") or im.get("downsized") or {}).get("url", "")
        if not (thumb and orig):
            continue
        out.append({"id": g.get("id", ""), "title": (g.get("title") or "GIF").strip() or "GIF",
                    "thumb": thumb, "url": orig, "page": g.get("url", "")})
    return out


def search(q, limit=15):
    """Busca GIFs; sin texto devuelve los del momento. Lanza RuntimeError si falta la clave."""
    key = api_key()
    if not key:
        raise RuntimeError("falta GIPHY_API_KEY")
    params = {"api_key": key, "limit": limit, "rating": "pg-13"}
    if q:
        params.update(q=q, lang="es")
        url = f"{API}/search?{urllib.parse.urlencode(params)}"
    else:
        url = f"{API}/trending?{urllib.parse.urlencode(params)}"
    return _parse(json.loads(_get(url)))


def fetch(url, ext=".gif"):
    """Baja el archivo al caché (si no está) y devuelve la ruta."""
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, hashlib.sha1(url.encode()).hexdigest()[:16] + ext)
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        # nombre temporal único: la animación y el copiado pueden bajar el mismo GIF a la vez
        fd, tmp = tempfile.mkstemp(dir=CACHE, suffix=".part")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(_get(url, timeout=20))
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return path


# ── historial: los GIFs más usados y las búsquedas anteriores ────────
def _load():
    try:
        with open(STATE, encoding="utf-8") as f:
            d = json.load(f)
        return {"gifs": d.get("gifs", {}), "queries": d.get("queries", {})}
    except (OSError, ValueError):
        return {"gifs": {}, "queries": {}}


def record(g, q=""):
    """Anota que se usó un GIF (y con qué búsqueda): lo que más se usa sale primero al abrir."""
    d = _load()
    now = time.time()
    e = d["gifs"].setdefault(g["id"], {"n": 0})
    e.update(n=e["n"] + 1, last=now, id=g["id"], title=g.get("title", "GIF"),
             thumb=g["thumb"], url=g["url"], page=g.get("page", ""))
    q = " ".join(q.lower().split())
    if q:
        qe = d["queries"].setdefault(q, {"n": 0})
        qe.update(n=qe["n"] + 1, last=now)
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + f".{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, STATE)


def top_used(n=6):
    """Los GIFs más usados (empata el más reciente)."""
    gs = sorted(_load()["gifs"].values(), key=lambda e: (e["n"], e["last"]), reverse=True)
    return [{k: e[k] for k in ("id", "title", "thumb", "url", "page")} for e in gs[:n]]


def recent_queries(prefix="", n=6):
    """Búsquedas anteriores, la más reciente primero; con prefix, solo las que empiezan igual."""
    p = " ".join(prefix.lower().split())
    qs = [(q, e) for q, e in _load()["queries"].items() if q.startswith(p) and q != p]
    qs.sort(key=lambda t: t[1]["last"], reverse=True)
    return [(q, e["n"]) for q, e in qs[:n]]


def cached(url, ext=".gif"):
    """Ruta en el caché si ya está bajado; si no, None (sin tocar la red)."""
    path = os.path.join(CACHE, hashlib.sha1(url.encode()).hexdigest()[:16] + ext)
    return path if os.path.exists(path) and os.path.getsize(path) else None


def main(argv):
    if not argv or argv[0] not in ("search", "trending"):
        print(__doc__)
        return 1
    try:
        res = search(" ".join(argv[1:]) if argv[0] == "search" else "")
    except Exception as e:  # noqa: BLE001
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
