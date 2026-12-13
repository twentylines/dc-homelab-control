from __future__ import annotations

import io
import math
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# Supersampling factor for razor-sharp antialiased curves, arcs, and rounded borders.
S = 2

BG_TOP = (14, 17, 26)
BG_BOT = (9, 11, 18)
CARD_BG = (20, 25, 38)
CARD_ALT = (26, 32, 48)
BORDER = (38, 46, 68)
HIGHLIGHT = (58, 70, 102)
TRACK = (32, 40, 59)

TEXT_PRIMARY = (244, 247, 255)
TEXT_SECONDARY = (152, 166, 198)
TEXT_MUTED = (102, 118, 150)

INDIGO = (99, 102, 241)
CYAN = (14, 165, 233)
EMERALD = (34, 197, 94)
AMBER = (245, 158, 11)
CRIMSON = (239, 68, 68)
VIOLET = (168, 85, 247)
SLATE = (148, 163, 184)

_FONT_DIRS = (
    Path("/usr/share/fonts/inter"),
    Path("/usr/share/fonts/jetbrains-mono"),
    Path("/usr/share/fonts/adwaita-sans-fonts"),
    Path("/usr/share/fonts/adwaita-mono-fonts"),
    Path("/usr/share/fonts/open-sans"),
    Path("/usr/share/fonts/source-foundry-hack-fonts"),
    Path("/usr/share/fonts/liberation-sans-fonts"),
    Path("/usr/share/fonts/liberation-mono-fonts"),
    Path("/usr/share/fonts/dejavu"),
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/usr/share/fonts"),
)

_SANS_REGULAR = (
    "Inter-Regular.ttf",
    "Inter-Regular.otf",
    "InterVariable.ttf",
    "AdwaitaSans-Regular.ttf",
    "OpenSans-Regular.ttf",
    "LiberationSans-Regular.ttf",
    "DejaVuSans.ttf",
)
_SANS_BOLD = (
    "Inter-Bold.ttf",
    "Inter-SemiBold.ttf",
    "Inter-Bold.otf",
    "Inter-SemiBold.otf",
    "OpenSans-Bold.ttf",
    "LiberationSans-Bold.ttf",
    "DejaVuSans-Bold.ttf",
)
_MONO_REGULAR = (
    "JetBrainsMono-Regular.ttf",
    "JetBrainsMono-Medium.ttf",
    "AdwaitaMono-Regular.ttf",
    "Hack-Regular.ttf",
    "LiberationMono-Regular.ttf",
    "DejaVuSansMono.ttf",
)
_MONO_BOLD = (
    "JetBrainsMono-Bold.ttf",
    "JetBrainsMono-SemiBold.ttf",
    "AdwaitaMono-Bold.ttf",
    "Hack-Bold.ttf",
    "LiberationMono-Bold.ttf",
    "DejaVuSansMono-Bold.ttf",
)


def _clean(value, limit=120):
    text = str(value if value is not None else "Unknown")
    return re.sub(r"[\r\n`*_~|]", " ", text).strip()[:limit]


def _finite(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def _size(value):
    value = _finite(value)
    if value is None or value < 0:
        return "N/A"
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024


def _duration(value):
    seconds = max(0, int(_finite(value) or 0))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes = seconds // 60
    parts = [
        v
        for v in (
            f"{days}d" if days else "",
            f"{hours}h" if hours else "",
            f"{minutes}m" if minutes else "",
        )
        if v
    ]
    return " ".join(parts) or "<1m"


def _os_name(data):
    info = (
        (data or {}).get("os")
        or (data or {}).get("operating_system")
        or (data or {}).get("host_os")
        or {}
    )
    return _clean(info.get("pretty_name") or info.get("name") or info.get("id") or "Host OS")


def _usage_color(pct_val):
    if pct_val is None:
        return SLATE
    if pct_val >= 90:
        return CRIMSON
    if pct_val >= 75:
        return AMBER
    if pct_val >= 50:
        return CYAN
    return EMERALD


@lru_cache(maxsize=16)
def _find_font_path(bold: bool, mono: bool) -> str | None:
    if mono:
        candidates = _MONO_BOLD if bold else _MONO_REGULAR
    else:
        candidates = _SANS_BOLD if bold else _SANS_REGULAR
    for directory in _FONT_DIRS:
        if not directory.is_dir():
            continue
        for name in candidates:
            direct = directory / name
            if direct.is_file():
                return str(direct)
        for name in candidates:
            for found in directory.rglob(name):
                if found.is_file():
                    return str(found)
    return None


@lru_cache(maxsize=64)
def _font(size: int, *, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    path = _find_font_path(bold, mono)
    px = max(8, int(size * S))
    if path:
        try:
            font = ImageFont.truetype(path, px)
            # Handle variable fonts cleanly when weight axis is supported.
            if bold and "Variable" in path:
                try:
                    font.set_variation_by_axes([700])
                except (OSError, ValueError):
                    pass
            return font
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=px)
    except TypeError:
        return ImageFont.load_default()


def _text_size(draw: ImageDraw.ImageDraw, text: str, font) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> str:
    text = str(text or "")
    if max_w <= 0:
        return ""
    if _text_size(draw, text, font)[0] <= max_w:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _text_size(draw, text[:mid].rstrip() + ell, font)[0] <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo].rstrip() + ell) if lo > 0 else ell


def _rgba(rgb: tuple[int, int, int], alpha: int) -> tuple[int, int, int, int]:
    return (rgb[0], rgb[1], rgb[2], max(0, min(255, alpha)))


def _make_canvas(width: int, height: int, accent: tuple[int, int, int] = INDIGO) -> Image.Image:
    W, H = width * S, height * S
    img = Image.new("RGBA", (W, H), (*BG_TOP, 255))
    draw = ImageDraw.Draw(img)

    # Smooth vertical obsidian background gradient.
    for y in range(0, H, 2):
        t = y / max(1, H - 1)
        r = int(BG_TOP[0] + (BG_BOT[0] - BG_TOP[0]) * t)
        g = int(BG_TOP[1] + (BG_BOT[1] - BG_TOP[1]) * t)
        b = int(BG_TOP[2] + (BG_BOT[2] - BG_TOP[2]) * t)
        draw.line([(0, y), (W, y)], fill=(r, g, b, 255), width=2)

    # Subtle ambient radial glow in top corners.
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    gdraw.ellipse([-W * 0.12, -H * 0.55, W * 0.42, H * 0.65], fill=_rgba(accent, 36))
    gdraw.ellipse([W * 0.65, -H * 0.45, W * 1.15, H * 0.55], fill=_rgba(INDIGO, 24))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=70 * S))
    img = Image.alpha_composite(img, glow)

    # Very subtle dot-grid texture for depth.
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    step = 28 * S
    for gx in range(step, W, step):
        for gy in range(step, H, step):
            odraw.rectangle([gx, gy, gx + S, gy + S], fill=(255, 255, 255, 9))
    img = Image.alpha_composite(img, overlay)

    # Top accent hairline bar + subtle outer frame.
    fdraw = ImageDraw.Draw(img)
    fdraw.rounded_rectangle(
        [S, S, W - S - 1, H - S - 1],
        radius=20 * S,
        outline=_rgba(BORDER, 220),
        width=S,
    )
    fdraw.rounded_rectangle(
        [24 * S, S, W - 24 * S, 3 * S],
        radius=2 * S,
        fill=_rgba(accent, 190),
    )
    return img


