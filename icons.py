"""Iconos de Rolight: normalización a canvas RGBA uniforme (32x32).

Los iconos de la grilla salen de tres fuentes distintas (tema de iconos por
nombre, archivo absoluto, Gio.Icon de content-type) y Gtk los renderizaba con
tamaños efectivos diferentes. Acá se normaliza todo a un canvas exacto de
``ICON_SIZE`` (32) con el glifo escalado preservando aspecto y centrado dentro
de ``ICON_CONTENT`` (28), dejando 2 px de padding uniforme.

Las miniaturas (``pixbuf_path``: portapapeles, GIFs) NO pasan por acá: se
muestran con su tamaño propio.
"""
import os

ICON_SIZE = 32
ICON_CONTENT = 28
ICON_FALLBACK = "application-x-executable"
CACHE_LIMIT = 512

_CACHE = {}


def fit(w, h, size=ICON_SIZE, content=ICON_CONTENT):
    """Ubicación del glifo dentro del canvas: ``(nw, nh, ox, oy)``.

    Escala ``w``x``h`` preservando aspecto para que entre en ``content``x
    ``content`` y lo centra en un canvas ``size``x``size``. Pura: sin GTK.
    """
    if w <= 0 or h <= 0:
        return (0, 0, size // 2, size // 2)
    scale = min(content / float(w), content / float(h))
    nw = max(1, min(content, int(round(w * scale))))
    nh = max(1, min(content, int(round(h * scale))))
    return (nw, nh, (size - nw) // 2, (size - nh) // 2)


def normalize_pixbuf(pb, size=ICON_SIZE, content=ICON_CONTENT):
    """Devuelve un GdkPixbuf RGBA ``size``x``size`` con el glifo centrado.

    No modifica ``pb``. Si el pixbuf es inválido devuelve ``None``.
    """
    if pb is None:
        return None
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    w, h = pb.get_width(), pb.get_height()
    nw, nh, ox, oy = fit(w, h, size, content)
    if nw <= 0 or nh <= 0:
        return None
    if not pb.get_has_alpha():
        pb = pb.add_alpha(False, 0, 0, 0)
    scaled = pb.scale_simple(nw, nh, GdkPixbuf.InterpType.BILINEAR)
    canvas = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, size, size)
    canvas.fill(0)
    scaled.composite(canvas, ox, oy, nw, nh, ox, oy, 1.0, 1.0,
                     GdkPixbuf.InterpType.BILINEAR, 255)
    return canvas


def _theme_icon(name, size):
    """Carga ``name`` del Gtk.IconTheme actual; ``None`` si no está."""
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    if not name:
        return None
    try:
        return Gtk.IconTheme.get_default().load_icon(name, size, 0)
    except (GLib.Error, Exception):
        return None


def resolve_pixbuf(icon, size=ICON_SIZE):
    """Resuelve nombre / ruta absoluta / Gio.Icon a un GdkPixbuf crudo."""
    if isinstance(icon, str) and icon.startswith("/"):
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf, GLib

        try:
            return GdkPixbuf.Pixbuf.new_from_file(icon)
        except (GLib.Error, Exception):
            return None
    if not isinstance(icon, str):
        # Gio.Icon (p.ej. content_type_get_icon): probar por gicon y por nombre.
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib, Gtk

        try:
            info = Gtk.IconTheme.get_default().lookup_by_gicon(icon, size, 0)
            if info is not None:
                pb = info.load_icon()
                if pb is not None:
                    return pb
        except (GLib.Error, Exception):
            pass
        if isinstance(icon, Gio.ThemedIcon):
            for name in icon.get_names():
                pb = _theme_icon(name, size)
                if pb is not None:
                    return pb
        return None
    return _theme_icon(icon, size)


def icon_pixbuf(icon, size=ICON_SIZE, content=ICON_CONTENT):
    """Icono normalizado a canvas ``size``x``size`` (con caché por icono)."""
    key = (str(icon), size, content)
    if key in _CACHE:
        return _CACHE[key] or None
    pb = None
    try:
        pb = resolve_pixbuf(icon, size)
    except Exception:
        pb = None
    if pb is None and icon != ICON_FALLBACK:
        pb = _theme_icon(ICON_FALLBACK, size)
    try:
        out = normalize_pixbuf(pb, size, content)
    except Exception:
        out = None
    if len(_CACHE) >= CACHE_LIMIT:
        _CACHE.clear()
    _CACHE[key] = out or False
    return out
