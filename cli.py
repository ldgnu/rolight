#!/usr/bin/env python3
"""CLI headless de rolight para asistentes de voz (y para SSH).

Siempre imprime JSON en stdout y sale 0 si salió bien, != 0 si no.
No acepta comandos de shell libres: cada subcomando recibe datos y los valida.

    cli.py apps [--limit N]
    cli.py open <nombre> [--dry-run]
    cli.py open-url <url> [--dry-run]
    cli.py volume up|down|mute|status|set <0-100> [--dry-run]
    cli.py media play|pause|next|prev|status [--dry-run]
    cli.py window
    cli.py lock [--dry-run]

Reusa la lógica de rolight (core.py, audio.py, music.py). No reimplementa el
lanzamiento de apps, el volumen ni el reproductor. Para que funcione por SSH
completa las variables de la sesión gráfica (XDG_RUNTIME_DIR, WAYLAND_DISPLAY,
DBUS_SESSION_BUS_ADDRESS y SWAYSOCK) antes de importar esos módulos.

Ver cli.md para el detalle de cada salida.
"""
import glob
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import unicodedata
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

VOLUME_STEP = 5

# ── Entorno de la sesión gráfica ─────────────────────────────────────
# Por SSH no hay XDG_RUNTIME_DIR, WAYLAND_DISPLAY, DBUS ni SWAYSOCK. Se
# completan acá, antes de importar core/audio/music (music fija su socket al
# importarse). Si la variable ya existe pero apunta a un socket muerto también
# se repara: es lo habitual cuando se exportó un entorno viejo.


def _unix_alive(path):
    if not path:
        return False
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.4)
    try:
        s.connect(path)
        return True
    except OSError:
        return False
    finally:
        s.close()


def _sway_alive(sock):
    """El socket existe pero puede ser de un sway que ya murió: preguntale."""
    if not shutil.which("swaymsg"):
        return False
    env = dict(os.environ, SWAYSOCK=sock)
    try:
        p = subprocess.run(["swaymsg", "-t", "get_version"], capture_output=True,
                           text=True, timeout=2, env=env)
        return p.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _dbus_alive(addr):
    if not addr:
        return False
    m = re.search(r"unix:path=([^,;]+)", addr)
    if m:
        return _unix_alive(urllib.parse.unquote(m.group(1)))
    m = re.search(r"unix:abstract=([^,;]+)", addr)
    if m:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.4)
        try:
            s.connect("\0" + urllib.parse.unquote(m.group(1)))
            return True
        except OSError:
            return False
        finally:
            s.close()
    # tcp: u otro transporte: no es nuestro caso, no lo toques.
    return True


def _wayland_ok(display):
    if not display:
        return False
    runtime = os.environ.get("XDG_RUNTIME_DIR") or ""
    path = display if os.path.isabs(display) else os.path.join(runtime, display)
    return _unix_alive(path)


def setup_env():
    """Completa/repare el entorno para hablar con sway, PipeWire y D-Bus."""
    cambios = {}
    uid = os.getuid()

    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if not runtime or not os.path.isdir(runtime):
        cand = f"/run/user/{uid}"
        if os.path.isdir(cand):
            os.environ["XDG_RUNTIME_DIR"] = runtime = cand
            cambios["XDG_RUNTIME_DIR"] = cand

    if not _wayland_ok(os.environ.get("WAYLAND_DISPLAY")):
        cands = []
        for path in glob.glob(os.path.join(runtime, "wayland-*")):
            if path.endswith(".lock") or not os.path.exists(path):
                continue
            cands.append((os.path.getmtime(path), path))
        for _, path in sorted(cands, reverse=True):
            # Un connect pelado alcanza: no manda ningún mensaje al compositor.
            if _unix_alive(path):
                display = os.path.basename(path)
                os.environ["WAYLAND_DISPLAY"] = display
                cambios["WAYLAND_DISPLAY"] = display
                break

    if not _dbus_alive(os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        bus = os.path.join(runtime, "bus")
        if _unix_alive(bus):
            addr = "unix:path=" + bus
            os.environ["DBUS_SESSION_BUS_ADDRESS"] = addr
            cambios["DBUS_SESSION_BUS_ADDRESS"] = addr

    if not _sway_alive(os.environ.get("SWAYSOCK", "")):
        cands = []
        for path in glob.glob(os.path.join(runtime, "sway-ipc.*.sock")):
            m = re.search(r"sway-ipc\.[0-9]+\.([0-9]+)\.sock$", path)
            # Primero los sockets cuyo sway sigue vivo; después, el más nuevo.
            vivo = bool(m and os.path.isdir(f"/proc/{m.group(1)}"))
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                mtime = 0
            cands.append((vivo, mtime, path))
        for _, _, path in sorted(cands, reverse=True):
            if _sway_alive(path):
                os.environ["SWAYSOCK"] = path
                cambios["SWAYSOCK"] = path
                break

    return cambios


# ── Salida JSON ──────────────────────────────────────────────────────
def emit(obj, code=0):
    print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    sys.exit(code)


def fail(msg, code=1, **extra):
    emit({"ok": False, "error": msg, **extra}, code)


def _run(argv, timeout=8):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              env=os.environ)
    except FileNotFoundError:
        return None
    except subprocess.SubprocessError as e:
        return e


