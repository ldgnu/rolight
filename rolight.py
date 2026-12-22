#!/usr/bin/env python3
"""Rolight en vivo para sway (GTK3 + gtk-layer-shell).

Queda residente: la primera vez arranca, las siguientes solo muestra/oculta
(ver el lanzador `rolight`). Los resultados se actualizan mientras escribís.

Modos: «/» + palabra + espacio (/gif gatos, /clima, /musica jazz); Backspace con la
búsqueda vacía sale. Escribí «?» para ver la lista.
"""
import glob
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from shutil import which as shutil_which

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, GtkLayerShell, Pango  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# sway no siempre exporta ~/.local/bin (opencode, claude, kitty, wtype, fd viven ahí)
os.environ["PATH"] = os.pathsep.join([os.path.expanduser("~/.local/bin"), os.path.expanduser("~/.cargo/bin"),
                                      os.path.expanduser("~/.opencode/bin"),
                                      os.environ.get("PATH", "")])
import core  # noqa: E402
import music  # noqa: E402
import notifs  # noqa: E402
import audio  # noqa: E402
import usage  # noqa: E402
import grafana  # noqa: E402
import updates  # noqa: E402
import acronis  # noqa: E402
import gif  # noqa: E402

APP_ID = "io.github.ldgnu.Rolight"
HERE = os.path.dirname(os.path.abspath(__file__))
WIDTH = 720
TILE = (205, 150)  # cuadro de GIF en la cuadrícula (3 por fila)
CLIP_DIR = os.path.join(core.CACHE, "clip")
AI_SYSTEM = "Respondé en español rioplatense, breve y directo. Sin preámbulos."

# tecla, id, nombre, ícono
MODES = [
    ("clip", "clip", "Portapapeles", "edit-paste"),
    ("archivos", "files", "Archivos", "system-file-manager"),
    ("web", "web", "Web", "web-browser"),
    ("ia", "ai", "IA", "help-about"),
    ("sesiones", "sessions", "Sesiones IA", "document-open-recent"),
    ("calc", "calc", "Calcular", "accessories-calculator"),
    ("ssh", "ssh", "SSH", "utilities-terminal"),
    ("rdp", "rdp", "Remoto", "org.remmina.Remmina"),
    ("vpn", "vpn", "VPN", "network-vpn"),
    ("wifi", "wifi", "Wi-Fi", "network-wireless"),
    ("bt", "bt", "Bluetooth", "bluetooth"),
    ("monitor", "monitor", "Monitores", "video-display"),
    ("clima", "weather", "Clima", "weather-few-clouds"),
    ("hora", "time", "Hora", "preferences-system-time"),
    ("energia", "power", "Energía", "system-shutdown"),
    ("acciones", "actions", "Acciones", "system-run"),
    ("bw", "bw", "Bitwarden", "dialog-password"),
    ("sistema", "stats", "Sistema", "utilities-system-monitor"),
    ("musica", "music", "Música", "audio-x-generic"),
    ("notif", "notifs", "Notificaciones", "preferences-system-notifications"),
    ("audio", "audio", "Sonido", "audio-speakers"),
    ("uso", "usage", "Consumo IA", "utilities-system-monitor"),
    ("calendario", "calendar", "Calendario", "x-office-calendar"),
    ("grafana", "grafana", "Grafana", "utilities-system-monitor"),
    ("updates", "updates", "Actualizaciones", "system-software-update"),
    ("acronis", "acronis", "Acronis", "document-save"),
    ("gif", "gif", "GIFs", "image-x-generic"),
]
STAT_WORDS = ("cpu", "mem", "memoria", "ram", "temp", "temperatura", "disco", "disk", "bateria", "batería",
              "battery", "sistema", "stats", "procesos", "proc", "ventilador", "fan", "swap", "carga")
# imagen para la pantalla de bloqueo (opcional); si no existe, bloquea en negro
LOCK_IMG = os.path.expanduser(os.environ.get("ROLIGHT_LOCK_IMAGE", "~/.config/rolight/lock.png"))
KB_ES = ("swaymsg input type:keyboard xkb_layout latam && swaymsg input type:keyboard xkb_variant deadtilde"
         " && swaymsg input type:keyboard xkb_model pc104; notify-send 'Teclado en Español'")
KB_EN = ("swaymsg input type:keyboard xkb_layout us && swaymsg input type:keyboard xkb_variant intl"
         " && swaymsg input type:keyboard xkb_model pc105; notify-send 'Teclado en Inglés'")
# Capturas con grim + slurp (flameshot gui en sway siempre se abre en el mismo monitor).
# Zona: se elige en cualquier monitor; con swappy se puede dibujar, si no va al portapapeles.
SHOT_AREA = ("sleep 0.3; z=$(slurp -d) || exit 0; if command -v swappy >/dev/null; "
             "then grim -g \"$z\" - | swappy -f -; else grim -g \"$z\" - | wl-copy; fi")
# Pantalla completa: el monitor con foco (en sway) o todos, guardada en Imágenes y copiada
SHOT_FULL = ("sleep 0.3; o=$(swaymsg -t get_outputs 2>/dev/null | jq -r '.[] | select(.focused).name'); "
             "f=\"$(xdg-user-dir PICTURES)/captura-$(date +%Y%m%d-%H%M%S).png\"; "
             "grim ${o:+-o \"$o\"} \"$f\" && wl-copy < \"$f\" && notify-send Captura \"$(basename \"$f\")\"")
# (título, palabras clave, ícono, comando sh, sección, ¿queda abierto?)
ACTIONS = [
    ("Teclado en Español", "teclado idioma latam español keyboard", "input-keyboard", KB_ES, "Sistema", False),
    ("Teclado en Inglés", "teclado idioma us ingles english keyboard", "input-keyboard", KB_EN, "Sistema", False),
    ("Captura de área", "captura screenshot pantallazo recorte grim slurp", "applets-screenshooter",
     SHOT_AREA, "Sistema", False),
    ("Captura de pantalla completa", "captura screenshot pantallazo grim",
     "applets-screenshooter", SHOT_FULL, "Sistema", False),
    ("Subir volumen", "volumen audio sonido mas", "audio-volume-high",
     "pactl set-sink-volume @DEFAULT_SINK@ +10%", "Audio", True),
    ("Bajar volumen", "volumen audio sonido menos", "audio-volume-low",
     "pactl set-sink-volume @DEFAULT_SINK@ -10%", "Audio", True),
    ("Silenciar audio", "mute volumen audio sonido silencio", "audio-volume-muted",
     "pactl set-sink-mute @DEFAULT_SINK@ toggle", "Audio", True),
    ("Silenciar micrófono", "mute microfono mic", "microphone-sensitivity-muted",
     "pactl set-source-mute @DEFAULT_SOURCE@ toggle", "Audio", True),
    ("Mezclador de audio", "volumen audio mixer pulsemixer", "multimedia-volume-control",
     "kitty --class rolight-ai --title Audio pulsemixer", "Audio", False),
    ("Play / Pausa", "musica media play pausa reproducir", "media-playback-start",
     "playerctl play-pause", "Medios", True),
    ("Siguiente tema", "musica media siguiente next", "media-skip-forward", "playerctl next", "Medios", True),
    ("Tema anterior", "musica media anterior previous", "media-skip-backward", "playerctl previous", "Medios", True),
    ("Subir brillo", "brillo pantalla luz", "display-brightness-high", "brightnessctl s 10%+", "Sistema", True),
    ("Bajar brillo", "brillo pantalla luz", "display-brightness-low", "brightnessctl s 10%-", "Sistema", True),
    ("Historial de notificaciones", "notificaciones dunst historial", "preferences-system-notifications",
     f"{HERE}/rolight notifs", "Sistema", False),
    ("Silenciar / activar notificaciones", "notificaciones dunst no molestar mute", "notifications-disabled",
     f"{HERE}/notifs.py mute", "Sistema", True),
    ("Bloquear pantalla", "bloquear lock swaylock", "system-lock-screen",
     f"if [ -f {json.dumps(LOCK_IMG)} ]; then swaylock -c 000000 -i {json.dumps(LOCK_IMG)}; "
     "else swaylock -f -c 000000; fi", "Sistema", False),
    ("Recargar sway", "recargar reload sway config", "view-refresh",
     "swaymsg reload; pkill -HUP kanshi", "Sistema", False),
    ("Wallpaper siguiente", "wallpaper fondo variety siguiente", "preferences-desktop-wallpaper",
     "variety -n", "Wallpaper y tema", True),
    ("Wallpaper anterior", "wallpaper fondo variety anterior", "preferences-desktop-wallpaper",
     "variety -p", "Wallpaper y tema", True),
    ("Borrar wallpaper actual", "wallpaper fondo variety borrar papelera", "user-trash",
     "variety -t; notify-send 'Se borró el wallpaper actual'", "Wallpaper y tema", True),
    ("Wallpaper a favoritos", "wallpaper fondo variety favorito", "emblem-favorite",
     "variety -f; notify-send 'Agregado a Wallpapers Favoritos'", "Wallpaper y tema", True),
    ("Pausar wallpapers", "wallpaper fondo variety pausar", "media-playback-pause",
     "variety --pause", "Wallpaper y tema", False),
    ("Reanudar wallpapers", "wallpaper fondo variety reanudar", "media-playback-start",
     "variety --resume", "Wallpaper y tema", False),
    ("Tema Blade Runner 1982", "tema theme colores blade runner 1982 noir ambar",
     "preferences-desktop-theme",
     "theme-apply --go blade-1982 >/dev/null 2>&1 && notify-send -a Qwerty 'Tema' 'Blade Runner 1982' || notify-send -a Qwerty 'Tema' 'falló blade-1982'",
     "Wallpaper y tema", False),
    ("Tema Blade Runner 2049", "tema theme colores blade runner 2049 naranja teal",
     "preferences-desktop-theme",
     "theme-apply --go blade-2049 >/dev/null 2>&1 && notify-send -a Qwerty 'Tema' 'Blade Runner 2049' || notify-send -a Qwerty 'Tema' 'falló blade-2049'",
     "Wallpaper y tema", False),
    ("Tema Blade Runner Joi", "tema theme colores blade runner joi holograma magenta",
     "preferences-desktop-theme",
     "theme-apply --go blade-joi >/dev/null 2>&1 && notify-send -a Qwerty 'Tema' 'Blade Runner Joi' || notify-send -a Qwerty 'Tema' 'falló blade-joi'",
     "Wallpaper y tema", False),
    ("Tema Matrix", "tema theme colores matrix verde phosphor", "preferences-desktop-theme",
     "theme-apply --go matrix >/dev/null 2>&1 && notify-send -a Qwerty 'Tema' 'Matrix' || notify-send -a Qwerty 'Tema' 'falló matrix'",
     "Wallpaper y tema", False),
    ("Tema blanco y negro", "tema theme colores blanco negro monocromo bw",
     "preferences-desktop-theme",
     "theme-apply --go bw >/dev/null 2>&1 && notify-send -a Qwerty 'Tema' 'Blanco y negro' || notify-send -a Qwerty 'Tema' 'falló bw'",
     "Wallpaper y tema", False),
]
MODE_BY_KEY = {m[0]: m for m in MODES}  # palabra canónica -> modo
MODE_BY_ID = {m[1]: m for m in MODES}
WORD_MODES = {"clima": "weather", "tiempo": "weather", "hora": "time", "ssh": "ssh",
              "rdp": "rdp", "vnc": "rdp", "ia": "ai", "sesiones": "sessions", "web": "web", "calc": "calc",
              "vpn": "vpn", "wireguard": "vpn", "wifi": "wifi", "bt": "bt",
              "bluetooth": "bt", "monitor": "monitor", "monitores": "monitor",
              "music": "music", "musica": "music", "música": "music", "radio": "music",
              "minitone": "music", "notif": "notifs", "notificaciones": "notifs", "dunst": "notifs",
              "audio": "audio", "sonido": "audio", "mic": "audio", "microfono": "audio", "micrófono": "audio",
              "pavucontrol": "audio", "codec": "audio",
              "uso": "usage", "tokens": "usage", "consumo": "usage", "cuota": "usage",
              "cuotas": "usage", "limites": "usage", "límites": "usage", "claude": "usage",
              "opencode": "usage", "suscripcion": "usage", "suscripción": "usage",
              "calendario": "calendar", "cal": "calendar", "fecha": "calendar", "dia": "calendar",
              "grafana": "grafana", "alertas": "grafana", "alertasgrafana": "grafana",
              "actualizaciones": "updates", "updates": "updates", "actualizar": "updates",
              "acronis": "acronis", "backup": "acronis", "backups": "acronis",
              "respaldos": "acronis", "respaldosacronis": "acronis",
              "gif": "gif", "gifs": "gif", "giphy": "gif",
              "clip": "clip", "portapapeles": "clip", "clipboard": "clip",
              "energia": "power", "energía": "power", "apagar": "power", "reiniciar": "power",
              "acciones": "actions", "bw": "bw", "bitwarden": "bw", "claves": "bw",
              "sistema": "stats", "stats": "stats", "procesos": "stats",
              "buscar": "files", "archivos": "files", "archivo": "files"}
# palabras que, escritas en la búsqueda general, sugieren entrar al modo
MODE_HINTS = {"clip": "portapapeles clipboard copiar", "files": "archivos files",
              "vpn": "vpn wireguard openvpn", "wifi": "wifi red wireless internet",
              "bt": "bluetooth auriculares mouse", "monitor": "monitores pantallas displays kanshi",
              "weather": "clima tiempo", "power": "energia apagar reiniciar",
              "ssh": "ssh servidor", "rdp": "rdp remmina escritorio remoto",
              "bw": "bitwarden contraseñas password claves usuario",
              "sessions": "sesiones claude opencode hermes agentes retomar",
              "music": "music musica música radio minitone reproducir escuchar jazz",
              "gif": "gif gifs giphy meme animado",
              "notifs": "notificaciones notifications avisos alertas dunst silenciar molestar",
              "audio": "audio sonido volumen parlantes auriculares micrófono microfono mic placa codec",
              "usage": "consumo tokens cuota límites limite claude opencode suscripción suscripcion",
              "calendar": "calendario fecha dia mes",
              "grafana": "grafana alertas monitoreo",
              "updates": "actualizaciones paquetes apt pacman",
              "acronis": "acronis backups respaldos vmware"}
KANSHI_CONFIG = os.path.expanduser("~/.config/kanshi/config")
MONITOR_SCRIPTS = os.path.expanduser("~/.config/sway/scripts")

