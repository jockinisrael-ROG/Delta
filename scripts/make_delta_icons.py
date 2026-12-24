"""Generate crisp purple multi-resolution DELTA application icons across all targets.

Produces a deep-violet squircle badge with a luminous purple energy-core Δ symbol,
matching DELTA's purple particle orb identity with zero red pixels anywhere.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def render_delta_icon(size: int = 1024, *, small: bool = False) -> Image.Image:
    """Render a supersampled RGBA purple DELTA icon at *size*×*size*."""
    s = size
    cx = s / 2.0
    cy = s / 2.0

    # 1. Rounded squircle mask
    pad = s * 0.03
    radius = s * 0.225
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (pad, pad, s - pad, s - pad), radius=radius, fill=255
    )

    # 2. Deep violet radial/vertical background gradient (pure violet, zero red bias)
    yy, xx = np.mgrid[0:s, 0:s].astype(np.float32)
    nx = (xx - cx) / (s * 0.5)
    ny = (yy - cy * 0.88) / (s * 0.5)
    dist = np.sqrt(nx * nx + ny * ny)
    t_rad = np.clip(dist, 0.0, 1.35) / 1.35
    t_vert = np.clip(yy / s, 0.0, 1.0)

    # Rich midnight-violet base -> illuminated royal violet center
    r = 42 * (1 - t_rad) ** 1.5 + 14 * (1 - t_vert) + 7 * t_vert
    g = 18 * (1 - t_rad) ** 1.6 + 6 * (1 - t_vert) + 4 * t_vert
    b = 98 * (1 - t_rad) ** 1.3 + 42 * (1 - t_vert) + 20 * t_vert

    # Soft central ultraviolet ambient bloom behind the core
    aura = np.exp(-((dist / 0.62) ** 2))
    r += aura * 88
    g += aura * 34
    b += aura * 165

    bg_rgb = np.stack(
        [np.clip(r, 0, 255), np.clip(g, 0, 255), np.clip(b, 0, 255)], axis=-1
    ).astype(np.uint8)
    base = Image.fromarray(bg_rgb, "RGB").convert("RGBA")
    base.putalpha(mask)

    # 3. Subtle luminous top-inner squircle rim highlight
    rim = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    rim_w = max(2, int(s * (0.018 if small else 0.012)))
    ImageDraw.Draw(rim).rounded_rectangle(
        (pad + rim_w, pad + rim_w, s - pad - rim_w, s - pad - rim_w),
        radius=radius * 0.94,
        outline=(196, 181, 253, 82),
        width=rim_w,
    )
    base = Image.alpha_composite(base, rim)

    # 4. Luminous purple energy rings (orb silhouette matching DELTA's particle core)
    ring_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring_layer)
    orb_r = s * (0.37 if small else 0.365)
    ring_w = max(3, int(s * (0.032 if small else 0.02)))
    rd.ellipse(
        (cx - orb_r, cy - orb_r, cx + orb_r, cy + orb_r),
        outline=(168, 85, 247, 175 if small else 145),
        width=ring_w,
    )

    if not small:
        # Fine orbital arcs + particle dots echoing DELTA's neural orb
        rng = np.random.default_rng(42)
        for k in range(36):
            ang = (k / 36.0) * math.tau + rng.uniform(-0.08, 0.08)
            pr = orb_r * rng.uniform(0.84, 1.06)
            px = cx + math.cos(ang) * pr
            py = cy + math.sin(ang) * pr
            dot_r = s * rng.uniform(0.005, 0.012)
            alpha = int(rng.uniform(95, 210))
            col = (224, 200, 255, alpha) if k % 3 == 0 else (167, 139, 250, alpha)
            rd.ellipse((px - dot_r, py - dot_r, px + dot_r, py + dot_r), fill=col)

        # Delicate tilted energy ring
        for i in range(0, 360, 2):
            a = math.radians(i)
            x0 = cx + math.cos(a) * orb_r * 1.08
            y0 = cy + math.sin(a) * orb_r * 0.42
            # Rotate by -26 deg
            ca, sa = math.cos(-0.45), math.sin(-0.45)
            dx, dy = x0 - cx, y0 - cy
            rx = cx + dx * ca - dy * sa
            ry = cy + dx * sa + dy * ca
            fade = int(75 * (0.35 + 0.65 * max(0.0, math.sin(a))))
            if fade > 12:
                dr = s * 0.0055
                rd.ellipse((rx - dr, ry - dr, rx + dr, ry + dr), fill=(216, 180, 254, fade))

    ring_glow = ring_layer.filter(ImageFilter.GaussianBlur(radius=s * 0.028))
    base = Image.alpha_composite(base, ring_glow)
    base = Image.alpha_composite(base, ring_layer)

    # 5. Bold geometric Δ (Delta) emblem centered inside the orb
    tri_top = (cx, cy - s * (0.29 if small else 0.275))
    tri_bl = (cx - s * (0.285 if small else 0.265), cy + s * (0.215 if small else 0.205))
    tri_br = (cx + s * (0.285 if small else 0.265), cy + s * (0.215 if small else 0.205))
    stroke_w = max(4, int(s * (0.072 if small else 0.052)))

    # Draw clean solid outer triangle minus inner triangle for razor-sharp beveled vertices
    tri_outer = [tri_top, tri_bl, tri_br]
    cx_t = (tri_top[0] + tri_bl[0] + tri_br[0]) / 3.0
    cy_t = (tri_top[1] + tri_bl[1] + tri_br[1]) / 3.0
    inset = 0.62 if small else 0.69
    tri_inner = [
        (cx_t + (px - cx_t) * inset, cy_t + (py - cy_t) * inset) for px, py in tri_outer
    ]
    tri_mask = Image.new("L", (s, s), 0)
    td = ImageDraw.Draw(tri_mask)
    td.polygon(tri_outer, fill=255)
    td.polygon(tri_inner, fill=0)

    # Gradient fill for Δ: bright lilac-white apex -> vivid violet base
    gy = np.clip((yy - tri_top[1]) / max(1.0, (tri_bl[1] - tri_top[1])), 0.0, 1.0)
    tr = 248 * (1 - gy) + 152 * gy
    tg = 240 * (1 - gy) + 88 * gy
    tb = 255 * (1 - gy) + 252 * gy
    tri_rgb = np.stack([tr, tg, tb], axis=-1).astype(np.uint8)
    tri_img = Image.fromarray(tri_rgb, "RGB").convert("RGBA")
    tri_img.putalpha(tri_mask)

    # Soft outer violet glow behind Δ
    tri_glow_mask = tri_mask.filter(ImageFilter.GaussianBlur(radius=s * (0.035 if small else 0.032)))
    tri_glow = Image.new("RGBA", (s, s), (168, 85, 247, 0))
    tri_glow.putalpha(tri_glow_mask)
    base = Image.alpha_composite(base, tri_glow)
    base = Image.alpha_composite(base, tri_img)

    # 6. Luminous purple energy core sphere nestled inside Δ centroid
    core_cy = cy + s * 0.045
    core_r = s * (0.095 if small else 0.088)
    cd = np.sqrt((xx - cx) ** 2 + (yy - core_cy) ** 2)
    core_glow = np.exp(-((cd / (core_r * 2.1)) ** 2))
    core_body = np.clip(1.0 - (cd / core_r) ** 2.2, 0.0, 1.0)

    cg_rgba = np.zeros((s, s, 4), dtype=np.uint8)
    cg_rgba[..., 0] = np.clip(158 * core_glow + 236 * core_body, 0, 255).astype(np.uint8)
    cg_rgba[..., 1] = np.clip(102 * core_glow + 226 * core_body, 0, 255).astype(np.uint8)
    cg_rgba[..., 2] = np.clip(255 * (core_glow + core_body), 0, 255).astype(np.uint8)
    cg_rgba[..., 3] = np.clip((core_glow * 0.85 + core_body * 0.95) * 255, 0, 255).astype(np.uint8)
    base = Image.alpha_composite(base, Image.fromarray(cg_rgba, "RGBA"))

    # Clip cleanly back to squircle alpha so glow never bleeds square corners
    final_alpha = np.minimum(np.array(base.getchannel("A")), np.array(mask))
    base.putalpha(Image.fromarray(final_alpha, "L"))
    return base


def assert_no_red_dominant(path: Path) -> None:
    im = Image.open(path).convert("RGBA")
    arr = np.array(im, dtype=np.int16)
    alpha = arr[..., 3] > 60
    if not np.any(alpha):
        return
    r, g, b = arr[..., 0][alpha], arr[..., 1][alpha], arr[..., 2][alpha]
    red_px = int(np.sum((r > b + 25) & (r > g + 35) & (r > 90)))
    assert red_px == 0, f"Found {red_px} red-dominant pixels in {path}!"


def main() -> None:
    master = render_delta_icon(1024, small=False)
    master_small = render_delta_icon(512, small=True)

    def sized(px: int) -> Image.Image:
        src = master_small if px <= 32 else master
        return src.resize((px, px), Image.LANCZOS)

    # Save exact 7-size Windows ICOs (16, 24, 32, 48, 64, 128, 256)
    ico_frames = [sized(w) for w, _ in ICO_SIZES]
    ico_targets = [
        ROOT / "frontend" / "public" / "favicon.ico",
        ROOT / "frontend" / "src-tauri" / "icons" / "icon.ico",
        ROOT / "src" / "ultron" / "assets" / "delta.ico",
    ]
    for target in ico_targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        ico_frames[-1].save(
            target,
            format="ICO",
            sizes=ICO_SIZES,
            append_images=ico_frames[:-1],
        )
        assert_no_red_dominant(target)
        print(f"ICO OK: {target} ({target.stat().st_size} bytes)")

    # Save PNG icon targets
    png_targets = {
        ROOT / "frontend" / "public" / "apple-touch-icon.png": 180,
        ROOT / "frontend" / "public" / "favicon-32x32.png": 32,
        ROOT / "frontend" / "public" / "pwa-192x192.png": 192,
        ROOT / "frontend" / "public" / "pwa-512x512.png": 512,
        ROOT / "frontend" / "src-tauri" / "icons" / "32x32.png": 32,
        ROOT / "frontend" / "src-tauri" / "icons" / "128x128.png": 128,
        ROOT / "frontend" / "src-tauri" / "icons" / "128x128@2x.png": 256,
        ROOT / "frontend" / "src-tauri" / "icons" / "256x256.png": 256,
        ROOT / "frontend" / "src-tauri" / "icons" / "icon.png": 512,
        ROOT / "src" / "ultron" / "assets" / "delta-icon.png": 256,
        ROOT / "assets" / "ultron-logo.png": 512,
        ROOT / "assets" / "ultron-slack-icon.png": 512,
    }
    for target, px in png_targets.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        sized(px).save(target, format="PNG", optimize=True)
        assert_no_red_dominant(target)
        print(f"PNG OK: {target} ({px}x{px}, {target.stat().st_size} bytes)")

    # Save macOS ICNS too for completeness (Tauri bundle config lists icons/icon.icns)
    icns_path = ROOT / "frontend" / "src-tauri" / "icons" / "icon.icns"
    try:
        master.save(icns_path, format="ICNS")
        print(f"ICNS OK: {icns_path} ({icns_path.stat().st_size} bytes)")
    except Exception as exc:
        print(f"ICNS skipped: {exc}")


if __name__ == "__main__":
    main()
