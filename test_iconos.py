#!/usr/bin/env python3
"""Tests de normalización de iconos de Rolight (canvas uniforme 32x32 RGBA).

    python3 test_iconos.py

La geometría (icons.fit) corre sin GTK. Los tests de pixbuf requieren
PyGObject/GdkPixbuf y se saltean si no está instalado; para el de tema de
iconos conviene correrlo con display (xvfb-run).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import icons  # noqa: E402

try:
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    HAVE_GDK = True
except Exception:
    HAVE_GDK = False


def solid(w, h, rgba):
    pb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, w, h)
    pb.fill((rgba[0] << 24) | (rgba[1] << 16) | (rgba[2] << 8) | rgba[3])
    return pb


def alpha_bounds(pb):
    """Caja (x0, y0, x1, y1) de píxeles con alpha > 0, inclusiva."""
    px = pb.get_pixels()
    rs = pb.get_rowstride()
    nc = pb.get_n_channels()
    w, h = pb.get_width(), pb.get_height()
    xs, ys = [], []
    for y in range(h):
        for x in range(w):
            if px[y * rs + x * nc + 3] > 0:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


class TestFit(unittest.TestCase):
    def test_cuadrado_32(self):
        self.assertEqual(icons.fit(32, 32), (28, 28, 2, 2))

    def test_rectangular(self):
        self.assertEqual(icons.fit(64, 32), (28, 14, 2, 9))
        self.assertEqual(icons.fit(32, 64), (14, 28, 9, 2))

    def test_chico_agranda(self):
        self.assertEqual(icons.fit(16, 16), (28, 28, 2, 2))

    def test_invalido(self):
        nw, nh, ox, oy = icons.fit(0, 10)
        self.assertEqual((nw, nh), (0, 0))
        self.assertEqual((ox, oy), (16, 16))


@unittest.skipUnless(HAVE_GDK, "GdkPixbuf no disponible")
class TestCanvas(unittest.TestCase):
    def test_canvas_exacto(self):
        out = icons.normalize_pixbuf(solid(64, 32, (255, 0, 0, 255)))
        self.assertEqual((out.get_width(), out.get_height()), (32, 32))
        self.assertEqual(out.get_n_channels(), 4)
        self.assertTrue(out.get_has_alpha())

    def test_padding_y_centrado(self):
        out = icons.normalize_pixbuf(solid(64, 32, (255, 0, 0, 255)))
        self.assertEqual(alpha_bounds(out), (2, 9, 29, 22))
        self.assertEqual(out.get_pixels()[3], 0)  # esquina transparente

    def test_cuadrado_queda_28(self):
        out = icons.normalize_pixbuf(solid(48, 48, (0, 255, 0, 255)))
        self.assertEqual(alpha_bounds(out), (2, 2, 29, 29))

    def test_chico_se_agranda(self):
        out = icons.normalize_pixbuf(solid(16, 16, (0, 0, 255, 255)))
        self.assertEqual(alpha_bounds(out), (2, 2, 29, 29))

    def test_sin_alpha_no_rompe(self):
        pb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 40, 20)
        pb.fill(0x112233)
        out = icons.normalize_pixbuf(pb)
        self.assertEqual((out.get_width(), out.get_height()), (32, 32))
        self.assertTrue(out.get_has_alpha())
        self.assertEqual(alpha_bounds(out), (2, 9, 29, 22))

    def test_alpha_preservado(self):
        out = icons.normalize_pixbuf(solid(64, 64, (255, 0, 0, 128)))
        self.assertEqual(alpha_bounds(out), (2, 2, 29, 29))
        a = out.get_pixels()[out.get_rowstride() * 16 + 16 * 4 + 3]
        self.assertTrue(120 <= a <= 135, a)

    def test_none(self):
        self.assertIsNone(icons.normalize_pixbuf(None))


@unittest.skipUnless(HAVE_GDK, "GdkPixbuf no disponible")
class TestResolve(unittest.TestCase):
    def test_archivo_y_fallback(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "i.png")
            solid(20, 40, (10, 20, 30, 255)).savev(p, "png", [], [])
            out = icons.icon_pixbuf(p)
            self.assertEqual((out.get_width(), out.get_height()), (32, 32))
            self.assertEqual(alpha_bounds(out), (9, 2, 22, 29))
        out = icons.icon_pixbuf("/no/existe/icono.png")
        self.assertEqual((out.get_width(), out.get_height()), (32, 32))

    def test_tema_iconos(self):
        out = icons.icon_pixbuf("folder")
        self.assertEqual((out.get_width(), out.get_height()), (32, 32))
        b = alpha_bounds(out)
        self.assertGreaterEqual(b[0], 2)
        self.assertGreaterEqual(b[1], 2)
        self.assertLessEqual(b[2], 29)
        self.assertLessEqual(b[3], 29)
        # cache: misma instancia
        self.assertIs(icons.icon_pixbuf("folder"), out)


if __name__ == "__main__":
    unittest.main()
