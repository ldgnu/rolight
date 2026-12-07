# `cli.py` — rolight headless para asistentes de voz

`cli.py` es una interfaz de línea de comandos sin GTK ni rofi. Reusa la lógica
que ya existe en rolight (`core.py`, `audio.py`, `music.py`) y devuelve **siempre
JSON por stdout**, para que lo consuma un asistente de voz, un atajo de sway o
una sesión SSH.

```sh
python3 cli.py <comando> [argumentos] [--dry-run]
```

- **stdout:** un único objeto JSON (sin texto extra, sin logs).
- **exit code:** `0` si salió bien; `!= 0` si hubo error (igual hay JSON, con
  `"ok": false` y `"error"`).
- `--dry-run` se puede poner en cualquier posición: valida y muestra qué haría,
  sin abrir apps, cambiar el volumen, reproducir ni bloquear.

## Comandos

| Comando | Qué hace | Reusa |
| --- | --- | --- |
| `apps [--limit N]` | Apps instaladas ordenadas por uso | `core.list_apps`, `core.load_history` |
| `open <nombre>` | Lanza la app con match difuso por nombre | `core.launch_app` |
| `open-url <url>` | Abre una URL `http://` o `https://` | `core.open_url` |
| `volume up\|down\|mute\|status\|set 0-100` | Volumen de la salida por defecto | `audio.py` (`state`, `volume`, `mute`, `pactl`) |
| `media play\|pause\|next\|prev\|status` | Música de rolight/minitone o `playerctl` | `music.py` |
| `window` | `app_id` y título de la ventana enfocada en sway | `swaymsg -t get_tree` |
| `lock` | Bloquea la sesión | `loginctl lock-session`, fallback `swaylock -f` |

Cada comando valida sus argumentos. No hay `eval`, no se ejecuta shell libre y
las URLs se limitan a `http`/`https`.

### `apps`

```sh
python3 cli.py apps
python3 cli.py apps --limit 10
```

```json
{"ok":true,"count":27,"shown":27,"apps":[
  {"rank":1,"name":"Zen","id":"zen-zen-bin.desktop","usage":26},
  {"rank":2,"name":"Hermes","id":"com.nousresearch.hermes.desktop","usage":5}
]}
```

`usage` sale del historial de rolight (`~/.cache/rolight/history.json`, claves
`app:<id>.desktop`). El orden es uso descendente y, a igual uso, nombre.

### `open`

```sh
python3 cli.py open firefox
python3 cli.py open "zen browser" --dry-run
```

La coincidencia se calcula sobre el nombre visible, el id del `.desktop`, el
nombre genérico y las `Keywords` (no sobre el `Comment`: un comentario no debe
elegir la app). Se prioriza lo más usado entre coincidencias parecidas.

```json
{"ok":true,"dry_run":true,"launched":false,
 "would_launch":{"name":"Zen","id":"zen-zen-bin.desktop"},
 "score":1078,"usage":26,"ambiguous":false,
 "candidates":[{"name":"Zen","id":"zen-zen-bin.desktop","usage":26,"score":1078}]}
```

- `ambiguous: true` avisa que el segundo candidato quedó a menos de 30 puntos:
  el asistente puede pedir confirmación, aunque se lanza el primero.
- Si no hay coincidencia, sale con código 1 y `candidates: []`.
- Al lanzar de verdad se suma 1 al historial (`bump_history`), igual que cuando
  se abre una app desde rolight.
- Se usa `core.launch_app` (`gtk-launch`, o `gio launch` si falta el primero).
  Si no hay lanzador o no hay sesión Wayland válida, se cae a
  `swaymsg exec -- <Exec del .desktop>`; así también funciona por SSH.

En esta máquina no hay Firefox instalado: `open firefox` responde
`{"ok":false,"error":"sin coincidencia…"}`. `open zen --dry-run` sí lo encuentra.

### `open-url`

```sh
python3 cli.py open-url 'https://example.com'
```

Rechaza cualquier esquema que no sea `http`/`https` o que no tenga host
(`file:`, `javascript:`, etc.). Abre con `core.open_url` (`xdg-open`).

### `volume`

