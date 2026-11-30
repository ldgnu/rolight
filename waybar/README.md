# Integración con waybar

Módulos de la barra que usan este repo. Copiá los bloques de `modulos.jsonc` en
tu `modulos-sway.jsonc` y el CSS de `style.css` en tu `style-sway.css`.
Los scripts se llaman por ruta absoluta (`~/.config/rolight/...`).

| Módulo | Qué muestra | Click |
| --- | --- | --- |
| `custom/grafana` | críticas de las últimas 48 h (ámbar), targets y certs en el tooltip | panel Grafana |
| `custom/acronis` | cobertura de backups `OK/total` (HP y EP) | panel Acronis |
| `custom/sistema` | CPU, RAM y temperatura | modo Sistema |
| `custom/claude` | sesión 5 h y semana de Claude Code | panel Consumo IA |
| `custom/opencode` | ventanas de OpenCode Go + tokens locales | panel Consumo IA |
| `custom/updates` | paquetes pendientes | panel Actualizaciones |
| `custom/clima` | temperatura y color según el estado | modo Clima |

Credenciales: Grafana lee `~/.config/rolight/grafana.env` (no se versiona).