# ── Módulos de rolight (import tardío, después de setup_env) ─────────
_MODS = {}


def mod(name):
    if name not in _MODS:
        import importlib
        _MODS[name] = importlib.import_module(name)
    return _MODS[name]


# ── Apps ─────────────────────────────────────────────────────────────
def norm(s):
    """minúsculas, sin acentos y con separadores colapsados."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s.casefold()).strip()


def _app_keywords(path):
    """Solo Keywords del .desktop (no Comment: un comentario no debe elegir la app)."""
    import configparser
    cp = configparser.RawConfigParser(strict=False, interpolation=None)
    cp.optionxform = str
    try:
        cp.read(path, encoding="utf-8")
        e = cp["Desktop Entry"]
    except Exception:
        return ""
    return e.get("Keywords[es]") or e.get("Keywords") or ""


def app_rows():
    core = mod("core")
    hist = core.load_history()
    rows = []
    for name, did, path, icon, sub, _kw in core.list_apps():
        rows.append({
            "name": name,
            "id": did,
            "path": path,
            "icon": icon or "application-x-executable",
            "sub": sub or "",
            "kw": _app_keywords(path),
            "usage": int(hist.get("app:" + did, 0) or 0),
        })
    rows.sort(key=lambda a: (-a["usage"], norm(a["name"]), a["id"]))
    return rows


def score_app(q, app):
    """Puntaje de coincidencia 0..~1120. Exacto > prefijo > contiene > difuso."""
    nq = norm(q)
    name = norm(app["name"])
    did = re.sub(r"\.desktop$", "", app["id"], flags=re.I)
    nid = norm(did)
    semantic = norm(" ".join(filter(None, [app["sub"], app["kw"]])))

    if nq in (name, nid):
        base = 1000
    elif name.startswith(nq) or nid.startswith(nq):
        base = 850
    elif nq in name:
        base = 720 - min(len(name) - len(nq), 80)
    elif nq in nid:
        base = 640
    elif nq in semantic:
        base = 560
    else:
        import difflib
        ratio = max(
            difflib.SequenceMatcher(None, nq, name).ratio(),
            difflib.SequenceMatcher(None, nq, nid).ratio(),
            difflib.SequenceMatcher(None, nq, semantic).ratio() if semantic else 0,
        )
        base = round(ratio * 500) if ratio >= 0.60 else 0
    if not base:
        return 0
    # Lo más usado gana entre coincidencias parecidas, nunca por encima de una
    # coincidencia exacta ni de un prefijo.
    return base + min(app["usage"] * 3, 120)


def pick_app(q, rows=None):
    rows = rows if rows is not None else app_rows()
    ranked = sorted(((score_app(q, a), i) for i, a in enumerate(rows)), reverse=True)
    hits = [(s, rows[i]) for s, i in ranked if s >= 300]
    if not hits:
        return None, []
    cands = [{"name": a["name"], "id": a["id"], "usage": a["usage"], "score": s}
             for s, a in hits[:6]]
    return hits[0], cands


def _desktop_exec(path):
    """argv de la línea Exec de un .desktop (sin %f/%U ni códigos de campo)."""
    import configparser
    cp = configparser.RawConfigParser(strict=False, interpolation=None)
    cp.optionxform = str
    try:
        cp.read(path, encoding="utf-8")
        e = cp["Desktop Entry"]
    except Exception:
        return None
    exec_line = e.get("Exec", "")
    if not exec_line:
        return None
    exec_line = re.sub(r"%[a-zA-Z]", "", exec_line).strip()
    try:
        argv = shlex.split(exec_line)
    except ValueError:
        return None
    return argv or None


def _launch_app(app):
    """Usa core.launch_app; si no hay lanzador/util, cae a swaymsg exec.

    gtk-launch y gio launch necesitan una sesión Wayland viva. Si falta el
    binario o no hay WAYLAND_DISPLAY, el proceso lanzado desde SSH no vería el
    compositor; en ese caso se le pide a sway que ejecute la línea Exec del
    .desktop, que corre con el entorno del compositor.
    """
    core = mod("core")
    wayland = _wayland_ok(os.environ.get("WAYLAND_DISPLAY"))
    launcher = shutil.which("gtk-launch") or shutil.which("gio")
    errors = []

    if launcher and wayland:
        try:
            # Ésta es la ruta normal de rolight: no se duplica lógica.
            core.launch_app(app["id"], app["path"])
            return "gtk-launch" if shutil.which("gtk-launch") else "gio"
        except Exception as e:  # noqa: BLE001 — se intenta el fallback
            errors.append(f"launcher: {e}")

    argv = _desktop_exec(app["path"])
    if argv and shutil.which("swaymsg"):
        # argv viene del .desktop (archivo local), no de la entrada del usuario.
        # shlex.join evita que el nombre de la app se interprete como shell.
        p = _run(["swaymsg", "exec", "--", shlex.join(argv)], timeout=6)
        if p is not None and not isinstance(p, Exception) and p.returncode == 0:
            return "swaymsg-exec"
        errors.append("swaymsg exec falló")

    raise RuntimeError("; ".join(errors) or "no hay lanzador disponible")


def cmd_apps(args):
    limit = 0
    if args:
        if len(args) == 2 and args[0] in ("--limit", "-n"):
            try:
                limit = int(args[1])
            except ValueError:
                fail("--limit necesita un número entero")
            if limit < 0:
                fail("--limit no puede ser negativo")
        else:
            fail("uso: apps [--limit N]")
    rows = app_rows()
    total = len(rows)
    if limit:
        rows = rows[:limit]
    apps = [{"rank": i + 1, "name": a["name"], "id": a["id"], "usage": a["usage"]}
            for i, a in enumerate(rows)]
    emit({"ok": True, "count": total, "shown": len(apps), "apps": apps})


def cmd_open(args, dry_run):
    name = " ".join(args).strip()
    if not name:
        fail("uso: open <nombre> [--dry-run]")
    hit, cands = pick_app(name)
    if not hit:
        fail(f"sin coincidencia para «{name}»", candidates=cands)
    score, app = hit
    ambiguous = len(cands) > 1 and cands[1]["score"] >= score - 30
    if dry_run:
        emit({"ok": True, "dry_run": True, "launched": False,
              "would_launch": {"name": app["name"], "id": app["id"]},
              "score": score, "usage": app["usage"], "ambiguous": ambiguous,
              "candidates": cands})
    try:
        method = _launch_app(app)
    except Exception as e:  # noqa: BLE001
        fail(f"no se pudo lanzar «{app['name']}»: {e}", app={
            "name": app["name"], "id": app["id"]}, candidates=cands)
    try:
        mod("core").bump_history("app:" + app["id"])
    except Exception:
        pass  # la app ya abrió; el historial no es crítico
    emit({"ok": True, "dry_run": False, "launched": True, "method": method,
          "app": {"name": app["name"], "id": app["id"]},
          "score": score, "usage": app["usage"], "ambiguous": ambiguous,
          "candidates": cands})


# ── URLs ─────────────────────────────────────────────────────────────
def cmd_open_url(args, dry_run):
    url = (args[0] if args else "").strip()
    if len(args) > 1:
        fail("uso: open-url <url> [--dry-run]")
    if not url:
        fail("uso: open-url <url> [--dry-run]")
    if any(c.isspace() or ord(c) < 0x20 for c in url):
        fail("la URL no puede tener espacios ni caracteres de control")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        fail("solo se permiten URLs http:// o https:// con host")
    if dry_run:
        emit({"ok": True, "dry_run": True, "opened": False, "url": url,
              "scheme": parts.scheme})
    if not shutil.which("xdg-open"):
        fail("falta xdg-open")
    try:
        mod("core").open_url(url)
    except Exception as e:  # noqa: BLE001
        fail(f"no se pudo abrir la URL: {e}", url=url)
    emit({"ok": True, "dry_run": False, "opened": True, "url": url,
          "scheme": parts.scheme})


# ── Volumen ──────────────────────────────────────────────────────────
def audio_payload():
    audio = mod("audio")
    if (msg := audio.available()):
        fail(msg)
    try:
        st = audio.state()
    except Exception as e:  # noqa: BLE001
        fail(f"no se pudo leer el audio: {e}")
    out = next((x for x in st.get("outs", []) if x.get("default")), None)
    mic = next((x for x in st.get("mics", []) if x.get("default")), None)
    return {
        "output": out and out.get("name"),
        "volume": out and out.get("volume"),
        "muted": bool(out and out.get("muted")),
        "input": mic and mic.get("name"),
        "input_muted": bool(mic and mic.get("muted")),
    }


def cmd_volume(args, dry_run):
    if not args:
        fail("uso: volume up|down|mute|status|set <0-100>")
    if len(args) > 2:
        fail("uso: volume up|down|mute|status|set <0-100>")
    accion, valor = args[0], (args[1] if len(args) > 1 else None)
    if accion not in ("up", "down", "mute", "status", "set"):
        fail(f"acción de volumen desconocida: {accion}")
    if accion == "set":
        if not valor or not re.fullmatch(r"\d{1,3}", valor):
            fail("volume set necesita un entero entre 0 y 100")
        nivel = int(valor)
        if not 0 <= nivel <= 100:
            fail("el volumen tiene que estar entre 0 y 100")
    elif valor is not None:
        fail(f"volume {accion} no lleva argumentos")
    else:
        nivel = None

    audio = mod("audio")
    if (msg := audio.available()):
        fail(msg)

    if accion == "status":
        emit({"ok": True, **audio_payload()})

    if dry_run:
        if accion == "set":
            would = f"set-sink-volume @DEFAULT_AUDIO_SINK@ {nivel}%"
        elif accion == "mute":
            would = "set-sink-mute @DEFAULT_AUDIO_SINK@ toggle"
        else:
            would = f"{'subir' if accion == 'up' else 'bajar'} {VOLUME_STEP}%"
        emit({"ok": True, "dry_run": True, "action": accion,
              "would": would, **audio_payload()})

    try:
        if accion == "set":
            audio.pactl("set-sink-volume", "@DEFAULT_AUDIO_SINK@", f"{nivel}%")
        elif accion == "mute":
            audio.mute("sink")
        else:
            audio.volume(VOLUME_STEP if accion == "up" else -VOLUME_STEP, "sink")
    except Exception as e:  # noqa: BLE001
        fail(f"no se pudo cambiar el volumen: {e}")
    emit({"ok": True, "action": accion, **audio_payload()})


# ── Media ────────────────────────────────────────────────────────────
def _playerctl_status():
    if not shutil.which("playerctl"):
        return None
    p = _run(["playerctl", "status"], timeout=4)
    if p is None or isinstance(p, Exception) or p.returncode != 0:
        return None
    state = (p.stdout or "").strip().lower()
    if state not in ("playing", "paused", "stopped"):
        return None
    meta = {"player": "", "artist": "", "title": "", "album": ""}
    m = _run(["playerctl", "metadata", "--format",
              "{{playerName}}\t{{artist}}\t{{title}}\t{{album}}"], timeout=4)
    if m is not None and not isinstance(m, Exception) and m.returncode == 0:
        cols = (m.stdout or "").rstrip("\n").split("\t")
        for key, val in zip(("player", "artist", "title", "album"), cols):
            meta[key] = val
    return {"backend": "playerctl", "state": state, "playing": state == "playing",
            "paused": state == "paused", "station": meta["player"],
            "title": meta["title"], "artist": meta["artist"],
            "album": meta["album"], "volume": None}


def media_payload():
    music = mod("music")
    st = None
    if not music.available():
        try:
            st = music.status()
        except Exception:  # noqa: BLE001
            st = None
    if st:
        return {"backend": "music", "state": "paused" if st["paused"] else "playing",
                "playing": not st["paused"], "paused": bool(st["paused"]),
                "station": st.get("station") or "", "title": st.get("title") or "",
                "artist": st.get("artist") or "", "album": "",
                "volume": st.get("volume"), "kbps": st.get("kbps"),
                "codec": st.get("codec"), "elapsed": st.get("elapsed")}
    return _playerctl_status()


def _music_active():
    music = mod("music")
    if music.available():
        return None
    try:
        return music.status()
    except Exception:  # noqa: BLE001
        return None


def cmd_media(args, dry_run):
    if len(args) != 1:
        fail("uso: media play|pause|next|prev|status")
    accion = args[0]
    if accion not in ("play", "pause", "next", "prev", "status"):
        fail(f"acción multimedia desconocida: {accion}")

    if accion == "status":
        st = media_payload()
        if not st:
            emit({"ok": True, "state": "stopped", "playing": False,
                  "backend": None, "title": "", "artist": "", "station": ""})
        emit({"ok": True, **st})

    if dry_run:
        active = _music_active()
        if active:
            would = {"play": "toggle (si está pausado)", "pause": "toggle",
                     "next": "siguiente en la lista de rolight",
                     "prev": "anterior en la lista de rolight"}[accion]
            backend = "music"
        elif shutil.which("playerctl"):
            would = f"playerctl {accion}"
            backend = "playerctl"
        else:
            fail("no hay reproductor disponible")
        emit({"ok": True, "dry_run": True, "action": accion,
              "backend": backend, "would": would})

    st = _music_active()
    if not st and accion == "play":
        # mpv de rolight detenido pero con cola guardada: music.py la retoma.
        music = mod("music")
        if not music.available():
            try:
                if music.toggle():
                    st = music.status()
            except Exception:  # noqa: BLE001 — se prueba playerctl abajo
                st = None
    if st:
        music = mod("music")
        try:
            if accion == "play":
                if st["paused"]:
                    music.toggle()
            elif accion == "pause":
                if not st["paused"]:
                    music.toggle()
            elif accion in ("next", "prev"):
                if not music.step(1 if accion == "next" else -1) and shutil.which("playerctl"):
                    # minitone usa mpv-mpris: playerctl también lo controla.
                    _run(["playerctl", "next" if accion == "next" else "previous"], timeout=4)
        except Exception as e:  # noqa: BLE001
            fail(f"no se pudo controlar el reproductor de rolight: {e}")
        emit({"ok": True, "action": accion, "backend": "music",
              **(media_payload() or {})})

    # Sin reproductor de rolight/minitone: playerctl.
    if not shutil.which("playerctl"):
        fail("no hay reproductor disponible (music.py y playerctl)")
    map_cmd = {"play": "play", "pause": "pause",
               "next": "next", "prev": "previous"}
    p = _run(["playerctl", map_cmd[accion]], timeout=4)
    if p is None or isinstance(p, Exception) or p.returncode != 0:
        fail(f"playerctl {map_cmd[accion]} falló")
    emit({"ok": True, "action": accion, "backend": "playerctl",
          **(media_payload() or {"state": "stopped", "playing": False})})


# ── Ventana enfocada (sway) ──────────────────────────────────────────
def _find_focused(node, workspace=""):
    if node.get("type") == "workspace":
        workspace = node.get("name") or workspace
    if node.get("focused") and node.get("type") in ("con", "floating_con"):
        return node, workspace
    for child in (node.get("nodes") or []) + (node.get("floating_nodes") or []):
        found = _find_focused(child, workspace)
        if found:
            return found
    return None


def cmd_window(args):
    if args:
        fail("uso: window")
    if not shutil.which("swaymsg"):
        fail("swaymsg no está instalado")
    p = _run(["swaymsg", "-t", "get_tree"], timeout=6)
    if p is None or isinstance(p, Exception):
        fail("no se pudo ejecutar swaymsg")
    if p.returncode != 0:
        fail((p.stderr or p.stdout or "swaymsg falló").strip())
    try:
        tree = json.loads(p.stdout)
    except ValueError:
        fail("swaymsg devolvió JSON inválido")
    found = _find_focused(tree)
    if not found:
        fail("no hay ventana enfocada")
    node, workspace = found
    props = node.get("window_properties") or {}
    app_id = node.get("app_id") or props.get("class") or props.get("instance")
    emit({
        "ok": True,
        "app_id": app_id,
        "title": node.get("name") or "",
        "workspace": workspace,
        "pid": node.get("pid"),
        "shell": node.get("shell"),
        "xwayland": not bool(node.get("app_id")),
    })


# ── Bloqueo ──────────────────────────────────────────────────────────
def _session_locked():
    """True/False según logind, o None si no se puede consultar."""
    sid = os.environ.get("XDG_SESSION_ID")
    if not sid or not shutil.which("loginctl"):
        return None
    p = _run(["loginctl", "show-session", sid, "-p", "LockedHint", "--value"], timeout=3)
    if p is None or isinstance(p, Exception) or p.returncode != 0:
        return None
    return (p.stdout or "").strip().lower() == "yes"


def cmd_lock(args, dry_run):
    if args:
        fail("uso: lock [--dry-run]")
    session = os.environ.get("XDG_SESSION_ID")
    loginctl = ["loginctl", "lock-session"] + ([session] if session else [])
    if dry_run:
        emit({"ok": True, "dry_run": True, "locked": False,
              "would": " ".join(loginctl),
              "fallback": "swaylock -f"})
    if shutil.which("loginctl"):
        p = _run(loginctl, timeout=6)
        if p is not None and not isinstance(p, Exception) and p.returncode == 0:
            # logind puede devolver 0 sin que nadie atienda la señal. Sway solo
            # la atiende si hay un locker suscripto, así que comprobamos el
            # estado real antes de confiar (máx. ~1 s).
            for _ in range(10):
                locked = _session_locked()
                if locked is None:
                    emit({"ok": True, "locked": True, "method": "loginctl",
                          "session": session})
                if locked:
                    emit({"ok": True, "locked": True, "method": "loginctl",
                          "session": session})
                time.sleep(0.1)
    # Fallback: swaylock tiene que quedar en segundo plano (bloquea hasta que
    # se desbloquee). No se espera su salida.
    if not shutil.which("swaylock"):
        fail("no se pudo bloquear: ni loginctl ni swaylock funcionaron")
    if not _wayland_ok(os.environ.get("WAYLAND_DISPLAY")):
        fail("no hay sesión Wayland para swaylock")
    try:
        subprocess.Popen(["swaylock", "-f"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, env=os.environ)
    except OSError as e:
        fail(f"no se pudo lanzar swaylock: {e}")
    emit({"ok": True, "locked": True, "method": "swaylock"})


# ── main ─────────────────────────────────────────────────────────────
USAGE = {
    "ok": True,
    "commands": {
        "apps [--limit N]": "apps instaladas ordenadas por uso",
        "open <nombre>": "lanza la app (match difuso, --dry-run)",
        "open-url <url>": "abre http/https en el navegador (--dry-run)",
        "volume up|down|mute|status|set 0-100": "volumen de salida (--dry-run)",
        "media play|pause|next|prev|status": "música/minitone o playerctl",
        "window": "app_id y título de la ventana enfocada (sway)",
        "lock": "bloquea la sesión (loginctl, fallback swaylock)",
    },
    "note": "salida JSON en stdout; exit 0 = ok, != 0 = error",
}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    setup_env()
    dry_run = "--dry-run" in argv
    argv = [a for a in argv if a != "--dry-run"]

    if not argv or argv[0] in ("help", "-h", "--help"):
        emit(USAGE, 0 if argv else 1)
    cmd, args = argv[0], argv[1:]

    try:
        if cmd == "apps":
            cmd_apps(args)
        elif cmd == "open":
            cmd_open(args, dry_run)
        elif cmd == "open-url":
            cmd_open_url(args, dry_run)
        elif cmd == "volume":
            cmd_volume(args, dry_run)
        elif cmd == "media":
            cmd_media(args, dry_run)
        elif cmd == "window":
            cmd_window(args)
        elif cmd == "lock":
            cmd_lock(args, dry_run)
        else:
            fail(f"comando desconocido: {cmd}")
    except SystemExit:
        raise
    except KeyboardInterrupt:
        fail("interrumpido", 130)
    except Exception as e:  # noqa: BLE001 — el asistente necesita JSON, no un traceback
        fail(f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
