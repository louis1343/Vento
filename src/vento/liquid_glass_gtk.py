"""Vento Optical Liquid Glass Cairo Surface Renderer.

Implements:
- Adaptive translucent fill (`rgba(255, 255, 255, 0.12)` on bright wallpaper regions,
  `rgba(14, 18, 24, 0.42)` on dark wallpaper regions)
- Frosted blur (`20px`) + `140%` color saturation boost
- Peripheral convex bevel lens refraction + subtle chromatic dispersion along curved bezels
- `1px` directional specular rim (`rgba(255, 255, 255, 0.55)` top-left -> `0.16` bottom-right)
- Soft outer ambient drop shadow (`0 16px 40px rgba(0, 0, 0, 0.25)`)
"""

from __future__ import annotations

import math
import os
import urllib.parse
from typing import Any

_CACHED_WP: tuple[str, int, int, Any] | None = None


def rounded_rect_path(cr: Any, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


def _detect_wallpaper_path() -> str | None:
    try:
        import gi  # type: ignore

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio  # type: ignore

        bg = Gio.Settings.new("org.gnome.desktop.background")
        for key in ("picture-uri-dark", "picture-uri"):
            uri = bg.get_string(key) or ""
            if uri.startswith("file://"):
                decoded = urllib.parse.unquote(uri[7:])
                if os.path.isfile(decoded):
                    return decoded
            elif os.path.isfile(uri):
                return uri
    except Exception:
        pass
    return None


def _get_scaled_wallpaper(screen_w: int, screen_h: int) -> Any:
    global _CACHED_WP
    from PIL import Image  # type: ignore

    wp_path = _detect_wallpaper_path() or ""
    if _CACHED_WP is not None:
        c_path, c_w, c_h, c_img = _CACHED_WP
        if c_path == wp_path and c_w == screen_w and c_h == screen_h:
            return c_img

    if wp_path and os.path.isfile(wp_path):
        try:
            im = Image.open(wp_path).convert("RGB")
            scale = max(screen_w / max(1, im.width), screen_h / max(1, im.height))
            nw, nh = max(1, int(im.width * scale)), max(1, int(im.height * scale))
            im = im.resize((nw, nh), Image.Resampling.BILINEAR)
            lx = max(0, (nw - screen_w) // 2)
            ty = max(0, (nh - screen_h) // 2)
            cropped = im.crop((lx, ty, lx + screen_w, ty + screen_h))
            _CACHED_WP = (wp_path, screen_w, screen_h, cropped)
            return cropped
        except Exception:
            pass

    fallback = Image.new("RGB", (max(1, screen_w), max(1, screen_h)), (22, 38, 54))
    _CACHED_WP = ("", screen_w, screen_h, fallback)
    return fallback


def invalidate_wallpaper_cache() -> None:
    global _CACHED_WP
    _CACHED_WP = None


def build_liquid_glass_surface(
    screen_x: int,
    screen_y: int,
    card_w: int,
    card_h: int,
    *,
    shadow_pad: int = 24,
    screen_w: int = 3440,
    screen_h: int = 1440,
    radius: float = 24.0,
) -> Any:
    """Builds a Cairo ARGB32 ImageSurface of `(card_w + 2*shadow_pad, card_h + 2*shadow_pad)`."""
    import cairo  # type: ignore

    card_w = max(180, int(card_w))
    card_h = max(110, int(card_h))
    pad_s = max(0, int(shadow_pad))
    total_w = card_w + 2 * pad_s
    total_h = card_h + 2 * pad_s

    is_bright_patch = False
    try:
        from PIL import Image, ImageEnhance, ImageFilter, ImageStat  # type: ignore

        wp = _get_scaled_wallpaper(screen_w, screen_h)
        blur_pad = 48
        cx0 = max(0, screen_x - blur_pad)
        cy0 = max(0, screen_y - blur_pad)
        cx1 = min(wp.width, screen_x + card_w + blur_pad)
        cy1 = min(wp.height, screen_y + card_h + blur_pad)

        if cx1 <= cx0 + 4 or cy1 <= cy0 + 4:
            patch = Image.new("RGB", (card_w + blur_pad * 2, card_h + blur_pad * 2), (22, 38, 54))
            ox, oy = blur_pad, blur_pad
        else:
            patch = wp.crop((cx0, cy0, cx1, cy1))
            ox = max(0, screen_x - cx0)
            oy = max(0, screen_y - cy0)

        stat_luma = ImageStat.Stat(patch.convert("L")).mean[0]
        is_bright_patch = stat_luma > 118.0

        patch = ImageEnhance.Color(patch).enhance(1.40)
        refr_patch = patch.filter(ImageFilter.GaussianBlur(radius=5))
        frosted_patch = patch.filter(ImageFilter.GaussianBlur(radius=20))

        core_img = (
            frosted_patch.crop((ox, oy, ox + card_w, oy + card_h))
            .resize((card_w, card_h), Image.Resampling.BILINEAR)
            .convert("RGBA")
        )

        zm = 12
        z_crop = (
            refr_patch.crop(
                (
                    max(0, ox - zm),
                    max(0, oy - zm),
                    min(refr_patch.width, ox + card_w + zm),
                    min(refr_patch.height, oy + card_h + zm),
                )
            )
            .resize((card_w, card_h), Image.Resampling.BICUBIC)
            .convert("RGBA")
        )

        def _pil_to_cairo(pil_rgba: Any) -> Any:
            r, g, b, a = pil_rgba.split()
            bgra = Image.merge("RGBA", (b, g, r, a))
            buf = bytearray(bgra.tobytes())
            return cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_ARGB32, pil_rgba.width, pil_rgba.height)

        core_surf = _pil_to_cairo(core_img)
        rim_surf = _pil_to_cairo(z_crop)
    except Exception:
        core_surf = None
        rim_surf = None

    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, total_w, total_h)
    cr = cairo.Context(out)

    cx = float(pad_s)
    cy = float(pad_s)
    cw = float(card_w)
    ch = float(card_h)

    if pad_s >= 12:
        cr.save()
        cr.rectangle(0, 0, total_w, total_h)
        rounded_rect_path(cr, cx, cy, cw, ch, radius)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.clip()
        cr.set_fill_rule(cairo.FILL_RULE_WINDING)

        for i in range(8):
            spread = (i + 1) * (pad_s / 8.5)
            y_off = min(pad_s * 0.48, 8.0) * ((i + 1) / 8.0)
            alpha = 0.042 * (1.0 - i / 9.0)
            rounded_rect_path(
                cr,
                cx - spread * 0.65,
                cy - spread * 0.35 + y_off,
                cw + spread * 1.3,
                ch + spread * 1.15,
                radius + spread * 0.7,
            )
            cr.set_source_rgba(0.0, 0.0, 0.0, alpha)
            cr.fill()
        cr.restore()

    cr.save()
    rounded_rect_path(cr, cx, cy, cw, ch, radius)
    cr.clip()

    if rim_surf is not None and core_surf is not None:
        cr.set_source_surface(rim_surf, cx, cy)
        cr.paint()

        bevel = max(9.0, min(15.0, cw * 0.032))
        cr.save()
        rounded_rect_path(cr, cx + bevel, cy + bevel, cw - 2 * bevel, ch - 2 * bevel, max(6.0, radius - bevel * 0.65))
        cr.clip()
        cr.set_source_surface(core_surf, cx, cy)
        cr.paint_with_alpha(0.94)
        cr.restore()
    else:
        fallback_grad = cairo.LinearGradient(cx, cy, cx + cw, cy + ch)
        fallback_grad.add_color_stop_rgba(0.0, 0.20, 0.30, 0.38, 0.78)
        fallback_grad.add_color_stop_rgba(1.0, 0.08, 0.12, 0.18, 0.84)
        cr.set_source(fallback_grad)
        cr.paint()

    cr.save()
    if is_bright_patch:
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.12)
        cr.paint()
        cr.set_source_rgba(0.05, 0.08, 0.10, 0.14)
        cr.paint()
    else:
        cr.set_source_rgba(14.0 / 255.0, 18.0 / 255.0, 24.0 / 255.0, 0.42)
        cr.paint()
    cr.restore()

    cr.save()
    prism = cairo.RadialGradient(cx + cw * 0.64, cy + ch * 0.05, 4.0, cx + cw * 0.64, cy + ch * 0.05, cw * 0.34)
    prism.add_color_stop_rgba(0.0, 0.58, 0.88, 1.0, 0.24)
    prism.add_color_stop_rgba(0.5, 0.88, 0.96, 1.0, 0.08)
    prism.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
    cr.set_source(prism)
    cr.paint()
    cr.restore()

    cr.restore()

    rounded_rect_path(cr, cx + 0.5, cy + 0.5, cw - 1.0, ch - 1.0, radius)
    rim = cairo.LinearGradient(cx, cy, cx + cw, cy + ch)
    rim.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.55)
    rim.add_color_stop_rgba(0.50, 1.0, 1.0, 1.0, 0.28)
    rim.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.16)
    cr.set_source(rim)
    cr.set_line_width(1.0)
    cr.stroke()

    return out
