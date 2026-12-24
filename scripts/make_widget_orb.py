"""Generate refined, smooth spherical purple AI core WebP loops for DELTA's floating desktop orb.

Renders supersampled 32-bit RGBA frames directly with NumPy + Pillow:
- Deep violet/purple spherical volume with controlled highlight & clean Fresnel rim
- Subtle 3D flowing internal energy streams strictly contained within the sphere
- Fine luminous micro-particles distributed cleanly on the sphere surface
- Feather-soft outer purple aura fading to alpha=0 well inside the frame boundary
- Cohesive purple styling across all states (idle, hearing, thinking, speaking, error)

Run:
    .venv\\Scripts\\python.exe scripts\\make_widget_orb.py
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image

OUT = Path(__file__).resolve().parents[1] / "src" / "ultron" / "widget_orb"
SIZE = 192       # stored high-DPI sprite size (rendered cleanly for 96-192px desktop widget)
SS = 384         # 2x supersampling -> LANCZOS downsample for ultra-clean silhouette
N_FRAMES = 48    # smooth seamless loop
TAU = 2.0 * math.pi


def _fibonacci_particles(count: int, seed: int = 42) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Generate evenly distributed points on a unit sphere + orbital attributes."""
    rng = np.random.default_rng(seed)
    idx = np.arange(count, dtype=np.float32) + 0.5
    phi = np.arccos(1.0 - 2.0 * idx / count)
    theta = math.pi * (1.0 + math.sqrt(5.0)) * idx
    # Add tiny organic jitter while keeping spherical uniformity
    phi = np.clip(phi + rng.normal(0.0, 0.04, size=count).astype(np.float32), 0.02, math.pi - 0.02)
    theta = theta + rng.normal(0.0, 0.06, size=count).astype(np.float32)
    radial = rng.uniform(0.56, 0.96, size=count).astype(np.float32)
    speed = rng.choice(np.array([-1.0, 1.0, 2.0], dtype=np.float32), size=count, p=[0.25, 0.55, 0.20])
    size_w = rng.uniform(0.55, 1.45, size=count).astype(np.float32)
    phase = rng.uniform(0.0, TAU, size=count).astype(np.float32)
    return phi, theta, radial, speed, np.stack([size_w, phase], axis=1)


# Precompute static geometry grids at SS x SS
_YY, _XX = np.mgrid[0:SS, 0:SS].astype(np.float32)
_CX = (SS - 1) * 0.5
_CY = (SS - 1) * 0.5
_R_PX = SS * 0.315  # leaves generous margin (~37% radial headroom) for zero-clip outer glow
_NX = (_XX - _CX) / _R_PX
_NY = (_YY - _CY) / _R_PX
_RR2 = _NX * _NX + _NY * _NY
_RR = np.sqrt(_RR2)
_IN_SPHERE = _RR <= 1.0
_NZ = np.sqrt(np.maximum(0.0, 1.0 - _RR2))

# Clean anti-aliased sphere mask (~1.8 px AA edge at SS=384 -> razor clean after 2x downsample)
_AA_W = 1.8 / _R_PX
_SPHERE_MASK = np.clip((1.0 - _RR) / _AA_W, 0.0, 1.0)
_INNER_CLIP = np.clip((0.975 - _RR) / (2.5 / _R_PX), 0.0, 1.0)

# Precompute particle set (~1050 fine grains across inner & surface shells)
_P_PHI, _P_THETA, _P_RAD, _P_SPD, _P_ATTR = _fibonacci_particles(1050, seed=108)
_P_SIN_PHI = np.sin(_P_PHI)
_P_COS_PHI = np.cos(_P_PHI)