```sh
python3 cli.py volume status
python3 cli.py volume up          # +5 %
python3 cli.py volume down        # -5 %
python3 cli.py volume mute        # alterna silencio
python3 cli.py volume set 40      # absoluto, 0-100
```

```json
{"ok":true,"output":"Auriculares con cable","volume":40,"muted":false,
 "input":"Micrófono de la notebook","input_muted":false}
```

Trabaja sobre la salida y el micrófono por defecto de PipeWire/PulseAudio. `set`
usa `pactl`; `up`/`down` usan `wpctl` si está y, si no, `pactl`. `mute` también
vuelve a leer el estado para confirmar el cambio.

### `media`

```sh
python3 cli.py media status
python3 cli.py media play
python3 cli.py media pause
python3 cli.py media next
python3 cli.py media prev
```

Primero intenta el reproductor de rolight/minitone (`music.py`): si hay una
cola guardada, `play` la retoma. Si no hay reproductor de rolight, cae a
`playerctl` (play/pause/next/previous). `status` no es un error cuando no hay
nada sonando: devuelve `state: "stopped"`, `playing: false` y `backend: null`.

```json
{"ok":true,"state":"playing","playing":true,"backend":"music",
 "station":"Radio ...","title":"Tema","artist":"Artista","volume":70}
```

### `window`

```sh
python3 cli.py window
```

```json
{"ok":true,"app_id":"kitty","title":"proyecto: nvim","workspace":"2",
 "pid":1646115,"shell":"xdg_shell","xwayland":false}
```

Parsea el árbol de `swaymsg -t get_tree` en Python. Para apps XWayland,
`app_id` cae a `window_properties.class` y `xwayland` queda en `true`. Si no hay
ventana enfocada, sale con código 1.

### `lock`

```sh
python3 cli.py lock
python3 cli.py lock --dry-run
```

Intenta `loginctl lock-session` (con `$XDG_SESSION_ID` si está). Si el comando
falla, no existe, o logind devuelve 0 pero `LockedHint` sigue en `no` (sway no
atiende esa señal por sí solo), lanza `swaylock -f` desacoplado
(`start_new_session`), porque swaylock queda en primer plano hasta que se
desbloquee. **Probalo con `--dry-run` si no querés perder la sesión.**

## Uso por SSH (sin sesión gráfica en el entorno)

Por SSH no están `XDG_RUNTIME_DIR`, `WAYLAND_DISPLAY`, `DBUS_SESSION_BUS_ADDRESS`
ni `SWAYSOCK`. `cli.py` los completa **antes de importar** `core`, `audio` y
`music`:

1. `XDG_RUNTIME_DIR=/run/user/<uid>` si no existe o no es un directorio.
2. `WAYLAND_DISPLAY`: si el actual no conecta, busca el `wayland-*` más nuevo de
   `$XDG_RUNTIME_DIR` que acepte una conexión Unix (el chequeo no manda ningún
   mensaje al compositor).
3. `DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus` si el actual apunta
   a un socket muerto (típico al arrastrar variables de una sesión vieja).
4. `SWAYSOCK`: si el actual no responde, recorre `sway-ipc.*.sock`, prioriza los
   sockets cuyo PID de sway sigue vivo y prueba cada uno con
   `swaymsg -t get_version`.

No usa `sudo` ni escribe fuera de `~/.cache/rolight` (historial de apps).

Ejemplo:

```sh
ssh mi-pc 'cd ~/.config/rolight && python3 cli.py window'
ssh mi-pc 'cd ~/.config/rolight && python3 cli.py open zen'
ssh mi-pc 'cd ~/.config/rolight && python3 cli.py volume up'
```

Si el usuario de SSH no es el dueño de la sesión gráfica (otro UID), pasá el
`XDG_RUNTIME_DIR` correcto en el entorno; el resto se detecta solo.

## Pruebas

```sh
python3 test_contrato.py     # contrato core.py ↔ versión GTK
python3 cli.py apps
python3 cli.py window
python3 cli.py open zen --dry-run
python3 cli.py volume status
python3 cli.py media status
python3 cli.py lock --dry-run
```

`test_contrato.py` sigue verde y no se tocó `core.py`: `cli.py` solo importa sus
helpers públicos.