def _draw_panel(
    img: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    *,
    radius: int = 16,
    fill=CARD_BG,
    border=BORDER,
    accent_top: tuple[int, int, int] | None = None,
):
    draw = ImageDraw.Draw(img, "RGBA")
    x0, y0, x1, y1 = x * S, y * S, (x + w) * S, (y + h) * S
    r = radius * S
    draw.rounded_rectangle(
        [x0, y0, x1, y1], radius=r, fill=(*fill, 245), outline=(*border, 255), width=S
    )
    # Crisp specular hairline on top edge.
    top_col = _rgba(accent_top, 140) if accent_top else _rgba(HIGHLIGHT, 110)
    draw.line([(x0 + r, y0 + S), (x1 - r, y0 + S)], fill=top_col, width=S)


def _blend(
    base: tuple[int, int, int], tint: tuple[int, int, int], alpha: float
) -> tuple[int, int, int, int]:
    r = int(base[0] * (1 - alpha) + tint[0] * alpha)
    g = int(base[1] * (1 - alpha) + tint[1] * alpha)
    b = int(base[2] * (1 - alpha) + tint[2] * alpha)
    return (r, g, b, 255)


def _draw_pill(
    img: Image.Image,
    x: int,
    y: int,
    text: str,
    color: tuple[int, int, int],
    *,
    dot: bool = True,
    font_size: int = 12,
    mono: bool = False,
    align_right: bool = False,
) -> int:
    """Draw a sleek translucent glass status pill and return its logical width in pixels."""
    draw = ImageDraw.Draw(img)
    fnt = _font(font_size, bold=True, mono=mono)
    tw, th = _text_size(draw, text, fnt)
    pad_x = 12 * S
    pad_y = 6 * S
    dot_space = (15 * S) if dot else 0
    pw = tw + pad_x * 2 + dot_space
    ph = th + pad_y * 2
    x0 = (x * S - pw) if align_right else (x * S)
    y0 = y * S
    fill_col = _blend(CARD_BG, color, 0.16)
    border_col = _blend(CARD_BG, color, 0.50)
    text_col = _blend((255, 255, 255), color, 0.28)
    draw.rounded_rectangle(
        [x0, y0, x0 + pw, y0 + ph],
        radius=ph // 2,
        fill=fill_col,
        outline=border_col,
        width=S,
    )
    tx = x0 + pad_x
    if dot:
        dr = 4 * S
        dcx = x0 + pad_x + dr
        dcy = y0 + ph // 2
        draw.ellipse(
            [dcx - dr * 1.9, dcy - dr * 1.9, dcx + dr * 1.9, dcy + dr * 1.9],
            fill=_blend(fill_col[:3], color, 0.38),
        )
        draw.ellipse([dcx - dr, dcy - dr, dcx + dr, dcy + dr], fill=(*color, 255))
        tx += dot_space
    bbox = draw.textbbox((0, 0), text, font=fnt)
    ty = y0 + (ph - (bbox[3] - bbox[1])) // 2 - bbox[1]
    draw.text((tx, ty), text, font=fnt, fill=text_col)
    return int(round(pw / S))