def _splat_points(
    buf_r: np.ndarray,
    buf_g: np.ndarray,
    buf_b: np.ndarray,
    buf_a: np.ndarray,
    px: np.ndarray,
    py: np.ndarray,
    weight: np.ndarray,
    sigma: float,
    col_rgb: tuple[float, float, float],
) -> None:
    """Splat soft subpixel Gaussian particles onto RGB+A buffers strictly clipped to sphere."""
    radius = max(1, int(math.ceil(sigma * 2.4)))
    ix = np.floor(px).astype(np.int32)
    iy = np.floor(py).astype(np.int32)
    valid = (ix >= radius + 1) & (ix < SS - radius - 1) & (iy >= radius + 1) & (iy < SS - radius - 1) & (weight > 0.005)
    px, py, ix, iy, weight = px[valid], py[valid], ix[valid], iy[valid], weight[valid]
    if len(px) == 0:
        return
    inv2s2 = 0.5 / (sigma * sigma)
    cr, cg, cb = col_rgb
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            gx = ix + dx
            gy = iy + dy
            dist2 = (gx - px) ** 2 + (gy - py) ** 2
            val = weight * np.exp(-dist2 * inv2s2)
            np.add.at(buf_r, (gy, gx), val * cr)
            np.add.at(buf_g, (gy, gx), val * cg)
            np.add.at(buf_b, (gy, gx), val * cb)
            np.add.at(buf_a, (gy, gx), val)


