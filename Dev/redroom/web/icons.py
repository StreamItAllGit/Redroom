# @module: redroom.web.icons
# @purpose: PWA and Sister-App icon asset generator for Redroom Web Dashboard.
# @depends-on: pathlib, shutil, PIL, redroom.core.shortcuts
# @exports: get_static_dir, get_icons_dir, ensure_pwa_icons
"""PWA and Sister-App icon asset generator for Redroom Web Dashboard."""

import shutil
from pathlib import Path

from PIL import Image, ImageDraw

from redroom.core.shortcuts import get_icon_ico_path, get_logo_png_path


def get_static_dir() -> Path:
    """Returns `redroom/web/static`."""
    return Path(__file__).resolve().parent / "static"


def get_icons_dir() -> Path:
    """Returns `redroom/web/static/icons`."""
    return get_static_dir() / "icons"


def _render_fallback_logo(size: int = 512) -> Image.Image:
    """Draws a crisp Darkroom Crimson camera-aperture emblem if redroom_logo.png is absent."""
    img = Image.new("RGBA", (size, size), (11, 16, 29, 255))
    draw = ImageDraw.Draw(img)
    pad = int(size * 0.10)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=int(size * 0.22),
        fill=(18, 25, 42, 255),
        outline=(244, 63, 94, 255),
        width=max(4, size // 32),
    )
    cx = cy = size // 2
    r_outer = int(size * 0.27)
    r_inner = int(size * 0.13)
    draw.ellipse(
        [cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer],
        fill=(220, 38, 38, 255),
    )
    draw.ellipse(
        [cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner],
        fill=(11, 16, 29, 255),
        outline=(251, 113, 133, 255),
        width=max(3, size // 48),
    )
    return img


def ensure_pwa_icons(force: bool = False) -> dict[str, Path]:
    """Ensures all WebAPK / iOS standalone PWA icons exist with exact pixel dimensions."""
    icons_dir = get_icons_dir()
    icons_dir.mkdir(parents=True, exist_ok=True)

    targets = {
        "icon-192.png": (192, False),
        "icon-512.png": (512, False),
        "icon-maskable-192.png": (192, True),
        "icon-maskable-512.png": (512, True),
        "apple-touch-icon.png": (180, True),
        "logo-96.png": (96, False),
    }

    favicon_target = icons_dir / "favicon.ico"
    need_build = force or not favicon_target.exists() or favicon_target.stat().st_size == 0
    if not need_build:
        for fname in targets:
            fp = icons_dir / fname
            if not fp.exists() or fp.stat().st_size == 0:
                need_build = True
                break

    out_paths: dict[str, Path] = {k: icons_dir / k for k in targets}
    out_paths["favicon.ico"] = favicon_target
    if not need_build:
        return out_paths

    logo_src = get_logo_png_path()
    try:
        if logo_src.exists():
            with Image.open(logo_src) as raw:
                base_img = raw.convert("RGBA")
        else:
            base_img = _render_fallback_logo(512)
    except Exception:
        base_img = _render_fallback_logo(512)

    bg_rgb = (11, 16, 29, 255)  # Redroom darkroom chrome

    for fname, (px, maskable) in targets.items():
        dst = icons_dir / fname
        if maskable:
            canvas = Image.new("RGBA", (px, px), bg_rgb)
            inner_px = round(px * 0.74)
            resized = base_img.resize((inner_px, inner_px), Image.Resampling.LANCZOS)
            offset = (px - inner_px) // 2
            canvas.paste(resized, (offset, offset), resized)
            canvas.convert("RGB").save(dst, format="PNG", optimize=True)
        else:
            resized = base_img.resize((px, px), Image.Resampling.LANCZOS)
            resized.save(dst, format="PNG", optimize=True)

    ico_src = get_icon_ico_path()
    if ico_src.exists():
        try:
            shutil.copy2(str(ico_src), str(favicon_target))
        except OSError:
            base_img.resize((64, 64), Image.Resampling.LANCZOS).save(favicon_target, format="ICO")
    else:
        base_img.resize((64, 64), Image.Resampling.LANCZOS).save(favicon_target, format="ICO")

    return out_paths