CSS = b"""
window { background: transparent; }
.panel {
  background: rgba(26, 29, 35, 0.985);
  border-radius: 16px;
  border: 1px solid rgba(255, 255, 255, 0.12);
}
.inputrow { padding: 6px 20px; }
.glyph { font-family: "JetBrainsMono Nerd Font"; font-size: 20px; color: #9B9FA9; }
.query, .query:focus {
  font-family: "SF Pro Display"; font-size: 22px; font-weight: 300;
  color: #CACCD3; background: transparent; border: none; box-shadow: none;
  padding: 12px 0; caret-color: #50A4E9;
}
.ghost {
  font-family: "SF Pro Display"; font-size: 22px; font-weight: 300;
  color: rgba(202, 204, 211, 0.38);
}
.pill {
  background: #50A4E9; color: #ffffff; border-radius: 8px;
  padding: 3px 10px; font-weight: 600; font-size: 13px;
}
.chips { padding: 0 18px 12px 18px; }
.chip, .chip:hover {
  background: rgba(255, 255, 255, 0.06); border: none; box-shadow: none;
  border-radius: 8px; padding: 3px 9px; color: #9B9FA9; font-size: 12px;
}
.chip:hover { background: rgba(80, 164, 233, 0.35); color: #ffffff; }
.sep { background: rgba(255, 255, 255, 0.08); min-height: 1px; }
.card { padding: 14px 22px; color: #CACCD3; font-size: 14px; }
.answer { font-size: 13px; }
list { background: transparent; padding: 4px 0 6px 0; }
row { border-radius: 9px; padding: 6px 10px; margin: 1px 8px; }
row:selected { background: rgba(80, 164, 233, 0.85); }
row.gridrow, row.gridrow:selected { background: transparent; padding: 3px 6px; }
.tile { border: 3px solid transparent; border-radius: 10px; background: rgba(255, 255, 255, 0.05); }
.tile-sel { border-color: rgba(80, 164, 233, 0.95); background: rgba(80, 164, 233, 0.18); }
row:selected label { color: #ffffff; }
.title { color: #CACCD3; font-size: 14px; }
.sub { color: rgba(202, 204, 211, 0.5); font-size: 11px; }
.section {
  color: rgba(202, 204, 211, 0.45); font-size: 11px; font-weight: 700;
  padding: 8px 20px 2px 20px;
}
.footer { color: rgba(202, 204, 211, 0.4); font-size: 11px; padding: 6px 18px 9px 18px; }
.brand { color: rgba(80, 164, 233, 0.75); font-size: 11px; font-weight: 700; padding: 6px 18px 9px 0; }
.calpage { padding: 14px 22px 16px 22px; }
.cal-title { color: #CACCD3; font-size: 15px; }
.cal-hoy {
  background: rgba(255, 255, 255, 0.08); border: none; box-shadow: none;
  border-radius: 7px; padding: 3px 10px; color: #CACCD3; font-size: 12px;
}
.cal-hoy:hover { background: rgba(80, 164, 233, 0.35); color: #ffffff; }
.cal-today { color: #CACCD3; font-size: 15px; padding-top: 4px; }
calendar { background: transparent; color: #CACCD3; padding: 4px 0; }
calendar:selected { background: #50A4E9; color: #ffffff; border-radius: 6px; }
calendar.header { color: #9B9FA9; }
calendar.button { color: #CACCD3; }
calendar:indeterminate { color: rgba(202, 204, 211, 0.35); }
"""

def load_theme_css() -> bytes:
    """theme.css externo si existe; si no, el CSS embebido (identidad bw)."""
    path = os.path.expanduser("~/.config/rolight/theme.css")
    try:
        if os.path.isfile(path):
            with open(path, "rb") as f:
                return f.read()
    except OSError:
        pass
    return CSS



class Item:
    def __init__(self, title, sub="", icon="", action=None, section="", alt=None,
                 pixbuf_path=None, close=True, pix_size=None):
        self.title, self.sub, self.icon = title, sub, icon
        self.action, self.alt, self.section = action, alt, section
        self.pixbuf_path, self.close, self.pix_size = pixbuf_path, close, pix_size


def image_thumb(path, max_bytes=3 * 1024 * 1024):
    """Miniatura para la lista: la del caché de miniaturas del sistema si existe; si no,
    la imagen misma cuando es chica (decodificar fotos grandes trabaría la interfaz)."""
    try:
        info = Gio.File.new_for_path(path).query_info("thumbnail::path,standard::size",
                                                      Gio.FileQueryInfoFlags.NONE, None)
        t = info.get_attribute_byte_string("thumbnail::path")
        if t and os.path.exists(t):
            return t
        return path if info.get_size() <= max_bytes else None
    except GLib.Error:
        return None


def run_bg(fn, done):
    """Corre fn en un thread y entrega el resultado en el loop de GTK."""
    def worker():
        try:
            res = fn()
        except Exception as e:  # noqa: BLE001
            res = e
        GLib.idle_add(done, res)
    threading.Thread(target=worker, daemon=True).start()


# ── Portapapeles (CopyQ) ─────────────────────────────────────────────
CLIP_JS = r"""
var dir = %s, out = [], n = Math.min(size(), 150);
for (var i = 0; i < n; i++) {
  var fmts = str(read("?", i)).split("\n"), img = "";
  for (var j = 0; j < fmts.length; j++) if (fmts[j].indexOf("image/") == 0) { img = fmts[j]; break; }
  if (img) {
    var d = read(img, i), p = dir + "/" + str(md5sum(d)) + "." + img.split("/")[1].split(";")[0];
    var f = new File(p);
    if (!f.exists()) { f.openWriteOnly(); f.write(d); f.close(); }
    out.push({i: i, k: "img", p: p});
  } else {
    out.push({i: i, k: "txt", t: str(read("text/plain", i)).substring(0, 2000)});
  }
}
JSON.stringify(out)
"""


def load_clipboard():
    os.makedirs(CLIP_DIR, exist_ok=True)
    out = subprocess.run(["copyq", "eval", "--", CLIP_JS % json.dumps(CLIP_DIR)],
                         capture_output=True, text=True, timeout=8).stdout
    return json.loads(out or "[]")


def clip_select(index, paste=False):
    subprocess.run(["copyq", "select", str(index)], timeout=3)
    if paste:
        core.spawn(["sh", "-c", "sleep 0.25; wtype -M ctrl v -m ctrl"])


# ── Wi-Fi / Bluetooth / VPN / Monitores ──────────────────────────────
def sh(cmd, timeout=10):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout


def nm_split(line):
    return [p.replace("\\:", ":") for p in re.split(r"(?<!\\):", line)]


def wifi_scan(rescan=False):
    radio = sh(["nmcli", "radio", "wifi"]).strip()
    saved = {nm_split(l)[0] for l in sh(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"]).splitlines()
             if "wireless" in l}
    rows = sh(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list",
               "--rescan", "yes" if rescan else "auto"], timeout=20).splitlines()
    nets = {}
    for l in rows:
        use, ssid, sig, sec = (nm_split(l) + ["", "", "0", ""])[:4]
        if not ssid:
            continue
        n = nets.setdefault(ssid, {"ssid": ssid, "signal": 0, "sec": sec, "active": False})
        n["signal"] = max(n["signal"], int(sig or 0))
        n["active"] = n["active"] or use.strip() == "*"
        n["saved"] = ssid in saved
    return radio, sorted(nets.values(), key=lambda n: (not n["active"], not n["saved"], -n["signal"]))


def bt_devices():
    powered = "Powered: yes" in sh(["bluetoothctl", "show"], 5)
    devs = []
    for l in sh(["bluetoothctl", "devices"], 5).splitlines():
        m = re.match(r"Device (\S+) (.+)", l)
        if not m:
            continue
        info = sh(["bluetoothctl", "info", m.group(1)], 5)
        icon = re.search(r"Icon: (\S+)", info)
        bat = re.search(r"Battery Percentage: \S+ \((\d+)\)", info)
        devs.append({"mac": m.group(1), "name": m.group(2), "connected": "Connected: yes" in info,
                     "icon": icon.group(1) if icon else "bluetooth", "battery": bat.group(1) if bat else ""})
    devs.sort(key=lambda d: (not d["connected"], d["name"].lower()))
    return powered, devs


def vpn_profiles():
    """Conexiones VPN/WireGuard de NetworkManager: [(nombre, tipo)], [activas]."""
    names, active = [], []
    for l in sh(["nmcli", "-t", "-f", "NAME,TYPE,ACTIVE", "connection", "show"], 10).splitlines():
        parts = nm_split(l)
        if len(parts) < 3 or parts[1] not in ("vpn", "wireguard"):
            continue
        names.append((parts[0], "WireGuard" if parts[1] == "wireguard" else "VPN"))
        if parts[2] == "yes":
            active.append(parts[0])
    return names, active


def _ago(ts):
    secs = max(0, int(time.time() - ts))
    for unit, n in (("d", 86400), ("h", 3600), ("min", 60)):
        if secs >= n:
            return f"hace {secs // n} {unit}"
    return "recién"


def _claude_sessions(limit=40):
    out = []
    files = glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl"))
    for path in sorted(files, key=os.path.getmtime, reverse=True)[:limit]:
        try:
            with open(path, "rb") as f:
                data = f.read(30_000_000)
        except OSError:
            continue
        titles = re.findall(rb'"(?:customTitle|aiTitle|summary)":"((?:[^"\\]|\\.)*)"', data)
        cwd = re.search(rb'"cwd":"((?:[^"\\]|\\.)*)"', data)
        if not titles and not cwd:
            continue
        title = json.loads(b'"' + titles[-1] + b'"') if titles else ""
        out.append(("Claude", title or "(sin título)", json.loads(b'"' + cwd.group(1) + b'"') if cwd else "",
                    os.path.getmtime(path), ["claude", "--resume", os.path.basename(path)[:-6]]))
    return out


def _sqlite_rows(path, sql):
    import sqlite3
    if not os.path.exists(path):
        return []
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


def _opencode_sessions(limit=40):
    rows = _sqlite_rows(os.path.expanduser("~/.local/share/opencode/opencode.db"),
                        "SELECT id, title, directory, time_updated FROM session WHERE parent_id IS NULL "
                        f"AND time_archived IS NULL ORDER BY time_updated DESC LIMIT {limit}")
    return [("OpenCode", t or "(sin título)", d or "", u / 1000, ["opencode", "-s", i]) for i, t, d, u in rows]


def _hermes_sessions(limit=40):
    rows = _sqlite_rows(os.path.expanduser("~/.hermes/state.db"),
                        "SELECT id, title, cwd, COALESCE(ended_at, started_at) FROM sessions "
                        "WHERE parent_session_id IS NULL AND COALESCE(archived, 0) = 0 AND source != 'subagent' "
                        f"ORDER BY started_at DESC LIMIT {limit}")
    return [("Hermes", t or "(sin título)", d or "", u or 0, ["hermes", "--resume", i]) for i, t, d, u in rows]


def ai_sessions():
    """Sesiones recientes de Claude Code, OpenCode y Hermes: (herramienta, título, carpeta, ts, cmd)."""
    out = []
    for tool, fn in (("claude", _claude_sessions), ("opencode", _opencode_sessions), ("hermes", _hermes_sessions)):
        if shutil_which(tool):
            try:
                out += fn()
            except Exception as e:  # noqa: BLE001
                print(f"sesiones {tool}: {e}", file=sys.stderr)
    return sorted(out, key=lambda r: r[3], reverse=True)[:150]


def kanshi_profiles():
    try:
        text = open(KANSHI_CONFIG).read()
    except OSError:
        return []
    out = []
    for name, body in re.findall(r"profile\s+(\S+)\s*\{(.*?)\}", text, re.S):
        outputs = [l.strip() for l in body.splitlines() if l.strip().startswith("output ")]
        out.append((name, outputs))
    return out


def kanshi_transform(t):
    """Pasa una rotación entre el sentido de kanshi y el de sway (90 ↔ 270, simétrico)."""
    return re.sub(r"(flipped-)?\b(90|270)\b", lambda m: f"{m[1] or ''}{'270' if m[2] == '90' else '90'}", t)


def apply_kanshi(outputs):
    """Aplica las líneas `output ...` de un perfil kanshi con swaymsg."""
    connected = {o["name"] for o in json.loads(sh(["swaymsg", "-t", "get_outputs"], 3))}
    listed = set()
    cmds = []
    for line in outputs:
        parts = line.split()
        name = parts[1].strip('"')
        listed.add(name)
        args = " ".join(parts[2:])
        args = re.sub(r"position\s+(-?\d+),(-?\d+)", r"position \1 \2", args)
        # kanshi usa el sentido de wl_output (antihorario) y swaymsg el horario:
        # el 270 de kanshi es el 90 de sway y viceversa
        args = re.sub(r"transform\s+(\S+)", lambda m: f"transform {kanshi_transform(m[1])}", args)
        cmds.append(f"output {name} {args}")
    for name in connected - listed:
        cmds.append(f"output {name} disable")
    # primero se prenden y después se apagan, así nunca queda todo apagado
    cmds.sort(key=lambda c: c.endswith("disable") or " disable " in c)
    for c in cmds:
        subprocess.run(["swaymsg", c], capture_output=True, timeout=5)


def glob_scripts():
    import glob
    return glob.glob(os.path.join(MONITOR_SCRIPTS, "*.sh"))


# ── Bitwarden (rbw) ──────────────────────────────────────────────────
CLIP_CLEAR_SECONDS = 30


def rbw_unlocked():
    return subprocess.run(["rbw", "unlocked"], capture_output=True, timeout=5).returncode == 0


def rbw_list():
    if not rbw_unlocked():
        return None
    rows = sh(["rbw", "list", "--fields", "id,name,user,folder"], 20).splitlines()
    out = []
    for r in rows:
        f = (r.split("\t") + ["", "", "", ""])[:4]
        out.append({"id": f[0], "name": f[1], "user": f[2], "folder": f[3]})
    return sorted(out, key=lambda e: e["name"].lower())