def render_frame(state: str, frame_idx: int) -> Image.Image:
    t = frame_idx / N_FRAMES  # [0, 1)
    ang = t * TAU

    # State-tuned dynamics (strictly purple, smooth, restrained highlights)
    if state == "idle":
        breathe = 0.5 + 0.5 * math.sin(ang)
        stream_gain = 0.72 + 0.12 * math.sin(ang)
        particle_gain = 0.78 + 0.14 * breathe
        halo_alpha = 0.34 + 0.07 * breathe
        halo_col = (147.0, 51.0, 234.0)
        core_glow = 0.52 + 0.10 * breathe
        spin_cycles = 1.0
        pulse_amp = 0.025 * math.sin(ang)
        ribbon_speed = 1.0
        rim_boost = 0.85
    elif state == "hearing":
        breathe = 0.5 + 0.5 * math.sin(ang * 2.0)
        stream_gain = 0.92 + 0.18 * math.sin(ang * 2.0)
        particle_gain = 1.05 + 0.22 * breathe
        halo_alpha = 0.44 + 0.14 * breathe
        halo_col = (186.0, 104.0, 255.0)
        core_glow = 0.70 + 0.16 * breathe
        spin_cycles = 1.0
        pulse_amp = 0.04 * math.sin(ang * 2.0)
        ribbon_speed = 1.0
        rim_boost = 1.12
    elif state == "thinking":
        breathe = 0.5 + 0.5 * math.sin(ang * 2.0)
        stream_gain = 1.08 + 0.15 * math.sin(ang * 3.0)
        particle_gain = 1.02 + 0.18 * breathe
        halo_alpha = 0.40 + 0.08 * breathe
        halo_col = (139.0, 92.0, 246.0)
        core_glow = 0.68 + 0.14 * math.sin(ang * 3.0)
        spin_cycles = 2.0
        pulse_amp = 0.02 * math.sin(ang * 2.0)
        ribbon_speed = 2.0
        rim_boost = 1.00
    elif state == "speaking":
        speak_wave = 0.55 * math.sin(ang * 3.0) + 0.45 * math.sin(ang * 5.0 + 0.7)
        pulse_pos = 0.5 + 0.5 * speak_wave
        stream_gain = 0.90 + 0.25 * pulse_pos
        particle_gain = 0.95 + 0.26 * pulse_pos
        halo_alpha = 0.42 + 0.16 * pulse_pos
        halo_col = (192.0, 132.0, 252.0)
        core_glow = 0.76 + 0.26 * pulse_pos
        spin_cycles = 1.0
        pulse_amp = 0.045 * pulse_pos
        ribbon_speed = 1.0
        rim_boost = 1.08
    else:  # "error" -> calm deep amethyst-plum dim state (never red/blue)
        breathe = 0.5 + 0.5 * math.sin(ang)
        stream_gain = 0.58 + 0.08 * breathe
        particle_gain = 0.64
        halo_alpha = 0.28 + 0.06 * breathe
        halo_col = (126.0, 58.0, 178.0)
        core_glow = 0.42 + 0.08 * breathe
        spin_cycles = 1.0
        pulse_amp = 0.015 * math.sin(ang)
        ribbon_speed = 1.0
        rim_boost = 0.75

    # Slight subtle breathing scale in sphere coordinates
    s_scale = 1.0 + pulse_amp
    nx = _NX / s_scale
    ny = _NY / s_scale
    rr2 = nx * nx + ny * ny
    rr = np.sqrt(rr2)
    nz = np.sqrt(np.maximum(0.0, 1.0 - rr2))
    mask = np.clip((1.0 - rr) / _AA_W, 0.0, 1.0)
    inner_clip = np.clip((0.975 - rr) / (2.5 / _R_PX), 0.0, 1.0)

    # 1. Outer soft ambient purple glow (feathers smoothly to 0 well inside image border)
    d_out = np.maximum(0.0, rr - 0.94)
    outer_glow = (
        halo_alpha
        * np.exp(-(d_out * d_out) / 0.065)
        * np.clip((1.50 - rr) / 0.24, 0.0, 1.0)
    )

    # 2. Sphere base shading (deep obsidian violet + 3D directional lighting + crisp Fresnel rim)
    lit = np.clip(-0.48 * nx - 0.54 * ny + 0.69 * nz, 0.0, 1.0)
    fresnel = np.power(np.clip(1.0 - nz, 0.0, 1.0), 2.5) * mask

    # Deep violet interior gradient + soft radial energy core
    base_r = 24.0 + 38.0 * nz + 44.0 * (lit ** 1.8) + 66.0 * fresnel * rim_boost
    base_g = 8.0 + 12.0 * nz + 16.0 * (lit ** 2.2) + 22.0 * fresnel * rim_boost
    base_b = 52.0 + 76.0 * nz + 94.0 * (lit ** 1.6) + 126.0 * fresnel * rim_boost

    # Smooth volumetric inner core glow
    core_profile = np.exp(-rr2 / 0.24) * (0.45 + 0.55 * nz) * core_glow
    base_r += 110.0 * core_profile
    base_g += 46.0 * core_profile
    base_b += 186.0 * core_profile

    # Subtle glass specular highlight at upper-left
    hx = nx + 0.34
    hy = ny + 0.36
    spec = np.exp(-(hx * hx + hy * hy) / 0.055) * 0.28 * nz
    base_r += 238.0 * spec
    base_g += 216.0 * spec
    base_b += 255.0 * spec

    # 3. Flowing organic energy streams inside the sphere (aurora waves, not a rigid grid)
    phase1 = ang * ribbon_speed
    u_lat = ny + 0.32 * nx
    v_lon = np.arctan2(nx, np.maximum(0.08, nz))
    wave_a = u_lat - 0.34 * np.sin(2.0 * v_lon - phase1 + 0.5 * ny)
    wave_b = (ny - 0.24 * nx) - 0.28 * np.cos(1.5 * v_lon + phase1 + 0.4 * nx)
    swirl_c = (nx * 0.65 - ny * 0.76) - 0.24 * np.sin(2.2 * (nx + ny) + phase1)
    stream_a = np.exp(-(wave_a ** 2) / 0.032) * 0.55
    stream_b = np.exp(-(wave_b ** 2) / 0.048) * 0.42
    stream_c = np.exp(-(swirl_c ** 2) / 0.055) * 0.32
    stream_total = (
        (stream_a + stream_b + stream_c)
        * inner_clip
        * (0.28 + 0.72 * (nz ** 0.85))
        * stream_gain
    )

    base_r += stream_total * 126.0
    base_g += stream_total * 56.0
    base_b += stream_total * 204.0

    # Sphere opacity: cleanly opaque deep violet core so light/dark desktops keep depth
    sphere_alpha = (0.95 * (1.0 - 0.12 * (1.0 - nz))) * mask

    # 4. Fine luminous surface particles strictly within sphere bounds
    p_buf_r = np.zeros((SS, SS), dtype=np.float32)
    p_buf_g = np.zeros((SS, SS), dtype=np.float32)
    p_buf_b = np.zeros((SS, SS), dtype=np.float32)
    p_buf_a = np.zeros((SS, SS), dtype=np.float32)

    cur_theta = _P_THETA + _P_SPD * ang * spin_cycles
    tilt = 0.24
    ux = _P_SIN_PHI * np.cos(cur_theta)
    uy = _P_COS_PHI
    uz = _P_SIN_PHI * np.sin(cur_theta)
    # Apply subtle axial tilt cleanly
    uy_t = uy * math.cos(tilt) - uz * math.sin(tilt)
    uz_t = uy * math.sin(tilt) + uz * math.cos(tilt)

    front = uz_t > -0.15
    depth_vis = np.clip((uz_t + 0.15) / 1.15, 0.0, 1.0)
    r_3d = _P_RAD * s_scale * 0.94  # Strictly kept inside 0.94*R so particles never poke past silhouette
    ppx = _CX + ux[front] * r_3d[front] * _R_PX
    ppy = _CY + uy_t[front] * r_3d[front] * _R_PX
    twinkle = 0.62 + 0.38 * np.sin(ang * 2.0 + _P_ATTR[front, 1])
    pw = (0.20 + 0.65 * (depth_vis[front] ** 1.3)) * twinkle * _P_ATTR[front, 0] * particle_gain * 0.45

    # Split particles: delicate lavender-white foreground & rich amethyst deeper particles
    bright_mask = depth_vis[front] > 0.68
    _splat_points(
        p_buf_r, p_buf_g, p_buf_b, p_buf_a,
        ppx[~bright_mask], ppy[~bright_mask], pw[~bright_mask],
        sigma=1.55, col_rgb=(176.0, 102.0, 250.0),
    )
    _splat_points(
        p_buf_r, p_buf_g, p_buf_b, p_buf_a,
        ppx[bright_mask], ppy[bright_mask], pw[bright_mask],
        sigma=1.35, col_rgb=(236.0, 210.0, 255.0),
    )

    # Clip particles strictly inside the sphere boundary
    p_buf_r *= inner_clip
    p_buf_g *= inner_clip
    p_buf_b *= inner_clip
    p_buf_a *= inner_clip

    # Composite layers straight-alpha: outer halo -> sphere body -> internal particles
    # Result is smooth un-premultiplied RGBA so LANCZOS resize + ULW premultiplication work cleanly.
    comp_r = np.where(mask > 0.02, base_r + p_buf_r, halo_col[0])
    comp_g = np.where(mask > 0.02, base_g + p_buf_g, halo_col[1])
    comp_b = np.where(mask > 0.02, base_b + p_buf_b, halo_col[2])

    # Blend outer glow seamlessly behind sphere boundary
    glow_only = outer_glow * (1.0 - mask)
    final_a = np.clip(sphere_alpha + glow_only, 0.0, 1.0)
    # Softly mix rim glow RGB with sphere edge RGB along the 1.8px AA border
    w_sphere = sphere_alpha / np.maximum(1e-4, final_a)
    w_halo = 1.0 - w_sphere
    final_r = np.clip(comp_r * w_sphere + halo_col[0] * w_halo, 0.0, 255.0)
    final_g = np.clip(comp_g * w_sphere + halo_col[1] * w_halo, 0.0, 255.0)
    final_b = np.clip(comp_b * w_sphere + halo_col[2] * w_halo, 0.0, 255.0)

    rgba = np.stack(
        [
            final_r,
            final_g,
            final_b,
            np.clip(final_a * 255.0, 0.0, 255.0),
        ],
        axis=-1,
    ).astype(np.uint8)
    img = Image.fromarray(rgba, "RGBA")
    return img.resize((SIZE, SIZE), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for state, dt_ms in (
        ("idle", 95),
        ("hearing", 65),
        ("thinking", 65),
        ("speaking", 65),
        ("error", 100),
    ):
        frames = [render_frame(state, i) for i in range(N_FRAMES)]
        path = OUT / f"{state}.webp"
        frames[0].save(
            path,
            save_all=True,
            append_images=frames[1:],
            duration=dt_ms,
            loop=0,
            lossless=False,
            quality=92,
            method=4,
        )
        print(f"Generated {path.name}: {path.stat().st_size // 1024} KB ({N_FRAMES} frames)")


if __name__ == "__main__":
    main()
