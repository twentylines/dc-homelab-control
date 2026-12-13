from __future__ import annotations

import io
import math
import os
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# 2x supersampling for crisp antialiased arcs, rounded corners, and typography.
S = 2

# Flat architectural dark palette (Linear / Vercel / Raycast inspired — zero gradients, zero glow).
BG = (17, 18, 21)  # #111215 matte canvas (blends naturally with Discord dark)
SURFACE = (24, 25, 30)  # #18191E primary card tile
SURFACE_ALT = (30, 32, 39)  # #1E2027 subtle badge / pill fill
BORDER = (39, 42, 50)  # #272A32 uniform hairline border
BORDER_SUB = (33, 36, 43)  # #21242B inner row divider
TRACK = (38, 41, 49)  # #262931 gauge & progress track

TEXT_PRIMARY = (244, 244, 245)  # #F4F4F5
TEXT_SECONDARY = (161, 161, 170)  # #A1A1AA
TEXT_MUTED = (113, 113, 122)  # #71717A

# Restrained single-tone semantic accents (used only where meaningful).
GREEN = (34, 197, 94)  # #22C55E healthy / running
AMBER = (234, 179, 8)  # #EAB308 warning / attention
RED = (239, 68, 68)  # #EF4444 critical / offline
BLUE = (59, 130, 246)  # #3B82F6 primary telemetry
ZINC = (212, 212, 216)  # #D4D4D8 neutral metric fill
SLATE = (113, 113, 122)  # #71717A idle / muted

# Compatibility exports referenced by ui.py.
INDIGO = BLUE
CYAN = BLUE
EMERALD = GREEN
CRIMSON = RED
VIOLET = ZINC

_DEFAULT_FONT_DIRS = (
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

_SANS_FILES = {
    "regular": (
        "InterVariable.ttf",
        "Inter-Regular.ttf",
        "Inter-Regular.otf",
        "AdwaitaSans-Regular.ttf",
        "OpenSans-Regular.ttf",
        "LiberationSans-Regular.ttf",
        "DejaVuSans.ttf",
    ),
    "medium": (
        "InterVariable.ttf",
        "Inter-Medium.ttf",
        "Inter-Medium.otf",
        "OpenSans-Medium.ttf",
        "AdwaitaSans-Regular.ttf",
        "LiberationSans-Regular.ttf",
    ),
    "semibold": (
        "InterVariable.ttf",
        "Inter-SemiBold.ttf",
        "Inter-SemiBold.otf",
        "Inter-Bold.ttf",
        "OpenSans-SemiBold.ttf",
        "LiberationSans-Bold.ttf",
        "DejaVuSans-Bold.ttf",
    ),
    "bold": (
        "InterVariable.ttf",
        "Inter-Bold.ttf",
        "Inter-Bold.otf",
        "OpenSans-Bold.ttf",
        "LiberationSans-Bold.ttf",
        "DejaVuSans-Bold.ttf",
    ),
}

_MONO_FILES = {
    "regular": (
        "JetBrainsMono-Regular.ttf",
        "JetBrainsMono-Medium.ttf",
        "AdwaitaMono-Regular.ttf",
        "Hack-Regular.ttf",
        "LiberationMono-Regular.ttf",
        "DejaVuSansMono.ttf",
    ),
    "medium": (
        "JetBrainsMono-Medium.ttf",
        "JetBrainsMono-Regular.ttf",
        "AdwaitaMono-Regular.ttf",
        "Hack-Regular.ttf",
    ),
    "semibold": (
        "JetBrainsMono-SemiBold.ttf",
        "JetBrainsMono-Bold.ttf",
        "AdwaitaMono-Bold.ttf",
        "Hack-Bold.ttf",
        "LiberationMono-Bold.ttf",
    ),
    "bold": (
        "JetBrainsMono-Bold.ttf",
        "JetBrainsMono-SemiBold.ttf",
        "AdwaitaMono-Bold.ttf",
        "Hack-Bold.ttf",
        "LiberationMono-Bold.ttf",
        "DejaVuSansMono-Bold.ttf",
    ),
}

_WEIGHT_AXES = {"regular": 400, "medium": 500, "semibold": 600, "bold": 700}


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


def _usage_color(pct_val, *, normal=ZINC):
    if pct_val is None:
        return SLATE
    if pct_val >= 90:
        return RED
    if pct_val >= 80:
        return AMBER
    return normal


def _font_dirs() -> tuple[Path, ...]:
    extra = os.getenv("HOMELAB_CONTROL_FONT_DIR", "").strip()
    if extra:
        return (Path(extra), *_DEFAULT_FONT_DIRS)
    return _DEFAULT_FONT_DIRS


@lru_cache(maxsize=16)
def _find_font_path(weight: str, mono: bool) -> str | None:
    candidates = (_MONO_FILES if mono else _SANS_FILES).get(weight, _SANS_FILES["regular"])
    for directory in _font_dirs():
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


@lru_cache(maxsize=96)
def _font(size: int, *, weight: str = "regular", mono: bool = False) -> ImageFont.FreeTypeFont:
    path = _find_font_path(weight, mono)
    px = max(8, int(size * S))
    if path:
        try:
            font = ImageFont.truetype(path, px)
            if "Variable" in path:
                w = _WEIGHT_AXES.get(weight, 400)
                opsz = max(14, min(32, size))
                try:
                    font.set_variation_by_axes([opsz, w])
                except (OSError, ValueError):
                    try:
                        font.set_variation_by_name(weight.title())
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


def _make_canvas(width: int, height: int) -> Image.Image:
    W, H = width * S, height * S
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        [S, S, W - S - 1, H - S - 1], radius=16 * S, fill=BG, outline=BORDER, width=S
    )
    return img


def _draw_card(
    img: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    *,
    radius: int = 12,
    fill=SURFACE,
    border=BORDER,
):
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        [x * S, y * S, (x + w) * S, (y + h) * S],
        radius=radius * S,
        fill=fill,
        outline=border,
        width=S,
    )


def _draw_dot(img: Image.Image, cx: int, cy: int, color: tuple[int, int, int], radius: int = 4):
    draw = ImageDraw.Draw(img)
    r = radius * S
    draw.ellipse([cx * S - r, cy * S - r, cx * S + r, cy * S + r], fill=color)