def copy_secret(text):
    """Copia sin que CopyQ lo guarde y lo borra a los 30 s si sigue ahí."""
    p = subprocess.Popen(["copyq", "eval", "--",
                          'copy("x-kde-passwordManagerHint", "secret", "text/plain", input())'],
                         stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    p.communicate(text.encode(), timeout=5)

    def clear():
        try:
            cur = subprocess.run(["wl-paste", "-n"], capture_output=True, text=True, timeout=2).stdout
            if cur == text:
                subprocess.run(["wl-copy", "--clear"], timeout=2)
        except Exception:  # noqa: BLE001
            pass
        return False
    GLib.timeout_add_seconds(CLIP_CLEAR_SECONDS, clear)


# ── Monitor del sistema ──────────────────────────────────────────────
def _read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def _hwmon():
    """{nombre_hwmon: {label: °C}} y lista de ventiladores en RPM."""
    temps, fans = {}, []
    base = "/sys/class/hwmon"
    for h in sorted(os.listdir(base)):
        d = os.path.join(base, h)
        name = _read(os.path.join(d, "name"))
        for f in sorted(os.listdir(d)):
            if f.startswith("temp") and f.endswith("_input"):
                v = int(_read(os.path.join(d, f), "0") or 0) / 1000
                if v > 0:
                    label = _read(os.path.join(d, f.replace("_input", "_label")), f.split("_")[0])
                    temps.setdefault(name, {})[label] = v
            elif f.startswith("fan") and f.endswith("_input"):
                rpm = int(_read(os.path.join(d, f), "0") or 0)
                fans.append(rpm)
    return temps, fans


class Stats:
    """Lecturas con delta entre llamadas (CPU, disco, procesos)."""
    def __init__(self):
        self.prev_cpu = None
        self.prev_disk = None
        self.prev_procs = {}
        self.prev_t = None
        self.hz = os.sysconf("SC_CLK_TCK")
        self.ncpu = os.cpu_count() or 1

    def cpu(self):
        f = [int(x) for x in _read("/proc/stat").splitlines()[0].split()[1:]]
        idle, total = f[3] + f[4], sum(f)
        pct = 0.0
        if self.prev_cpu:
            di, dt = idle - self.prev_cpu[0], total - self.prev_cpu[1]
            pct = 100 * (1 - di / dt) if dt else 0
        self.prev_cpu = (idle, total)
        return pct

    def disk_io(self, dt):
        rd = wr = 0
        for l in _read("/proc/diskstats").splitlines():
            p = l.split()
            if re.match(r"^(nvme\d+n\d+|sd[a-z])$", p[2]):
                rd += int(p[5]) * 512
                wr += int(p[9]) * 512
        res = (0, 0)
        if self.prev_disk and dt:
            res = ((rd - self.prev_disk[0]) / dt, (wr - self.prev_disk[1]) / dt)
        self.prev_disk = (rd, wr)
        return res

    def procs(self, dt):
        cur, out = {}, []
        mem_total = int(re.search(r"MemTotal:\s+(\d+)", _read("/proc/meminfo")).group(1))
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            st = _read(f"/proc/{pid}/stat")
            if not st:
                continue
            name = st[st.find("(") + 1:st.rfind(")")]
            f = st[st.rfind(")") + 2:].split()
            ticks = int(f[11]) + int(f[12])
            rss_kb = int(f[21]) * 4
            cur[pid] = ticks
            if pid in self.prev_procs and dt:
                pct = 100 * (ticks - self.prev_procs[pid]) / self.hz / dt
                out.append((pct, 100 * rss_kb / mem_total, name, pid))
        self.prev_procs = cur
        return sorted(out, reverse=True)

    def snapshot(self):
        import time
        now = time.monotonic()
        dt = (now - self.prev_t) if self.prev_t else 0
        self.prev_t = now
        mi = dict(re.findall(r"(\w+):\s+(\d+)", _read("/proc/meminfo")))
        freqs = [int(_read(f"/sys/devices/system/cpu/cpu{i}/cpufreq/scaling_cur_freq", "0") or 0)
                 for i in range(self.ncpu)]
        temps, fans = _hwmon()
        st = os.statvfs("/")
        bat = "/sys/class/power_supply/BAT0"
        return {
            "cpu": self.cpu(), "load": os.getloadavg(),
            "ghz": (sum(freqs) / len(freqs) / 1e6) if any(freqs) else 0,
            "mem_total": int(mi["MemTotal"]) * 1024, "mem_used": (int(mi["MemTotal"]) - int(mi["MemAvailable"])) * 1024,
            "swap_total": int(mi["SwapTotal"]) * 1024, "swap_used": (int(mi["SwapTotal"]) - int(mi["SwapFree"])) * 1024,
            "temps": temps, "fans": fans,
            "disk_total": st.f_blocks * st.f_frsize, "disk_used": (st.f_blocks - st.f_bfree) * st.f_frsize,
            "io": self.disk_io(dt),
            "bat": {"cap": _read(f"{bat}/capacity"), "status": _read(f"{bat}/status"),
                    "power": int(_read(f"{bat}/power_now", "0") or 0) / 1e6} if os.path.isdir(bat) else None,
            "uptime": float(_read("/proc/uptime", "0").split()[0]),
            "procs": self.procs(dt),
        }


def _gb(b):
    return f"{b / 1024 ** 3:.1f} GB"


def _rate(b):
    return f"{b / 1024 ** 2:.1f} MB/s" if b >= 1024 ** 2 else f"{b / 1024:.0f} KB/s"


def _bar(pct, width=18):
    pct = max(0, min(100, pct))
    full = round(pct / 100 * width)
    color = "#75AD47" if pct < 60 else "#D09214" if pct < 85 else "#F8747E"
    return (f"<span font_family='SF Mono' foreground='{color}'>{'█' * full}</span>"
            f"<span font_family='SF Mono' alpha='25%'>{'█' * (width - full)}</span>")


def _tcolor(t):
    return "#75AD47" if t < 65 else "#D09214" if t < 85 else "#F8747E"


def stats_markup(d):
    esc = GLib.markup_escape_text
    lines = []
    lbl = lambda t: f"<span font_family='SF Mono' alpha='60%'>{t:<6}</span>"  # noqa: E731
    lines.append(f"{lbl('CPU')} {_bar(d['cpu'])}  <b>{d['cpu']:4.0f}%</b>  "
                 f"<span alpha='60%'>{d['ghz']:.1f} GHz · carga {d['load'][0]:.2f}</span>")
    mp = 100 * d["mem_used"] / d["mem_total"]
    lines.append(f"{lbl('RAM')} {_bar(mp)}  <b>{mp:4.0f}%</b>  "
                 f"<span alpha='60%'>{_gb(d['mem_used'])} de {_gb(d['mem_total'])}</span>")
    if d["swap_total"]:
        sp = 100 * d["swap_used"] / d["swap_total"]
        lines.append(f"{lbl('Swap')} {_bar(sp)}  <b>{sp:4.0f}%</b>  "
                     f"<span alpha='60%'>{_gb(d['swap_used'])} de {_gb(d['swap_total'])}</span>")
    dp = 100 * d["disk_used"] / d["disk_total"]
    rd, wr = d["io"]
    lines.append(f"{lbl('Disco')} {_bar(dp)}  <b>{dp:4.0f}%</b>  "
                 f"<span alpha='60%'>{_gb(d['disk_total'] - d['disk_used'])} libres · ↓{_rate(rd)} ↑{_rate(wr)}</span>")
    t = d["temps"]
    parts = []
    pkg = t.get("coretemp", {}).get("Package id 0")
    if pkg:
        parts.append(f"Micro <b><span foreground='{_tcolor(pkg)}'>{pkg:.0f}°</span></b>")
    tp = t.get("thinkpad", {})
    if "GPU" in tp:
        parts.append(f"GPU <b><span foreground='{_tcolor(tp['GPU'])}'>{tp['GPU']:.0f}°</span></b>")
    nb = t.get("acpitz", {}).get("temp1")
    if nb:
        parts.append(f"Notebook <b><span foreground='{_tcolor(nb)}'>{nb:.0f}°</span></b>")
    nv = t.get("nvme", {}).get("Composite")
    if nv:
        parts.append(f"SSD <b><span foreground='{_tcolor(nv)}'>{nv:.0f}°</span></b>")
    wf = t.get("iwlwifi_1", {}).get("temp1")
    if wf:
        parts.append(f"Wi-Fi <b>{wf:.0f}°</b>")
    if parts:
        lines.append(f"{lbl('Temp')} " + "  ·  ".join(parts))
    extra = []
    fans = [f for f in d["fans"] if f]
    extra.append("Ventiladores " + (" / ".join(f"{f} rpm" for f in fans) if fans else "quietos"))
    b = d["bat"]
    if b and b["cap"]:
        est = {"Charging": "cargando", "Discharging": "con batería", "Full": "llena",
               "Not charging": "enchufada"}.get(b["status"], b["status"].lower())
        w = f" · {b['power']:.1f} W" if b["power"] else ""
        extra.append(f"Batería <b>{b['cap']}%</b> {est}{w}")
    up = int(d["uptime"])
    extra.append(f"encendida hace {up // 86400}d {up % 86400 // 3600}h {up % 3600 // 60}m"
                 if up >= 86400 else f"encendida hace {up // 3600}h {up % 3600 // 60}m")
    lines.append(f"{lbl('')} <span alpha='70%'>{esc(' · ').join(extra)}</span>")
    return "\n".join(lines)


# ── Ventana ──────────────────────────────────────────────────────────
class Rolight:
    def __init__(self, app):
        self.app = app
        self.gen = 0
        self.mode = None
        self.recent_mode = False
        self.items = []
        self.apps = core.list_apps()
        self.clip = []
        self.weather_cache = {}
        self.sys_cache = {}
        self.remmina = sorted(core.remmina_profiles(), key=lambda r: r[0].lower())
        self.stats = Stats()
        self._stats_timer = None
        self._music_timer = None
        self.music_cache = {}
        self.gif_cache = {}
        self._anim = None
        self.notif_seen = None
        self.pix_cache = {}
        self.ai_answer = ""
        self.ai_session = None
        self.ai_image = None
        self.sessions_list = []
        self.confirm = None
        self._mute = False
        self._timer = None

        icon_theme = os.environ.get("ROLIGHT_ICON_THEME", "").strip()
        if icon_theme:
            Gtk.Settings.get_default().set_property("gtk-icon-theme-name", icon_theme)
        prov = Gtk.CssProvider()
        prov.load_from_data(load_theme_css())
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), prov,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        w = self.win = Gtk.Window(application=app)
        w.set_decorated(False)
        w.set_app_paintable(True)
        visual = w.get_screen().get_rgba_visual()
        if visual:
            w.set_visual(visual)
        GtkLayerShell.init_for_window(w)
        GtkLayerShell.set_namespace(w, "rolight")
        GtkLayerShell.set_layer(w, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_anchor(w, GtkLayerShell.Edge.TOP, True)
        if hasattr(GtkLayerShell, "set_keyboard_mode"):
            GtkLayerShell.set_keyboard_mode(w, GtkLayerShell.KeyboardMode.EXCLUSIVE)
        else:
            GtkLayerShell.set_keyboard_interactivity(w, True)
        w.connect("key-press-event", self.on_key)
        w.connect("delete-event", lambda *a: self.hide() or True)

        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        panel.get_style_context().add_class("panel")
        panel.set_size_request(WIDTH, -1)
        self.panel = panel
        w.add(panel)

        row = Gtk.Box(spacing=12)
        row.get_style_context().add_class("inputrow")
        glyph = Gtk.Label(label="\uf002")
        glyph.get_style_context().add_class("glyph")
        self.pill = Gtk.Label()
        self.pill.get_style_context().add_class("pill")
        self.pill.set_valign(Gtk.Align.CENTER)
        self.entry = Gtk.Entry()
        self.entry.set_has_frame(False)
        self.entry.set_hexpand(True)
        self.entry.get_style_context().add_class("query")
        self.entry.connect("changed", self.on_changed)
        row.pack_start(glyph, False, False, 0)
        row.pack_start(self.pill, False, False, 0)
        # GTK3 oculta el placeholder con foco: usamos una etiqueta gris superpuesta
        self.ghost = Gtk.Label(xalign=0)
        self.ghost.get_style_context().add_class("ghost")
        self.ghost.set_halign(Gtk.Align.START)
        overlay = Gtk.Overlay()
        overlay.add(self.entry)
        overlay.add_overlay(self.ghost)
        overlay.set_overlay_pass_through(self.ghost, True)
        row.pack_start(overlay, True, True, 0)
        panel.pack_start(row, False, False, 0)

        self.chips = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.chips.get_style_context().add_class("chips")
        chip_rows = [Gtk.Box(spacing=6) for _ in range((len(MODES) + 6) // 7)]
        for r in chip_rows:
            self.chips.pack_start(r, False, False, 0)
        for n, (key, mid, name, _) in enumerate(MODES):
            b = Gtk.Button()
            lbl = Gtk.Label()
            lbl.set_markup(f"<span foreground='#50A4E9' weight='bold'>/{GLib.markup_escape_text(key)}</span>  {name}")
            b.add(lbl)
            b.get_style_context().add_class("chip")
            b.set_can_focus(False)
            b.connect("clicked", lambda _b, m=mid: self.set_mode(m))
            chip_rows[n // 7].pack_start(b, False, False, 0)
        panel.pack_start(self.chips, False, False, 0)

        self.sep1 = self._sep()
        panel.pack_start(self.sep1, False, False, 0)

        self.card = Gtk.Label(xalign=0)
        self.card.set_line_wrap(True)
        self.card.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.card.set_selectable(True)
        self.card.set_can_focus(False)
        self.card.get_style_context().add_class("card")
        self.card_scroll = Gtk.ScrolledWindow()
        self.card_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.card_scroll.set_propagate_natural_height(True)
        self.card_scroll.set_max_content_height(320)
        self.card_scroll.add(self.card)
        panel.pack_start(self.card_scroll, False, False, 0)
        # panel a medida (calendario, consumo IA): reemplaza tarjeta + lista
        self.custom_scroll = Gtk.ScrolledWindow()
        self.custom_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.custom_scroll.set_propagate_natural_height(True)
        self.custom_scroll.set_max_content_height(640)
        self.custom_scroll.set_visible(False)
        panel.pack_start(self.custom_scroll, False, False, 0)
        self.sep2 = self._sep()
        panel.pack_start(self.sep2, False, False, 0)

        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.BROWSE)
        self.listbox.set_header_func(self._header)
        self.listbox.connect("row-activated", lambda _l, r: self.activate(r.item, False))
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_propagate_natural_height(True)
        self.scroll.set_max_content_height(470)
        self.scroll.add(self.listbox)
        panel.pack_start(self.scroll, False, False, 0)

        self.footer = Gtk.Label(xalign=0)
        self.footer.get_style_context().add_class("footer")
        self.footer_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.footer_box.pack_start(self._sep(), False, False, 0)
        foot = Gtk.Box()
        foot.pack_start(self.footer, True, True, 0)
        brand = Gtk.Label(label="✦ rolight", xalign=1)
        brand.get_style_context().add_class("brand")
        foot.pack_end(brand, False, False, 0)
        self.footer_box.pack_start(foot, False, False, 0)
        panel.pack_start(self.footer_box, False, False, 0)

    # ── utilidades de UI ─────────────────────────────────────────────
    def _sep(self):
        s = Gtk.Box()
        s.get_style_context().add_class("sep")
        return s

    def _header(self, row, before):
        sec = row.item.section
        if sec and (before is None or before.item.section != sec):
            lbl = Gtk.Label(label=sec.upper(), xalign=0)
            lbl.get_style_context().add_class("section")
            row.set_header(lbl)
        else:
            row.set_header(None)

    def _image(self, it):
        size = 32
        if it.pixbuf_path:
            w, h = it.pix_size or (72, 48)
            pb = self.pix_cache.get((it.pixbuf_path, w, h))
            if pb is None:
                try:
                    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(it.pixbuf_path, w, h, True)
                except GLib.Error:
                    pb = False
                self.pix_cache[(it.pixbuf_path, w, h)] = pb
            if pb:
                return Gtk.Image.new_from_pixbuf(pb)
        icon = it.icon or "application-x-executable"
        if isinstance(icon, Gio.Icon):
            img = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DND)
        elif icon.startswith("/"):
            try:
                img = Gtk.Image.new_from_pixbuf(
                    GdkPixbuf.Pixbuf.new_from_file_at_scale(icon, size, size, True))
            except GLib.Error:
                img = Gtk.Image.new_from_icon_name("application-x-executable", Gtk.IconSize.DND)
        else:
            img = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.DND)
        img.set_pixel_size(size)
        return img

    def _row(self, it):
        r = Gtk.ListBoxRow()
        r.item = it
        if getattr(it, "tiles", None):
            box = Gtk.Box(spacing=8)
            r.tw = []
            for n, t in enumerate(it.tiles):
                eb = Gtk.EventBox()
                eb.get_style_context().add_class("tile")
                eb.set_size_request(TILE[0] + 6, TILE[1] + 6)
                eb.add(self._image(t))
                eb.connect("button-press-event", lambda _w, _e, r=r, n=n: self._tile_click(r, n))
                box.pack_start(eb, False, False, 0)
                r.tw.append(eb)
            r.get_style_context().add_class("gridrow")
            r.add(box)
            return r
        box = Gtk.Box(spacing=12)
        box.pack_start(self._image(it), False, False, 0)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.set_valign(Gtk.Align.CENTER)
        if it.title:
            t = Gtk.Label(label=it.title, xalign=0)
            t.set_ellipsize(Pango.EllipsizeMode.END)
            t.get_style_context().add_class("title")
            texts.pack_start(t, False, False, 0)
        if it.sub:
            s = Gtk.Label(label=it.sub, xalign=0)
            s.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            s.get_style_context().add_class("sub")
            texts.pack_start(s, False, False, 0)
        box.pack_start(texts, True, True, 0)
        r.add(box)
        return r

    def _mark(self, row, on=True):
        """Resalta el cuadro elegido de una fila-cuadrícula (los GIFs) y lo anima."""
        for n, w in enumerate(getattr(row, "tw", [])):
            ctx = w.get_style_context()
            (ctx.add_class if on and n == row.item.col else ctx.remove_class)("tile-sel")
        if getattr(row, "tw", None):
            self._anim_start(row) if on else self._anim_stop()

    def _anim_stop(self):
        """Corta la animación en curso y deja el primer cuadro quieto."""
        tok, self._anim = self._anim, None
        if tok and tok.get("img") is not None and tok.get("still") is not None:
            tok["img"].set_from_pixbuf(tok["still"])

    def _anim_start(self, row):
        self._anim_stop()
        n = row.item.col
        url = getattr(row.item.tiles[n], "gif_url", None)
        if not url:
            return
        tok = {"img": None, "still": None}
        self._anim = tok

        def play(path):
            if self._anim is not tok or not isinstance(path, str):
                return
            try:
                anim = GdkPixbuf.PixbufAnimation.new_from_file(path)
            except GLib.Error:
                return
            img = row.tw[n].get_child()
            tok["img"], tok["still"] = img, img.get_pixbuf()
            it = anim.get_iter(None)

            def tick():
                if self._anim is not tok:
                    return False
                pb = it.get_pixbuf()
                f = min(TILE[0] / pb.get_width(), TILE[1] / pb.get_height())
                img.set_from_pixbuf(pb.scale_simple(max(1, int(pb.get_width() * f)),
                                                    max(1, int(pb.get_height() * f)),
                                                    GdkPixbuf.InterpType.BILINEAR))
                GLib.timeout_add(max(20, it.get_delay_time()), tick)
                it.advance(None)
                return False
            tick()
        run_bg(lambda: gif.fetch(url), play)

    def _tile_click(self, row, n):
        row.item.col = n
        self.listbox.select_row(row)
        self._mark(row)
        self.activate(row.item, False)

    def _tile_key(self, k):
        """Izquierda/derecha entre cuadros de la fila elegida; True si lo manejó."""
        row = self.listbox.get_selected_row()
        if not row or not getattr(row.item, "tiles", None) or k not in (Gdk.KEY_Left, Gdk.KEY_Right):
            return False
        d = 1 if k == Gdk.KEY_Right else -1
        n = row.item.col + d
        if 0 <= n < len(row.item.tiles):
            row.item.col = n
            self._mark(row)
        else:
            self.move(d)
            nxt = self.listbox.get_selected_row()
            if nxt is not row and getattr(nxt.item, "tiles", None):
                nxt.item.col = 0 if d > 0 else len(nxt.item.tiles) - 1
                self._mark(nxt)
        return True

    def render(self, items, card=None, footer=None, widget=None):
        self._anim_stop()
        self.items = items
        for child in self.listbox.get_children():
            self.listbox.remove(child)
        for it in items:
            self.listbox.add(self._row(it))
        self.listbox.show_all()
        first = self.listbox.get_row_at_index(0)
        if first:
            self.listbox.select_row(first)
            self._mark(first)
        custom = widget is not None
        if custom:
            for child in self.custom_scroll.get_children():
                self.custom_scroll.remove(child)
            self.custom_scroll.add(widget)
            self.custom_scroll.show_all()
        self.custom_scroll.set_visible(custom)
        self.scroll.set_visible(bool(items) and not custom)
        if custom:
            self.card.set_markup("")
            self.card_scroll.set_visible(False)
            self.sep2.set_visible(False)
        else:
            self.set_card(card)
        self.footer.set_text(footer or self.default_footer())
        self.footer_box.set_visible(bool(items) or bool(card) or custom)
        GLib.idle_add(self._fit)

    def _fit(self):
        """gtk-layer-shell no respeta resize(): fijamos el mínimo de cada scroll."""
        custom_child = self.custom_scroll.get_child()
        for scroll, child, cap in ((self.scroll, self.listbox, 470), (self.card_scroll, self.card, 320),
                                   (self.custom_scroll, custom_child, 640)):
            if scroll.get_visible() and child is not None:
                _, nat = child.get_preferred_height_for_width(WIDTH)
                scroll.set_min_content_height(min(nat, cap))
            else:
                scroll.set_min_content_height(0)
        _mn, nat_h = self.panel.get_preferred_height_for_width(WIDTH)
        self.win.resize(WIDTH, max(1, int(nat_h)))
        return False

    def set_card(self, markup):
        self.card.set_markup(markup or "")
        self.card_scroll.set_visible(bool(markup))
        self.sep2.set_visible(bool(markup) and self.scroll.get_visible())
        if markup:
            GLib.idle_add(self._card_top)

    def _card_top(self):
        adj = self.card_scroll.get_vadjustment()
        if adj:
            adj.set_value(0)
        return False

    def default_footer(self):
        if self.mode:
            return "↵ elegir · Ctrl+↵ alternativa · ⌫ salir del modo · Esc cerrar"
        return "↵ abrir · Ctrl+↵ alternativa · ? atajos · Esc cerrar"

    def move(self, delta):
        rows = self.listbox.get_children()
        if not rows:
            return
        cur = self.listbox.get_selected_row()
        idx = cur.get_index() if cur else -1
        nxt = self.listbox.get_row_at_index(max(0, min(len(rows) - 1, idx + delta)))
        if cur is not None and nxt is not cur:
            self._mark(cur, False)
            if getattr(nxt.item, "tiles", None):
                nxt.item.col = min(getattr(cur.item, "col", 0), len(nxt.item.tiles) - 1)
        self.listbox.select_row(nxt)
        self._mark(nxt)
        nxt.grab_focus()
        self.entry.grab_focus_without_selecting()

    # ── mostrar / ocultar ────────────────────────────────────────────
    def toggle(self):
        if self.win.get_visible():
            self.hide()
        else:
            self.show()

    def show(self):
        fo = None
        h = 1080
        try:
            outs = json.loads(subprocess.run(["swaymsg", "-t", "get_outputs"],
                                             capture_output=True, text=True, timeout=1).stdout)
            fo = next(o for o in outs if o.get("focused"))
            h = fo["rect"]["height"]
        except Exception:  # noqa: BLE001
            pass
        if fo is None:
            # qwertywm (sin sway): «qwertywmctl get state» trae la salida enfocada con su geometría
            try:
                st = json.loads(subprocess.run(["qwertywmctl", "get", "state"],
                                               capture_output=True, text=True, timeout=1).stdout)
                o = next(o for o in st.get("outputs", []) if o.get("focused"))
                fo = {"rect": {k: o[k] for k in ("x", "y", "width", "height")}}
                h = fo["rect"]["height"]
            except Exception:  # noqa: BLE001
                pass
        # Se abre en el monitor con foco de sway (el que elegiste con teclado o mouse), no donde
        # quedó el puntero. Se identifica por geometría; el modelo es el respaldo (NO el nombre
        # DP-2/HDMI-A-1: Gdk no lo expone). El puntero queda como último recurso (sin sway).
        if hasattr(GtkLayerShell, "set_monitor"):
            disp = self.win.get_display()
            mon = None
            if fo:
                r = fo["rect"]
                mons = [disp.get_monitor(i) for i in range(disp.get_n_monitors())]
                mon = next((m for m in mons if (m.get_geometry().x, m.get_geometry().y,
                                                m.get_geometry().width, m.get_geometry().height)
                            == (r["x"], r["y"], r["width"], r["height"])), None)
                if mon is None:
                    mon = next((m for m in mons if fo.get("model") and m.get_model() == fo["model"]), None)
            if mon is None:
                try:
                    _s, px, py = disp.get_default_seat().get_pointer().get_position()
                    mon = disp.get_monitor_at_point(px, py)
                except Exception:  # noqa: BLE001
                    mon = None
            if mon is not None:
                GtkLayerShell.set_monitor(self.win, mon)
                h = mon.get_geometry().height
        GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.TOP, int(h * 0.2))
        self.reset()
        self.win.show_all()
        self.update()
        GLib.timeout_add(50, self._late_update)
        self.entry.grab_focus()
        run_bg(core.list_apps, self._apps_loaded)
        run_bg(lambda: sorted(core.remmina_profiles(), key=lambda r: r[0].lower()),
               lambda r: setattr(self, "remmina", r) if isinstance(r, list) else None)
        run_bg(load_clipboard, self._clip_loaded)

    def _late_update(self):
        if self.win.get_visible():
            self.update()
        return False

    def hide(self):
        self._anim_stop()
        self.win.hide()
        self.reset()

    def reset(self):
        self.mode, self.confirm, self.ai_answer = None, None, ""
        self.recent_mode = False
        self.notif_seen = None
        self._mute = True
        self.entry.set_text("")
        self._mute = False

    def _apps_loaded(self, res):
        if isinstance(res, list):
            self.apps = res

    def _clip_loaded(self, res):
        if isinstance(res, list):
            self.clip = res
            if self.mode == "clip" or (self.mode is None and len(self.query()) >= 3):
                self.update()

    # ── entrada ──────────────────────────────────────────────────────
    def query(self):
        return self.entry.get_text().strip()

    def set_mode(self, mid, rest=""):
        self.mode, self.confirm, self.ai_answer = mid, None, ""
        self.recent_mode = False
        self._mute = True
        self.entry.set_text(rest)
        self.entry.set_position(-1)
        self._mute = False
        self.entry.grab_focus_without_selecting()
        self.update()

    def on_changed(self, _e):
        if self._mute:
            return
        self.confirm = None
        text = self.entry.get_text()
        if self.mode is None:
            # «/modo …» entra a cualquier modo por su palabra; «/ nombre» busca archivos
            m = re.match(r"^/\s(.*)$", text, re.S)
            if m:
                return self.set_mode("files", m.group(1))
            m = re.match(r"^/(\w+)\s(.*)$", text, re.S)
            if m and m.group(1).lower() in WORD_MODES:
                return self.set_mode(WORD_MODES[m.group(1).lower()], m.group(2))
            m = re.match(r"^=(.*)$", text, re.S)
            if m:
                return self.set_mode("calc", m.group(1))
        if self.mode == "ai":
            self.ai_answer = ""
        self.update()

    def on_key(self, _w, ev):
        k = ev.keyval
        ctrl = bool(ev.state & Gdk.ModifierType.CONTROL_MASK)
        if k == Gdk.KEY_Escape:
            self.hide()
            return True
        if self.mode == "gif" and self._tile_key(k):
            return True
        if k in (Gdk.KEY_Down, Gdk.KEY_Tab) or (ctrl and k in (Gdk.KEY_n, Gdk.KEY_j)):
            self.move(1)
            return True
        if k in (Gdk.KEY_Up, Gdk.KEY_ISO_Left_Tab) or (ctrl and k in (Gdk.KEY_p, Gdk.KEY_k)):
            self.move(-1)
            return True
        if k in (Gdk.KEY_Page_Down, Gdk.KEY_Page_Up):
            self.move(6 if k == Gdk.KEY_Page_Down else -6)
            return True
        if k in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            row = self.listbox.get_selected_row()
            if row:
                self.activate(row.item, ctrl)
            return True
        if k == Gdk.KEY_BackSpace and self.mode and not self.entry.get_text():
            self.mode, self.confirm = None, None
            self.update()
            return True
        return False

    def activate(self, it, alt):
        fn = it.alt if (alt and it.alt) else it.action
        if fn is None:
            return
        keep = fn() is False or not it.close
        if not keep:
            self.hide()

    # ── resultados ───────────────────────────────────────────────────
    def update(self):
        self.gen += 1
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = None
        q = self.query()
        mode = self.mode
        if mode:
            _, _, name, _ = MODE_BY_ID[mode]
            self.pill.set_text(name)
            self.pill.show()
        else:
            self.pill.hide()
        self.chips.set_visible(False)
        self.ghost.set_text(self.placeholder())
        self.ghost.set_visible(not self.entry.get_text())
        if self.confirm:
            return self.render(self.confirm[1], self.confirm[0])
        getattr(self, f"mode_{mode or 'mixed'}")(q)
        self.sep1.set_visible(bool(self.items) or self.card_scroll.get_visible()
                              or self.custom_scroll.get_visible())

    def placeholder(self):
        return {
            None: self.greeting(),
            "clip": "Buscar en el portapapeles (img = solo imágenes)",
            "ssh": "Servidor o user@host", "rdp": "Equipo o perfil de Remmina",
            "files": "Nombre de archivo o carpeta", "web": "Buscar en Google o URL",
            "ai": f"Preguntale algo a {core.ai_name()} y ↵", "calc": "Ej. 12*3+4, 2^10, 15% de 200",
            "weather": "Ciudad (vacío = donde estás)", "time": "Ciudad (vacío = acá)",
            "power": "Bloquear, suspender, reiniciar…",
            "vpn": "Nombre de la VPN", "sessions": "Buscar sesión de Claude, OpenCode o Hermes", "wifi": "Nombre de la red",
            "bt": "Dispositivo bluetooth", "monitor": "Perfil de monitores",
            "actions": "Teclado, captura, volumen, wallpaper, tema…",
            "bw": "Buscar en Bitwarden",
            "stats": "Filtrar procesos…",
            "notifs": "Buscar en las notificaciones",
            "audio": "Salida, micrófono o codec…",
            "music": "Radio o género (jazz, tango…) · «yt …» busca en YouTube",
            "usage": "Tus suscripciones de IA en vivo",
            "calendar": "Calendario del mes",
            "grafana": "Alertas activas de Grafana",
            "updates": "Paquetes pendientes",
            "acronis": "Backups de VMware en Acronis",
            "gif": "Buscar GIF (vacío = tendencias)",
        }[self.mode]

    @staticmethod
    def greeting():
        h = __import__("datetime").datetime.now().hour
        saludo = "Buenos días" if 5 <= h < 13 else "Buenas tardes" if h < 20 else "Buenas noches"
        return f"{saludo}, Javi…"

    def later(self, ms, fn):
        gen = self.gen

        def fire():
            self._timer = None
            if gen == self.gen:
                fn(gen)
            return False
        self._timer = GLib.timeout_add(ms, fire)

    def deliver(self, gen, fn):
        """Wrapper para resultados async: descarta si el usuario siguió escribiendo."""
        def done(res):
            if gen == self.gen and self.win.get_visible():
                fn(res)
            return False
        return done

    # ── items reutilizables ──────────────────────────────────────────
    def app_items(self, q, limit=8):
        hist = core.load_history()
        ql = q.lower()
        scored = []
        for name, did, path, icon, sub, kw in self.apps:
            n = name.lower()
            if not ql:
                s = hist.get("app:" + did, 0)
                if not s:
                    continue
            elif n.startswith(ql):
                s = 100
            elif any(w.startswith(ql) for w in re.split(r"[\s\-_.()]+", n)):
                s = 80
            elif ql in n:
                s = 60
            elif ql in kw.lower() or ql in sub.lower():
                s = 30
            else:
                continue
            s += min(hist.get("app:" + did, 0), 25)
            scored.append((s, name, did, path, icon, sub))
        scored.sort(key=lambda x: (-x[0], x[1].lower()))
        sec = "Aplicaciones" if ql else "Recientes"
        return [Item(n, sub, icon, self._launch(did, path), sec)
                for _, n, did, path, icon, sub in scored[:limit]]

    def _launch(self, did, path):
        def go():
            core.bump_history("app:" + did)
            core.launch_app(did, path)
        return go

    def power_items(self, q=""):
        ql = q.lower()
        out = []
        for title, act, icon, kw in core.POWER:
            if ql and ql not in title.lower() and ql not in kw:
                continue
            out.append(Item(title, "sistema", icon, self._power(act, title, icon), "Sistema"))
        return out

    def _power(self, act, title, icon):
        def go():
            if act in ("reboot", "poweroff", "logout"):
                self.confirm = (f"¿Seguro que querés <b>{title.lower()}</b>?", [
                    Item(f"Sí, {title.lower()}", "", icon, lambda: core.do_power(act)),
                    Item("Cancelar", "", "dialog-cancel", self._cancel_confirm, close=False),
                ])
                self.update()
                return False
            core.do_power(act)
        return go

    def _cancel_confirm(self):
        self.confirm = None
        self.update()
        return False

    def ssh_items(self, q, limit=20):
        ql = q.lower()
        hosts = [h for h in core.ssh_hosts() if ql in h.lower()]
        return [Item(h, "ssh · abrir en kitty", "utilities-terminal",
                     lambda h=h: core.run_ssh(h), "Servidores") for h in hosts[:limit]]

    def remmina_items(self, q, limit=80):
        words = q.lower().split()
        out = []
        for n, proto, srv, path, group in self.remmina:
            hay = f"{n} {srv} {group} {proto}".lower()
            if words and not all(w in hay for w in words):
                continue
            sub = " · ".join(filter(None, [proto, srv, group]))
            out.append(Item(n, sub, "org.remmina.Remmina", lambda p=path: core.run_rdp(p), "Remmina"))
            if len(out) >= limit:
                break
        return out

    def fallback_items(self, q):
        return [
            Item(f"Buscar «{q}» en la web", "Google", "web-browser", lambda: self._web(q), "Más"),
            Item(f"Preguntar a la IA: {q}", f"{core.ai_name()} · ↵ responde acá · Ctrl+↵ terminal",
                 "help-about", lambda: self._ask_inline(q), "Más",
                 alt=lambda: core.ask_ai(q)),
        ]

    def _web(self, q):
        core.open_url(core.WEB_SEARCH.format(urllib.parse.quote_plus(q)))

    def calc_card(self, q):
        res = core.calc(q)
        if res is None:
            return None, []
        card = (f"<span alpha='60%'>{GLib.markup_escape_text(q)} =</span>\n"
                f"<span size='xx-large' weight='bold'>{GLib.markup_escape_text(res)}</span>")
        return card, [Item(f"= {res}", "↵ copiar resultado", "accessories-calculator",
                           lambda: core.copy(res), "Calculadora")]

    def file_items(self, paths, section="Archivos"):
        home = os.path.expanduser("~")
        out = []
        for p in paths:
            p = p.rstrip("/")
            thumb = None
            if os.path.isdir(p):
                icon = "folder"
            else:
                ctype, _ = Gio.content_type_guess(p, None)
                icon = Gio.content_type_get_icon(ctype)
                if ctype.startswith("image/"):
                    thumb = image_thumb(p)
            parent = os.path.dirname(p).replace(home, "~", 1)
            out.append(Item(os.path.basename(p), parent, icon,
                            lambda p=p: core.spawn(["xdg-open", p]), section,
                            alt=lambda p=p: core.spawn(["xdg-open", os.path.dirname(p)]),
                            pixbuf_path=thumb))
        return out

    def clip_items(self, q, limit=60, section="Portapapeles"):
        ql = q.lower()
        only_img = ql in ("img", "imagen", "imagenes", "imágenes", "image")
        out = []
        for c in self.clip:
            if c["k"] == "img":
                if ql and not only_img:
                    continue
                try:
                    _, w, h = GdkPixbuf.Pixbuf.get_file_info(c["p"])
                    sub = f"Imagen {w}×{h}"
                except Exception:  # noqa: BLE001
                    sub = "Imagen"
                out.append(Item("Imagen", sub + " · ↵ copiar · Ctrl+↵ copiar y pegar", "image-x-generic",
                                self._clip(c["i"]), section, alt=self._clip(c["i"], True),
                                pixbuf_path=c["p"]))
            else:
                t = c.get("t", "")
                if only_img or (ql and ql not in t.lower()):
                    continue
                first = " ".join(t.split())[:120] or "(vacío)"
                lines = t.count("\n") + 1
                sub = f"{lines} líneas · {len(t)} caracteres" if lines > 1 else f"{len(t)} caracteres"
                out.append(Item(first, sub, "edit-paste", self._clip(c["i"]), section,
                                alt=self._clip(c["i"], True)))
            if len(out) >= limit:
                break
        return out

    def _clip(self, index, paste=False):
        def go():
            clip_select(index, paste)
            if not paste:
                core.notify("Copiado al portapapeles")
        return go

    # ── modos ────────────────────────────────────────────────────────
    def mode_mixed(self, q):
        if not q:
            if self.recent_mode:
                return self.render(self.app_items("", limit=8), None,
                                   "recientes · ↵ abrir · Esc cerrar")
            return self.render([])
        if q.lower() in STAT_WORDS:
            return self.mode_stats("")
        if q.startswith("/"):
            return self.slash_hint(q[1:].strip())
        if q == "?":
            return self.render([Item(name, f"/{key} + espacio", icon,
                                     lambda m=mid: self.set_mode(m) or False, "Atajos", close=False)
                                for key, mid, name, icon in MODES]
                               + [Item("Buscar archivos rápido", "«/ » + nombre · «buscar img», «buscar pdf»… por tipo", "system-file-manager",
                                       lambda: self.set_mode("files") or False, "Atajos", close=False)],
                               None, "↵ entrar al modo · Ctrl+↵ alternativa en cada resultado · Esc cerrar")
        card, items = self.calc_card(q)
        if re.match(r"^(https?://|www\.)\S+$|^[\w-]+(\.[\w-]+)+(/\S*)?$", q) and not card:
            url = q if q.startswith("http") else "https://" + q
            items.append(Item(f"Abrir {url}", "navegador predeterminado", "web-browser",
                              lambda: core.open_url(url), "Web"))
        ql = q.lower()
        if len(ql) >= 2:
            for mid, words in MODE_HINTS.items():
                key, _, name, icon = MODE_BY_ID[mid]
                if any(w.startswith(ql) for w in words.split()):
                    items.append(Item(name, f"modo · /{key} + espacio", icon,
                                      lambda m=mid: self.set_mode(m) or False, "Modos", close=False))
        items += self.app_items(q)
        items += self.action_items(q, 5) if len(q) >= 3 else []
        items += self.power_items(q) if len(q) >= 3 else []
        items += self.ssh_items(q, 4) if len(q) >= 2 else []
        items += self.remmina_items(q, 5) if len(q) >= 2 else []
        if len(q) >= 3:
            items += self.clip_items(q, 3)
        base = items + self.fallback_items(q)
        self.render(base, card)
        if len(q) >= 3:
            self.later(220, lambda gen: run_bg(
                lambda: core.find_files(q), self.deliver(gen, lambda paths: self.render(
                    items + (self.file_items(paths[:6]) if isinstance(paths, list) else [])
                    + self.fallback_items(q), card))))

    def slash_hint(self, w):
        """«/gi…»: todavía se está escribiendo el modo; sugiere en vez de saltar a archivos."""
        wl, seen, items = w.lower(), set(), []
        for word, mid in WORD_MODES.items():
            if wl and word.startswith(wl) and mid not in seen:
                seen.add(mid)
                _, _, name, icon = MODE_BY_ID[mid]
                items.append(Item(name, f"/{word} + espacio", icon,
                                  lambda m=mid: self.set_mode(m) or False, "Modos", close=False))
        if wl:
            items.append(Item(f"Buscar archivos «{w}»", "o «/ nombre» (barra + espacio)", "system-file-manager",
                              lambda: self.set_mode("files", w) or False, "Archivos", close=False))
        self.render(items, None if items else "<span alpha='60%'>/modo + espacio · «/ » + nombre = archivos</span>",
                    "↵ elegir · «/gif gatos» entra directo")

    def mode_clip(self, q):
        items = self.clip_items(q)
        if not self.clip:
            return self.render([], "<span alpha='60%'>Cargando portapapeles…</span>")
        self.render(items, None if items else "<span alpha='60%'>Nada coincide</span>",
                    "↵ copiar · Ctrl+↵ copiar y pegar · «img» = solo imágenes · ⌫ salir")

    def mode_ssh(self, q):
        items = self.ssh_items(q)
        if q and q not in core.ssh_hosts():
            items.insert(0, Item(f"Conectar a {q}", "ssh", "utilities-terminal",
                                 lambda: core.run_ssh(q), "Servidores"))
        self.render(items)

    def mode_rdp(self, q):
        items = self.remmina_items(q, 80)
        if q:
            target = q if "://" in q else f"rdp://{q}"
            quick = [Item(f"RDP a {q}", "conexión nueva · pide credenciales", "org.remmina.Remmina",
                          lambda: core.run_rdp(target), "Conexión nueva"),
                     Item(f"VNC a {q}", "conexión nueva", "org.remmina.Remmina",
                          lambda: core.run_rdp(f"vnc://{q}"), "Conexión nueva")]
            items = items + quick if items else quick
        items.append(Item("Abrir Remmina", "", "org.remmina.Remmina",
                          lambda: core.spawn(["remmina"]), "Opciones"))
        self.render(items, None, "↵ conectar con el perfil guardado · ⌫ salir")

    def mode_files(self, q):
        filtros = ("<span alpha='60%'>Filtrá por tipo: <b>img</b> · <b>audio</b> · <b>video</b> · "
                   "<b>doc</b> · <b>pdf</b> · <b>zip</b> · <b>.ext</b>  —  ej. «buscar img logo», «buscar .png fondo»; "
                   "solo el tipo muestra los más recientes</span>")
        if len(q) < 2:
            return self.render([], "<span alpha='60%'>Escribí al menos 2 letras…</span>\n" + filtros)
        name, label, _exts = core.parse_file_query(q)
        que = (f"{label} " if label else "") + (f"«{name}»" if name else "recientes")
        self.render([], "<span alpha='60%'>Buscando…</span>")
        self.later(150, lambda gen: run_bg(lambda: core.find_files(q), self.deliver(gen, lambda paths: self.render(
            self.file_items(paths, section=label or "Archivos") if isinstance(paths, list) else [],
            None if paths else f"Sin resultados: {GLib.markup_escape_text(que.strip() or q)}\n" + filtros,
            "↵ abrir · Ctrl+↵ abrir carpeta · ⌫ salir"))))

    def mode_web(self, q):
        if not q:
            return self.render([])
        items = []
        if re.match(r"^(https?://|www\.)\S+$|^[\w-]+(\.[\w-]+)+(/\S*)?$", q):
            url = q if q.startswith("http") else "https://" + q
            items.append(Item(f"Abrir {url}", "", "web-browser", lambda: core.open_url(url), "Web"))
        items.append(Item(f"Buscar «{q}»", "Google", "web-browser", lambda: self._web(q), "Web"))
        self.render(items)

    def ai_shot(self):
        """Elige un área con slurp, la captura y abre la IA con la imagen adjunta."""
        self.hide()

        def grab():
            try:
                z = subprocess.run(["slurp", "-d"], capture_output=True, text=True,
                                   timeout=120).stdout.strip()
            except Exception:
                return ""
            if not z:
                return ""
            path = f"/tmp/rolight-ia-{int(__import__('time').time())}.png"
            r = subprocess.run(["grim", "-g", z, path], capture_output=True, timeout=30)
            return path if r.returncode == 0 and os.path.exists(path) else ""

        def done(path):
            self.ai_image = path or None
            self.show()
            self.set_mode("ai")
            if path:
                core.notify("Captura lista", "Escribí qué querés preguntar")

        run_bg(grab, done)

    def _ai_capture_item(self):
        if self.ai_image:
            return Item("Captura adjunta", f"{os.path.basename(self.ai_image)} · click para quitarla",
                        "edit-delete", self._ai_clear_image, "Captura", close=False)
        return Item("Preguntar sobre una captura", "Super+Alt+A · elegí el área de la pantalla",
                    "camera-photo", self.ai_shot, "Captura", close=False)

    def _ai_clear_image(self):
        if self.ai_image and os.path.exists(self.ai_image):
            try:
                os.remove(self.ai_image)
            except OSError:
                pass
        self.ai_image = None
        self.update()
        return False

    def mode_ai(self, q):
        cap = self._ai_capture_item()
        if self.ai_answer:
            ans = self.ai_answer
            items = [
                Item("Copiar respuesta", "", "edit-copy", lambda: core.copy(ans)),
                Item("Seguir la charla en terminal", core.ai_name(), "utilities-terminal",
                     lambda s=self.ai_session: core.ask_ai(q, s)),
            ]
            if cap:
                items.append(cap)
            return self.render(items,
                               f"<span size='small'>{GLib.markup_escape_text(ans)}</span>",
                               "↵ elegir · escribí para preguntar otra cosa · Esc cerrar")
        if not q:
            return self.render([cap] if cap else [])
        items = [Item(f"Preguntar: {q}",
                      f"↵ responde acá · Ctrl+↵ abre {core.ai_name()} en terminal",
                      "help-about", lambda: self._ask_inline(q), alt=lambda: core.ask_ai(q))]
        if cap:
            items.append(cap)
        self.render(items)

    def _ask_inline(self, q):
        if self.mode != "ai":
            self.set_mode("ai", q)
        self.render([], "<span alpha='60%'>Pensando…</span>", "Esc cerrar")
        gen = self.gen

        def ask():
            home = os.path.expanduser("~")
            img = self.ai_image if self.ai_image and os.path.exists(self.ai_image) else None
            if core.AI_BACKEND == "opencode":
                cmd = ["opencode", "run", "--format", "json"]
                if img:
                    cmd += ["--file", img]
                cmd.append(f"{AI_SYSTEM}\n\n{q}")
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=180, cwd=home)
                parts, sid = [], None
                for line in r.stdout.splitlines():
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    sid = ev.get("sessionID") or sid
                    if ev.get("type") == "text":
                        parts.append(ev.get("part", {}).get("text", ""))
                return "".join(parts).strip() or r.stderr.strip(), sid
            prompt = q + (f"\n\nAnalizá la imagen adjunta: {img}" if img else "")
            r = subprocess.run(["claude", "-p", prompt, "--append-system-prompt", AI_SYSTEM],
                               capture_output=True, text=True, timeout=120, cwd=home)
            return (r.stdout or r.stderr).strip(), None

        def done(res):
            if isinstance(res, Exception):
                self.ai_answer, self.ai_session = f"Error: {res}", None
            else:
                self.ai_answer, self.ai_session = res
            self.mode_ai(q)
        run_bg(ask, self.deliver(gen, done))
        return False

    def mode_calc(self, q):
        card, items = self.calc_card(q)
        self.render(items, card or (q and "<span alpha='60%'>…</span>"))

    def mode_weather(self, q):
        city = q
        if city in self.weather_cache:
            return self._show_weather(city, self.weather_cache[city])
        self.render([], "<span alpha='60%'>Consultando el clima…</span>")
        self.later(450 if q else 0, lambda gen: run_bg(
            lambda: core.weather(city), self.deliver(gen, lambda res: self._show_weather(city, res))))

    def _show_weather(self, city, res):
        if isinstance(res, Exception):
            return self.render([], f"No pude obtener el clima ({GLib.markup_escape_text(type(res).__name__)})")
        self.weather_cache[city] = res
        msg, days = res
        loc = urllib.parse.quote(city or core.WEATHER_CITY)
        full = lambda: core.spawn(core.TERMINAL + ["--class", "rolight-ai", "--title", "Clima", "--hold",  # noqa: E731
                                                   "curl", "-s", f"https://wttr.in/{loc}?lang=es"])
        self.render([Item(f"{d}   {t}", f"{desc} · lluvia {rain}%", "weather-few-clouds", full, "Pronóstico")
                     for d, t, desc, rain in days], msg, "↵ pronóstico completo · ⌫ salir")

    def mode_time(self, q):
        msg = core.time_message(q)
        hhmm = re.search(r"\d\d:\d\d", msg)
        items = [Item(f"Copiar {hhmm.group()}", "", "edit-copy", lambda: core.copy(hhmm.group()))] if hhmm else []
        self.render(items, msg)

    def action_items(self, q, limit=100):
        words = q.lower().split()
        out = []
        for title, kw, icon, cmd, sec, keep in ACTIONS:
            hay = f"{title.lower()} {kw}"
            if all(w in hay for w in words):
                out.append(Item(title, sec, icon, lambda c=cmd: core.spawn(["sh", "-c", c]),
                                "Acciones" if limit < 100 else sec, close=not keep))
            if len(out) >= limit:
                break
        return out

    def mode_actions(self, q):
        self.render(self.action_items(q), None, "↵ ejecutar · volumen/brillo/música/wallpaper quedan abiertos · ⌫ salir")

    def mode_bw(self, q):
        if not shutil_which("rbw"):
            return self.render([], "rbw no está instalado")

        def show(res):
            if isinstance(res, Exception):
                return self.render([], f"Error con Bitwarden: {GLib.markup_escape_text(str(res))}")
            if res is None:
                return self.render([Item("Desbloquear Bitwarden", "te pide la contraseña maestra", "dialog-password",
                                         self._bw_unlock, close=False)], "<b>Bitwarden está bloqueado</b>")
            words = q.lower().split()
            items = []
            first = None
            for e in res:
                hay = f"{e['name']} {e['user']} {e['folder']}".lower()
                if words and not all(w in hay for w in words):
                    continue
                sub = " · ".join(filter(None, [e["user"], e["folder"]]))
                first = first or e
                items.append(Item(e["name"], sub, "dialog-password", self._bw_copy(e, "password"),
                                  "Bóveda", alt=self._bw_copy(e, "user")))
                if len(items) >= 60:
                    break
            items += [
                Item(f"Copiar código 2FA de {first['name']}", "TOTP", "appointment-soon",
                     self._bw_copy(first, "totp"), "Opciones"),
            ] if first else []
            items += [
                Item("Sincronizar bóveda", "rbw sync", "view-refresh", self._bw_sync, "Opciones", close=False),
                Item("Bloquear Bitwarden", "rbw lock", "system-lock-screen",
                     lambda: (subprocess.run(["rbw", "lock"], timeout=5), self.sys_cache.pop("bw", None)), "Opciones"),
            ] if items or not words else []
            self.render(items, None if items else "<span alpha='60%'>Nada coincide</span>",
                        f"↵ copiar contraseña · Ctrl+↵ copiar usuario · se borra a los {CLIP_CLEAR_SECONDS}s · ⌫ salir")
        self.async_mode("bw", rbw_list, show, "Abriendo bóveda…")

    def _bw_copy(self, e, what):
        def go():
            if what == "user":
                if e["user"]:
                    copy_secret(e["user"])
                    core.notify("Usuario copiado", e["name"])
                return
            cmd = ["rbw", "code", e["id"]] if what == "totp" else ["rbw", "get", e["id"]]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            val = r.stdout.rstrip("\n")
            if r.returncode or not val:
                core.notify("Bitwarden", (r.stderr or "sin dato").strip()[:200])
                return
            copy_secret(val)
            core.notify("Código 2FA copiado" if what == "totp" else "Contraseña copiada",
                        f"{e['name']} · se borra en {CLIP_CLEAR_SECONDS}s")
        return go

    def _bw_unlock(self):
        # pinentry necesita el teclado: ocultamos el Rolight mientras pide la clave
        self.hide()

        def done(res):
            ok = not isinstance(res, Exception) and res.returncode == 0
            self.sys_cache.pop("bw", None)
            if ok:
                self.app.open_mode("bw")
            else:
                core.notify("Bitwarden", "No se pudo desbloquear")
            return False
        run_bg(lambda: subprocess.run(["rbw", "unlock"], capture_output=True, timeout=180), done)
        return None

    def _bw_sync(self):
        self.bg_cmd(["rbw", "sync"], "Bóveda sincronizada")()
        self.sys_cache.pop("bw", None)
        return False

    def mode_updates(self, q):
        def show(res):
            if isinstance(res, Exception):
                self.render([], f"<span foreground='#F8747E'>Actualizaciones: "
                                f"{GLib.markup_escape_text(str(res))}</span>")
                return
            items = [
                Item("Actualizar ahora", "abre el actualizador del sistema en una terminal",
                     "system-software-update", self._updates_run, "Actualizaciones"),
                Item("Refrescar", "vuelve a mirar los paquetes", "view-refresh",
                     self._updates_refresh, "Actualizaciones"),
            ]
            self.render(items, updates.card_markup(res),
                        "paquetes pendientes · ↵ ejecutar · Esc cerrar")

        self.async_mode("updates", updates.list_updates, show, loading="Mirando paquetes…")

    def _updates_run(self):
        self.hide()
        core.spawn(core.TERMINAL + ["--class", "rolight-ai", "--title", "Actualizar el sistema",
                                    os.path.expanduser("~/.scripts/actualizar.sh")])
        return False

    def _updates_refresh(self):
        self.sys_cache.pop("updates", None)
        self.render([], "<span alpha='60%'>Actualizando…</span>")
        run_bg(updates.list_updates,
               lambda r: (None if isinstance(r, Exception)
                          else self.sys_cache.__setitem__("updates", r), self.update()))
        return False

    def mode_acronis(self, q):
        def show(res):
            if isinstance(res, Exception):
                self.render([], f"<span foreground='#F9E2AF'>Acronis: "
                                f"{GLib.markup_escape_text(str(res))}</span>")
                return
            url = (res.get("url") or "").rstrip("/")
            dash = res.get("dashboard") or "acronis-backup-status"
            items = [
                Item("Abrir dashboard de Acronis", "backup status en Grafana", "web-browser",
                     lambda: core.open_url(f"{url}/d/{dash}"), "Acronis"),
                Item("Actualizar ahora", "vuelve a consultar los backups", "view-refresh",
                     self._acronis_refresh, "Acronis"),
            ]
            self.render(items, acronis.card_markup(res),
                        "backups de VMware · ↵ abrir · Esc cerrar")

        self.async_mode("acronis", acronis.fetch, show, loading="Consultando Acronis…")

    def _acronis_refresh(self):
        self.sys_cache.pop("acronis", None)
        self.render([], "<span alpha='60%'>Actualizando…</span>")
        run_bg(lambda: acronis.fetch(force=True),
               lambda r: (None if isinstance(r, Exception)
                          else self.sys_cache.__setitem__("acronis", r), self.update()))
        return False

    def mode_grafana(self, q):
        def show(res):
            if isinstance(res, Exception):
                self.render([], f"<span foreground='#F8747E'>Grafana: "
                                f"{GLib.markup_escape_text(str(res))}</span>")
                return
            url = (res.get("url") or "").rstrip("/")
            items = [
                Item("Abrir alertas", "alerting/list en el navegador", "web-browser",
                     lambda: core.open_url(url + "/alerting/list"), "Grafana"),
                Item("Abrir Grafana", url, "web-browser",
                     lambda: core.open_url(url), "Grafana"),
                Item("Actualizar ahora", "vuelve a consultar las alertas", "view-refresh",
                     self._grafana_refresh, "Grafana"),
            ]
            self.render(items, grafana.card_markup(res),
                        "alertas activas · ↵ abrir · Esc cerrar")

        self.async_mode("grafana", grafana.fetch, show, loading="Consultando Grafana…")

    def _grafana_refresh(self):
        self.sys_cache.pop("grafana", None)
        self.render([], "<span alpha='60%'>Actualizando…</span>")
        run_bg(lambda: grafana.fetch(force=True),
               lambda r: (None if isinstance(r, Exception)
                          else self.sys_cache.__setitem__("grafana", r), self.update()))
        return False

    def mode_calendar(self, q):
        if getattr(self, "_cal_widget", None) is None:
            cal = Gtk.Calendar()
            cal.get_style_context().add_class("rolight-cal")
            cal.connect("day-selected", self._cal_update)
            self._cal_widget = cal
            self._cal_label = Gtk.Label(xalign=0)
            self._cal_label.get_style_context().add_class("cal-today")
        cal, lbl = self._cal_widget, self._cal_label
        for w in (cal, lbl):
            parent = w.get_parent()
            if parent:
                parent.remove(w)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.get_style_context().add_class("calpage")
        head = Gtk.Box(spacing=8)
        title = Gtk.Label(xalign=0)
        title.set_markup("<b>Calendario</b>")
        title.get_style_context().add_class("cal-title")
        head.pack_start(title, False, False, 0)
        hoy = Gtk.Button(label="Hoy")
        hoy.get_style_context().add_class("cal-hoy")
        hoy.connect("clicked", self._cal_today)
        head.pack_end(hoy, False, False, 0)
        box.pack_start(head, False, False, 0)
        box.pack_start(Gtk.Separator(), False, False, 0)
        box.pack_start(cal, False, False, 0)
        box.pack_start(lbl, False, False, 0)
        hint = Gtk.Label(xalign=0)
        hint.set_markup("<span alpha='45%'>click en un día de otro mes para hojear</span>")
        box.pack_start(hint, False, False, 0)
        self._cal_update(cal)
        self.render([], footer="calendario · ↵ hoy · Esc cerrar", widget=box)

    def _cal_update(self, cal):
        y, m, d = cal.get_date()
        date = __import__("datetime").date(y, m + 1, d)
        dias = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
        meses = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
                 "agosto", "septiembre", "octubre", "noviembre", "diciembre")
        texto = f"{dias[date.weekday()]} {date.day} de {meses[date.month - 1]} de {date.year}"
        self._cal_label.set_markup(f"<b>{texto}</b>  "
                                   f"<span alpha='45%'>· semana {date.isocalendar()[1]}</span>")

    def _cal_today(self, _b=None):
        t = __import__("datetime").date.today()
        self._cal_widget.select_month(t.month - 1, t.year)
        self._cal_widget.select_day(t.day)
        self._cal_update(self._cal_widget)

    def mode_usage(self, q):
        def show(rep):
            if isinstance(rep, Exception):
                self.render([], f"<span foreground='{usage.RED}'>No se pudo leer el consumo: "
                                f"{GLib.markup_escape_text(str(rep))}</span>")
                return
            items = [
                Item("Actualizar ahora", "vuelve a consultar Claude y OpenCode",
                     "view-refresh", self._usage_refresh, "Consumo IA"),
                Item("Uso de Claude en la web", "claude.ai/settings/usage", "web-browser",
                     lambda: core.open_url("https://claude.ai/settings/usage"), "Abrir"),
                Item("OpenCode Console", "suscripción, claves y facturación", "web-browser",
                     lambda: core.open_url("https://opencode.ai/console"), "Abrir"),
                Item("Sesiones de IA", "retomar una sesión de Claude u OpenCode",
                     "document-open-recent", lambda: self.set_mode("sessions"), "Ver"),
            ]
            self.render(items, usage.card_markup(rep),
                        "tokens y límites de tus suscripciones · ↵ abrir · Esc cerrar")

        self.async_mode("usage", usage.report, show, loading="Consultando consumo…")

    def _usage_refresh(self):
        self.sys_cache.pop("usage", None)
        self.render([], "<span alpha='60%'>Actualizando…</span>")
        run_bg(lambda: usage.report(force=True),
               lambda rep: (None if isinstance(rep, Exception)
                            else self.sys_cache.__setitem__("usage", rep), self.update()))
        return False

    def mode_stats(self, q, keep_sel=False):
        d = self.stats.snapshot()
        if not d["procs"]:  # primera lectura: sin delta todavía
            d = (GLib.usleep(250000), self.stats.snapshot())[1]
        ql = q.lower()
        items = []
        for cpu, mem, name, pid in d["procs"]:
            if ql and ql not in name.lower():
                continue
            items.append(Item(name, f"CPU {cpu:.1f}%  ·  RAM {mem:.1f}%  ·  PID {pid}", "utilities-system-monitor",
                              lambda: core.spawn(core.TERMINAL + ["--title", "btop", "btop"]),
                              "Procesos que más consumen",
                              alt=lambda p=pid, n=name: self._kill_confirm(p, n)))
            if len(items) >= 8:
                break
        items.append(Item("Abrir btop", "monitor completo", "utilities-system-monitor",
                          lambda: core.spawn(core.TERMINAL + ["--title", "btop", "btop"]), "Más"))
        sel = self.listbox.get_selected_row()
        idx = sel.get_index() if (keep_sel and sel) else 0
        self.render(items, stats_markup(d), "en vivo · ↵ abrir btop · Ctrl+↵ terminar proceso · Esc cerrar")
        row = self.listbox.get_row_at_index(min(idx, len(items) - 1))
        if row:
            self.listbox.select_row(row)
        if self._stats_timer is None:
            self._stats_timer = GLib.timeout_add(1000, self._stats_tick)

    def _stats_tick(self):
        live = self.win.get_visible() and not self.confirm and (
            self.mode == "stats" or (self.mode is None and self.query().lower() in STAT_WORDS))
        if not live:
            self._stats_timer = None
            return False
        self.mode_stats(self.query() if self.mode == "stats" else "", keep_sel=True)
        return True

    def _kill_confirm(self, pid, name):
        self.confirm = (f"¿Terminar <b>{GLib.markup_escape_text(name)}</b> (PID {pid})?", [
            Item(f"Sí, terminar {name}", "kill -TERM", "process-stop",
                 lambda: subprocess.run(["kill", "-TERM", str(pid)], timeout=3)),
            Item("Cancelar", "", "dialog-cancel", self._cancel_confirm, close=False),
        ])
        self.update()
        return False

    def mode_power(self, q):
        self.render(self.power_items(q))

    # ── modos de sistema (async) ─────────────────────────────────────
    def async_mode(self, key, loader, show, loading="Cargando…"):
        """Muestra lo cacheado al instante y refresca en segundo plano."""
        cached = self.sys_cache.get(key)
        if cached is not None:
            show(cached)
        else:
            self.render([], f"<span alpha='60%'>{loading}</span>")
        gen = self.gen
        def done(res):
            if not isinstance(res, Exception):
                self.sys_cache[key] = res
            if gen == self.gen and self.win.get_visible():
                show(res)
        run_bg(loader, done)

    def bg_cmd(self, cmd, ok_msg, refresh=True):
        def go():
            def run():
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=40)
                return r.returncode, (r.stdout + r.stderr).strip()

            def done(res):
                if isinstance(res, Exception) or res[0] != 0:
                    detail = str(res) if isinstance(res, Exception) else res[1][-200:]
                    core.notify("Falló", detail)
                else:
                    core.notify(ok_msg)
                if refresh and self.win.get_visible():
                    self.update()
            run_bg(run, done)
            self.render([], "<span alpha='60%'>Procesando…</span>")
            return False
        return go

    def mode_wifi(self, q):
        def show(res):
            if isinstance(res, Exception):
                return self.render([], f"Error leyendo Wi-Fi: {GLib.markup_escape_text(str(res))}")
            radio, nets = res
            ql = q.lower()
            items = []
            if radio != "enabled":
                return self.render([Item("Encender Wi-Fi", "", "network-wireless",
                                         self.bg_cmd(["nmcli", "radio", "wifi", "on"], "Wi-Fi encendido"))])
            for n in nets:
                if ql and ql not in n["ssid"].lower():
                    continue
                s = n["signal"]
                lvl = "excellent" if s >= 75 else "good" if s >= 50 else "ok" if s >= 25 else "weak"
                sub = " · ".join(filter(None, ["conectado" if n["active"] else ("guardada" if n["saved"] else ""),
                                               f"{s}%", n["sec"] or "abierta"]))
                if n["active"]:
                    act = self.bg_cmd(["nmcli", "connection", "down", "id", n["ssid"]], f"Desconectado de {n['ssid']}")
                elif n["saved"]:
                    act = self.bg_cmd(["nmcli", "connection", "up", "id", n["ssid"]], f"Conectado a {n['ssid']}")
                elif n["sec"]:
                    act = (lambda ssid=n["ssid"]: core.spawn(core.TERMINAL + [
                        "--class", "rolight-ai", "--title", f"Wi-Fi {ssid}", "--hold",
                        "nmcli", "--ask", "dev", "wifi", "connect", ssid]))
                else:
                    act = self.bg_cmd(["nmcli", "dev", "wifi", "connect", n["ssid"]], f"Conectado a {n['ssid']}")
                items.append(Item(n["ssid"], sub, f"network-wireless-signal-{lvl}", act,
                                  "Conectada" if n["active"] else "Redes"))
            items += [
                Item("Buscar redes de nuevo", "", "view-refresh", self._wifi_rescan, "Opciones", close=False),
                Item("Apagar Wi-Fi", "", "network-wireless-offline",
                     self.bg_cmd(["nmcli", "radio", "wifi", "off"], "Wi-Fi apagado"), "Opciones"),
                Item("Configuración avanzada", "nm-connection-editor", "preferences-system-network",
                     lambda: core.spawn(["nm-connection-editor"]), "Opciones"),
            ]
            self.render(items, None, "↵ conectar/desconectar · redes nuevas piden clave en una terminal · ⌫ salir")
        self.async_mode("wifi", wifi_scan, show, "Buscando redes…")

    def _wifi_rescan(self):
        self.sys_cache.pop("wifi", None)
        self.async_mode("wifi", lambda: wifi_scan(True), lambda r: (self.sys_cache.__setitem__("wifi", r), self.update()),
                        "Escaneando…")
        return False

    def mode_bt(self, q):
        def show(res):
            if isinstance(res, Exception):
                return self.render([], f"Error leyendo bluetooth: {GLib.markup_escape_text(str(res))}")
            powered, devs = res
            if not powered:
                return self.render([Item("Encender Bluetooth", "", "bluetooth",
                                         self.bg_cmd(["bluetoothctl", "power", "on"], "Bluetooth encendido"))])
            ql = q.lower()
            items = []
            for d in devs:
                if ql and ql not in d["name"].lower():
                    continue
                sub = "conectado" if d["connected"] else "desconectado"
                if d["battery"]:
                    sub += f" · batería {d['battery']}%"
                cmd = "disconnect" if d["connected"] else "connect"
                msg = f"{'Desconectado' if d['connected'] else 'Conectado'}: {d['name']}"
                items.append(Item(d["name"], sub, d["icon"], self.bg_cmd(["bluetoothctl", cmd, d["mac"]], msg),
                                  "Conectados" if d["connected"] else "Dispositivos"))
            items += [
                Item("Emparejar dispositivo nuevo", "bluetuith", "bluetooth",
                     lambda: core.spawn(core.TERMINAL + ["--class", "rolight-ai", "--title", "Bluetooth",
                                                         "bluetuith"]), "Opciones"),
                Item("Apagar Bluetooth", "", "bluetooth-disabled",
                     self.bg_cmd(["bluetoothctl", "power", "off"], "Bluetooth apagado"), "Opciones"),
            ]
            self.render(items, None, "↵ conectar/desconectar · ⌫ salir")
        self.async_mode("bt", bt_devices, show, "Leyendo dispositivos…")

    def mode_sessions(self, q):
        def show(res):
            if isinstance(res, Exception):
                return self.render([], f"Error leyendo sesiones: {GLib.markup_escape_text(str(res))}")
            if not res:
                return self.render([], "No encontré sesiones de Claude Code, OpenCode ni Hermes")
            words = q.lower().split()
            items = []
            home = os.path.expanduser("~")
            for tool, title, cwd, ts, cmd in res:
                where = cwd.replace(home, "~", 1) if cwd else ""
                if words and not all(w in f"{tool} {title} {where}".lower() for w in words):
                    continue
                run = ["sh", "-c", 'cd "$0" 2>/dev/null; exec "$@"', cwd or home] + cmd
                items.append(Item(title, f"{tool}  ·  {where}  ·  {_ago(ts)}" if where else f"{tool}  ·  {_ago(ts)}",
                                  "utilities-terminal",
                                  lambda r=run, t=title: core.spawn(core.TERMINAL + ["--title", t[:60]] + r),
                                  "Recientes"))
                if len(items) >= 60:
                    break
            self.render(items, None, "↵ retomar en terminal · escribí para filtrar (claude, opencode, hermes…) · ⌫ salir")
        self.async_mode("sessions", ai_sessions, show, "Buscando sesiones…")

    def mode_vpn(self, q):
        def show(res):
            if isinstance(res, Exception):
                return self.render([], f"Error con NetworkManager: {GLib.markup_escape_text(str(res))}")
            names, active = res
            ql = q.lower()
            items = []
            card = None
            if active:
                card = f"<b>VPN conectada</b>\n<span alpha='60%'>{GLib.markup_escape_text(', '.join(active))}</span>"
                for n in active:
                    items.append(Item(f"Desconectar {n}", "nmcli", "network-vpn-disconnected",
                                      self.bg_cmd(["nmcli", "connection", "down", n], "VPN desconectada"), "Estado"))
            for name, kind in names:
                if name in active or (ql and ql not in name.lower()):
                    continue
                items.append(Item(name, kind, "network-vpn", lambda n=name: core.spawn(core.TERMINAL + [
                    "--class", "rolight-ai", "--title", f"VPN {n}", "--hold",
                    "nmcli", "--ask", "connection", "up", n]), "Perfiles"))
            items.append(Item("Configurar VPNs", "nm-connection-editor", "network-vpn",
                              lambda: core.spawn(["nm-connection-editor"]), "Opciones"))
            self.render(items, card, "↵ conectar (si pide clave, abre una terminal flotante) · ⌫ salir")
        self.async_mode("vpn", vpn_profiles, show, "Consultando VPNs…")

    def mode_monitor(self, q):
        try:
            outs = json.loads(sh(["swaymsg", "-t", "get_outputs"], 3))
        except Exception:  # noqa: BLE001
            outs = []
        connected = {o["name"] for o in outs}
        active = ", ".join(f"{o['name']} {o['rect']['width']}×{o['rect']['height']}"
                           + (f" ↻{kanshi_transform(o['transform'])}" if o.get("transform") not in (None, "normal") else "")
                           for o in outs if o.get("active"))
        ql = q.lower()
        items = []
        for name, lines in kanshi_profiles():
            names = {l.split()[1].strip('"') for l in lines}
            if not names <= connected or (ql and ql not in name.lower()):
                continue
            exact = names == connected
            sub = ("coincide con lo conectado · " if exact else "") + "; ".join(
                " ".join(l.split()[1:3]) for l in lines)
            items.append(Item(name.replace("_", " "), sub, "video-display",
                              lambda l=lines, n=name: (apply_kanshi(l), core.notify("Monitores", n)),
                              "Perfiles kanshi"))
        for path in sorted(glob_scripts()):
            base = os.path.basename(path)
            if ql and ql not in base.lower():
                continue
            items.append(Item(base, "script de sway", "utilities-terminal",
                              lambda p=path: core.spawn(["sh", p]), "Scripts"))
        items.append(Item("Configurar pantallas", "nwg-displays", "preferences-desktop-display",
                          lambda: core.spawn(["nwg-displays"]), "Opciones"))
        self.render(items, f"<span alpha='60%'>Activos:</span> {GLib.markup_escape_text(active)}",
                    "↵ aplicar perfil · ⌫ salir")


    # ── sonido (PipeWire / PulseAudio) ───────────────────────────────
    BT_CODECS = {  # orden de calidad y explicación corta
        "LDAC": (0, "la mejor calidad (Sony), gasta más batería"),
        "aptX HD": (1, "muy alta calidad"), "aptX": (2, "alta calidad, poca demora"),
        "AAC": (3, "la mejor calidad para la mayoría de auriculares"),
        "SBC-XQ": (4, "alta calidad y compatible"), "SBC": (5, "básico, el más estable si se corta"),
        "LC3": (6, "llamada con micrófono, buena calidad"), "MSBC": (7, "llamada con micrófono"),
        "mSBC": (7, "llamada con micrófono"), "CVSD": (8, "llamada con micrófono, la calidad más baja"),
    }

    def _audio_do(self, fn, msg=None):
        """Corre un cambio de audio en segundo plano y vuelve a leer el estado."""
        if msg:
            self.set_card(f"<span alpha='60%'>{GLib.markup_escape_text(msg)}…</span>")

        def done(res):
            if isinstance(res, Exception):
                core.notify("Sonido", str(res))
            if self.win.get_visible() and self.mode == "audio":
                self.update()
        run_bg(fn, done)
        return False

    def mode_audio(self, q):
        missing = audio.available()
        if missing:
            return self.render([], f"<b>Sonido</b>\n<span alpha='60%'>{missing}</span>")
        self.async_mode("audio", audio.state, lambda st: self._show_audio(q, st), "Leyendo el audio…")
        if getattr(self, "_audio_timer", None) is None:
            self._audio_timer = GLib.timeout_add(1500, self._audio_tick)

    def _audio_tick(self):
        """Los atajos de sway (Alt+=, Alt+Shift+M…) cambian el audio con rolight abierto: refrescar."""
        if not self.win.get_visible() or self.mode != "audio":
            self._audio_timer = None
            return False

        def done(st):
            if isinstance(st, Exception) or self.mode != "audio" or self.confirm:
                return
            if repr(st) != repr(self.sys_cache.get("audio")):
                self.sys_cache["audio"] = st
                self._show_audio(self.query(), st)
        run_bg(audio.state, done)
        return True

    def _show_audio(self, q, st):
        if isinstance(st, Exception):
            return self.render([], f"No pude leer el audio: {GLib.markup_escape_text(str(st))}")
        e = GLib.markup_escape_text
        out = next((o for o in st["outs"] if o["default"]), None)
        mic = next((m for m in st["mics"] if m["default"]), None)
        lines = []
        if out:
            bits = [f"{out['volume']} %" if not out["muted"] else "<span foreground='#FF9AA2'>silenciado</span>"]
            if out.get("bt"):
                bits.append(f"{out['bt']['kind'].lower()} · {e(out['bt']['codec'])}")
            bits.append("suena " + e(", ".join(out["apps"])) if out["apps"] else "nada sonando")
            lines.append(f"<span size='large' weight='bold'>󰕾  {e(out['name'])}</span>   "
                         f"<span alpha='60%'>{'  ·  '.join(bits)}</span>")
        if mic:
            bits = [f"{mic['volume']} %" if not mic["muted"] else "<span foreground='#FF9AA2'>silenciado</span>",
                    "lo usa " + e(", ".join(mic["apps"])) if mic["apps"] else "nadie lo está usando"]
            lines.append(f"<span weight='bold'>󰍬  {e(mic['name'])}</span>   "
                         f"<span alpha='60%'>{'  ·  '.join(bits)}</span>")
        card = "\n".join(lines) or "<span alpha='60%'>No encontré placas de sonido.</span>"
        do = self._audio_do

        def out_icon(o):
            n = o["name"].lower()
            return ("bluetooth" if o.get("bt") else "audio-headphones" if "auricular" in n
                    else "video-display" if "monitor" in n else "audio-speakers")
        items = []
        for o in st["outs"]:
            if o["default"]:
                sub = "✓ en uso" + (f" · suenan {', '.join(o['apps'])}" if o["apps"] else "")
            else:
                sub = "↵ usar esta salida" + ("" if o["in_profile"] else " (cambia el perfil de la placa)")
            items.append(Item(o["name"], sub, out_icon(o),
                              lambda o=o: do(lambda: audio.use("sink", o), f"Pasando el sonido a {o['name']}"),
                              "Salida · por dónde suena", close=False))
        for m in st["mics"]:
            if m["default"]:
                sub = "✓ en uso" + (f" · lo usa {', '.join(m['apps'])}" if m["apps"] else "")
            elif m.get("bt") and m["bt"]["kind"] == "Música":
                sub = "↵ usar · los auriculares pasan a modo llamada (baja la calidad)"
            else:
                sub = "↵ usar este micrófono"
            items.append(Item(m["name"], sub, "audio-input-microphone",
                              lambda m=m: do(lambda: audio.use("source", m), f"Cambiando a {m['name']}"),
                              "Micrófono", close=False))
        for b in st["bt"]:
            for p in sorted(b["profiles"], key=lambda p: (p["kind"] != "Música",
                                                          self.BT_CODECS.get(p["codec"], (9, ""))[0])):
                why = self.BT_CODECS.get(p["codec"], (9, ""))[1]
                items.append(Item(f"{p['kind']} · {p['codec']}", ("✓ en uso · " if p["active"] else "") + why,
                                  "bluetooth", lambda b=b, p=p: do(lambda: audio.bt_profile(b["card"], p["profile"]),
                                                                 f"Cambiando a {p['codec']}"),
                                  f"Bluetooth · {b['name']} · codec", close=False))
        items += [
            Item("Subir volumen", "Alt+= (en cualquier lado)", "audio-volume-high", lambda: do(lambda: audio.volume(5)),
                 "Volumen", close=False),
            Item("Bajar volumen", "Alt+-", "audio-volume-low", lambda: do(lambda: audio.volume(-5)),
                 "Volumen", close=False),
            Item("Activar el sonido" if out and out["muted"] else "Silenciar la salida", "Alt+Shift+M",
                 "audio-volume-muted", lambda: do(lambda: audio.mute("sink")), "Volumen", close=False),
            Item("Activar el micrófono" if mic and mic["muted"] else "Silenciar el micrófono", "Alt+Shift+V o la tecla de micrófono",
                 "microphone-sensitivity-muted", lambda: do(lambda: audio.mute("source")), "Volumen",
                 close=False),
        ]
        if shutil_which("pavucontrol"):
            items.append(Item("Mezclador completo", "pavucontrol: volumen por app y más", "multimedia-volume-control",
                              lambda: core.spawn(["pavucontrol"]), "Más"))
        ql = q.lower()
        if ql:
            items = [it for it in items if ql in f"{it.title} {it.sub} {it.section}".lower()]
        sel = self.listbox.get_selected_row()
        idx = sel.get_index() if sel else 0
        self.render(items, card, "↵ usar · Alt+=/- volumen · Alt+Shift+M silenciar · Alt+Shift+V mic · Esc cerrar")
        row = self.listbox.get_row_at_index(min(idx, max(len(items) - 1, 0)))
        if row:
            self.listbox.select_row(row)

    # ── notificaciones (dunst) ───────────────────────────────────────
    def mode_notifs(self, q):
        missing = notifs.available()
        if missing:
            return self.render([], f"<b>Notificaciones</b>\n<span alpha='60%'>{missing}</span>")
        hist = notifs.history()
        if self.notif_seen is None:  # al entrar: lo que había sin ver queda arriba y se marca visto
            self.notif_seen = notifs.seen_id()
            notifs.mark_seen(hist)
        e = GLib.markup_escape_text
        muted, until = notifs.paused(), notifs.dnd_until()
        new = [n for n in hist if n["id"] > self.notif_seen]
        if muted:
            w = notifs.waiting()
            card = ("<span size='large' weight='bold'>󰂛  Silenciadas</span>"
                    + (f"  <span alpha='60%'>hasta las {time.strftime('%H:%M', time.localtime(until))}</span>"
                       if until else "")
                    + (f"\n<span alpha='60%'>{w} esperando: aparecen al activarlas</span>" if w else ""))
        else:
            card = (f"<span size='large' weight='bold'>󰂚  Activas</span>   <span alpha='60%'>"
                    f"{len(new) or 'ninguna'} nueva{'s' if len(new) != 1 else ''} · {len(hist)} en el historial</span>")
        redo = lambda fn: (lambda: (fn(), self.update(), False)[-1])  # noqa: E731
        items = []
        if not q:
            items.append(Item("Activar notificaciones" if muted else "Silenciar notificaciones",
                              "click derecho en la campanita también", "preferences-system-notifications"
                              if muted else "notifications-disabled",
                              redo(notifs.toggle_mute), "Estado", close=False))
            if not muted:
                items.append(Item("No molestar 1 hora", "se activan solas después", "notifications-disabled",
                                  redo(lambda: notifs.dnd(60)), "Estado", close=False))
            if hist:
                items.append(Item("Limpiar historial", f"borra las {len(hist)}", "user-trash",
                                  self._notifs_clear_confirm, "Estado", close=False))
        ql = q.lower()
        for n in hist:
            text = f"{n['summary']} {n['body']} {n['app']}".lower()
            if ql and ql not in text:
                continue
            icon = n["icon"] if n["icon"].startswith("/") and os.path.exists(n["icon"]) else (
                "dialog-error" if n["urgency"] == "critical" else "preferences-system-notifications")
            body = " ".join(n["body"].split())
            sub = " · ".join(b for b in (n["app"] if n["app"] != "notify-send" else "",
                                         notifs.ago(n["age"]), body) if b)
            full = f"{n['summary']}\n{n['body']}".strip()
            items.append(Item(n["summary"] or n["app"] or "(sin título)", sub, icon,
                              lambda t=full: core.copy(t),
                              "Nuevas" if n["id"] > self.notif_seen else "Anteriores",
                              alt=redo(lambda i=n["id"]: notifs.remove(i))))
            if len(items) >= 80:
                break
        if not hist:
            card += "\n<span alpha='60%'>No hay nada en el historial.</span>"
        self.render(items, card, "↵ copiar el texto · Ctrl+↵ borrar del historial · ⌫ salir · Esc cerrar")

    def _notifs_clear_confirm(self):
        self.confirm = ("¿Borrar <b>todo</b> el historial de notificaciones?", [
            Item("Sí, limpiar", "dunstctl history-clear", "user-trash",
                 lambda: (notifs.clear(), self._cancel_confirm(), False)[-1], close=False),
            Item("Cancelar", "", "dialog-cancel", self._cancel_confirm, close=False),
        ])
        self.update()
        return False

    # ── música (minitone) ────────────────────────────────────────────
    MUSIC_GENRES = ("jazz", "lofi", "tango", "rock nacional", "folklore", "clásica", "blues", "ambient")

    def _music_do(self, fn, close=False):
        """Corre un control de música en segundo plano y refresca el estado."""
        def done(res):
            if isinstance(res, Exception):
                core.notify("Música", str(res))
            elif res is False:
                core.notify("Música", "No hay más en la lista")
            if not close and self.win.get_visible() and self.mode == "music":
                self._music_refresh(force=True)
        run_bg(fn, done)
        return False

    def _music_play(self, songs, idx, close=False):
        self._music_do(lambda: music.play(songs, idx), close)
        if close:
            self.hide()
        else:
            self.set_card(f"<span alpha='60%'>Conectando con {GLib.markup_escape_text(songs[idx]['title'])}…</span>")
        return False

    def _open_minitone(self):
        core.spawn(core.TERMINAL + ["--class", "rolight-ai", "--title", "minitone", "minitone"])
        self.hide()
        return False

    def _music_markup(self, s):
        if not s:
            return ("<span alpha='60%'>Nada sonando. Buscá una radio o género y ↵ para escuchar"
                    " (con minitone).</span>")
        e = GLib.markup_escape_text
        state = "<span foreground='#E9B350'>⏸ en pausa</span>" if s["paused"] else \
            "<span foreground='#50E9A4'>▶ sonando</span>"
        out = f"<span size='large' weight='bold'>♪ {e(s['station'])}</span>   {state}"
        if s["title"]:
            out += f"\n<span size='large'>{e(s['title'])}</span>"
        t = music.clock(s["elapsed"]) + (f" / {music.clock(s['duration'])}" if s["duration"] else "")
        bits = [s["artist"], s["genre"], f"{s['kbps']} kbps {s['codec']}".strip() if s["kbps"] else s["codec"],
                t, f"vol {s['volume']}%"]
        if s["total"]:
            bits.append(f"{s['index'] + 1}/{s['total']}")
        bits.append("vía minitone" if s["owner"] == "minitone" else "rolight · motor minitone")
        return out + "\n<span alpha='60%'>" + e("  ·  ".join(b for b in bits if b)) + "</span>"

    def _music_controls(self, s):
        if not s:
            return []
        do = self._music_do
        items = [Item("Reanudar" if s["paused"] else "Pausar", "Alt+L (también con rolight cerrado)",
                      "media-playback-start" if s["paused"] else "media-playback-pause",
                      lambda: do(music.toggle), "Reproduciendo", close=False)]
        if s["total"]:
            if s["index"] + 1 < s["total"]:
                items.append(Item("Siguiente", "Alt+K", "media-skip-forward",
                                  lambda: do(lambda: music.step(1)), "Reproduciendo", close=False))
            if s["index"] > 0:
                items.append(Item("Anterior", "Alt+J", "media-skip-backward",
                                  lambda: do(lambda: music.step(-1)), "Reproduciendo", close=False))
        items += [Item("Subir volumen de la radio", "solo la radio · Alt+= sube el de todo", "audio-volume-high",
                       lambda: do(lambda: music.volume(5)), "Reproduciendo", close=False),
                  Item("Bajar volumen de la radio", "solo la radio · Alt+- baja el de todo", "audio-volume-low",
                       lambda: do(lambda: music.volume(-5)), "Reproduciendo", close=False),
                  Item("Detener", "", "media-playback-stop",
                       lambda: do(music.stop), "Reproduciendo", close=False)]
        return items

    def _song_items(self, songs, section):
        items = []
        for i, sg in enumerate(songs):
            if sg.get("source") == "youtube":
                sub = " · ".join(b for b in ("YouTube", sg.get("artist"),
                                             music.clock(sg["duration"]) if sg.get("duration") else "") if b)
                icon = "video-x-generic"
            else:
                kb = f"{sg['bitrate']} kbps" if sg.get("bitrate") else ""
                sub = " · ".join(b for b in (sg.get("artist"), sg.get("genre"), kb, sg.get("format")) if b)
                icon = "audio-x-generic"
            items.append(Item(sg.get("title") or sg["url"], sub, icon,
                              lambda s=songs, n=i: self._music_play(s, n), section, close=False,
                              alt=lambda s=songs, n=i: self._music_play(s, n, close=True)))
        return items

    def mode_gif(self, q):
        footer = "←→↑↓ elegir · ↵ copiar el GIF · Ctrl+↵ copiar el link · ⌫ salir"
        if not gif.api_key():
            return self.render([Item("Sacar una clave de Giphy", "gratis · developers.giphy.com/dashboard",
                                     "web-browser", lambda: core.open_url("https://developers.giphy.com/dashboard/")),
                                Item(f"Buscar «{q}» en giphy.com" if q else "Abrir giphy.com", "sin clave, en el navegador",
                                     "web-browser", lambda: core.open_url(
                                         "https://giphy.com/search/" + urllib.parse.quote(q) if q else "https://giphy.com"))],
                               "<b>Falta la clave de Giphy</b>\n<span alpha='60%'>Guardala en "
                               "~/.config/rolight/giphy.env como GIPHY_API_KEY=…</span>")
        key = q.lower()

        def rows_of(gifs, sec):
            tiles = [Item("", "", "image-x-generic", self._gif_file(g, q), sec, alt=self._gif_link(g, q),
                          pixbuf_path=g.get("local") or gif.cached(g["thumb"]), pix_size=TILE) for g in gifs]
            for t, g in zip(tiles, gifs):
                t.gif_url = g["url"]
            rows = []
            for i in range(0, len(tiles), 3):
                row = Item("", "", "", None, sec)
                row.tiles, row.col = tiles[i:i + 3], 0
                row.action = lambda row=row: row.tiles[row.col].action()
                row.alt = lambda row=row: row.tiles[row.col].alt()
                rows.append(row)
            return rows

        def before():
            """Lo propio de abrir/escribir: los más usados (con la búsqueda vacía) y búsquedas anteriores."""
            out = rows_of(gif.top_used(6), "Más usados") if not q else []
            out += [Item(t, f"{n} {'vez' if n == 1 else 'veces'} · ↵ buscar de nuevo", "edit-find",
                         lambda t=t: self.set_mode("gif", t) or False, "Búsquedas anteriores", close=False)
                    for t, n in gif.recent_queries(q, 5 if not q else 3)]
            return out

        def show(res):
            head = before()
            if not isinstance(res, list):
                return self.render(head + [Item("Reintentar", GLib.markup_escape_text(str(res))[:120], "view-refresh",
                                                lambda: self.update() or False, "GIFs", close=False)], None, footer)
            if not res and not head:
                return self.render([], "<span alpha='60%'>Sin resultados</span>", footer)
            self.render(head + rows_of(res, "Tendencias" if not q else "GIFs"), None, footer)

        if key in self.gif_cache:
            return show(self.gif_cache[key])
        head = before()
        if head:  # ya hay algo útil para mostrar mientras llegan los resultados
            self.render(head, "<span alpha='60%'>Buscando GIFs…</span>", footer)
        else:
            self.render([], "<span alpha='60%'>Buscando GIFs…</span>", footer)

        def finder():
            from concurrent.futures import ThreadPoolExecutor
            res = gif.search(q)
            used = gif.top_used(6) if not q else []

            def thumb(g):
                try:
                    g["local"] = gif.fetch(g["thumb"])
                except Exception:  # noqa: BLE001
                    g["local"] = None
                return g
            with ThreadPoolExecutor(8) as ex:
                list(ex.map(thumb, used))
                return list(ex.map(thumb, res))

        def found(res):
            if isinstance(res, list):
                self.gif_cache[key] = res
            show(res)
        self.later(0 if not q else 450, lambda gen: run_bg(finder, self.deliver(gen, found)))

    def _gif_used(self, g, q):
        try:
            gif.record(g, q)
        except Exception:  # noqa: BLE001
            pass

    def _gif_link(self, g, q=""):
        """Ctrl+Enter: copia el link del GIF."""
        def go():
            core.copy(g["page"] or g["url"])
            core.notify("Link del GIF copiado")
            self._gif_used(g, q)
        return go

    def _gif_file(self, g, q=""):
        """Enter: baja el GIF (versión mediana) y lo copia como imagen para pegarlo donde quieras."""
        def go():
            def work():
                try:
                    path = gif.fetch(g["url"])
                    # como archivo (text/uri-list): Teams, Slack, WhatsApp Web, el explorador… lo pegan
                    # como adjunto animado; image/gif suelto lo ignoran casi todas las apps basadas en Chromium
                    subprocess.run(["wl-copy", "-t", "text/uri-list"],
                                   input=("file://" + urllib.parse.quote(path) + "\r\n").encode(), timeout=10)
                    core.notify("GIF copiado", "Pegalo con Ctrl+V")
                    self._gif_used(g, q)
                except Exception as e:  # noqa: BLE001
                    core.notify("No se pudo copiar el GIF", str(e)[:100])
            threading.Thread(target=work, daemon=True).start()
        return go

    def mode_music(self, q):
        missing = music.available()
        if missing:
            return self.render([Item("Instalar minitone", "github.com/ldgnu/minitone", "web-browser",
                                     lambda: core.open_url("https://github.com/ldgnu/minitone"))],
                               f"<b>El modo música usa minitone</b>\n<span alpha='60%'>{missing}</span>")
        s = self.music_cache.get("_status")
        ql = q.lower()
        favs = [f for f in self.music_cache.setdefault("_favs", music.favorites())
                if not ql or ql in (f.get("title", "") + " " + f.get("artist", "")).lower()]
        footer = "↵ escuchar · Ctrl+↵ escuchar y cerrar · Alt+L pausa · Alt+J/K anterior/siguiente"
        base = self._music_controls(s) + self._song_items(favs[:8], "Favoritos de minitone")
        if not q:
            base += self._song_items(music.history()[:6], "Recientes en minitone")
            base += [Item(g.capitalize(), "buscar radios", "audio-x-generic",
                          lambda g=g: self.set_mode("music", g) or False, "Géneros", close=False)
                     for g in self.MUSIC_GENRES]
            if not music.minitone_running():
                base.append(Item("Abrir minitone", "reproductor completo en terminal",
                                 "utilities-terminal", self._open_minitone, "Más"))
            self.render(base, self._music_markup(s), footer)
        else:
            yt = re.match(r"^(yt|youtube)\s+(.+)$", q, re.I)
            term, src = (yt.group(2), "YouTube") if yt else (q, "Radios")
            key = f"{src}:{term.lower()}"
            show = lambda res: self.render(  # noqa: E731
                base + (self._song_items(res, src) if isinstance(res, list) else
                        [Item("Reintentar", GLib.markup_escape_text(str(res))[:120], "view-refresh",
                              lambda: self.update() or False, src,
                              close=False)]),
                self._music_markup(s), footer)
            if key in self.music_cache:
                show(self.music_cache[key])
            else:
                self.render(base, self._music_markup(s) + f"\n<span alpha='60%'>Buscando en {src}…</span>",
                            footer)
                finder = (lambda: music.search_youtube(term)) if yt else (lambda: music.search_radio(term))

                def found(res):
                    if isinstance(res, list):
                        self.music_cache[key] = res
                    show(res)
                self.later(450, lambda gen: run_bg(finder, self.deliver(gen, found)))
        self._music_refresh()

    def _music_refresh(self, force=False):
        """Lee el estado del reproductor en segundo plano; tick de 1s mientras el modo está abierto."""
        def done(s):
            if isinstance(s, Exception) or not self.win.get_visible() or self.mode != "music":
                return
            old = self.music_cache.get("_status")
            self.music_cache["_status"] = s
            sig = lambda x: x and (x["paused"], x["owner"], x["index"], x["total"])  # noqa: E731
            if force or sig(old) != sig(s):
                self.music_cache.pop("_favs", None)
                sel = self.listbox.get_selected_row()
                idx = sel.get_index() if sel else 0
                self.update()
                row = self.listbox.get_row_at_index(min(idx, max(len(self.items) - 1, 0)))
                if row:
                    self.listbox.select_row(row)
            elif not self.confirm:
                card = self.card.get_text()
                if "Buscando" not in card and "Conectando" not in card:
                    self.set_card(self._music_markup(s))
        if force:
            run_bg(music.status, done)
        if self._music_timer is None:
            def tick():
                if not self.win.get_visible() or self.mode != "music":
                    self._music_timer = None
                    return False
                run_bg(music.status, done)
                return True
            self._music_timer = GLib.timeout_add(1000, tick)
            run_bg(music.status, done)


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.ui = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.hold()
        act = Gio.SimpleAction.new("mode", GLib.VariantType.new("s"))
        act.connect("activate", lambda _a, v: self.open_mode(v.get_string()))
        self.add_action(act)

    def open_mode(self, mid):
        if self.ui is None:
            self.ui = Rolight(self)
        ui = self.ui
        self.start_hidden = False
        if mid in ("home", "recent"):
            rec = mid == "recent"
            if ui.win.get_visible() and ui.mode is None and ui.recent_mode == rec:
                return ui.hide()
            if not ui.win.get_visible():
                ui.show()
            else:
                ui.reset()
            ui.recent_mode = rec
            ui.update()
            return
        if ui.win.get_visible() and ui.mode == mid:
            return ui.hide()
        if mid == "iashot":
            return ui.ai_shot()
        if not ui.win.get_visible():
            ui.show()
        if mid in MODE_BY_ID:
            ui.set_mode(mid)

    start_hidden = False

    def do_activate(self):
        if self.ui is None:
            self.ui = Rolight(self)
        if self.start_hidden:  # arranque silencioso desde autostart
            self.start_hidden = False
            return
        self.ui.toggle()


# personalizaciones propias fuera del repo: local.py junto a este archivo (ver README)
_LOCAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "local.py")
if os.path.exists(_LOCAL):
    import importlib.util
    _spec = importlib.util.spec_from_file_location("rolight_local", _LOCAL)
    _mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    if hasattr(_mod, "setup"):
        _mod.setup(sys.modules[__name__])


if __name__ == "__main__":
    app = App()
    if sys.argv[1:] == ["--daemon"]:
        app.start_hidden = True
        # que el arranque silencioso no se coma el primer Super+D
        GLib.timeout_add(1500, lambda: (setattr(app, "start_hidden", False), False)[1])
    elif len(sys.argv) > 1:  # primer arranque pidiendo un modo
        app.connect("activate", lambda a: GLib.idle_add(lambda: a.open_mode(sys.argv[1]) and False))
    sys.exit(app.run(sys.argv[:1]))