def _draw_arc_gauge(
    img: Image.Image,
    cx: int,
    cy: int,
    radius: int,
    thickness: int,
    pct_val: float | None,
    color: tuple[int, int, int],
    *,
    center_text: str | None = None,
    sub_text: str = "",
    footer_text: str = "",
):
    """Draw a smooth 270-degree antialiased ring gauge with rounded end-caps."""
    draw = ImageDraw.Draw(img)
    CX, CY, R, T = cx * S, cy * S, radius * S, thickness * S
    box = [CX - R, CY - R, CX + R, CY + R]
    start_deg = 135
    sweep_deg = 270

    # Background track arc + rounded caps.
    draw.arc(box, start=start_deg, end=start_deg + sweep_deg, fill=(*TRACK, 255), width=T)
    mid_r = R - T / 2
    cap_r = T / 2
    for deg in (start_deg, start_deg + sweep_deg):
        rad = math.radians(deg)
        px = CX + mid_r * math.cos(rad)
        py = CY + mid_r * math.sin(rad)
        draw.ellipse([px - cap_r, py - cap_r, px + cap_r, py + cap_r], fill=(*TRACK, 255))

    val = max(0.0, min(100.0, pct_val)) if pct_val is not None else 0.0
    active_sweep = sweep_deg * (val / 100.0)
    if active_sweep > 0.5:
        # Subtle glow under the active arc.
        glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(glow)
        gdraw.arc(
            box,
            start=start_deg,
            end=start_deg + active_sweep,
            fill=_rgba(color, 95),
            width=T + 6 * S,
        )
        glow = glow.filter(ImageFilter.GaussianBlur(radius=6 * S))
        img.alpha_composite(glow)

        draw = ImageDraw.Draw(img)
        draw.arc(box, start=start_deg, end=start_deg + active_sweep, fill=(*color, 255), width=T)
        for deg in (start_deg, start_deg + active_sweep):
            rad = math.radians(deg)
            px = CX + mid_r * math.cos(rad)
            py = CY + mid_r * math.sin(rad)
            draw.ellipse([px - cap_r, py - cap_r, px + cap_r, py + cap_r], fill=(*color, 255))

    # Center headline figure.
    main_label = (
        center_text
        if center_text is not None
        else (f"{val:.0f}%" if pct_val is not None else "N/A")
    )
    f_main = _font(26 if len(main_label) <= 4 else 19, bold=True, mono=True)
    bbox = draw.textbbox((0, 0), main_label, font=f_main)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    y_shift = -8 * S if sub_text else 0
    draw.text(
        (CX - tw // 2 - bbox[0], CY - th // 2 - bbox[1] + y_shift),
        main_label,
        font=f_main,
        fill=(*TEXT_PRIMARY, 255),
    )

    if sub_text:
        f_sub = _font(11, bold=False)
        sb = draw.textbbox((0, 0), sub_text, font=f_sub)
        sw = sb[2] - sb[0]
        draw.text(
            (CX - sw // 2 - sb[0], CY + 15 * S - sb[1]),
            sub_text,
            font=f_sub,
            fill=(*TEXT_MUTED, 255),
        )

    if footer_text:
        f_ft = _font(12, bold=True, mono=True)
        fb = draw.textbbox((0, 0), footer_text, font=f_ft)
        fw = fb[2] - fb[0]
        draw.text(
            (CX - fw // 2 - fb[0], CY + R - 4 * S - fb[1]),
            footer_text,
            font=f_ft,
            fill=(*TEXT_SECONDARY, 255),
        )


def _draw_progress_bar(
    img: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    pct_val: float | None,
    color_a: tuple[int, int, int],
    color_b: tuple[int, int, int] | None = None,
):
    draw = ImageDraw.Draw(img, "RGBA")
    x0, y0, x1, y1 = x * S, y * S, (x + w) * S, (y + h) * S
    r = (h * S) // 2
    draw.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=(*TRACK, 255))
    if pct_val is None or pct_val <= 0:
        return
    val = max(0.0, min(100.0, pct_val))
    fw = max(h * S, int((w * S) * (val / 100.0)))
    c2 = color_b or color_a
    # Gradient fill clipped to rounded pill mask.
    bar_img = Image.new("RGBA", (fw, h * S), (0, 0, 0, 0))
    bdraw = ImageDraw.Draw(bar_img)
    for px in range(0, fw, 2):
        t = px / max(1, fw - 1)
        cr = int(color_a[0] + (c2[0] - color_a[0]) * t)
        cg = int(color_a[1] + (c2[1] - color_a[1]) * t)
        cb = int(color_a[2] + (c2[2] - color_a[2]) * t)
        bdraw.line([(px, 0), (px, h * S)], fill=(cr, cg, cb, 255), width=2)
    mask = Image.new("L", (fw, h * S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, fw - 1, h * S - 1], radius=r, fill=255)
    img.paste(bar_img, (x0, y0), mask)


def _draw_segmented_bar(
    img: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    segments: list[tuple[int, tuple[int, int, int]]],
):
    draw = ImageDraw.Draw(img, "RGBA")
    x0, y0, x1, y1 = x * S, y * S, (x + w) * S, (y + h) * S
    r = (h * S) // 2
    draw.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=(*TRACK, 255))
    total = sum(max(0, count) for count, _ in segments)
    if total <= 0:
        return
    bar_img = Image.new("RGBA", (w * S, h * S), (*TRACK, 255))
    bdraw = ImageDraw.Draw(bar_img)
    cursor = 0
    non_zero = [(c, col) for c, col in segments if c > 0]
    for idx, (count, col) in enumerate(non_zero):
        seg_w = (
            (w * S - cursor)
            if idx == len(non_zero) - 1
            else max(4 * S, int(round((w * S) * (count / total))))
        )
        bdraw.rectangle([cursor, 0, cursor + seg_w, h * S], fill=(*col, 255))
        cursor += seg_w
    mask = Image.new("L", (w * S, h * S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=r, fill=255)
    img.paste(bar_img, (x0, y0), mask)


def _draw_header(
    img: Image.Image,
    eyebrow: str,
    title: str,
    *,
    pills: list[tuple[str, tuple[int, int, int], bool]] = (),
    width: int = 1100,
):
    draw = ImageDraw.Draw(img, "RGBA")
    f_eye = _font(11, bold=True)
    f_title = _font(26, bold=True)
    draw.text((28 * S, 22 * S), eyebrow.upper(), font=f_eye, fill=(*TEXT_MUTED, 255))
    # Calculate space taken by right pills.
    rx = width - 28
    for text, color, dot in reversed(pills):
        pw = _draw_pill(img, rx, 26, text, color, dot=dot, font_size=12, align_right=True)
        rx -= pw + 10
    max_title_w = max(160, rx - 40) * S
    draw.text(
        (28 * S, 40 * S),
        _fit_text(draw, title, f_title, max_title_w),
        font=f_title,
        fill=(*TEXT_PRIMARY, 255),
    )


def _encode(img: Image.Image) -> bytes:
    w, h = img.size[0] // S, img.size[1] // S
    final = img.convert("RGB").resize((w, h), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    final.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Screen Graphics Renderers
# ---------------------------------------------------------------------------


def render_home_card(
    data: dict,
    services=(),
    media=(),
    updates=None,
    issues=(),
    *,
    server_name: str = "Home server",
    bot_name: str = "Homelab Control",
    title_suffix: str = "Overview",
) -> bytes:
    disks = (data.get("storage") or [])[:3]
    has_issues = bool(issues)
    W = 1100
    H = 445 + (46 if has_issues else 0) + (108 if disks else 0)
    accent = AMBER if has_issues else EMERALD
    img = _make_canvas(W, H, accent=accent)
    draw = ImageDraw.Draw(img, "RGBA")

    status_pill = (
        f"{len(issues)} ATTENTION NEEDED" if has_issues else "ALL SYSTEMS HEALTHY",
        AMBER if has_issues else EMERALD,
        True,
    )
    pills = [
        (f"UP {_duration(data.get('uptime_seconds'))}", SLATE, False),
        status_pill,
    ]
    _draw_header(img, f"{bot_name}  ·  {title_suffix}", server_name, pills=pills, width=W)

    y = 92
    if has_issues:
        _draw_panel(
            img,
            28,
            y,
            W - 56,
            36,
            radius=10,
            fill=_blend(CARD_BG, AMBER, 0.14)[:3],
            border=_blend(CARD_BG, AMBER, 0.45)[:3],
            accent_top=AMBER,
        )
        # Crisp vector amber indicator dot
        dcx, dcy = 44 * S, (y + 18) * S
        draw.ellipse(
            [dcx - 8 * S, dcy - 8 * S, dcx + 8 * S, dcy + 8 * S], fill=_blend(CARD_BG, AMBER, 0.35)
        )
        draw.ellipse([dcx - 4 * S, dcy - 4 * S, dcx + 4 * S, dcy + 4 * S], fill=(*AMBER, 255))
        f_warn = _font(13, bold=True)
        summary_text = "  ·  ".join(_clean(i, 60) for i in issues[:3])
        draw.text(
            (60 * S, (y + 9) * S),
            _fit_text(draw, summary_text, f_warn, (W - 104) * S),
            font=f_warn,
            fill=(253, 211, 118, 255),
        )
        y += 48

    # 3 Glassmorphic KPI Cards
    gap = 18
    card_w = (W - 56 - gap * 2) // 3
    card_h = 224

    # 1. CPU Gauge Card
    x1 = 28
    cpu_val = _finite(data.get("cpu_percent"))
    cpu_col = _usage_color(cpu_val) if cpu_val is not None else INDIGO
    _draw_panel(img, x1, y, card_w, card_h, accent_top=cpu_col)
    draw.text(
        ((x1 + 18) * S, (y + 16) * S),
        "CPU LOAD",
        font=_font(11, bold=True),
        fill=(*TEXT_MUTED, 255),
    )
    temp = _finite(data.get("temperature_c"))
    if temp is not None:
        t_col = CRIMSON if temp >= 85 else AMBER if temp >= 70 else CYAN
        _draw_pill(
            img,
            x1 + card_w - 14,
            y + 12,
            f"{temp:.0f}°C",
            t_col,
            dot=False,
            font_size=11,
            mono=True,
            align_right=True,
        )
    _draw_arc_gauge(
        img,
        x1 + card_w // 2,
        y + 116,
        62,
        12,
        cpu_val,
        cpu_col,
        sub_text="processor",
        footer_text="live host load",
    )

    # 2. Memory Gauge Card
    x2 = x1 + card_w + gap
    mem = data.get("memory") or {}
    mem_pct = (100.0 * mem.get("used", 0) / mem["total"]) if mem.get("total") else None
    mem_col = _usage_color(mem_pct) if mem_pct is not None else VIOLET
    _draw_panel(img, x2, y, card_w, card_h, accent_top=mem_col)
    draw.text(
        ((x2 + 18) * S, (y + 16) * S), "MEMORY", font=_font(11, bold=True), fill=(*TEXT_MUTED, 255)
    )
    _draw_arc_gauge(
        img,
        x2 + card_w // 2,
        y + 116,
        62,
        12,
        mem_pct,
        mem_col,
        sub_text="memory",
        footer_text=f"{_size(mem.get('used'))} / {_size(mem.get('total'))}",
    )

    # 3. Runtime & Containers Card
    x3 = x2 + card_w + gap
    containers = data.get("containers") or {}
    running = int(containers.get("running") or 0)
    total = int(containers.get("total") or len(services) or 0)
    unhealthy = len(containers.get("unhealthy") or [])
    stopped = max(0, total - running)
    healthy = max(0, running - unhealthy)
    rt_col = CRIMSON if unhealthy else EMERALD if running else SLATE
    _draw_panel(img, x3, y, card_w, card_h, accent_top=rt_col)
    draw.text(
        ((x3 + 18) * S, (y + 16) * S),
        "CONTAINERS & HOST",
        font=_font(11, bold=True),
        fill=(*TEXT_MUTED, 255),
    )

    big_num = f"{running}"
    f_big = _font(44, bold=True, mono=True)
    f_den = _font(22, bold=True, mono=True)
    draw.text(((x3 + 18) * S, (y + 44) * S), big_num, font=f_big, fill=(*TEXT_PRIMARY, 255))
    bw, _ = _text_size(draw, big_num, f_big)
    draw.text(
        ((x3 + 22) * S + bw, (y + 62) * S),
        f"/ {total} running",
        font=f_den,
        fill=(*TEXT_SECONDARY, 255),
    )

    _draw_segmented_bar(
        img,
        x3 + 18,
        y + 108,
        card_w - 36,
        10,
        [(healthy, EMERALD), (unhealthy, CRIMSON), (stopped, (72, 82, 108))],
    )

    # Host OS & Software Update summary inside card 3
    f_lbl = _font(12, bold=False)
    f_val = _font(12, bold=True)
    os_str = _os_name(data)
    draw.text(((x3 + 18) * S, (y + 132) * S), "Host OS", font=f_lbl, fill=(*TEXT_MUTED, 255))
    draw.text(
        ((x3 + 18) * S, (y + 148) * S),
        _fit_text(draw, os_str, f_val, (card_w - 36) * S),
        font=f_val,
        fill=(*TEXT_PRIMARY, 255),
    )

    bot_info = (updates or {}).get("bot") or {}
    app_count = len((updates or {}).get("updates") or [])
    if bot_info.get("update_available"):
        sw_text = f"Bot {bot_info.get('current')} -> {bot_info.get('latest')}"
        sw_col = EMERALD
    elif app_count:
        sw_text = f"{app_count} Runtipi app update{'s' if app_count != 1 else ''}"
        sw_col = CYAN
    elif bot_info.get("current"):
        sw_text = f"v{bot_info.get('current')} up to date"
        sw_col = SLATE
    else:
        ctl = (data.get("container_os") or {}).get("pretty_name") or "Control healthy"
        sw_text = _clean(ctl, 30)
        sw_col = SLATE
    _draw_pill(
        img,
        x3 + 18,
        y + 178,
        _fit_text(draw, sw_text, _font(11, bold=True), (card_w - 60) * S),
        sw_col,
        dot=True,
        font_size=11,
    )

    y += card_h + 18

    # Storage Capacity Strip
    if disks:
        d_w = (W - 56 - gap * (len(disks) - 1)) // len(disks)
        d_h = 92
        for idx, disk in enumerate(disks):
            dx = 28 + idx * (d_w + gap)
            dpct = _finite(disk.get("percent"))
            dcol = _usage_color(dpct)
            dcol_b = CYAN if dcol == EMERALD else dcol
            _draw_panel(img, dx, y, d_w, d_h, radius=14, fill=CARD_BG, border=BORDER)
            label = _clean(disk.get("label") or "Volume", 36)
            draw.text(
                ((dx + 16) * S, (y + 14) * S),
                _fit_text(draw, label, _font(13, bold=True), (d_w - 86) * S),
                font=_font(13, bold=True),
                fill=(*TEXT_PRIMARY, 255),
            )
            pct_str = f"{dpct:.0f}%" if dpct is not None else "N/A"
            _draw_pill(
                img,
                dx + d_w - 14,
                y + 10,
                pct_str,
                dcol,
                dot=False,
                font_size=11,
                mono=True,
                align_right=True,
            )
            _draw_progress_bar(img, dx + 16, y + 44, d_w - 32, 10, dpct, dcol, dcol_b)
            cap = f"{_size(disk.get('used'))} used  ·  {_size(disk.get('free'))} free"
            draw.text(
                ((dx + 16) * S, (y + 64) * S),
                _fit_text(draw, cap, _font(11, mono=True), (d_w - 32) * S),
                font=_font(11, mono=True),
                fill=(*TEXT_SECONDARY, 255),
            )

    return _encode(img)


def render_services_card(
    rows: list[dict],
    page: int,
    total_pages: int,
    *,
    controlling: bool = False,
    policy_mode: str = "opt-out",
) -> bytes:
    W, H = 1100, 240
    total = len(rows)
    running = sum(1 for r in rows if str(r.get("state", "")).lower() == "running")
    unhealthy = sum(
        1 for r in rows if str(r.get("health", "")).lower() in {"unhealthy", "unreachable"}
    )
    protected = sum(1 for r in rows if r.get("protected"))
    manageable = sum(1 for r in rows if r.get("manageable") and not r.get("protected"))
    healthy = max(0, running - unhealthy)
    stopped = max(0, total - running)

    accent = CRIMSON if unhealthy else INDIGO
    img = _make_canvas(W, H, accent=accent)
    draw = ImageDraw.Draw(img, "RGBA")

    title = "Container Controls" if controlling else "Docker Services"
    eyebrow = "SETTINGS  ›  CONTROLS" if controlling else "HOMELAB CONTROL  ›  SERVICES"
    pills = [(f"PAGE {page + 1}/{total_pages}", SLATE, False)]
    if controlling:
        pills.insert(0, (f"POLICY: {policy_mode.upper()}", INDIGO, False))
    _draw_header(img, eyebrow, title, pills=pills, width=W)

    if controlling:
        kpis = [
            ("TOTAL", str(total), TEXT_PRIMARY, SLATE),
            ("ENABLED", str(manageable), EMERALD, EMERALD),
            ("READ-ONLY", str(max(0, total - manageable - protected)), CYAN, CYAN),
            ("PROTECTED", str(protected), AMBER, AMBER),
        ]
        segs = [
            (manageable, EMERALD),
            (max(0, total - manageable - protected), CYAN),
            (protected, AMBER),
        ]
    else:
        kpis = [
            ("TOTAL", str(total), TEXT_PRIMARY, SLATE),
            ("RUNNING", str(running), EMERALD, EMERALD),
            ("HEALTHY", str(healthy), CYAN, CYAN),
            (
                "ATTENTION",
                str(unhealthy),
                CRIMSON if unhealthy else SLATE,
                CRIMSON if unhealthy else SLATE,
            ),
        ]
        segs = [(healthy, EMERALD), (unhealthy, CRIMSON), (stopped, (72, 82, 108))]

    gap = 16
    kw = (W - 56 - gap * 3) // 4
    y = 92
    for idx, (lbl, val, vcol, top_col) in enumerate(kpis):
        kx = 28 + idx * (kw + gap)
        _draw_panel(img, kx, y, kw, 90, radius=14, accent_top=top_col)
        draw.text(
            ((kx + 18) * S, (y + 14) * S), lbl, font=_font(11, bold=True), fill=(*TEXT_MUTED, 255)
        )
        draw.text(
            ((kx + 18) * S, (y + 38) * S),
            val,
            font=_font(32, bold=True, mono=True),
            fill=(*vcol, 255),
        )

    _draw_segmented_bar(img, 28, 202, W - 56, 12, segs)
    return _encode(img)


def render_service_detail_card(item: dict) -> bytes:
    W, H = 1100, 260
    state = str(item.get("state") or "unknown").lower()
    health = str(item.get("health") or "unknown").lower()
    accent = (
        CRIMSON
        if health in {"unhealthy", "unreachable"}
        else EMERALD
        if state == "running"
        else SLATE
    )
    img = _make_canvas(W, H, accent=accent)
    draw = ImageDraw.Draw(img, "RGBA")

    label = _clean(item.get("label") or item.get("key"), 60)
    _draw_header(
        img,
        "SERVICES  ›  CONTAINER",
        label,
        pills=[
            (health.upper(), accent, True),
            (state.upper(), EMERALD if state == "running" else SLATE, False),
        ],
        width=W,
    )

    access = (
        "PROTECTED"
        if item.get("protected")
        else "CONTROLLABLE"
        if item.get("manageable")
        else "READ-ONLY"
    )
    access_col = AMBER if item.get("protected") else EMERALD if item.get("manageable") else SLATE

    gap = 16
    cw = (W - 56 - gap * 2) // 3
    y = 94
    tiles = [
        ("CONTAINER", _clean(item.get("container") or item.get("key"), 40), INDIGO),
        ("HEALTH STATUS", health.title(), accent),
        ("CONTROL ACCESS", access, access_col),
    ]
    for idx, (k, v, col) in enumerate(tiles):
        tx = 28 + idx * (cw + gap)
        _draw_panel(img, tx, y, cw, 82, radius=14, accent_top=col)
        draw.text(
            ((tx + 16) * S, (y + 14) * S), k, font=_font(11, bold=True), fill=(*TEXT_MUTED, 255)
        )
        draw.text(
            ((tx + 16) * S, (y + 40) * S),
            _fit_text(draw, v, _font(17, bold=True, mono=(idx == 0)), (cw - 32) * S),
            font=_font(17, bold=True, mono=(idx == 0)),
            fill=(*TEXT_PRIMARY, 255),
        )

    detail = _clean(
        item.get("health_detail") or item.get("status") or "No extra status detail returned", 140
    )
    _draw_panel(img, 28, 192, W - 56, 44, radius=12, fill=CARD_ALT)
    draw.text(
        (44 * S, 205 * S),
        _fit_text(draw, detail, _font(13, mono=True), (W - 88) * S),
        font=_font(13, mono=True),
        fill=(*TEXT_SECONDARY, 255),
    )
    return _encode(img)


def render_tasks_card(
    snapshot: dict, *, page: int = 0, total_pages: int = 1, live: bool = False
) -> bytes:
    rows = (snapshot.get("containers") or [])[page * 6 : (page + 1) * 6]
    docker = snapshot.get("docker") or {}
    host = snapshot.get("host_memory") or {}
    mem_pct = (100.0 * host.get("used", 0) / host["total"]) if host.get("total") else None

    W = 1100
    H = 220 + max(1, len(rows)) * 52 + 24
    accent = CYAN if live else INDIGO
    img = _make_canvas(W, H, accent=accent)
    draw = ImageDraw.Draw(img, "RGBA")

    pills = [(f"PAGE {page + 1}/{total_pages}", SLATE, False)]
    if live:
        pills.insert(0, ("LIVE 1M", CRIMSON, True))
    pills.insert(
        0,
        (
            f"{docker.get('sampled', len(rows))}/{docker.get('running', len(rows))} SAMPLED",
            CYAN,
            False,
        ),
    )
    _draw_header(img, "HOMELAB CONTROL  ›  TELEMETRY", "Task Manager", pills=pills, width=W)

    # Top host & docker totals bar
    _draw_panel(img, 28, 90, W - 56, 98, radius=14, accent_top=accent)
    draw.text((46 * S, 104 * S), "HOST MEMORY", font=_font(11, bold=True), fill=(*TEXT_MUTED, 255))
    draw.text(
        (170 * S, 102 * S),
        f"{_size(host.get('used'))} / {_size(host.get('total'))}",
        font=_font(13, bold=True, mono=True),
        fill=(*TEXT_PRIMARY, 255),
    )
    _draw_progress_bar(img, 46, 128, 460, 10, mem_pct, INDIGO, CYAN)
    draw.text(
        (520 * S, 123 * S),
        f"{mem_pct:.0f}%" if mem_pct is not None else "N/A",
        font=_font(13, bold=True, mono=True),
        fill=(*TEXT_PRIMARY, 255),
    )

    # Right-side Docker summary pills inside top panel
    _draw_pill(
        img,
        W - 46,
        104,
        f"DOCKER CPU {(_finite(docker.get('cpu_percent')) or 0):.1f}%",
        CYAN,
        dot=False,
        font_size=12,
        mono=True,
        align_right=True,
    )
    _draw_pill(
        img,
        W - 46,
        142,
        f"WORKING SET {_size(docker.get('memory_used'))}",
        VIOLET,
        dot=False,
        font_size=12,
        mono=True,
        align_right=True,
    )
    draw.text(
        (46 * S, 154 * S),
        "CPU bar = container CPU%  ·  RAM bar = share of host RAM",
        font=_font(11),
        fill=(*TEXT_MUTED, 255),
    )

    # Ranked container bar chart
    y = 206
    if not rows:
        _draw_panel(img, 28, y, W - 56, 52, radius=12)
        draw.text(
            (46 * S, (y + 17) * S),
            "No running container resource samples returned.",
            font=_font(14),
            fill=(*TEXT_SECONDARY, 255),
        )
    else:
        host_total = _finite(host.get("total")) or 1.0
        max_cpu = max([100.0, *(_finite(r.get("cpu_percent")) or 0.0 for r in rows)])
        for row in rows:
            _draw_panel(img, 28, y, W - 56, 44, radius=10, fill=CARD_BG)
            name = _clean(row.get("label") or row.get("name"), 40)
            cpu = _finite(row.get("cpu_percent")) or 0.0
            ram = _finite(row.get("memory_used")) or 0.0
            ram_pct = min(100.0, 100.0 * ram / max(1.0, host_total))
            pids = row.get("pids", "—")

            draw.text(
                (44 * S, (y + 13) * S),
                _fit_text(draw, name, _font(13, bold=True), 230 * S),
                font=_font(13, bold=True),
                fill=(*TEXT_PRIMARY, 255),
            )
            # CPU bar
            _draw_progress_bar(
                img, 290, y + 17, 210, 10, min(100.0, 100.0 * cpu / max_cpu), CYAN, INDIGO
            )
            draw.text(
                (512 * S, (y + 14) * S),
                f"{cpu:5.1f}%",
                font=_font(12, bold=True, mono=True),
                fill=(*CYAN, 255),
            )
            # RAM bar
            _draw_progress_bar(img, 600, y + 17, 210, 10, ram_pct, EMERALD, VIOLET)
            draw.text(
                (822 * S, (y + 14) * S),
                f"{_size(ram):>9}",
                font=_font(12, bold=True, mono=True),
                fill=(*TEXT_PRIMARY, 255),
            )
            draw.text(
                (955 * S, (y + 14) * S),
                f"{pids} PIDs",
                font=_font(11, mono=True),
                fill=(*TEXT_MUTED, 255),
            )
            y += 52

    return _encode(img)


def render_task_detail_card(task: dict) -> bytes:
    W, H = 1100, 310
    img = _make_canvas(W, H, accent=CYAN)
    draw = ImageDraw.Draw(img, "RGBA")
    name = _clean(task.get("label") or task.get("name"), 60)
    _draw_header(
        img,
        "TASK MANAGER  ›  CONTAINER",
        name,
        pills=[("READ-ONLY TELEMETRY", CYAN, True)],
        width=W,
    )

    cpu = _finite(task.get("cpu_percent"))
    mem_used = _finite(task.get("memory_used"))
    mem_limit = _finite(task.get("memory_limit"))
    mem_pct = (
        (100.0 * mem_used / mem_limit)
        if (mem_used is not None and mem_limit and mem_limit > 0)
        else None
    )

    gap = 18
    cw = (W - 56 - gap * 2) // 3
    y = 92
    ch = 192

    _draw_panel(img, 28, y, cw, ch, accent_top=CYAN)
    draw.text(
        (46 * S, (y + 14) * S),
        "CPU UTILIZATION",
        font=_font(11, bold=True),
        fill=(*TEXT_MUTED, 255),
    )
    _draw_arc_gauge(
        img,
        28 + cw // 2,
        y + 112,
        58,
        11,
        min(100.0, cpu) if cpu is not None else None,
        CYAN,
        center_text=f"{cpu:.1f}%" if cpu is not None else "N/A",
        sub_text="docker cpu",
    )

    x2 = 28 + cw + gap
    _draw_panel(img, x2, y, cw, ch, accent_top=VIOLET)
    draw.text(
        ((x2 + 18) * S, (y + 14) * S),
        "MEMORY USAGE",
        font=_font(11, bold=True),
        fill=(*TEXT_MUTED, 255),
    )
    _draw_arc_gauge(
        img,
        x2 + cw // 2,
        y + 106,
        54,
        11,
        mem_pct,
        VIOLET,
        center_text=_size(mem_used),
        sub_text="memory",
        footer_text=f"limit {_size(mem_limit)}",
    )

    x3 = x2 + cw + gap
    _draw_panel(img, x3, y, cw, ch, accent_top=EMERALD)
    draw.text(
        ((x3 + 18) * S, (y + 14) * S),
        "PROCESSES & I/O",
        font=_font(11, bold=True),
        fill=(*TEXT_MUTED, 255),
    )
    draw.text(
        ((x3 + 18) * S, (y + 44) * S),
        str(task.get("pids", "N/A")),
        font=_font(34, bold=True, mono=True),
        fill=(*TEXT_PRIMARY, 255),
    )
    draw.text(((x3 + 18) * S, (y + 88) * S), "active PIDs", font=_font(12), fill=(*TEXT_MUTED, 255))
    _draw_pill(
        img,
        x3 + 18,
        y + 118,
        f"RX  {_size(task.get('network_rx'))}",
        EMERALD,
        dot=False,
        font_size=12,
        mono=True,
    )
    _draw_pill(
        img,
        x3 + 18,
        y + 150,
        f"TX  {_size(task.get('network_tx'))}",
        INDIGO,
        dot=False,
        font_size=12,
        mono=True,
    )
    return _encode(img)


def render_storage_card(data: dict, server_name: str = "Home server") -> bytes:
    disks = (data.get("storage") or [])[:6]
    drives = (data.get("drives") or [])[:6]
    warn = any((_finite(d.get("percent")) or 0) >= 90 for d in disks) or any(
        d.get("warning") or d.get("critical") for d in drives
    )

    W = 1100
    disk_rows = max(1, (len(disks) + 1) // 2)
    drive_rows = max(1, (len(drives) + 1) // 2)
    H = 104 + disk_rows * 102 + 40 + drive_rows * 68 + 24
    img = _make_canvas(W, H, accent=AMBER if warn else CYAN)
    draw = ImageDraw.Draw(img, "RGBA")
    _draw_header(
        img,
        f"HOMELAB CONTROL  ·  {server_name}",
        "Storage & SMART Drives",
        pills=[
            (f"{len(disks)} VOLUMES", CYAN, False),
            (f"{len(drives)} DRIVES", AMBER if warn else EMERALD, True),
        ],
        width=W,
    )

    y = 94
    gap = 18
    col_w = (W - 56 - gap) // 2
    if not disks:
        _draw_panel(img, 28, y, W - 56, 86, radius=14)
        draw.text(
            (46 * S, (y + 32) * S),
            "No storage mounts reported.",
            font=_font(14),
            fill=(*TEXT_SECONDARY, 255),
        )
        y += 102
    else:
        for idx, disk in enumerate(disks):
            col = idx % 2
            row = idx // 2
            dx = 28 + col * (col_w + gap)
            dy = y + row * 102
            pct_val = _finite(disk.get("percent"))
            dcol = _usage_color(pct_val)
            _draw_panel(img, dx, dy, col_w, 88, radius=14, accent_top=dcol)
            draw.text(
                ((dx + 18) * S, (dy + 14) * S),
                _fit_text(
                    draw, _clean(disk.get("label"), 45), _font(14, bold=True), (col_w - 100) * S
                ),
                font=_font(14, bold=True),
                fill=(*TEXT_PRIMARY, 255),
            )
            _draw_pill(
                img,
                dx + col_w - 14,
                dy + 10,
                f"{pct_val:.0f}%" if pct_val is not None else "N/A",
                dcol,
                dot=False,
                font_size=11,
                mono=True,
                align_right=True,
            )
            _draw_progress_bar(
                img,
                dx + 18,
                dy + 44,
                col_w - 36,
                10,
                pct_val,
                dcol,
                CYAN if dcol == EMERALD else dcol,
            )
            draw.text(
                ((dx + 18) * S, (dy + 62) * S),
                f"{_size(disk.get('used'))} used  ·  {_size(disk.get('free'))} free  ·  {_size(disk.get('total'))} total",
                font=_font(11, mono=True),
                fill=(*TEXT_SECONDARY, 255),
            )
        y += disk_rows * 102

    draw.text(
        (28 * S, (y + 8) * S),
        "SMART DRIVE HEALTH",
        font=_font(11, bold=True),
        fill=(*TEXT_MUTED, 255),
    )
    y += 32
    if not drives:
        _draw_panel(img, 28, y, W - 56, 56, radius=12)
        draw.text(
            (46 * S, (y + 19) * S),
            "Drive monitoring has not returned a sample.",
            font=_font(13),
            fill=(*TEXT_SECONDARY, 255),
        )
    else:
        for idx, drive in enumerate(drives):
            col = idx % 2
            row = idx // 2
            dx = 28 + col * (col_w + gap)
            dy = y + row * 68
            scol = CRIMSON if drive.get("critical") else AMBER if drive.get("warning") else EMERALD
            _draw_panel(img, dx, dy, col_w, 56, radius=12, fill=CARD_BG)
            draw.text(
                ((dx + 16) * S, (dy + 11) * S),
                _fit_text(
                    draw, _clean(drive.get("model"), 45), _font(13, bold=True), (col_w - 170) * S
                ),
                font=_font(13, bold=True),
                fill=(*TEXT_PRIMARY, 255),
            )
            draw.text(
                ((dx + 16) * S, (dy + 31) * S),
                _clean(drive.get("state"), 35),
                font=_font(11),
                fill=(*scol, 255),
            )
            if drive.get("temperature_c") is not None:
                temp = _finite(drive.get("temperature_c")) or 0
                tcol = CRIMSON if temp >= 55 else AMBER if temp >= 45 else CYAN
                _draw_pill(
                    img,
                    dx + col_w - 14,
                    dy + 14,
                    f"{temp:.0f}°C",
                    tcol,
                    dot=False,
                    font_size=11,
                    mono=True,
                    align_right=True,
                )
    return _encode(img)


def render_providers_card(
    eyebrow: str,
    title: str,
    providers: list[dict],
    *,
    pills: list[tuple[str, tuple[int, int, int], bool]] = (),
    top_tiles: list[tuple[str, str, tuple[int, int, int]]] = (),
    accent: tuple[int, int, int] = INDIGO,
) -> bytes:
    """Shared sleek graphical card for Media Stack and Network & DNS screens."""
    items = providers[:9]
    grid_rows = max(1, (len(items) + 2) // 3)
    W = 1100
    H = 104 + (92 if top_tiles else 0) + grid_rows * 72 + 24
    img = _make_canvas(W, H, accent=accent)
    draw = ImageDraw.Draw(img, "RGBA")
    _draw_header(img, eyebrow, title, pills=pills, width=W)

    y = 92
    gap = 16
    if top_tiles:
        tw = (W - 56 - gap * (len(top_tiles) - 1)) // len(top_tiles)
        for idx, (lbl, val, col) in enumerate(top_tiles):
            tx = 28 + idx * (tw + gap)
            _draw_panel(img, tx, y, tw, 76, radius=14, accent_top=col)
            draw.text(
                ((tx + 16) * S, (y + 13) * S),
                lbl.upper(),
                font=_font(11, bold=True),
                fill=(*TEXT_MUTED, 255),
            )
            draw.text(
                ((tx + 16) * S, (y + 36) * S),
                _fit_text(draw, val, _font(18, bold=True, mono=True), (tw - 32) * S),
                font=_font(18, bold=True, mono=True),
                fill=(*TEXT_PRIMARY, 255),
            )
        y += 92

    if not items:
        _draw_panel(img, 28, y, W - 56, 60, radius=12)
        draw.text(
            (46 * S, (y + 21) * S),
            "No providers detected.",
            font=_font(14),
            fill=(*TEXT_SECONDARY, 255),
        )
    else:
        pw = (W - 56 - gap * 2) // 3
        for idx, prov in enumerate(items):
            col = idx % 3
            row = idx // 3
            px = 28 + col * (pw + gap)
            py = y + row * 72
            online = bool(prov.get("online"))
            pcol = EMERALD if online else CRIMSON
            _draw_panel(img, px, py, pw, 60, radius=12, fill=CARD_BG)
            # Glowing status dot
            dcx, dcy = (px + 20) * S, (py + 30) * S
            draw.ellipse([dcx - 8 * S, dcy - 8 * S, dcx + 8 * S, dcy + 8 * S], fill=_rgba(pcol, 48))
            draw.ellipse([dcx - 4 * S, dcy - 4 * S, dcx + 4 * S, dcy + 4 * S], fill=(*pcol, 255))

            name = _clean(prov.get("label") or prov.get("id"), 28)
            process_only = prov.get("health_source") in {"docker", "process"} and not prov.get(
                "probe_type"
            )
            latency = _finite(prov.get("latency_ms")) if not process_only else None
            sub = (
                "Running"
                if (process_only or prov.get("probe_type") in {"process", "container"})
                else ("Online" if online else "Unreachable")
            )
            draw.text(
                ((px + 36) * S, (py + 12) * S),
                _fit_text(draw, name, _font(14, bold=True), (pw - 115) * S),
                font=_font(14, bold=True),
                fill=(*TEXT_PRIMARY, 255),
            )
            draw.text(
                ((px + 36) * S, (py + 34) * S), sub, font=_font(11), fill=(*TEXT_SECONDARY, 255)
            )
            if latency is not None:
                _draw_pill(
                    img,
                    px + pw - 12,
                    py + 17,
                    f"{latency:.0f} ms",
                    CYAN,
                    dot=False,
                    font_size=11,
                    mono=True,
                    align_right=True,
                )

    return _encode(img)


def render_minecraft_card(servers: list[dict], selected: dict | None = None) -> bytes:
    if selected:
        r = selected.get("resources") or {}
        running = bool(selected.get("running"))
        accent = EMERALD if running else CRIMSON
        W, H = 1100, 310
        img = _make_canvas(W, H, accent=accent)
        draw = ImageDraw.Draw(img, "RGBA")
        state = (
            "UNKNOWN"
            if selected.get("state") == "unknown"
            else ("ONLINE" if running else "OFFLINE")
        )
        _draw_header(
            img,
            f"MINECRAFT  ›  {_clean(selected.get('panel'), 30)}",
            _clean(selected.get("name"), 50),
            pills=[(state, accent, True)],
            width=W,
        )
        cpu = _finite(r.get("cpu_percent"))
        mem_used = _finite(r.get("memory_used"))
        mem_limit = _finite(r.get("memory_limit"))
        mem_pct = (
            (100.0 * mem_used / mem_limit)
            if (mem_used is not None and mem_limit and mem_limit > 0)
            else None
        )

        gap = 18
        cw = (W - 56 - gap * 2) // 3
        y, ch = 92, 192
        _draw_panel(img, 28, y, cw, ch, accent_top=CYAN)
        draw.text(
            (46 * S, (y + 14) * S), "CPU LOAD", font=_font(11, bold=True), fill=(*TEXT_MUTED, 255)
        )
        _draw_arc_gauge(
            img,
            28 + cw // 2,
            y + 112,
            58,
            11,
            min(100.0, cpu) if cpu is not None else None,
            CYAN,
            center_text=f"{cpu:.1f}%" if cpu is not None else "N/A",
            sub_text="server cpu",
        )

        x2 = 28 + cw + gap
        _draw_panel(img, x2, y, cw, ch, accent_top=EMERALD)
        draw.text(
            ((x2 + 18) * S, (y + 14) * S),
            "MEMORY",
            font=_font(11, bold=True),
            fill=(*TEXT_MUTED, 255),
        )
        _draw_arc_gauge(
            img,
            x2 + cw // 2,
            y + 106,
            54,
            11,
            mem_pct,
            EMERALD,
            center_text=_size(mem_used),
            sub_text="memory",
            footer_text=f"limit {_size(mem_limit)}" if mem_limit else "allocated",
        )

        x3 = x2 + cw + gap
        _draw_panel(img, x3, y, cw, ch, accent_top=INDIGO)
        draw.text(
            ((x3 + 18) * S, (y + 14) * S),
            "DISK & NETWORK",
            font=_font(11, bold=True),
            fill=(*TEXT_MUTED, 255),
        )
        draw.text(
            ((x3 + 18) * S, (y + 44) * S),
            f"PIDs  {r.get('pids', 'N/A')}",
            font=_font(16, bold=True, mono=True),
            fill=(*TEXT_PRIMARY, 255),
        )
        draw.text(
            ((x3 + 18) * S, (y + 74) * S),
            f"Disk  {_size(r.get('disk_used'))}",
            font=_font(14, mono=True),
            fill=(*TEXT_SECONDARY, 255),
        )
        _draw_pill(
            img,
            x3 + 18,
            y + 114,
            f"RX  {_size(r.get('network_rx'))}",
            EMERALD,
            dot=False,
            font_size=12,
            mono=True,
        )
        _draw_pill(
            img,
            x3 + 18,
            y + 148,
            f"TX  {_size(r.get('network_tx'))}",
            INDIGO,
            dot=False,
            font_size=12,
            mono=True,
        )
        return _encode(img)

    online = sum(1 for s in servers if s.get("running"))
    items = [
        {
            "label": s.get("name"),
            "online": bool(s.get("running")),
            "probe_type": "container",
            "health_source": "docker",
        }
        for s in servers
    ]
    return render_providers_card(
        "HOMELAB CONTROL  ›  MINECRAFT",
        "Minecraft Servers",
        items,
        pills=[(f"{online}/{len(servers)} ONLINE", EMERALD if online else SLATE, True)],
        accent=EMERALD if online else INDIGO,
    )


def render_updates_card(
    snapshot: dict, host: dict | None, bot_name: str = "Homelab Control"
) -> bytes:
    bot = (snapshot or {}).get("bot") or {}
    apps = (snapshot or {}).get("updates") or []
    pending = (host or {}).get("pending_count") if host and host.get("available") else None
    has_any = bool(bot.get("update_available") or apps or (pending or 0) > 0)

    W, H = 1100, 276
    img = _make_canvas(W, H, accent=EMERALD if has_any else INDIGO)
    draw = ImageDraw.Draw(img, "RGBA")
    _draw_header(
        img,
        "HOMELAB CONTROL  ›  UPDATES",
        "Software & Release Center",
        pills=[
            ("UPDATES AVAILABLE" if has_any else "ALL CURRENT", EMERALD if has_any else SLATE, True)
        ],
        width=W,
    )

    gap = 18
    cw = (W - 56 - gap * 2) // 3
    y, ch = 92, 160

    # Tile 1: Bot Release
    x1 = 28
    b_col = EMERALD if bot.get("update_available") else SLATE
    _draw_panel(img, x1, y, cw, ch, accent_top=b_col)
    draw.text(
        ((x1 + 18) * S, (y + 14) * S),
        bot_name.upper()[:28],
        font=_font(11, bold=True),
        fill=(*TEXT_MUTED, 255),
    )
    if bot.get("update_available"):
        ver_str = f"{_clean(bot.get('current'), 14)} → {_clean(bot.get('latest'), 14)}"
        sub = f"{_size(bot.get('asset_size'))} · {'Verified' if bot.get('asset_verified') else 'Unverified'}"
        badge = "READY" if bot.get("update_supported") else "BRIDGE HELD"
        badge_col = EMERALD if bot.get("update_supported") else AMBER
    elif bot.get("configured"):
        ver_str = f"v{_clean(bot.get('current'), 16)}"
        sub = f"{str(bot.get('channel') or 'stable').title()} channel"
        badge = "UP TO DATE"
        badge_col = SLATE
    else:
        ver_str = "Not configured"
        sub = "Set repository"
        badge = "UNSET"
        badge_col = SLATE
    draw.text(
        ((x1 + 18) * S, (y + 44) * S),
        _fit_text(draw, ver_str, _font(22, bold=True, mono=True), (cw - 36) * S),
        font=_font(22, bold=True, mono=True),
        fill=(*TEXT_PRIMARY, 255),
    )
    draw.text(
        ((x1 + 18) * S, (y + 80) * S),
        _fit_text(draw, sub, _font(12), (cw - 36) * S),
        font=_font(12),
        fill=(*TEXT_SECONDARY, 255),
    )
    _draw_pill(img, x1 + 18, y + 114, badge, badge_col, dot=True, font_size=11)

    # Tile 2: Host OS
    x2 = x1 + cw + gap
    h_col = (
        CRIMSON if (host or {}).get("reboot_required") else AMBER if (pending or 0) > 0 else EMERALD
    )
    _draw_panel(img, x2, y, cw, ch, accent_top=h_col)
    draw.text(
        ((x2 + 18) * S, (y + 14) * S),
        "HOST OPERATING SYSTEM",
        font=_font(11, bold=True),
        fill=(*TEXT_MUTED, 255),
    )
    p_str = str(pending) if pending is not None else "N/A"
    draw.text(
        ((x2 + 18) * S, (y + 40) * S),
        p_str,
        font=_font(34, bold=True, mono=True),
        fill=(*TEXT_PRIMARY, 255),
    )
    pw_px, _ = _text_size(draw, p_str, _font(34, bold=True, mono=True))
    draw.text(
        ((x2 + 26) * S + pw_px, (y + 54) * S),
        "pending",
        font=_font(14),
        fill=(*TEXT_SECONDARY, 255),
    )
    draw.text(
        ((x2 + 18) * S, (y + 86) * S),
        _fit_text(draw, _os_name(host or {}), _font(12), (cw - 36) * S),
        font=_font(12),
        fill=(*TEXT_SECONDARY, 255),
    )
    h_badge = (
        "REBOOT REQUIRED"
        if (host or {}).get("reboot_required")
        else str((host or {}).get("phase") or "idle").replace("_", " ").upper()
    )
    _draw_pill(img, x2 + 18, y + 114, h_badge, h_col, dot=True, font_size=11)

    # Tile 3: Runtipi Apps
    x3 = x2 + cw + gap
    a_col = CYAN if apps else SLATE
    _draw_panel(img, x3, y, cw, ch, accent_top=a_col)
    draw.text(
        ((x3 + 18) * S, (y + 14) * S),
        "RUNTIPI APPS",
        font=_font(11, bold=True),
        fill=(*TEXT_MUTED, 255),
    )
    a_str = str(len(apps)) if snapshot.get("available") else "—"
    draw.text(
        ((x3 + 18) * S, (y + 40) * S),
        a_str,
        font=_font(34, bold=True, mono=True),
        fill=(*TEXT_PRIMARY, 255),
    )
    aw_px, _ = _text_size(draw, a_str, _font(34, bold=True, mono=True))
    draw.text(
        ((x3 + 26) * S + aw_px, (y + 54) * S),
        "available",
        font=_font(14),
        fill=(*TEXT_SECONDARY, 255),
    )
    a_sub = (
        ", ".join(_clean(a.get("label"), 18) for a in apps[:2])
        if apps
        else (
            "All eligible apps current" if snapshot.get("available") else "Runtipi API unavailable"
        )
    )
    draw.text(
        ((x3 + 18) * S, (y + 86) * S),
        _fit_text(draw, a_sub, _font(12), (cw - 36) * S),
        font=_font(12),
        fill=(*TEXT_SECONDARY, 255),
    )
    _draw_pill(
        img,
        x3 + 18,
        y + 114,
        "UPDATES READY" if apps else ("CURRENT" if snapshot.get("available") else "OFFLINE"),
        a_col,
        dot=True,
        font_size=11,
    )

    return _encode(img)


def render_ping_card(gateway_ms: str, controller_ms: float, timing: dict | None = None) -> bytes:
    W, H = 1100, 236
    img = _make_canvas(W, H, accent=EMERALD)
    draw = ImageDraw.Draw(img, "RGBA")
    _draw_header(
        img,
        "HOMELAB CONTROL  ›  DIAGNOSTICS",
        "Response Latency",
        pills=[("ONLINE", EMERALD, True)],
        width=W,
    )

    gw_probe = ((timing or {}).get("gateway") or {}).get("latency_ms")
    tiles = [
        ("DISCORD GATEWAY", gateway_ms, INDIGO, 22),
        (
            "CONTROLLER ROUND TRIP",
            f"{controller_ms:.0f} ms",
            EMERALD if controller_ms < 250 else AMBER,
            min(100, controller_ms / 5),
        ),
        (
            "INTERNAL GATEWAY",
            f"{gw_probe} ms" if gw_probe is not None else "N/A",
            CYAN,
            min(100, (_finite(gw_probe) or 0) * 2),
        ),
    ]
    gap = 18
    cw = (W - 56 - gap * 2) // 3
    y = 92
    for idx, (lbl, val, col, bar_pct) in enumerate(tiles):
        tx = 28 + idx * (cw + gap)
        _draw_panel(img, tx, y, cw, 118, radius=14, accent_top=col)
        draw.text(
            ((tx + 18) * S, (y + 16) * S), lbl, font=_font(11, bold=True), fill=(*TEXT_MUTED, 255)
        )
        draw.text(
            ((tx + 18) * S, (y + 44) * S),
            val,
            font=_font(30, bold=True, mono=True),
            fill=(*TEXT_PRIMARY, 255),
        )
        _draw_progress_bar(
            img, tx + 18, y + 92, cw - 36, 8, max(8, bar_pct), col, CYAN if col == INDIGO else col
        )
    return _encode(img)