def _draw_badge(
    img: Image.Image,
    x: int,
    y: int,
    text: str,
    *,
    dot_color: tuple[int, int, int] | None = None,
    text_color: tuple[int, int, int] = TEXT_PRIMARY,
    font_size: int = 12,
    mono: bool = False,
    align_right: bool = False,
) -> int:
    """Draw a quiet, tactile dark badge with an optional crisp status dot."""
    draw = ImageDraw.Draw(img)
    fnt = _font(font_size, weight="medium", mono=mono)
    tw, th = _text_size(draw, text, fnt)
    pad_x = 11 * S
    pad_y = 6 * S
    dot_w = (13 * S) if dot_color is not None else 0
    pw = tw + pad_x * 2 + dot_w
    ph = th + pad_y * 2
    x0 = (x * S - pw) if align_right else (x * S)
    y0 = y * S
    draw.rounded_rectangle(
        [x0, y0, x0 + pw, y0 + ph],
        radius=8 * S,
        fill=SURFACE_ALT,
        outline=BORDER,
        width=S,
    )
    tx = x0 + pad_x
    if dot_color is not None:
        dr = 3.5 * S
        dcx = x0 + pad_x + dr
        dcy = y0 + ph / 2
        draw.ellipse([dcx - dr, dcy - dr, dcx + dr, dcy + dr], fill=dot_color)
        tx += dot_w
    bbox = draw.textbbox((0, 0), text, font=fnt)
    ty = y0 + (ph - (bbox[3] - bbox[1])) // 2 - bbox[1]
    draw.text((tx, ty), text, font=fnt, fill=text_color)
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
    """Draw a crisp, flat 270-degree ring gauge with rounded end-caps and zero glow."""
    draw = ImageDraw.Draw(img)
    CX, CY, R, T = cx * S, cy * S, radius * S, thickness * S
    box = [CX - R, CY - R, CX + R, CY + R]
    start_deg = 135
    sweep_deg = 270

    draw.arc(box, start=start_deg, end=start_deg + sweep_deg, fill=TRACK, width=T)
    mid_r = R - T / 2
    cap_r = T / 2
    for deg in (start_deg, start_deg + sweep_deg):
        rad = math.radians(deg)
        px = CX + mid_r * math.cos(rad)
        py = CY + mid_r * math.sin(rad)
        draw.ellipse([px - cap_r, py - cap_r, px + cap_r, py + cap_r], fill=TRACK)

    val = max(0.0, min(100.0, pct_val)) if pct_val is not None else 0.0
    active_sweep = sweep_deg * (val / 100.0)
    if active_sweep > 0.5:
        draw.arc(box, start=start_deg, end=start_deg + active_sweep, fill=color, width=T)
        for deg in (start_deg, start_deg + active_sweep):
            rad = math.radians(deg)
            px = CX + mid_r * math.cos(rad)
            py = CY + mid_r * math.sin(rad)
            draw.ellipse([px - cap_r, py - cap_r, px + cap_r, py + cap_r], fill=color)

    main_label = (
        center_text
        if center_text is not None
        else (f"{val:.0f}%" if pct_val is not None else "N/A")
    )
    f_main = _font(28 if len(main_label) <= 4 else 18, weight="semibold", mono=False)
    bbox = draw.textbbox((0, 0), main_label, font=f_main)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    y_shift = -7 * S if sub_text else 0
    draw.text(
        (CX - tw // 2 - bbox[0], CY - th // 2 - bbox[1] + y_shift),
        main_label,
        font=f_main,
        fill=TEXT_PRIMARY,
    )

    if sub_text:
        f_sub = _font(11, weight="regular")
        sb = draw.textbbox((0, 0), sub_text, font=f_sub)
        sw = sb[2] - sb[0]
        draw.text(
            (CX - sw // 2 - sb[0], CY + 15 * S - sb[1]), sub_text, font=f_sub, fill=TEXT_MUTED
        )

    if footer_text:
        f_ft = _font(12, weight="medium", mono=True)
        fb = draw.textbbox((0, 0), footer_text, font=f_ft)
        fw = fb[2] - fb[0]
        draw.text(
            (CX - fw // 2 - fb[0], CY + R + 2 * S - fb[1]),
            footer_text,
            font=f_ft,
            fill=TEXT_SECONDARY,
        )


def _draw_bar(
    img: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    pct_val: float | None,
    color: tuple[int, int, int],
):
    """Draw a clean flat progress bar (zero gradients)."""
    draw = ImageDraw.Draw(img)
    x0, y0, x1, y1 = x * S, y * S, (x + w) * S, (y + h) * S
    r = (h * S) // 2
    draw.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=TRACK)
    if pct_val is None or pct_val <= 0:
        return
    val = max(0.0, min(100.0, pct_val))
    fw = max(h * S, int((w * S) * (val / 100.0)))
    draw.rounded_rectangle([x0, y0, x0 + fw, y1], radius=r, fill=color)


def _draw_segmented_bar(
    img: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    segments: list[tuple[int, tuple[int, int, int]]],
):
    draw = ImageDraw.Draw(img)
    x0, y0, x1, y1 = x * S, y * S, (x + w) * S, (y + h) * S
    r = (h * S) // 2
    draw.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=TRACK)
    total = sum(max(0, count) for count, _ in segments)
    if total <= 0:
        return
    bar_img = Image.new("RGB", (w * S, h * S), TRACK)
    bdraw = ImageDraw.Draw(bar_img)
    cursor = 0
    non_zero = [(c, col) for c, col in segments if c > 0]
    for idx, (count, col) in enumerate(non_zero):
        seg_w = (
            (w * S - cursor)
            if idx == len(non_zero) - 1
            else max(4 * S, int(round((w * S) * (count / total))))
        )
        bdraw.rectangle([cursor, 0, cursor + seg_w, h * S], fill=col)
        cursor += seg_w
    mask = Image.new("L", (w * S, h * S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=r, fill=255)
    img.paste(bar_img, (x0, y0), mask)


def _draw_header(
    img: Image.Image,
    title: str,
    subtitle: str,
    *,
    badges: list[tuple[str, tuple[int, int, int] | None]] = (),
    width: int = 1100,
):
    draw = ImageDraw.Draw(img)
    rx = width - 28
    for text, dot_col in reversed(badges):
        pw = _draw_badge(img, rx, 26, text, dot_color=dot_col, font_size=12, align_right=True)
        rx -= pw + 8
    max_title_w = max(160, rx - 40) * S
    draw.text(
        (28 * S, 22 * S),
        _fit_text(draw, title, _font(24, weight="semibold"), max_title_w),
        font=_font(24, weight="semibold"),
        fill=TEXT_PRIMARY,
    )
    draw.text(
        (28 * S, 54 * S),
        _fit_text(draw, subtitle, _font(13, weight="regular"), max_title_w),
        font=_font(13, weight="regular"),
        fill=TEXT_MUTED,
    )
    draw.line([(28 * S, 82 * S), ((width - 28) * S, 82 * S)], fill=BORDER_SUB, width=S)


def _encode(img: Image.Image) -> bytes:
    w, h = img.size[0] // S, img.size[1] // S
    final = img.resize((w, h), Image.Resampling.LANCZOS)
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
    H = 342 + (48 if has_issues else 0) + (104 if disks else 0)
    img = _make_canvas(W, H)
    draw = ImageDraw.Draw(img)

    subtitle = f"{_os_name(data)}  ·  Up {_duration(data.get('uptime_seconds'))}  ·  {bot_name}"
    badges = [
        (
            f"{len(issues)} issue{'s' if len(issues) != 1 else ''}" if has_issues else "Healthy",
            AMBER if has_issues else GREEN,
        ),
    ]
    _draw_header(img, server_name, subtitle, badges=badges, width=W)

    y = 98
    if has_issues:
        _draw_card(img, 28, y, W - 56, 36, radius=10, fill=(32, 28, 20), border=(74, 58, 28))
        _draw_dot(img, 44, y + 18, AMBER, radius=4)
        summary_text = "  ·  ".join(_clean(i, 60) for i in issues[:3])
        draw.text(
            (58 * S, (y + 9) * S),
            _fit_text(draw, summary_text, _font(13, weight="medium"), (W - 96) * S),
            font=_font(13, weight="medium"),
            fill=(250, 214, 122),
        )
        y += 48

    # 3 Clean Bento KPI Tiles (uniform 1px hairline border, no top stripes)
    gap = 16
    cw = (W - 56 - gap * 2) // 3
    ch = 216

    # 1. CPU
    x1 = 28
    cpu_val = _finite(data.get("cpu_percent"))
    cpu_col = _usage_color(cpu_val, normal=BLUE)
    _draw_card(img, x1, y, cw, ch)
    draw.text(
        ((x1 + 18) * S, (y + 16) * S), "CPU", font=_font(13, weight="medium"), fill=TEXT_SECONDARY
    )
    temp = _finite(data.get("temperature_c"))
    if temp is not None:
        t_col = RED if temp >= 85 else AMBER if temp >= 70 else TEXT_SECONDARY
        _draw_badge(
            img,
            x1 + cw - 14,
            y + 11,
            f"{temp:.0f}°C",
            text_color=t_col,
            font_size=11,
            mono=True,
            align_right=True,
        )
    _draw_arc_gauge(
        img,
        x1 + cw // 2,
        y + 114,
        56,
        8,
        cpu_val,
        cpu_col,
        sub_text="load",
        footer_text="processor",
    )

    # 2. Memory
    x2 = x1 + cw + gap
    mem = data.get("memory") or {}
    mem_pct = (100.0 * mem.get("used", 0) / mem["total"]) if mem.get("total") else None
    mem_col = _usage_color(mem_pct, normal=ZINC)
    _draw_card(img, x2, y, cw, ch)
    draw.text(
        ((x2 + 18) * S, (y + 16) * S),
        "Memory",
        font=_font(13, weight="medium"),
        fill=TEXT_SECONDARY,
    )
    _draw_arc_gauge(
        img,
        x2 + cw // 2,
        y + 114,
        56,
        8,
        mem_pct,
        mem_col,
        sub_text="used",
        footer_text=f"{_size(mem.get('used'))} / {_size(mem.get('total'))}",
    )

    # 3. Containers & Software
    x3 = x2 + cw + gap
    containers = data.get("containers") or {}
    running = int(containers.get("running") or 0)
    total = int(containers.get("total") or len(services) or 0)
    unhealthy = len(containers.get("unhealthy") or [])
    stopped = max(0, total - running)
    healthy = max(0, running - unhealthy)
    _draw_card(img, x3, y, cw, ch)
    draw.text(
        ((x3 + 18) * S, (y + 16) * S),
        "Containers",
        font=_font(13, weight="medium"),
        fill=TEXT_SECONDARY,
    )

    big_num = str(running)
    f_big = _font(40, weight="semibold")
    f_den = _font(18, weight="regular")
    draw.text(((x3 + 18) * S, (y + 46) * S), big_num, font=f_big, fill=TEXT_PRIMARY)
    bw, _ = _text_size(draw, big_num, f_big)
    draw.text(((x3 + 24) * S + bw, (y + 66) * S), f"/ {total} running", font=f_den, fill=TEXT_MUTED)

    _draw_segmented_bar(
        img,
        x3 + 18,
        y + 108,
        cw - 36,
        7,
        [(healthy, GREEN), (unhealthy, RED), (stopped, (63, 63, 70))],
    )

    # Clean bottom summary rows inside tile 3
    draw.line(
        [((x3 + 18) * S, (y + 132) * S), ((x3 + cw - 18) * S, (y + 132) * S)],
        fill=BORDER_SUB,
        width=S,
    )
    health_str = f"{unhealthy} unhealthy" if unhealthy else "All containers healthy"
    _draw_dot(img, x3 + 24, y + 154, RED if unhealthy else GREEN, radius=3)
    draw.text(
        ((x3 + 36) * S, (y + 146) * S),
        health_str,
        font=_font(13, weight="medium"),
        fill=TEXT_SECONDARY,
    )

    bot_info = (updates or {}).get("bot") or {}
    app_count = len((updates or {}).get("updates") or [])
    if bot_info.get("update_available"):
        sw_text = f"Update {bot_info.get('current')} → {bot_info.get('latest')}"
        sw_dot = GREEN
    elif app_count:
        sw_text = f"{app_count} app update{'s' if app_count != 1 else ''} ready"
        sw_dot = BLUE
    elif bot_info.get("current"):
        sw_text = f"v{bot_info.get('current')} · Up to date"
        sw_dot = SLATE
    else:
        ctl = (data.get("container_os") or {}).get("pretty_name") or "Control healthy"
        sw_text = _clean(ctl, 32)
        sw_dot = SLATE
    _draw_dot(img, x3 + 24, y + 182, sw_dot, radius=3)
    draw.text(
        ((x3 + 36) * S, (y + 174) * S),
        _fit_text(draw, sw_text, _font(13, weight="regular"), (cw - 52) * S),
        font=_font(13, weight="regular"),
        fill=TEXT_MUTED,
    )

    y += ch + 16

    # Clean flat storage tiles
    if disks:
        dw = (W - 56 - gap * (len(disks) - 1)) // len(disks)
        dh = 86
        for idx, disk in enumerate(disks):
            dx = 28 + idx * (dw + gap)
            dpct = _finite(disk.get("percent"))
            dcol = _usage_color(dpct, normal=ZINC)
            _draw_card(img, dx, y, dw, dh)
            label = _clean(disk.get("label") or "Volume", 34)
            draw.text(
                ((dx + 16) * S, (y + 14) * S),
                _fit_text(draw, label, _font(13, weight="medium"), (dw - 78) * S),
                font=_font(13, weight="medium"),
                fill=TEXT_PRIMARY,
            )
            pct_str = f"{dpct:.0f}%" if dpct is not None else "N/A"
            pw_px, _ = _text_size(draw, pct_str, _font(13, weight="semibold", mono=True))
            draw.text(
                ((dx + dw - 16) * S - pw_px, (y + 14) * S),
                pct_str,
                font=_font(13, weight="semibold", mono=True),
                fill=dcol if dpct and dpct >= 80 else TEXT_PRIMARY,
            )
            _draw_bar(img, dx + 16, y + 42, dw - 32, 6, dpct, dcol)
            cap = f"{_size(disk.get('used'))} used  ·  {_size(disk.get('free'))} free"
            draw.text(
                ((dx + 16) * S, (y + 58) * S),
                _fit_text(draw, cap, _font(11, mono=True), (dw - 32) * S),
                font=_font(11, mono=True),
                fill=TEXT_MUTED,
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
    W, H = 1100, 224
    total = len(rows)
    running = sum(1 for r in rows if str(r.get("state", "")).lower() == "running")
    unhealthy = sum(
        1 for r in rows if str(r.get("health", "")).lower() in {"unhealthy", "unreachable"}
    )
    protected = sum(1 for r in rows if r.get("protected"))
    manageable = sum(1 for r in rows if r.get("manageable") and not r.get("protected"))
    healthy = max(0, running - unhealthy)
    stopped = max(0, total - running)

    img = _make_canvas(W, H)
    draw = ImageDraw.Draw(img)

    title = "Container Controls" if controlling else "Services"
    sub = (
        f"Default policy: {policy_mode}  ·  Page {page + 1} of {total_pages}"
        if controlling
        else f"Docker container discovery  ·  Page {page + 1} of {total_pages}"
    )
    badges = [
        (
            f"{running}/{total} running",
            GREEN if unhealthy == 0 and running else RED if unhealthy else SLATE,
        )
    ]
    _draw_header(img, title, sub, badges=badges, width=W)

    if controlling:
        kpis = [
            ("Total", str(total), TEXT_PRIMARY),
            ("Enabled", str(manageable), GREEN if manageable else TEXT_SECONDARY),
            ("Read-only", str(max(0, total - manageable - protected)), TEXT_PRIMARY),
            ("Protected", str(protected), AMBER if protected else TEXT_SECONDARY),
        ]
        segs = [
            (manageable, GREEN),
            (max(0, total - manageable - protected), ZINC),
            (protected, AMBER),
        ]
    else:
        kpis = [
            ("Total", str(total), TEXT_PRIMARY),
            ("Running", str(running), GREEN if running else TEXT_SECONDARY),
            ("Healthy", str(healthy), TEXT_PRIMARY),
            ("Attention", str(unhealthy), RED if unhealthy else TEXT_MUTED),
        ]
        segs = [(healthy, GREEN), (unhealthy, RED), (stopped, (63, 63, 70))]

    gap = 16
    kw = (W - 56 - gap * 3) // 4
    y = 98
    for idx, (lbl, val, vcol) in enumerate(kpis):
        kx = 28 + idx * (kw + gap)
        _draw_card(img, kx, y, kw, 84)
        draw.text(
            ((kx + 16) * S, (y + 14) * S), lbl, font=_font(12, weight="medium"), fill=TEXT_MUTED
        )
        draw.text(((kx + 16) * S, (y + 38) * S), val, font=_font(28, weight="semibold"), fill=vcol)

    _draw_segmented_bar(img, 28, 198, W - 56, 8, segs)
    return _encode(img)


def render_service_detail_card(item: dict) -> bytes:
    W, H = 1100, 248
    state = str(item.get("state") or "unknown").lower()
    health = str(item.get("health") or "unknown").lower()
    hcol = RED if health in {"unhealthy", "unreachable"} else GREEN if state == "running" else SLATE
    img = _make_canvas(W, H)
    draw = ImageDraw.Draw(img)

    label = _clean(item.get("label") or item.get("key"), 60)
    _draw_header(
        img,
        label,
        f"Container  ·  {_clean(item.get('container') or item.get('key'), 80)}",
        badges=[(f"{state.title()} · {health}", hcol)],
        width=W,
    )

    access = (
        "Protected"
        if item.get("protected")
        else "Controllable"
        if item.get("manageable")
        else "Read-only"
    )
    access_col = (
        AMBER if item.get("protected") else GREEN if item.get("manageable") else TEXT_SECONDARY
    )

    gap = 16
    cw = (W - 56 - gap * 2) // 3
    y = 98
    tiles = [
        ("State", state.title(), GREEN if state == "running" else TEXT_SECONDARY),
        ("Health", health.title(), hcol),
        ("Control Access", access, access_col),
    ]
    for idx, (k, v, col) in enumerate(tiles):
        tx = 28 + idx * (cw + gap)
        _draw_card(img, tx, y, cw, 76)
        draw.text(
            ((tx + 16) * S, (y + 14) * S), k, font=_font(12, weight="medium"), fill=TEXT_MUTED
        )
        draw.text(((tx + 16) * S, (y + 38) * S), v, font=_font(18, weight="semibold"), fill=col)

    detail = _clean(
        item.get("health_detail") or item.get("status") or "No extra status detail returned", 140
    )
    _draw_card(img, 28, 188, W - 56, 40, radius=10, fill=SURFACE_ALT)
    draw.text(
        (44 * S, 200 * S),
        _fit_text(draw, detail, _font(12, mono=True), (W - 88) * S),
        font=_font(12, mono=True),
        fill=TEXT_SECONDARY,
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
    table_h = 36 + max(1, len(rows)) * 46
    H = 212 + table_h + 24
    img = _make_canvas(W, H)
    draw = ImageDraw.Draw(img)

    badges = [(f"Page {page + 1}/{total_pages}", None)]
    if live:
        badges.insert(0, ("Live · 1m", RED))
    _draw_header(
        img,
        "Task Manager",
        f"{docker.get('sampled', len(rows))}/{docker.get('running', len(rows))} containers sampled  ·  Docker CPU {(_finite(docker.get('cpu_percent')) or 0):.1f}%  ·  Working set {_size(docker.get('memory_used'))}",
        badges=badges,
        width=W,
    )

    # Compact Host Memory summary card
    _draw_card(img, 28, 98, W - 56, 72)
    draw.text(
        (46 * S, 112 * S), "Host Memory", font=_font(13, weight="medium"), fill=TEXT_SECONDARY
    )
    mem_right = (
        f"{_size(host.get('used'))} / {_size(host.get('total'))}  ({mem_pct:.0f}%)"
        if mem_pct is not None
        else "Not reported"
    )
    mr_w, _ = _text_size(draw, mem_right, _font(13, weight="medium", mono=True))
    draw.text(
        ((W - 46) * S - mr_w, 112 * S),
        mem_right,
        font=_font(13, weight="medium", mono=True),
        fill=TEXT_PRIMARY,
    )
    _draw_bar(img, 46, 144, W - 92, 7, mem_pct, _usage_color(mem_pct, normal=ZINC))

    # Clean hairline-divided Activity Monitor table
    ty = 186
    _draw_card(img, 28, ty, W - 56, table_h)
    f_col = _font(11, weight="medium")
    draw.text((46 * S, (ty + 11) * S), "CONTAINER", font=f_col, fill=TEXT_MUTED)
    draw.text((310 * S, (ty + 11) * S), "CPU", font=f_col, fill=TEXT_MUTED)
    draw.text((610 * S, (ty + 11) * S), "MEMORY", font=f_col, fill=TEXT_MUTED)
    draw.text((970 * S, (ty + 11) * S), "PIDS", font=f_col, fill=TEXT_MUTED)

    ry = ty + 36
    if not rows:
        draw.line([(28 * S, ry * S), ((W - 28) * S, ry * S)], fill=BORDER_SUB, width=S)
        draw.text(
            (46 * S, (ry + 14) * S),
            "No running container samples returned.",
            font=_font(13),
            fill=TEXT_SECONDARY,
        )
    else:
        host_total = _finite(host.get("total")) or 1.0
        max_cpu = max([100.0, *(_finite(r.get("cpu_percent")) or 0.0 for r in rows)])
        for row in rows:
            draw.line([(28 * S, ry * S), ((W - 28) * S, ry * S)], fill=BORDER_SUB, width=S)
            name = _clean(row.get("label") or row.get("name"), 36)
            cpu = _finite(row.get("cpu_percent")) or 0.0
            ram = _finite(row.get("memory_used")) or 0.0
            ram_pct = min(100.0, 100.0 * ram / max(1.0, host_total))
            pids = str(row.get("pids", "—"))

            draw.text(
                (46 * S, (ry + 14) * S),
                _fit_text(draw, name, _font(13, weight="medium"), 246 * S),
                font=_font(13, weight="medium"),
                fill=TEXT_PRIMARY,
            )
            _draw_bar(img, 310, ry + 20, 185, 6, min(100.0, 100.0 * cpu / max_cpu), BLUE)
            draw.text(
                (510 * S, (ry + 15) * S),
                f"{cpu:5.1f}%",
                font=_font(12, weight="medium", mono=True),
                fill=TEXT_PRIMARY,
            )

            _draw_bar(img, 610, ry + 20, 185, 6, ram_pct, ZINC)
            draw.text(
                (810 * S, (ry + 15) * S),
                f"{_size(ram):>9}",
                font=_font(12, weight="medium", mono=True),
                fill=TEXT_SECONDARY,
            )
            draw.text((970 * S, (ry + 15) * S), pids, font=_font(12, mono=True), fill=TEXT_MUTED)
            ry += 46

    return _encode(img)


def render_task_detail_card(task: dict) -> bytes:
    W, H = 1100, 312
    img = _make_canvas(W, H)
    draw = ImageDraw.Draw(img)
    name = _clean(task.get("label") or task.get("name"), 60)
    _draw_header(
        img, name, "Read-only container resource counters", badges=[("Telemetry", BLUE)], width=W
    )

    cpu = _finite(task.get("cpu_percent"))
    mem_used = _finite(task.get("memory_used"))
    mem_limit = _finite(task.get("memory_limit"))
    mem_pct = (
        (100.0 * mem_used / mem_limit)
        if (mem_used is not None and mem_limit and mem_limit > 0)
        else None
    )

    gap = 16
    cw = (W - 56 - gap * 2) // 3
    y, ch = 98, 190

    _draw_card(img, 28, y, cw, ch)
    draw.text((46 * S, (y + 14) * S), "CPU", font=_font(13, weight="medium"), fill=TEXT_SECONDARY)
    _draw_arc_gauge(
        img,
        28 + cw // 2,
        y + 106,
        52,
        8,
        min(100.0, cpu) if cpu is not None else None,
        BLUE,
        center_text=f"{cpu:.1f}%" if cpu is not None else "N/A",
        sub_text="docker cpu",
    )

    x2 = 28 + cw + gap
    _draw_card(img, x2, y, cw, ch)
    draw.text(
        ((x2 + 18) * S, (y + 14) * S),
        "Memory",
        font=_font(13, weight="medium"),
        fill=TEXT_SECONDARY,
    )
    _draw_arc_gauge(
        img,
        x2 + cw // 2,
        y + 102,
        50,
        8,
        mem_pct,
        ZINC,
        center_text=_size(mem_used),
        sub_text="used",
        footer_text=f"limit {_size(mem_limit)}",
    )

    x3 = x2 + cw + gap
    _draw_card(img, x3, y, cw, ch)
    draw.text(
        ((x3 + 18) * S, (y + 14) * S),
        "Processes & I/O",
        font=_font(13, weight="medium"),
        fill=TEXT_SECONDARY,
    )
    draw.text(
        ((x3 + 18) * S, (y + 44) * S),
        str(task.get("pids", "N/A")),
        font=_font(34, weight="semibold"),
        fill=TEXT_PRIMARY,
    )
    draw.text(((x3 + 18) * S, (y + 86) * S), "Active PIDs", font=_font(12), fill=TEXT_MUTED)
    draw.line(
        [((x3 + 18) * S, (y + 114) * S), ((x3 + cw - 18) * S, (y + 114) * S)],
        fill=BORDER_SUB,
        width=S,
    )
    draw.text(
        ((x3 + 18) * S, (y + 126) * S),
        f"RX   {_size(task.get('network_rx'))}",
        font=_font(12, weight="medium", mono=True),
        fill=TEXT_SECONDARY,
    )
    draw.text(
        ((x3 + 18) * S, (y + 152) * S),
        f"TX   {_size(task.get('network_tx'))}",
        font=_font(12, weight="medium", mono=True),
        fill=TEXT_SECONDARY,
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
    drive_table_h = 36 + max(1, len(drives)) * 44
    H = 98 + disk_rows * 100 + 18 + drive_table_h + 24
    img = _make_canvas(W, H)
    draw = ImageDraw.Draw(img)
    _draw_header(
        img,
        "Storage & Drives",
        f"{server_name}  ·  {len(disks)} volumes  ·  {len(drives)} SMART drives",
        badges=[("Attention" if warn else "Healthy", AMBER if warn else GREEN)],
        width=W,
    )

    y = 98
    gap = 16
    col_w = (W - 56 - gap) // 2
    if not disks:
        _draw_card(img, 28, y, W - 56, 84)
        draw.text(
            (46 * S, (y + 32) * S),
            "No storage mounts reported.",
            font=_font(14),
            fill=TEXT_SECONDARY,
        )
        y += 100
    else:
        for idx, disk in enumerate(disks):
            col = idx % 2
            row = idx // 2
            dx = 28 + col * (col_w + gap)
            dy = y + row * 100
            pct_val = _finite(disk.get("percent"))
            dcol = _usage_color(pct_val, normal=ZINC)
            _draw_card(img, dx, dy, col_w, 86)
            draw.text(
                ((dx + 18) * S, (dy + 14) * S),
                _fit_text(
                    draw,
                    _clean(disk.get("label"), 42),
                    _font(14, weight="medium"),
                    (col_w - 90) * S,
                ),
                font=_font(14, weight="medium"),
                fill=TEXT_PRIMARY,
            )
            pct_str = f"{pct_val:.0f}%" if pct_val is not None else "N/A"
            pw_px, _ = _text_size(draw, pct_str, _font(14, weight="semibold", mono=True))
            draw.text(
                ((dx + col_w - 18) * S - pw_px, (dy + 14) * S),
                pct_str,
                font=_font(14, weight="semibold", mono=True),
                fill=dcol if pct_val and pct_val >= 80 else TEXT_PRIMARY,
            )
            _draw_bar(img, dx + 18, dy + 44, col_w - 36, 6, pct_val, dcol)
            draw.text(
                ((dx + 18) * S, (dy + 60) * S),
                f"{_size(disk.get('used'))} used  ·  {_size(disk.get('free'))} free  ·  {_size(disk.get('total'))} total",
                font=_font(11, mono=True),
                fill=TEXT_MUTED,
            )
        y += disk_rows * 100

    # Clean SMART drives table
    ty = y + 12
    _draw_card(img, 28, ty, W - 56, drive_table_h)
    draw.text(
        (46 * S, (ty + 11) * S), "SMART DRIVE", font=_font(11, weight="medium"), fill=TEXT_MUTED
    )
    draw.text((640 * S, (ty + 11) * S), "STATUS", font=_font(11, weight="medium"), fill=TEXT_MUTED)
    draw.text((960 * S, (ty + 11) * S), "TEMP", font=_font(11, weight="medium"), fill=TEXT_MUTED)

    ry = ty + 36
    if not drives:
        draw.line([(28 * S, ry * S), ((W - 28) * S, ry * S)], fill=BORDER_SUB, width=S)
        draw.text(
            (46 * S, (ry + 13) * S),
            "Drive monitoring has not returned a sample.",
            font=_font(13),
            fill=TEXT_SECONDARY,
        )
    else:
        for drive in drives:
            draw.line([(28 * S, ry * S), ((W - 28) * S, ry * S)], fill=BORDER_SUB, width=S)
            scol = RED if drive.get("critical") else AMBER if drive.get("warning") else GREEN
            draw.text(
                (46 * S, (ry + 13) * S),
                _fit_text(
                    draw, _clean(drive.get("model"), 55), _font(13, weight="medium"), 560 * S
                ),
                font=_font(13, weight="medium"),
                fill=TEXT_PRIMARY,
            )
            _draw_dot(img, 646, ry + 22, scol, radius=4)
            draw.text(
                (660 * S, (ry + 13) * S),
                _clean(drive.get("state"), 32),
                font=_font(13),
                fill=TEXT_SECONDARY,
            )
            if drive.get("temperature_c") is not None:
                temp = _finite(drive.get("temperature_c")) or 0
                tcol = RED if temp >= 55 else AMBER if temp >= 45 else TEXT_PRIMARY
                draw.text(
                    (960 * S, (ry + 14) * S),
                    f"{temp:.0f}°C",
                    font=_font(13, weight="medium", mono=True),
                    fill=tcol,
                )
            else:
                draw.text((960 * S, (ry + 14) * S), "—", font=_font(13, mono=True), fill=TEXT_MUTED)
            ry += 44
    return _encode(img)


def render_providers_card(
    eyebrow: str,
    title: str,
    providers: list[dict],
    *,
    pills: list[tuple[str, tuple[int, int, int], bool]] = (),
    top_tiles: list[tuple[str, str, tuple[int, int, int]]] = (),
    accent: tuple[int, int, int] = BLUE,
) -> bytes:
    """Clean architectural grid card for Media Stack, Network & DNS, and Minecraft."""
    items = providers[:9]
    grid_rows = max(1, (len(items) + 2) // 3)
    W = 1100
    H = 98 + (88 if top_tiles else 0) + grid_rows * 68 + 24
    img = _make_canvas(W, H)
    draw = ImageDraw.Draw(img)

    badges = [(txt, col if dot else None) for txt, col, dot in pills]
    _draw_header(img, title, eyebrow, badges=badges, width=W)

    y = 98
    gap = 16
    if top_tiles:
        tw = (W - 56 - gap * (len(top_tiles) - 1)) // len(top_tiles)
        for idx, (lbl, val, col) in enumerate(top_tiles):
            tx = 28 + idx * (tw + gap)
            _draw_card(img, tx, y, tw, 72)
            draw.text(
                ((tx + 16) * S, (y + 13) * S), lbl, font=_font(12, weight="medium"), fill=TEXT_MUTED
            )
            draw.text(
                ((tx + 16) * S, (y + 36) * S),
                _fit_text(draw, val, _font(17, weight="semibold", mono=True), (tw - 32) * S),
                font=_font(17, weight="semibold", mono=True),
                fill=TEXT_PRIMARY,
            )
        y += 88

    if not items:
        _draw_card(img, 28, y, W - 56, 56)
        draw.text(
            (46 * S, (y + 19) * S), "No providers detected.", font=_font(14), fill=TEXT_SECONDARY
        )
    else:
        pw = (W - 56 - gap * 2) // 3
        for idx, prov in enumerate(items):
            col = idx % 3
            row = idx // 3
            px = 28 + col * (pw + gap)
            py = y + row * 68
            online = bool(prov.get("online"))
            _draw_card(img, px, py, pw, 56)
            _draw_dot(img, px + 20, py + 28, GREEN if online else RED, radius=4)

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
                ((px + 34) * S, (py + 11) * S),
                _fit_text(draw, name, _font(13, weight="medium"), (pw - 110) * S),
                font=_font(13, weight="medium"),
                fill=TEXT_PRIMARY,
            )
            draw.text(((px + 34) * S, (py + 31) * S), sub, font=_font(11), fill=TEXT_MUTED)
            if latency is not None:
                lstr = f"{latency:.0f} ms"
                lw, _ = _text_size(draw, lstr, _font(12, weight="medium", mono=True))
                draw.text(
                    ((px + pw - 16) * S - lw, (py + 21) * S),
                    lstr,
                    font=_font(12, weight="medium", mono=True),
                    fill=TEXT_SECONDARY,
                )

    return _encode(img)


def render_minecraft_card(servers: list[dict], selected: dict | None = None) -> bytes:
    if selected:
        r = selected.get("resources") or {}
        running = bool(selected.get("running"))
        W, H = 1100, 312
        img = _make_canvas(W, H)
        draw = ImageDraw.Draw(img)
        state = (
            "Unknown"
            if selected.get("state") == "unknown"
            else ("Online" if running else "Offline")
        )
        _draw_header(
            img,
            _clean(selected.get("name"), 50),
            f"Minecraft  ·  {_clean(selected.get('panel'), 30)}",
            badges=[(state, GREEN if running else RED)],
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

        gap = 16
        cw = (W - 56 - gap * 2) // 3
        y, ch = 98, 190
        _draw_card(img, 28, y, cw, ch)
        draw.text(
            (46 * S, (y + 14) * S), "CPU", font=_font(13, weight="medium"), fill=TEXT_SECONDARY
        )
        _draw_arc_gauge(
            img,
            28 + cw // 2,
            y + 106,
            52,
            8,
            min(100.0, cpu) if cpu is not None else None,
            BLUE,
            center_text=f"{cpu:.1f}%" if cpu is not None else "N/A",
            sub_text="server",
        )

        x2 = 28 + cw + gap
        _draw_card(img, x2, y, cw, ch)
        draw.text(
            ((x2 + 18) * S, (y + 14) * S),
            "Memory",
            font=_font(13, weight="medium"),
            fill=TEXT_SECONDARY,
        )
        _draw_arc_gauge(
            img,
            x2 + cw // 2,
            y + 102,
            50,
            8,
            mem_pct,
            GREEN if running else SLATE,
            center_text=_size(mem_used),
            sub_text="used",
            footer_text=f"limit {_size(mem_limit)}" if mem_limit else "allocated",
        )

        x3 = x2 + cw + gap
        _draw_card(img, x3, y, cw, ch)
        draw.text(
            ((x3 + 18) * S, (y + 14) * S),
            "Resources",
            font=_font(13, weight="medium"),
            fill=TEXT_SECONDARY,
        )
        draw.text(
            ((x3 + 18) * S, (y + 46) * S),
            f"PIDs   {r.get('pids', 'N/A')}",
            font=_font(14, weight="medium", mono=True),
            fill=TEXT_PRIMARY,
        )
        draw.text(
            ((x3 + 18) * S, (y + 74) * S),
            f"Disk   {_size(r.get('disk_used'))}",
            font=_font(13, mono=True),
            fill=TEXT_SECONDARY,
        )
        draw.line(
            [((x3 + 18) * S, (y + 108) * S), ((x3 + cw - 18) * S, (y + 108) * S)],
            fill=BORDER_SUB,
            width=S,
        )
        draw.text(
            ((x3 + 18) * S, (y + 122) * S),
            f"RX     {_size(r.get('network_rx'))}",
            font=_font(12, mono=True),
            fill=TEXT_SECONDARY,
        )
        draw.text(
            ((x3 + 18) * S, (y + 148) * S),
            f"TX     {_size(r.get('network_tx'))}",
            font=_font(12, mono=True),
            fill=TEXT_SECONDARY,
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
        "Minecraft Server Panel",
        "Minecraft",
        items,
        pills=[(f"{online}/{len(servers)} online", GREEN if online else SLATE, True)],
    )


def render_updates_card(
    snapshot: dict, host: dict | None, bot_name: str = "Homelab Control"
) -> bytes:
    bot = (snapshot or {}).get("bot") or {}
    apps = (snapshot or {}).get("updates") or []
    pending = (host or {}).get("pending_count") if host and host.get("available") else None
    has_any = bool(bot.get("update_available") or apps or (pending or 0) > 0)

    W, H = 1100, 268
    img = _make_canvas(W, H)
    draw = ImageDraw.Draw(img)
    _draw_header(
        img,
        "Updates",
        "Bot releases, host packages and Runtipi apps",
        badges=[("Updates available" if has_any else "Up to date", GREEN if has_any else SLATE)],
        width=W,
    )

    gap = 16
    cw = (W - 56 - gap * 2) // 3
    y, ch = 98, 146

    # Tile 1: Bot Release
    x1 = 28
    _draw_card(img, x1, y, cw, ch)
    draw.text(
        ((x1 + 18) * S, (y + 14) * S),
        bot_name[:28],
        font=_font(12, weight="medium"),
        fill=TEXT_MUTED,
    )
    if bot.get("update_available"):
        ver_str = f"{_clean(bot.get('current'), 14)} → {_clean(bot.get('latest'), 14)}"
        sub = f"{_size(bot.get('asset_size'))} · {'Verified' if bot.get('asset_verified') else 'Unverified'}"
        badge = "Ready to install" if bot.get("update_supported") else "Bridge required"
        bdot = GREEN if bot.get("update_supported") else AMBER
    elif bot.get("available") is False:
        ver_str = f"v{_clean(bot.get('current'), 16)}"
        sub = "GitHub check failed"
        badge = "Check unavailable"
        bdot = AMBER
    elif bot.get("configured"):
        ver_str = f"v{_clean(bot.get('current'), 16)}"
        sub = f"{str(bot.get('channel') or 'stable').title()} channel"
        badge = "Up to date"
        bdot = SLATE
    else:
        ver_str = "Not configured"
        sub = "Set repository"
        badge = "Unset"
        bdot = SLATE
    draw.text(
        ((x1 + 18) * S, (y + 42) * S),
        _fit_text(draw, ver_str, _font(22, weight="semibold"), (cw - 36) * S),
        font=_font(22, weight="semibold"),
        fill=TEXT_PRIMARY,
    )
    draw.text(
        ((x1 + 18) * S, (y + 76) * S),
        _fit_text(draw, sub, _font(12), (cw - 36) * S),
        font=_font(12),
        fill=TEXT_MUTED,
    )
    _draw_badge(img, x1 + 18, y + 104, badge, dot_color=bdot, font_size=11)

    # Tile 2: Host OS
    x2 = x1 + cw + gap
    _draw_card(img, x2, y, cw, ch)
    draw.text(
        ((x2 + 18) * S, (y + 14) * S), "Host OS", font=_font(12, weight="medium"), fill=TEXT_MUTED
    )
    p_str = str(pending) if pending is not None else "N/A"
    f_num = _font(30, weight="semibold")
    draw.text(((x2 + 18) * S, (y + 38) * S), p_str, font=f_num, fill=TEXT_PRIMARY)
    pw_px, _ = _text_size(draw, p_str, f_num)
    draw.text(((x2 + 26) * S + pw_px, (y + 50) * S), "pending", font=_font(14), fill=TEXT_MUTED)
    draw.text(
        ((x2 + 18) * S, (y + 78) * S),
        _fit_text(draw, _os_name(host or {}), _font(12), (cw - 36) * S),
        font=_font(12),
        fill=TEXT_MUTED,
    )
    h_badge = (
        "Reboot required"
        if (host or {}).get("reboot_required")
        else str((host or {}).get("phase") or "idle").replace("_", " ").title()
    )
    h_dot = RED if (host or {}).get("reboot_required") else AMBER if (pending or 0) > 0 else GREEN
    _draw_badge(img, x2 + 18, y + 104, h_badge, dot_color=h_dot, font_size=11)

    # Tile 3: Runtipi Apps
    x3 = x2 + cw + gap
    _draw_card(img, x3, y, cw, ch)
    draw.text(
        ((x3 + 18) * S, (y + 14) * S),
        "Runtipi Apps",
        font=_font(12, weight="medium"),
        fill=TEXT_MUTED,
    )
    a_str = str(len(apps)) if snapshot.get("available") else "—"
    draw.text(((x3 + 18) * S, (y + 38) * S), a_str, font=f_num, fill=TEXT_PRIMARY)
    aw_px, _ = _text_size(draw, a_str, f_num)
    draw.text(((x3 + 26) * S + aw_px, (y + 50) * S), "available", font=_font(14), fill=TEXT_MUTED)
    a_sub = (
        ", ".join(_clean(a.get("label"), 18) for a in apps[:2])
        if apps
        else (
            "All eligible apps current" if snapshot.get("available") else "Runtipi API unavailable"
        )
    )
    draw.text(
        ((x3 + 18) * S, (y + 78) * S),
        _fit_text(draw, a_sub, _font(12), (cw - 36) * S),
        font=_font(12),
        fill=TEXT_MUTED,
    )
    _draw_badge(
        img,
        x3 + 18,
        y + 104,
        "Updates ready" if apps else ("Current" if snapshot.get("available") else "Unavailable"),
        dot_color=BLUE if apps else SLATE,
        font_size=11,
    )

    return _encode(img)


def render_ping_card(gateway_ms: str, controller_ms: float, timing: dict | None = None) -> bytes:
    W, H = 1100, 224
    img = _make_canvas(W, H)
    draw = ImageDraw.Draw(img)
    _draw_header(
        img,
        "Response Time",
        "Discord gateway and local controller latency",
        badges=[("Online", GREEN)],
        width=W,
    )

    gw_probe = ((timing or {}).get("gateway") or {}).get("latency_ms")
    tiles = [
        ("Discord Gateway", gateway_ms, ZINC, 22),
        (
            "Controller Round Trip",
            f"{controller_ms:.0f} ms",
            GREEN if controller_ms < 250 else AMBER,
            min(100, controller_ms / 5),
        ),
        (
            "Internal Gateway",
            f"{gw_probe} ms" if gw_probe is not None else "N/A",
            BLUE,
            min(100, (_finite(gw_probe) or 0) * 2),
        ),
    ]
    gap = 16
    cw = (W - 56 - gap * 2) // 3
    y = 98
    for idx, (lbl, val, col, bar_pct) in enumerate(tiles):
        tx = 28 + idx * (cw + gap)
        _draw_card(img, tx, y, cw, 102)
        draw.text(
            ((tx + 18) * S, (y + 14) * S), lbl, font=_font(12, weight="medium"), fill=TEXT_MUTED
        )
        draw.text(
            ((tx + 18) * S, (y + 38) * S),
            val,
            font=_font(26, weight="semibold", mono=True),
            fill=TEXT_PRIMARY,
        )
        _draw_bar(img, tx + 18, y + 80, cw - 36, 6, max(8, bar_pct), col)
    return _encode(img)
