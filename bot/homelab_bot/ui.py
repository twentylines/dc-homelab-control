from __future__ import annotations

import copy
import math
import re
import time
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import UTC, datetime

import discord

from .api import safe_error

COLORS = {
    "normal": 0x3B82F6,
    "ok": 0x22C55E,
    "warn": 0xEAB308,
    "bad": 0xEF4444,
    "live": 0x0EA5E9,
    "muted": 0x52525B,
}
GLYPHS = ("◓", "◑", "◒", "◐")
PAGE_SIZE = 6
MAX_COMPONENTS = 40
MAX_TEXT_CHARS = 3950

# Standard Discord ANSI SGR codes (natively rendered in ```ansi blocks at full readable font size).
A_RST = "\x1b[0m"
A_DIM = "\x1b[0;30m"
A_MUTED = "\x1b[0;37m"
A_BOLD = "\x1b[1;37m"
A_GREEN = "\x1b[0;32m"
A_BGREEN = "\x1b[1;32m"
A_AMBER = "\x1b[0;33m"
A_BAMBER = "\x1b[1;33m"
A_RED = "\x1b[0;31m"
A_BRED = "\x1b[1;31m"
A_BLUE = "\x1b[0;34m"
A_BBLUE = "\x1b[1;34m"
A_CYAN = "\x1b[0;36m"

PAGES = {
    "panel": "Home",
    "status": "Status",
    "services": "Services",
    "minecraft": "Minecraft",
    "storage": "Storage",
    "media": "Media",
    "tasks": "Task Manager",
    "network": "Network",
    "updates": "Updates",
    "wake": "Wake-on-LAN",
    "settings": "Settings",
    "controls": "Controls",
    "health": "Health",
    "report": "Report",
    "audit": "Audit Log",
    "help": "Help",
    "ping": "Ping",
}

TIPS = {
    "panel": "Click any module below or open the web app",
    "status": "Live host telemetry and container runtime",
    "services": "Click Inspect on any container for controls and logs",
    "minecraft": "Click Manage on a server for resources and power actions",
    "storage": "Mount capacity and SMART drive health",
    "media": "Detected media stack, sessions and recent additions",
    "tasks": "Container CPU can exceed 100% across multiple cores",
    "network": "Endpoint checks include protocol and measured latency",
    "updates": "Review release notes before installing an update",
    "wake": "Send Wake-on-LAN packets to trusted local devices",
    "controls": "Toggle controls inline; protected containers stay read-only",
    "settings": "Changes persist across container restarts",
    "rollback": "Only the owner-approved golden version is recommended",
    "audit": "Most recent controller actions",
    "help": "Slash commands jump straight to any screen",
    "ping": "Controller timing includes gateway and DNS probes",
}


def clean(value, limit=160):
    text = str(value if value is not None else "Unknown")
    return re.sub(r"[\r\n`*_~|]", " ", text).replace("@", "＠").strip()[:limit]


def finite(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def size(value):
    value = finite(value)
    if value is None or value < 0:
        return "Size unavailable"
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024


def pct(value):
    n = finite(value)
    return f"{n:.1f}%" if n is not None else "Not reported"


def bar(value):
    n = finite(value)
    if n is None:
        return "Usage not reported"
    n = max(0, min(100, n))
    filled = min(10, int(n / 10 + 0.5))
    return "▰" * filled + "▱" * (10 - filled) + f" {n:.0f}%"


def ansi_bar(value, *, width=10, normal=A_BOLD):
    n = finite(value)
    if n is None:
        return f"{A_DIM}{'─' * width}{A_RST}  {A_MUTED}N/A{A_RST}"
    n = max(0.0, min(100.0, n))
    filled = min(width, int(round(n / 100.0 * width)))
    col = A_BRED if n >= 90 else A_BAMBER if n >= 80 else normal
    return f"{col}{'━' * filled}{A_DIM}{'─' * (width - filled)}{A_RST} {col}{n:3.0f}%{A_RST}"


def ansi_block(lines: list[str]) -> str:
    return "```ansi\n" + "\n".join(lines) + "\n```"


def duration(value):
    seconds = max(0, int(finite(value) or 0))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes = seconds // 60
    return (
        " ".join(
            v
            for v in (
                f"{days}d" if days else "",
                f"{hours}h" if hours else "",
                f"{minutes}m" if minutes else "",
            )
            if v
        )
        or "<1m"
    )


def os_name(data):
    info = data.get("os") or data.get("operating_system") or data.get("host_os") or {}
    return clean(
        info.get("pretty_name") or info.get("name") or info.get("id") or "Host OS unavailable"
    )


def relative_now():
    return f"<t:{int(time.time())}:R>"


def status_dot(state):
    value = str(state or "").lower()
    if value in {"healthy", "running", "online", "ok", "reachable", "enabled", "complete"}:
        return "🟢"
    if value in {"starting", "warn", "warning", "degraded", "incomplete", "restarting", "queued"}:
        return "🟡"
    if value in {"unhealthy", "unreachable", "offline", "bad", "critical", "failed", "error"}:
        return "🔴"
    if value == "protected":
        return "🔒"
    return "⚪"


def field(embed, name, value, inline=False):
    if value and len(embed.fields) < 25:
        budget = 5700 - len(embed) - len(name)
        if budget > 40:
            embed.add_field(
                name=clean(name, 256), value=str(value)[: min(1024, budget)], inline=inline
            )
    return embed


@dataclass
class Control:
    label: str
    key: str
    value: object = None
    style: discord.ButtonStyle = discord.ButtonStyle.secondary
    options: list[tuple[str, str, str]] = dataclass_field(default_factory=list)
    disabled: bool = False
    custom_id: str | None = None
    url: str | None = None


@dataclass
class TextBlock:
    content: str


@dataclass
class Divider:
    visible: bool = True
    spacing: discord.SeparatorSpacing = discord.SeparatorSpacing.small


@dataclass
class SectionRow:
    text: str
    action: Control


@dataclass
class ActionBar:
    controls: list[Control]


Block = TextBlock | Divider | SectionRow | ActionBar


@dataclass
class Card:
    blocks: list[Block] = dataclass_field(default_factory=list)
    accent: int = COLORS["normal"]
    spoiler: bool = False

    def add(self, block: Block) -> Card:
        self.blocks.append(block)
        return self

    def text(self, content: str) -> Card:
        content = str(content or "").strip()
        if content:
            self.blocks.append(TextBlock(content))
        return self

    def divider(self, *, visible=True, spacing=discord.SeparatorSpacing.small) -> Card:
        if self.blocks and not isinstance(self.blocks[-1], Divider):
            self.blocks.append(Divider(visible=visible, spacing=spacing))
        return self

    def section(self, text: str, action: Control) -> Card:
        content = str(text or "").strip() or "Section"
        self.blocks.append(SectionRow(content, action))
        return self

    def actions(self, *controls: Control) -> Card:
        items = [c for c in controls if c is not None]
        if items:
            self.blocks.append(ActionBar(items))
        return self


def _bar_rows(controls: list[Control]) -> list[list[Control]]:
    rows: list[list[Control]] = []
    buttons: list[Control] = []
    for control in controls:
        if control.options:
            if buttons:
                rows.append(buttons)
                buttons = []
            rows.append([control])
        else:
            buttons.append(control)
            if len(buttons) == 5:
                rows.append(buttons)
                buttons = []
    if buttons:
        rows.append(buttons)
    return rows


def _block_component_count(block: Block) -> int:
    if isinstance(block, (TextBlock, Divider)):
        return 1
    if isinstance(block, SectionRow):
        return 3
    if isinstance(block, ActionBar):
        return sum(1 + len(row) for row in _bar_rows(block.controls))
    return 0


def _block_text_length(block: Block) -> int:
    if isinstance(block, TextBlock):
        return len(block.content)
    if isinstance(block, SectionRow):
        return len(block.text)
    return 0


@dataclass
class Screen:
    cards: list[Card]
    page: str = "panel"

    @property
    def controls(self) -> list[Control]:
        result: list[Control] = []
        for card in self.cards:
            for block in card.blocks:
                if isinstance(block, SectionRow):
                    result.append(block.action)
                elif isinstance(block, ActionBar):
                    result.extend(block.controls)
        return result

    def attachments(self) -> list[discord.File]:
        return []

    def component_count(self) -> int:
        return sum(1 + sum(_block_component_count(b) for b in c.blocks) for c in self.cards)

    def text_length(self) -> int:
        return sum(sum(_block_text_length(b) for b in c.blocks) for c in self.cards)

    def plain_text(self) -> str:
        parts: list[str] = []
        for card in self.cards:
            for block in card.blocks:
                if isinstance(block, TextBlock):
                    parts.append(block.content)
                elif isinstance(block, SectionRow):
                    parts.append(block.text)
        return "\n".join(parts)

    def clone(self) -> Screen:
        return copy.deepcopy(self)

    def with_footer(self, caption: str) -> Screen:
        cloned = self.clone()
        if not cloned.cards:
            return cloned
        blocks = cloned.cards[-1].blocks
        note = f"-# {caption}"
        for idx in range(len(blocks) - 1, -1, -1):
            if isinstance(blocks[idx], TextBlock) and blocks[idx].content.startswith("-# "):
                blocks[idx] = TextBlock(note)
                return cloned.fit()
        blocks.append(TextBlock(note))
        return cloned.fit()

    def fit(self) -> Screen:
        """Enforce Discord Components V2 budgets (<= 40 components, <= 4000 display chars)."""
        for card in self.cards:
            card.blocks = [
                b for b in card.blocks if not (isinstance(b, TextBlock) and not b.content.strip())
            ]
        while self.component_count() > MAX_COMPONENTS:
            trimmed = False
            for card in reversed(self.cards):
                for idx in range(len(card.blocks) - 1, -1, -1):
                    if isinstance(card.blocks[idx], Divider):
                        card.blocks.pop(idx)
                        trimmed = True
                        break
                if trimmed:
                    break
            if trimmed:
                continue
            if len(self.cards) > 1:
                self.cards.pop()
                continue
            blocks = self.cards[0].blocks
            if len(blocks) > 2:
                blocks.pop(-2)
            else:
                break

        while self.text_length() > MAX_TEXT_CHARS:
            excess = self.text_length() - MAX_TEXT_CHARS
            longest_card, longest_idx, longest_len = None, -1, 0
            for card in self.cards:
                for idx, block in enumerate(card.blocks):
                    length = _block_text_length(block)
                    if length > longest_len:
                        longest_card, longest_idx, longest_len = card, idx, length
            if longest_card is None or longest_len <= 80:
                if len(self.cards) > 1:
                    self.cards.pop()
                    continue
                break
            target = longest_card.blocks[longest_idx]
            keep = max(60, longest_len - excess - 24)
            if isinstance(target, TextBlock):
                target.content = target.content[:keep].rstrip() + "\n-# …truncated"
            elif isinstance(target, SectionRow):
                target.text = target.text[:keep].rstrip() + "…"
        return self

    def to_wire_components(self, prefix: str = "nav") -> list[dict]:
        """Serialize a Screen directly to Discord Components V2 JSON (for webhook PATCH)."""
        self.fit()
        containers = []
        counter = 0

        def button_dict(ctrl: Control) -> dict:
            nonlocal counter
            if ctrl.url:
                return {
                    "type": 2,
                    "style": 5,
                    "label": ctrl.label[:80],
                    "url": ctrl.url,
                    "disabled": bool(ctrl.disabled),
                }
            cid = ctrl.custom_id or f"{prefix}:{ctrl.value or ctrl.key}:{counter}"
            counter += 1
            return {
                "type": 2,
                "style": int(ctrl.style.value),
                "label": ctrl.label[:80],
                "custom_id": cid[:100],
                "disabled": bool(ctrl.disabled),
            }

        for card in self.cards:
            children = []
            for block in card.blocks:
                if isinstance(block, TextBlock):
                    children.append({"type": 10, "content": block.content})
                elif isinstance(block, Divider):
                    children.append(
                        {
                            "type": 14,
                            "divider": bool(block.visible),
                            "spacing": int(block.spacing.value),
                        }
                    )
                elif isinstance(block, SectionRow):
                    children.append(
                        {
                            "type": 9,
                            "components": [{"type": 10, "content": block.text}],
                            "accessory": button_dict(block.action),
                        }
                    )
                elif isinstance(block, ActionBar):
                    for row in _bar_rows(block.controls):
                        row_items = []
                        for ctrl in row:
                            if ctrl.options:
                                cid = ctrl.custom_id or f"{prefix}:{ctrl.key}:{counter}"
                                counter += 1
                                seen = set()
                                opts = []
                                for label, val, desc in ctrl.options[:25]:
                                    sval = str(val)[:100]
                                    if sval in seen:
                                        continue
                                    seen.add(sval)
                                    opt = {"label": (label or sval)[:100], "value": sval}
                                    if desc:
                                        opt["description"] = desc[:100]
                                    opts.append(opt)
                                row_items.append(
                                    {
                                        "type": 3,
                                        "custom_id": cid[:100],
                                        "placeholder": ctrl.label[:150],
                                        "options": opts,
                                        "disabled": bool(ctrl.disabled),
                                    }
                                )
                            else:
                                row_items.append(button_dict(ctrl))
                        children.append({"type": 1, "components": row_items})
            containers.append(
                {
                    "type": 17,
                    "accent_color": card.accent,
                    "spoiler": bool(card.spoiler),
                    "components": children,
                }
            )
        return containers


Panel = Screen


def navigation(page="panel", parent=None):
    result = []
    if parent and parent != "panel":
        result.append(Control(f"◀ {PAGES.get(parent, parent)}", "page", parent))
    if page != "panel":
        result.append(Control("Home", "page", "panel"))
    return result


class Renderer:
    def __init__(self, cfg):
        self.cfg = cfg

    @property
    def dashboard_url(self) -> str | None:
        raw = self.cfg.get("DASHBOARD_URL")
        if raw and (raw.startswith("https://") or raw.startswith("http://")):
            return raw
        return None

    def server_label(self, host=None):
        return clean(
            self.cfg.get("SERVER_NAME") or (host or {}).get("hostname") or "Home server", 80
        )

    def header_text(self, title, *, subtitle="", crumb=None, host=None):
        parts = [self.cfg.bot_name.upper()]
        if host:
            parts.append(self.server_label(host).upper())
        if crumb:
            parts.append(crumb.upper())
        lines = [f"-# {'  ›  '.join(parts)}", f"## {clean(title, 100)}"]
        if subtitle:
            lines.append(subtitle)
        return "\n".join(lines)

    def footer_line(self, tip=""):
        stamp = f"Updated {relative_now()}"
        return f"-# {stamp}  ·  {tip}" if tip else f"-# {stamp}"

    def card(self, title, *, subtitle="", crumb=None, kind="normal", host=None, action=None):
        card = Card(accent=COLORS.get(kind, COLORS["normal"]))
        head = self.header_text(title, subtitle=subtitle, crumb=crumb, host=host)
        if action is not None:
            card.section(head, action)
        else:
            card.text(head)
        card.divider()
        return card

    # --- Classic Embed helper (retained strictly for external channel webhooks) ---

    def embed(self, title, description="", *, kind="normal", tip="", host=None):
        if host is not None:
            title = self.server_label(host) + " · " + title
        embed = discord.Embed(
            title=title[:256],
            description=str(description)[:4000] or None,
            colour=COLORS.get(kind, COLORS["normal"]),
            timestamp=datetime.now(UTC),
        )
        embed.set_author(name=self.cfg.bot_name)
        if tip:
            embed.set_footer(text=tip[:240])
        return embed

    # --- Shared State Screens ---

    def message_screen(
        self,
        title,
        body,
        *,
        kind="normal",
        crumb=None,
        tip="",
        nav=None,
        page="panel",
        refresh=None,
    ):
        card = self.card(title, crumb=crumb, kind=kind, action=refresh)
        card.text(body)
        if nav:
            card.divider()
            card.actions(*nav)
        card.text(self.footer_line(tip))
        return Screen([card], page=page).fit()

    def notice_card(self, title, body, *, kind="ok"):
        card = Card(accent=COLORS.get(kind, COLORS["ok"]))
        card.text(f"-# {self.cfg.bot_name.upper()}  ·  NOTICE\n### {clean(title, 100)}\n{body}")
        return card

    def loading(self, page, tick=0, previous=None):
        label = PAGES.get(page, page).lower()
        note = f"{GLYPHS[tick % 4]} Refreshing {label}…"
        if isinstance(previous, Screen) and previous.cards:
            return previous.with_footer(note)
        card = self.card(PAGES.get(page, page), crumb="LOADING", kind="normal")
        card.text("Fetching the latest snapshot from the controller…")
        card.text(f"-# {note}")
        return Screen([card], page=page).fit()

    def working(self, title="Working", detail="Waiting for the confirmed action to finish."):
        card = self.card(title, crumb="IN PROGRESS", kind="live")
        card.text(f"◓ {detail}")
        card.text(self.footer_line("Please wait for verification"))
        return Screen([card], page="working").fit()

    def error(self, error):
        secrets_list = [
            v
            for k, v in self.cfg.values.items()
            if any(word in k for word in ("TOKEN", "SECRET", "PASSWORD", "API_KEY", "WEBHOOK"))
        ]
        card = self.card("Request needs attention", crumb="ERROR", kind="bad")
        card.text(safe_error(error, secrets_list))
        card.divider()
        card.actions(
            Control("↻ Retry", "page", "panel", discord.ButtonStyle.primary),
            Control("Home", "page", "panel"),
        )
        card.text(self.footer_line("Check the reported issue and try again"))
        return Screen([card], page="error").fit()

    def confirmation(self, title, description, *, notes=None):
        card = self.card(title, crumb="CONFIRMATION REQUIRED", kind="warn")
        card.text(description)
        if notes:
            trimmed = str(notes).strip()[:1600]
            if trimmed:
                card.divider()
                card.text(f"**Release notes**\n{trimmed}")
        card.divider()
        card.actions(
            Control("Confirm", "confirm", None, discord.ButtonStyle.danger),
            Control("Cancel", "cancel"),
            Control("Home", "page", "panel"),
        )
        card.text(self.footer_line("Confirmation expires after 60 seconds"))
        return Screen([card], page="confirm").fit()

    # --- Assessment & ANSI Telemetry Helpers ---

    def assessment(self, data, services=(), media=(), summary=None):
        issues = []
        if (finite(data.get("temperature_c")) or 0) >= 85:
            issues.append("CPU temperature is high")
        memory = data.get("memory") or {}
        if memory.get("total") and memory.get("used", 0) / memory["total"] >= 0.9:
            issues.append("Memory is over 90% used")
        for disk in data.get("storage", []):
            if (finite(disk.get("percent")) or 0) >= 90:
                issues.append(clean(disk.get("label")) + " is nearly full")
        for drive in data.get("drives", []):
            if drive.get("warning") or drive.get("critical"):
                issues.append("Drive warning: " + clean(drive.get("model")))
        for service in services:
            if service.get("health") in {"unhealthy", "unreachable"}:
                issues.append("Check " + clean(service.get("label")))
        for provider in media:
            if not provider.get("online"):
                issues.append(clean(provider.get("label")) + " is unreachable")
        if summary and summary.get("assessed") and not summary.get("complete"):
            issues.append(
                "Media stack incomplete: " + ", ".join(map(clean, summary.get("missing", [])))
            )
        containers = data.get("containers") or {}
        for name in containers.get("unhealthy", []):
            text = "Unhealthy container: " + clean(name)
            if text not in issues:
                issues.append(text)
        return issues

    def telemetry_ansi(self, data, *, max_disks=3):
        mem = data.get("memory") or {}
        mem_pct = 100 * mem.get("used", 0) / mem["total"] if mem.get("total") else None
        temp = finite(data.get("temperature_c"))
        temp_str = (
            f"  {A_AMBER if temp >= 70 else A_MUTED}{temp:.0f}°C{A_RST}" if temp is not None else ""
        )
        containers = data.get("containers") or {}
        running = containers.get("running", "?")
        total = containers.get("total", "?")
        unhealthy = len(containers.get("unhealthy") or [])
        c_col = A_BRED if unhealthy else A_BGREEN

        lines = [
            f"{A_MUTED}{'CPU':<10}{A_RST}{ansi_bar(data.get('cpu_percent'), normal=A_BBLUE)}{temp_str}",
            f"{A_MUTED}{'Memory':<10}{A_RST}{ansi_bar(mem_pct)}  {A_MUTED}{size(mem.get('used'))} / {size(mem.get('total'))}{A_RST}",
            f"{A_MUTED}{'Docker':<10}{A_RST}{c_col}{running}/{total} running{A_RST}  {A_MUTED}Up {duration(data.get('uptime_seconds'))}{A_RST}",
        ]
        disks = data.get("storage") or []
        for disk in disks[:max_disks]:
            lbl = clean(disk.get("label") or "Disk", 10)
            lines.append(
                f"{A_MUTED}{lbl:<10}{A_RST}{ansi_bar(disk.get('percent'))}  {A_MUTED}{size(disk.get('used'))} / {size(disk.get('total'))}{A_RST}"
            )
        info = data.get("container_os") or {}
        ctl = (
            f" · {clean(info.get('pretty_name') or info.get('name') or info.get('id'), 22)}"
            if info.get("id") and info.get("id") != "unknown"
            else ""
        )
        lines.append(
            f"{A_MUTED}{'Host OS':<10}{A_RST}{A_BOLD}{os_name(data)}{A_RST}{A_MUTED}{ctl}{A_RST}"
        )
        return ansi_block(lines)

    def software(self, updates, host):
        lines = []
        bot = (updates or {}).get("bot") or {}
        if bot.get("configured"):
            channel = "Beta channel" if bot.get("channel") == "beta" else "Stable channel"
            if bot.get("available") is False:
                lines.append(f"🟡 **{channel}** · GitHub check unavailable")
            elif bot.get("update_available"):
                lines.append(
                    f"🟢 **{channel}** · `{clean(bot.get('current'))}` → **`{clean(bot.get('latest'))}`**"
                )
            else:
                lines.append(f"⚪ **{channel}** · `{clean(bot.get('current'))}` (current)")
        if updates and updates.get("available"):
            count = len(updates.get("updates", []))
            dot = "🟢" if count else "⚪"
            lines.append(f"{dot} **Runtipi apps** · {count} updates available")
        if host and host.get("available"):
            count = host.get("pending_count")
            dot = "🟡" if (count or 0) > 0 else "⚪"
            lines.append(
                f"{dot} **{os_name(host)}** · {count if count is not None else 'Unknown'} pending"
            )
        return "\n".join(lines) or "Update sources have not returned a status."

    # --- Home & Overview Screens (Clean Native Multi-Card + ANSI) ---

    def home(
        self,
        data,
        services=(),
        media=(),
        updates=None,
        summary=None,
        *,
        admin=False,
        show_media=True,
        show_minecraft=True,
    ):
        issues = self.assessment(data, services, media, summary)
        badge = (
            f"🟡 **{len(issues)} item{'s' if len(issues) != 1 else ''} need attention**"
            if issues
            else "🟢 **All monitored systems healthy**"
        )
        hero = self.card(
            self.server_label(data),
            subtitle=badge,
            kind="warn" if issues else "ok",
            action=Control("↻ Refresh", "page", "panel", discord.ButtonStyle.primary),
        )
        parts = [self.telemetry_ansi(data, max_disks=3)]
        if issues:
            extra = (
                f"\n-# +{len(issues) - 3} more — open Services to inspect"
                if len(issues) > 3
                else ""
            )
            parts.append("> **Attention**\n" + "\n".join(f"> • {i}" for i in issues[:3]) + extra)
        if updates:
            bot_info = updates.get("bot") or {}
            app_count = len(updates.get("updates") or [])
            if bot_info.get("update_available") or app_count:
                parts.append(self.software(updates, None))
        hero.text("\n".join(parts))

        # Card 2: Interactive module launcher
        nav_card = Card(accent=COLORS["muted"])
        containers = data.get("containers") or {}
        running = containers.get("running", len(services))
        total = containers.get("total", len(services))
        unhealthy = len(containers.get("unhealthy") or [])
        svc_sub = (
            f"{running}/{total} running · {unhealthy} need attention"
            if unhealthy
            else f"{running}/{total} running · Docker containers"
        )
        nav_card.section(f"**Services**\n-# {svc_sub}", Control("Services", "page", "services"))

        mem = data.get("memory") or {}
        nav_card.section(
            f"**Task Manager**\n-# CPU {pct(data.get('cpu_percent'))} · RAM {size(mem.get('used'))} · Live 1m monitor",
            Control("Tasks", "page", "tasks"),
        )

        disks = data.get("storage") or []
        drives = data.get("drives") or []
        drive_warn = sum(1 for d in drives if d.get("warning") or d.get("critical"))
        st_sub = f"{len(disks)} mount{'s' if len(disks) != 1 else ''} · " + (
            f"{drive_warn} drive warning{'s' if drive_warn != 1 else ''}"
            if drive_warn
            else f"{len(drives)} SMART drive{'s' if len(drives) != 1 else ''}"
        )
        nav_card.section(
            f"**Storage & Drives**\n-# {st_sub}", Control("Storage", "page", "storage")
        )

        if show_media:
            online_media = sum(bool(r.get("online")) for r in media)
            media_sub = f"{online_media}/{len(media)} providers online"
            if summary and summary.get("assessed") and not summary.get("complete"):
                media_sub += " · Stack incomplete"
            nav_card.section(f"**Media Stack**\n-# {media_sub}", Control("Media", "page", "media"))

        if show_minecraft:
            nav_card.section(
                "**Minecraft**\n-# Servers, live resources, backups & console",
                Control("Minecraft", "page", "minecraft"),
            )

        nav_card.divider()
        has_updates = bool(
            updates
            and (
                (updates.get("bot") or {}).get("update_available")
                or len(updates.get("updates") or []) > 0
            )
        )
        dock = [
            Control("Status", "page", "status"),
            Control("Network", "page", "network"),
            Control(
                "Updates •" if has_updates else "Updates",
                "page",
                "updates",
                discord.ButtonStyle.success if has_updates else discord.ButtonStyle.secondary,
            ),
            Control("Wake", "page", "wake"),
            Control("Settings", "page", "settings") if admin else Control("Help", "page", "help"),
        ]
        nav_card.actions(*dock)
        if self.dashboard_url:
            nav_card.actions(
                Control(
                    "Open Web Dashboard",
                    "dashboard_link",
                    style=discord.ButtonStyle.link,
                    url=self.dashboard_url,
                )
            )
        nav_card.text(self.footer_line(TIPS["panel"]))
        return Screen([hero, nav_card], page="panel").fit()

    def overview(self, page, data, services=(), media=(), updates=None, summary=None):
        issues = self.assessment(data, services, media, summary)
        title = "Health" if page == "health" else "Status" if page == "status" else "Overview"
        badge = (
            f"🟡 **{len(issues)} item{'s' if len(issues) != 1 else ''} need attention**"
            if issues
            else "🟢 **All monitored systems healthy**"
        )
        card = self.card(
            title,
            subtitle=badge,
            crumb=title,
            kind="warn" if issues else "ok",
            host=data,
            action=Control("↻ Refresh", "page", page, discord.ButtonStyle.primary),
        )
        parts = [self.telemetry_ansi(data, max_disks=4)]
        if issues:
            parts.append("> **Attention**\n" + "\n".join(f"> • {i}" for i in issues[:5]))
        if updates:
            parts.append("**Software**\n" + self.software(updates, None))
        card.text("\n\n".join(parts))
        card.divider()
        card.actions(
            Control("Home", "page", "panel"),
            Control("Services", "page", "services"),
            Control("Storage", "page", "storage"),
            Control("Tasks", "page", "tasks"),
            Control("Updates", "page", "updates"),
        )
        card.text(self.footer_line(TIPS.get(page, TIPS["status"])))
        return Screen([card], page=page).fit()

    def report(self, data, services, media, updates, host, summary):
        issues = self.assessment(data, services, media, summary)
        badge = (
            f"🟡 **{len(issues)} item{'s' if len(issues) != 1 else ''} need attention**"
            if issues
            else "🟢 **All monitored systems healthy**"
        )
        main_card = self.card(
            "Detailed Homelab Report",
            subtitle=badge,
            crumb="REPORT",
            kind="warn" if issues else "ok",
            host=data,
            action=Control("↻ Refresh", "page", "report", discord.ButtonStyle.primary),
        )
        parts = [self.telemetry_ansi(data, max_disks=4)]
        if issues:
            parts.append("> **Attention**\n" + "\n".join(f"> • {i}" for i in issues[:5]))
        parts.append("**Software & Updates**\n" + self.software(updates, host))
        main_card.text("\n\n".join(parts))

        svc_card = Card(accent=COLORS["muted"])
        if services:
            lines = [
                f"{status_dot(s.get('health') or s.get('state'))} **{clean(s.get('label') or s.get('key'), 60)}** · `{clean(s.get('state'))}` · {clean(s.get('health'))}"
                for s in services[:18]
            ]
            if len(services) > 18:
                lines.append(f"-# +{len(services) - 18} more containers in Services")
            svc_card.text(f"### Containers ({len(services)})\n" + "\n".join(lines))
        else:
            svc_card.text("### Containers\nNo containers detected.")
        svc_card.divider()
        svc_card.actions(
            Control("Home", "page", "panel"),
            Control("Services", "page", "services"),
            Control("Updates", "page", "updates"),
            Control("Audit Log", "page", "audit"),
        )
        svc_card.text(self.footer_line("Snapshot report generated on demand"))
        return Screen([main_card, svc_card], page="report").fit()

    # --- Storage ---

    def storage(self, data):
        disks = data.get("storage") or []
        drives = data.get("drives") or []
        warn = any((finite(d.get("percent")) or 0) >= 90 for d in disks) or any(
            d.get("warning") or d.get("critical") for d in drives
        )
        card = self.card(
            "Storage & Drives",
            subtitle=f"{len(disks)} volume{'s' if len(disks) != 1 else ''}  ·  {len(drives)} SMART drive{'s' if len(drives) != 1 else ''}",
            crumb="STORAGE",
            kind="warn" if warn else "normal",
            host=data,
            action=Control("↻ Refresh", "page", "storage", discord.ButtonStyle.primary),
        )
        if disks:
            lines = []
            for disk in disks[:12]:
                lbl = clean(disk.get("label") or "Volume", 14)
                lines.append(
                    f"{A_BOLD}{lbl:<14}{A_RST} {ansi_bar(disk.get('percent'))}  {A_MUTED}{size(disk.get('used'))} / {size(disk.get('total'))}{A_RST}"
                )
            card.text(ansi_block(lines))
        else:
            card.text("No storage mounts reported.")
        card.divider()
        if drives:
            drive_lines = []
            for drive in drives[:10]:
                dot = "🔴" if drive.get("critical") else "🟡" if drive.get("warning") else "🟢"
                temp = (
                    f"  ·  `{drive['temperature_c']}°C`"
                    if drive.get("temperature_c") is not None
                    else ""
                )
                drive_lines.append(
                    f"{dot} **{clean(drive.get('model'), 80)}** · {clean(drive.get('state'))}{temp}"
                )
            card.text("**SMART Drive Health**\n" + "\n".join(drive_lines))
        else:
            card.text("**SMART Drive Health**\nDrive monitoring has not returned a sample.")
        card.divider()
        card.actions(
            Control("Home", "page", "panel"),
            Control("Status", "page", "status"),
            Control("Tasks", "page", "tasks"),
        )
        card.text(self.footer_line(TIPS["storage"]))
        return Screen([card], page="storage").fit()

    # --- Services & Inline Controls ---

    def services(self, rows, page=0, policy=None, admin=False):
        controlling = policy is not None
        name = "controls" if controlling else "services"
        total_pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(max(0, page), total_pages - 1)
        batch = rows[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
        running = sum(1 for r in rows if str(r.get("state", "")).lower() == "running")

        if controlling:
            mode = policy.get("mode", "opt-out")
            subtitle = (
                f"Policy: `{mode}`  ·  {len(rows)} containers  ·  Page {page + 1}/{total_pages}"
            )
        else:
            subtitle = (
                f"{len(rows)} containers  ·  {running} running  ·  Page {page + 1}/{total_pages}"
                if rows
                else "No containers detected"
            )

        card = self.card(
            "Container Controls" if controlling else "Services",
            subtitle=subtitle,
            crumb="SETTINGS › CONTROLS" if controlling else "SERVICES",
            kind="normal",
            action=Control(
                "↻ Refresh",
                "controls_page" if controlling else "services_page",
                page,
                discord.ButtonStyle.primary,
            ),
        )

        if controlling:
            mode = policy.get("mode", "opt-out")
            mode_help = (
                "Opt-out: new containers get controls unless disabled below."
                if mode == "opt-out"
                else "Opt-in: enable each container before it can be controlled."
            )
            card.text(f"-# {mode_help} Protected containers stay read-only.")
            card.divider()

        if not batch:
            card.text("No containers detected. Start a Docker service, then refresh.")
        else:
            for item in batch:
                label = clean(item.get("label") or item.get("key"), 70)
                if controlling:
                    if item.get("protected"):
                        row_text = f"🔒 **{label}**\n-# Protected · always read-only"
                        btn = Control("Inspect", "control_detail", item["key"])
                    elif item.get("manageable"):
                        row_text = f"🟢 **{label}**\n-# Controls enabled"
                        btn = (
                            Control("Disable", "control_toggle", (item["key"], False))
                            if admin
                            else Control("Inspect", "control_detail", item["key"])
                        )
                    else:
                        row_text = f"⚪ **{label}**\n-# Read-only"
                        btn = (
                            Control(
                                "Enable",
                                "control_toggle",
                                (item["key"], True),
                                discord.ButtonStyle.success,
                            )
                            if admin
                            else Control("Inspect", "control_detail", item["key"])
                        )
                    card.section(row_text, btn)
                else:
                    dot = (
                        "🔒"
                        if item.get("protected")
                        else status_dot(item.get("health") or item.get("state"))
                    )
                    access = (
                        "protected"
                        if item.get("protected")
                        else "controllable"
                        if item.get("manageable")
                        else "read-only"
                    )
                    row_text = (
                        f"{dot} **{label}**\n"
                        f"-# {clean(item.get('state'))} · {clean(item.get('health'))} · {access}"
                    )
                    card.section(row_text, Control("Inspect", "service_detail", item["key"]))

        card.divider()

        if len(rows) > PAGE_SIZE:
            window_start = max(0, min(page * PAGE_SIZE, len(rows) - 25))
            window = rows[window_start : window_start + 25]
            card.actions(
                Control(
                    "Jump to container…",
                    "control_detail" if controlling else "service_detail",
                    options=[
                        (
                            clean(s.get("label") or s.get("key"), 100),
                            str(s["key"]),
                            "Protected"
                            if s.get("protected")
                            else f"{clean(s.get('state'), 40)} · {clean(s.get('health'), 40)}",
                        )
                        for s in window
                    ],
                )
            )
        if controlling and admin:
            card.actions(
                Control(
                    "Default control policy",
                    "control_mode",
                    options=[
                        ("Opt-out", "opt-out", "New containers get controls unless disabled"),
                        ("Opt-in", "opt-in", "New containers stay read-only until enabled"),
                    ],
                )
            )

        nav = []
        if controlling and admin:
            nav.append(Control("◀ Settings", "page", "settings"))
        nav.append(Control("Home", "page", "panel"))
        if page > 0:
            nav.append(
                Control("◀ Prev", "controls_page" if controlling else "services_page", page - 1)
            )
        if (page + 1) * PAGE_SIZE < len(rows):
            nav.append(
                Control("Next ▶", "controls_page" if controlling else "services_page", page + 1)
            )
        if not controlling and admin:
            nav.append(Control("Controls", "page", "controls"))
        card.actions(*nav[:5])
        card.text(self.footer_line(TIPS[name]))
        return Screen([card], page=name).fit()

    def service_detail(self, item, admin, control=False):
        label = clean(item.get("label") or item.get("key"), 80)
        dot = "🔒" if item.get("protected") else status_dot(item.get("health") or item.get("state"))
        parent = "controls" if control else "services"
        refresh_key = "control_detail" if control else "service_detail"
        card = self.card(
            label,
            subtitle=f"{dot} **{clean(item.get('state'))}**  ·  {clean(item.get('health'))}",
            crumb=f"{PAGES[parent].upper()} › DETAIL",
            kind="bad"
            if item.get("health") in {"unhealthy", "unreachable"}
            else "ok"
            if item.get("state") == "running"
            else "muted",
            action=Control("↻ Refresh", refresh_key, item["key"], discord.ButtonStyle.primary),
        )
        access_text = (
            "Protected (read-only)"
            if item.get("protected")
            else "Controllable"
            if item.get("manageable")
            else "Read-only"
        )
        detail = clean(
            item.get("health_detail") or item.get("status") or "No extra status returned", 900
        )
        card.text(
            f"**Container**  `{clean(item.get('container'), 200)}`\n"
            f"**Control access**  {access_text}\n"
            f"**Status detail**  {detail}"
        )

        if control:
            if admin and not item.get("protected"):
                card.divider()
                card.section(
                    "**Toggle Container Controls**\n-# Enable or disable administrator lifecycle actions",
                    Control(
                        "Disable controls" if item.get("manageable") else "Enable controls",
                        "control_toggle",
                        (item["key"], not item.get("manageable")),
                        discord.ButtonStyle.secondary
                        if item.get("manageable")
                        else discord.ButtonStyle.success,
                    ),
                )
        elif admin:
            action_row = []
            if item.get("manageable") and not item.get("protected"):
                actions = ["restart", "stop"] if item.get("state") == "running" else ["start"]
                for action in actions:
                    style = (
                        discord.ButtonStyle.danger
                        if action == "stop"
                        else discord.ButtonStyle.success
                        if action == "start"
                        else discord.ButtonStyle.primary
                    )
                    action_row.append(
                        Control(action.title(), "service_action", (item["key"], action), style)
                    )
            action_row.append(Control("Recent logs", "logs", item["key"]))
            if not item.get("protected"):
                action_row.append(
                    Control(
                        "Disable controls" if item.get("manageable") else "Enable controls",
                        "control_toggle",
                        (item["key"], not item.get("manageable")),
                    )
                )
            card.divider()
            card.actions(*action_row)

        card.divider()
        card.actions(
            Control(f"◀ {PAGES[parent]}", "page", parent),
            Control("Home", "page", "panel"),
        )
        card.text(self.footer_line("Container controls require administrator confirmation"))
        return Screen([card], page=parent).fit()

    # --- Updates & Rollback ---

    def updates(self, snapshot, host, admin):
        bot = snapshot.get("bot") or {}
        apps = snapshot.get("updates") or []
        card = self.card(
            "Updates",
            subtitle="Bot releases, host packages and Runtipi apps",
            crumb="UPDATES",
            kind="ok" if (bot.get("update_available") or apps) else "normal",
            action=Control("↻ Refresh", "page", "updates", discord.ButtonStyle.primary),
        )

        if bot.get("configured"):
            channel = "Beta" if bot.get("channel") == "beta" else "Stable"
            if bot.get("available") is False:
                bot_desc = f"🟡 **{self.cfg.bot_name}** · `{channel}`\n" + safe_error(
                    bot.get("detail", "GitHub release check failed")
                )
            elif bot.get("update_available"):
                ver = (
                    "Verified archive" if bot.get("asset_verified") else "Awaiting verified archive"
                )
                bot_desc = (
                    f"🟢 **{self.cfg.bot_name}** · `{channel}`\n"
                    f"`{clean(bot.get('current'))}` → **`{clean(bot.get('latest'))}`** · "
                    f"{size(bot.get('asset_size'))} · {ver}"
                )
                if not bot.get("update_supported") and bot.get("detail"):
                    bot_desc += f"\n-# ⚠ {safe_error(bot['detail'])}"
            else:
                bot_desc = (
                    f"⚪ **{self.cfg.bot_name}** · `{channel}`\n"
                    f"Running `{clean(bot.get('current'))}` · Up to date"
                )
            can_update_bot = (
                admin
                and bot.get("update_available")
                and bot.get("asset_verified")
                and bot.get("update_supported")
            )
            if can_update_bot:
                card.section(
                    bot_desc,
                    Control(
                        "Update · " + clean(bot.get("latest"), 35),
                        "bot_update",
                        style=discord.ButtonStyle.success,
                    ),
                )
            else:
                card.text(bot_desc)
        else:
            card.text(
                "**Bot releases**\nSet `HOMELAB_CONTROL_REPOSITORY` to `twentylines/dc-homelab-control`."
            )

        if host:
            card.divider()
            phase = clean(host.get("phase", "idle")).replace("_", " ").title()
            lines = [f"**Host OS** · {os_name(host)}"]
            if host.get("available"):
                pending = host.get("pending_count")
                sec = host.get("security_count")
                lines.append(
                    f"Pending: `{pending if pending is not None else 'Unknown'}`  ·  "
                    f"Security: `{sec if sec is not None else 'Not reported'}`  ·  Phase: `{phase}`"
                )
            else:
                lines.append(safe_error(host.get("detail", "Host update check unavailable")))
            info = host.get("container_os") or {}
            if info.get("id") and info.get("id") != "unknown":
                lines.append(
                    f"-# Control container: {clean(info.get('pretty_name') or info.get('name') or info.get('id'))}"
                )
            if host.get("reboot_required"):
                lines.append("-# A separately confirmed restart is required.")
            if host.get("deferred_packages"):
                lines.append(f"-# {len(host['deferred_packages'])} packages deferred by the host.")
            host_text = "\n".join(lines)
            host_btn = None
            if (
                admin
                and host.get("maintenance_available")
                and host.get("update_supported") is not False
            ):
                if host.get("phase") == "ready_for_reboot" and host.get("reboot_required"):
                    host_btn = Control(
                        "Restart host", "host_reboot", style=discord.ButtonStyle.danger
                    )
                elif (host.get("pending_count") or 0) > 0 and host.get("phase") not in {
                    "checking",
                    "applying",
                    "rebooting",
                    "ready_for_reboot",
                }:
                    host_btn = Control(
                        "Update host", "host_update", style=discord.ButtonStyle.primary
                    )
            if host_btn:
                card.section(host_text, host_btn)
            else:
                card.text(host_text)

        if snapshot.get("available"):
            card.divider()
            if apps:
                app_lines = [
                    f"• **{clean(a.get('label'), 60)}** · `{clean(a.get('current'))}` → `{clean(a.get('latest'))}`"
                    for a in apps[:8]
                ]
                if len(apps) > 8:
                    app_lines.append(f"-# +{len(apps) - 8} more eligible apps")
                app_text = f"**Runtipi Apps** ({len(apps)} available)\n" + "\n".join(app_lines)
                if admin:
                    card.section(app_text, Control("Update all", "apps_update"))
                else:
                    card.text(app_text)
            else:
                card.text("**Runtipi Apps**\n⚪ All eligible apps are current.")

        card.divider()
        if admin and apps:
            card.actions(
                Control(
                    "Update one app…",
                    "app_update",
                    options=[
                        (clean(a.get("label"), 100), str(a["id"]), clean(a.get("latest"), 100))
                        for a in apps[:25]
                    ],
                )
            )

        nav = [Control("Home", "page", "panel")]
        if (
            admin
            and bot.get("update_supported")
            and (bot.get("rollback_available") or bot.get("rollback_options"))
        ):
            nav.append(Control("Rollback options", "rollback"))
        if admin:
            nav.append(Control("Update settings", "page", "settings/updates"))
        card.actions(*nav)
        card.text(self.footer_line(TIPS["updates"]))
        return Screen([card], page="updates").fit()

    def rollback(self, release):
        options = release.get("rollback_options") or release.get("github_rollback_options") or []
        quick = [
            o
            for o in release.get("rollback_quick_options", options)
            if (o.get("quick_role") or o.get("approval")) in {"golden", "last_major"}
        ]
        card = self.card(
            "Rollback Options",
            subtitle=f"Current version `{clean(release.get('current'))}`",
            crumb="UPDATES › ROLLBACK",
            kind="warn",
            action=Control("↻ Refresh", "rollback", None, discord.ButtonStyle.primary),
        )
        card.text(
            "> Only the owner-approved golden version is recommended. Every other version is not "
            "recommended and may be broken or obsolete. Much older versions may be incompatible "
            "with your current configuration and data."
        )
        card.divider()
        seen = set()
        for item in quick:
            version = str(item.get("version", ""))
            if version in seen or len(seen) >= 2:
                continue
            seen.add(version)
            is_golden = (item.get("quick_role") or item.get("approval")) == "golden"
            role = (
                "🟢 Owner-approved golden version"
                if is_golden
                else "🟡 Last major release · not recommended"
            )
            card.section(
                f"**v{clean(version)}**\n-# {role} · {size(item.get('asset_size'))}",
                Control(
                    "Rollback to v" + clean(version, 45),
                    "rollback_version",
                    version,
                    discord.ButtonStyle.primary if is_golden else discord.ButtonStyle.secondary,
                ),
            )
        if release.get("rollback_available") and release.get("rollback_source") == "local":
            version = clean(release.get("rollback_version") or "unlabelled version")
            card.section(
                f"**Retained legacy images** (`{version}`)\n-# Stored locally · not recommended",
                Control("Rollback to retained legacy", "rollback_retained"),
            )
        if options:
            card.divider()
            card.actions(
                Control(
                    "Choose a legacy version · not recommended",
                    "rollback_version",
                    options=[
                        (
                            "v" + clean(o.get("version"), 60),
                            str(o["version"]),
                            size(o.get("asset_size")),
                        )
                        for o in options[:25]
                    ],
                )
            )
        elif release.get("github_rollback_detail"):
            card.text("**GitHub history**\n" + safe_error(release["github_rollback_detail"]))

        card.divider()
        card.actions(
            Control("◀ Updates", "page", "updates"),
            Control("Home", "page", "panel"),
        )
        card.text(self.footer_line(TIPS["rollback"]))
        return Screen([card], page="rollback").fit()

    # --- Task Manager ---

    def tasks(self, snapshot, page=0, live=False):
        if not snapshot.get("available"):
            return self.error(snapshot.get("detail", "Docker resource sample unavailable"))
        rows = snapshot.get("containers") or []
        total_pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(max(0, page), total_pages - 1)
        batch = rows[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
        docker, host = snapshot.get("docker") or {}, snapshot.get("host_memory") or {}
        mem_pct = 100 * host.get("used", 0) / host["total"] if host.get("total") else None

        sub = f"{docker.get('sampled', len(rows))}/{docker.get('running', len(rows))} sampled  ·  Page {page + 1}/{total_pages}"
        if live:
            sub += "  ·  🔴 **LIVE (1m)**"

        card = self.card(
            "Task Manager",
            subtitle=sub,
            crumb="TASKS",
            kind="live" if live else "normal",
            action=Control(
                "■ Stop live" if live else "● Live 1m",
                "tasks_stop" if live else "tasks_live",
                style=discord.ButtonStyle.danger if live else discord.ButtonStyle.primary,
            ),
        )
        summary_lines = [
            f"{A_MUTED}{'Host RAM':<10}{A_RST}{ansi_bar(mem_pct)}  {A_MUTED}{size(host.get('used'))} / {size(host.get('total'))}{A_RST}",
            f"{A_MUTED}{'Docker':<10}{A_RST}{A_BBLUE}CPU {pct(docker.get('cpu_percent'))}{A_RST}  {A_MUTED}Working set {size(docker.get('memory_used'))}{A_RST}",
        ]
        card.text(ansi_block(summary_lines))
        card.divider()

        if not batch:
            card.text("No running container samples returned.")
        else:
            for row in batch:
                label = clean(row.get("label") or row.get("name"), 70)
                card.section(
                    f"**{label}**\n-# CPU `{pct(row.get('cpu_percent'))}`  ·  RAM `{size(row.get('memory_used'))}`  ·  PIDs `{row.get('pids', '—')}`",
                    Control("Details", "task_detail", row["id"]),
                )

        card.divider()
        if len(rows) > PAGE_SIZE:
            window_start = max(0, min(page * PAGE_SIZE, len(rows) - 25))
            window = rows[window_start : window_start + 25]
            card.actions(
                Control(
                    "Inspect another container…",
                    "task_detail",
                    options=[
                        (
                            clean(r.get("label") or r.get("name"), 100),
                            str(r["id"]),
                            f"CPU {pct(r.get('cpu_percent'))} · RAM {size(r.get('memory_used'))}",
                        )
                        for r in window
                    ],
                )
            )

        nav = [Control("Home", "page", "panel"), Control("↻ Refresh", "tasks_page", page)]
        if page > 0:
            nav.append(Control("◀ Prev", "tasks_page", page - 1))
        if (page + 1) * PAGE_SIZE < len(rows):
            nav.append(Control("Next ▶", "tasks_page", page + 1))
        card.actions(*nav[:5])
        card.text(self.footer_line(TIPS["tasks"]))
        return Screen([card], page="tasks").fit()

    def task_detail(self, task):
        label = clean(task.get("label") or task.get("name"), 80)
        card = self.card(
            label,
            subtitle="Read-only container resource counters",
            crumb="TASKS › DETAIL",
            kind="normal",
            action=Control("↻ Refresh", "task_detail", task["id"], discord.ButtonStyle.primary),
        )
        mem_used = finite(task.get("memory_used"))
        mem_limit = finite(task.get("memory_limit"))
        mem_pct = (
            (100.0 * mem_used / mem_limit)
            if (mem_used is not None and mem_limit and mem_limit > 0)
            else None
        )
        card.text(
            ansi_block(
                [
                    f"{A_MUTED}{'CPU':<10}{A_RST}{A_BBLUE}{pct(task.get('cpu_percent'))}{A_RST}",
                    f"{A_MUTED}{'Memory':<10}{A_RST}{ansi_bar(mem_pct)}  {A_MUTED}{size(mem_used)} / {size(mem_limit)}{A_RST}",
                    f"{A_MUTED}{'PIDs':<10}{A_RST}{A_BOLD}{task.get('pids', 'Not reported')}{A_RST}",
                    f"{A_MUTED}{'Network':<10}{A_RST}{A_GREEN}↓ {size(task.get('network_rx'))}{A_RST}  {A_CYAN}↑ {size(task.get('network_tx'))}{A_RST}",
                ]
            )
        )
        card.divider()
        card.actions(
            Control("◀ Task Manager", "page", "tasks"),
            Control("Home", "page", "panel"),
        )
        card.text(self.footer_line("Resource counters are read-only"))
        return Screen([card], page="tasks").fit()

    # --- Minecraft ---

    def minecraft(self, servers, selected=None, admin=False, page=0):
        if selected:
            r = selected.get("resources") or {}
            state = (
                "Status unknown"
                if selected.get("state") == "unknown"
                else "Online"
                if selected.get("running")
                else "Offline"
            )
            dot = (
                "🟡"
                if selected.get("state") == "unknown"
                else "🟢"
                if selected.get("running")
                else "🔴"
            )
            card = self.card(
                clean(selected.get("name"), 80),
                subtitle=f"{dot} **{state}**  ·  `{clean(selected.get('panel'))}`",
                crumb="MINECRAFT › SERVER",
                kind="ok" if selected.get("running") else "muted",
                action=Control(
                    "↻ Refresh", "mc_detail", selected["id"], discord.ButtonStyle.primary
                ),
            )
            mem_used = finite(r.get("memory_used"))
            mem_limit = finite(r.get("memory_limit"))
            mem_pct = (
                (100.0 * mem_used / mem_limit)
                if (mem_used is not None and mem_limit and mem_limit > 0)
                else None
            )
            card.text(
                ansi_block(
                    [
                        f"{A_MUTED}{'CPU':<10}{A_RST}{A_BBLUE}{pct(r.get('cpu_percent'))}{A_RST}",
                        f"{A_MUTED}{'Memory':<10}{A_RST}{ansi_bar(mem_pct)}  {A_MUTED}{size(mem_used)}{(' / ' + size(mem_limit)) if mem_limit else ''}{A_RST}",
                        f"{A_MUTED}{'PIDs':<10}{A_RST}{A_BOLD}{r.get('pids', 'Not reported')}{A_RST}  {A_MUTED}Disk {size(r.get('disk_used'))}{A_RST}",
                        f"{A_MUTED}{'Network':<10}{A_RST}{A_GREEN}↓ {size(r.get('network_rx'))}{A_RST}  {A_CYAN}↑ {size(r.get('network_tx'))}{A_RST}",
                    ]
                )
            )
            if selected.get("resource_error"):
                card.text(f"-# ⚠ {safe_error(selected['resource_error'])}")
            if admin and selected.get("manageable") and not selected.get("protected"):
                card.divider()
                actions = (
                    ["restart", "stop", "backup"]
                    if selected.get("running")
                    else ["start", "backup"]
                )
                btns = [
                    Control(
                        action.title(),
                        "mc_action",
                        (selected["id"], action),
                        discord.ButtonStyle.danger
                        if action == "stop"
                        else discord.ButtonStyle.success
                        if action == "start"
                        else discord.ButtonStyle.secondary,
                    )
                    for action in actions
                ]
                btns.append(Control("Console", "mc_console", selected["id"]))
                card.actions(*btns)
            card.divider()
            card.actions(
                Control("◀ Minecraft", "page", "minecraft"),
                Control("Home", "page", "panel"),
            )
            card.text(self.footer_line("Power actions require administrator confirmation"))
            return Screen([card], page="minecraft").fit()

        total_pages = max(1, (len(servers) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(max(0, page), total_pages - 1)
        batch = servers[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
        online = sum(1 for s in servers if s.get("running"))
        card = self.card(
            "Minecraft",
            subtitle=f"{online}/{len(servers)} online  ·  Page {page + 1}/{total_pages}"
            if servers
            else "No Minecraft servers detected",
            crumb="MINECRAFT",
            kind="ok" if online else "normal",
            action=Control("↻ Refresh", "mc_page", page, discord.ButtonStyle.primary),
        )
        if not batch:
            card.text(
                "No Minecraft servers detected. Configure your panel or start a Minecraft container, then refresh."
            )
        else:
            for row in batch:
                r = row.get("resources") or {}
                dot = (
                    "🟡" if row.get("state") == "unknown" else "🟢" if row.get("running") else "🔴"
                )
                state = (
                    "Unknown"
                    if row.get("state") == "unknown"
                    else "Online"
                    if row.get("running")
                    else "Offline"
                )
                ram = size(r.get("memory_used")) + (
                    f" / {size(r['memory_limit'])}" if r.get("memory_limit") else ""
                )
                line = (
                    f"{dot} **{clean(row.get('name'), 70)}** · `{clean(row.get('panel'))}`\n"
                    f"-# {state} · CPU {pct(r.get('cpu_percent'))} · RAM {ram}"
                )
                card.section(line, Control("Manage", "mc_detail", row["id"]))

        card.divider()
        if len(servers) > PAGE_SIZE:
            window_start = max(0, min(page * PAGE_SIZE, len(servers) - 25))
            window = servers[window_start : window_start + 25]
            card.actions(
                Control(
                    "Jump to server…",
                    "mc_detail",
                    options=[
                        (clean(r.get("name"), 100), str(r["id"]), clean(r.get("panel"), 100))
                        for r in window
                    ],
                )
            )
        nav = [Control("Home", "page", "panel")]
        if page > 0:
            nav.append(Control("◀ Prev", "mc_page", page - 1))
        if (page + 1) * PAGE_SIZE < len(servers):
            nav.append(Control("Next ▶", "mc_page", page + 1))
        card.actions(*nav)
        card.text(self.footer_line(TIPS["minecraft"]))
        return Screen([card], page="minecraft").fit()

    # --- Media & Network ---

    def provider(self, row):
        state = "Online" if row.get("online") else "Unreachable"
        dot = "🟢" if row.get("online") else "🔴"
        process_only = row.get("health_source") in {"docker", "process"} and not row.get(
            "probe_type"
        )
        if process_only or row.get("probe_type") in {"process", "container"}:
            state = "Container running"
        latency = finite(row.get("latency_ms")) if not process_only else None
        timing = (
            f" · {clean(row.get('probe_type') or 'probe')} `{latency:.0f} ms`"
            if latency is not None
            else ""
        )
        return f"{dot} **{clean(row.get('label') or row.get('id'))}** · {state}{timing}"

    def media(self, rows, jelly, plex, host, usage, summary):
        online = sum(bool(r.get("online")) for r in rows)
        incomplete = bool(summary and summary.get("assessed") and not summary.get("complete"))
        card = self.card(
            "Media Stack",
            subtitle=f"{online}/{len(rows)} providers online"
            + ("  ·  🟡 Incomplete" if incomplete else "")
            if rows
            else "No media services detected",
            crumb="MEDIA",
            kind="warn" if incomplete or (rows and online < len(rows)) else "normal",
            host=host or {},
            action=Control("↻ Refresh", "page", "media", discord.ButtonStyle.primary),
        )
        top_lines = []
        if summary and summary.get("assessed"):
            top_lines.append(
                "**Stack**  🟢 Complete"
                if summary.get("complete")
                else "**Stack**  🟡 Incomplete · Missing: "
                + ", ".join(map(clean, summary.get("missing", [])))
            )
        if usage and usage.get("available"):
            top_lines.append(
                f"**Resources**  CPU `{pct(usage.get('cpu_percent'))}`  ·  RAM `{size(usage.get('memory_used'))}`"
            )
        if rows:
            top_lines.append("\n".join(self.provider(r) for r in rows))
        else:
            top_lines.append("No media services detected.")
        card.text("\n\n".join(top_lines))

        playback_blocks = []
        for name, playback in (("Jellyfin", jelly), ("Plex", plex)):
            if not playback or not playback.get("enabled"):
                continue
            p_lines = [f"### {name}"]
            sessions = playback.get("sessions") or []
            if sessions:
                p_lines.append(
                    "\n".join(
                        f"▶ **{clean(s.get('title'))}** — {clean(s.get('user'))} · {clean(s.get('device'))} · `{clean(s.get('play_method') or s.get('state'))}`"
                        for s in sessions[:6]
                    )
                )
            else:
                p_lines.append("-# No active playback sessions")
            added, seen = [], set()
            for item in playback.get("recently_added") or []:
                title = clean(item.get("title"))
                if item.get("season") is not None:
                    title += f" · S{int(item['season']):02d}"
                elif item.get("type") == "Movie" and item.get("year"):
                    title += " · " + str(item["year"])
                if title not in seen:
                    added.append(title)
                    seen.add(title)
            if added:
                p_lines.append("**Recently added**\n" + "\n".join(f"• {a}" for a in added[:6]))
            library = playback.get("library") or {}
            if library:
                p_lines.append(
                    "**Library**  " + "  ·  ".join(f"{clean(k)} `{v}`" for k, v in library.items())
                )
            if playback.get("detail"):
                p_lines.append(f"-# {safe_error(playback['detail'])}")
            if playback.get("alerts"):
                p_lines.append(
                    "**Alerts**  "
                    + " · ".join(clean(a.get("name")) for a in playback["alerts"][:4])
                )
            playback_blocks.append("\n".join(p_lines))

        if playback_blocks:
            card.divider()
            card.text("\n\n".join(playback_blocks))

        card.divider()
        card.actions(
            Control("Home", "page", "panel"),
            Control("Services", "page", "services"),
            Control("Storage", "page", "storage"),
        )
        card.text(self.footer_line(TIPS["media"]))
        return Screen([card], page="media").fit()

    def network(self, providers, summary, host, connectivity):
        online = sum(bool(p.get("online")) for p in providers)
        incomplete = bool(summary and summary.get("assessed") and not summary.get("complete"))
        card = self.card(
            "Network & DNS",
            subtitle=f"{online}/{len(providers)} providers online"
            if providers
            else "No network providers detected",
            crumb="NETWORK",
            kind="warn" if incomplete or (providers and online < len(providers)) else "normal",
            host=host,
            action=Control("↻ Refresh", "page", "network", discord.ButtonStyle.primary),
        )
        probe_lines = []
        for name in ("gateway", "dns"):
            probe = (connectivity or {}).get(name) or {}
            if not probe:
                continue
            label = "Internal gateway" if name == "gateway" else "DNS"
            if probe.get("configured") is False:
                probe_lines.append(f"⚪ **{label}** · Not configured")
            elif probe.get("reachable"):
                lat = (
                    f" · `{probe['latency_ms']} ms`" if probe.get("latency_ms") is not None else ""
                )
                probe_lines.append(f"🟢 **{label}** · Reachable{lat}")
            else:
                probe_lines.append(f"🔴 **{label}** · Unreachable")
        if incomplete:
            probe_lines.append(
                "🟡 **Incomplete** · Missing: " + ", ".join(map(clean, summary.get("missing", [])))
            )
        if probe_lines:
            card.text("\n".join(probe_lines))
            card.divider()
        if providers:
            card.text("\n".join(self.provider(p) for p in providers))
        else:
            card.text("No network providers detected.")
        card.divider()
        card.actions(
            Control("Home", "page", "panel"),
            Control("Ping", "page", "ping"),
            Control("Services", "page", "services"),
        )
        card.text(self.footer_line(TIPS["network"]))
        return Screen([card], page="network").fit()

    # --- Wake-on-LAN App Screen ---

    def wake_panel(self, favorites):
        items = list(favorites.items())
        card = self.card(
            "Wake-on-LAN",
            subtitle=f"{len(items)} saved favourite{'s' if len(items) != 1 else ''}",
            crumb="WAKE-ON-LAN",
            kind="normal",
            action=Control("Custom wake", "wake_custom", None, discord.ButtonStyle.primary),
        )
        if not items:
            card.text(
                "No saved devices yet. Click **Custom wake** to send a Wake-on-LAN packet by MAC address, "
                "or run `/wake` with a label to save a favourite."
            )
        else:
            for label, entry in items[:PAGE_SIZE]:
                mac = clean(entry.get("mac", ""))
                bcast = clean(entry.get("broadcast", "255.255.255.255"))
                card.section(
                    f"**{clean(label, 70)}**\n-# MAC `{mac}`  ·  Broadcast `{bcast}`",
                    Control("Wake", "wake_send", label, discord.ButtonStyle.success),
                )
            if len(items) > PAGE_SIZE:
                card.divider()
                card.actions(
                    Control(
                        "Wake another saved device…",
                        "wake_send",
                        options=[
                            (clean(label, 100), label[:100], clean(entry.get("mac"), 100))
                            for label, entry in items[:25]
                        ],
                    )
                )
        card.divider()
        card.actions(
            Control("Home", "page", "panel"),
            Control("Network", "page", "network"),
        )
        card.text(self.footer_line(TIPS["wake"]))
        return Screen([card], page="wake").fit()

    # --- Settings Hub & Sub-screens ---

    def settings(self, page, state, level, owner_id=""):
        category = page.partition("/")[2]
        if not category:
            card = self.card(
                "Settings",
                subtitle=f"Channel: `{state['releaseChannel']}`  ·  Auto-updates: `{state['autoUpdateMode']}`",
                crumb="SETTINGS",
                kind="normal",
                action=Control("↻ Refresh", "page", "settings", discord.ButtonStyle.primary),
            )
            card.section(
                "**Access Control**\n-# Superusers, administrators and read-only guests",
                Control("Manage", "page", "settings/access"),
            )
            card.section(
                f"**Updates & Release Channel**\n-# {state['releaseChannel'].title()} channel · Schedule: {state['autoUpdateMode']}",
                Control("Configure", "page", "settings/updates"),
            )
            card.section(
                f"**Container Controls**\n-# Policy: {state.get('serviceControlMode', 'opt-out')} · Inline enable/disable toggles",
                Control("Open", "page", "controls"),
            )
            card.section(
                "**Recovery & Maintenance**\n-# Restart controller, restore backup or repair installation",
                Control("Open", "page", "settings/recovery"),
            )
            card.divider()
            card.actions(
                Control("Home", "page", "panel"),
                Control("Audit Log", "page", "audit"),
                Control("Help", "page", "help"),
            )
            card.text(self.footer_line(TIPS["settings"]))
            return Screen([card], page="settings").fit()

        if category == "access":
            card = self.card(
                "Access Control",
                subtitle="Who can inspect and control this homelab",
                crumb="SETTINGS › ACCESS",
                kind="normal",
                action=Control("↻ Refresh", "page", "settings/access", discord.ButtonStyle.primary),
            )
            blocks = []
            for kind, label in (
                ("superuserIds", "Superusers"),
                ("adminUserIds", "Administrators"),
                ("guestUserIds", "Read-only guests"),
            ):
                ids = state[kind]
                formatted = ", ".join(f"<@{i}> (`{i}`)" for i in ids) if ids else "None configured"
                blocks.append(f"**{label}**\n{formatted}")
            card.text("\n\n".join(blocks))
            if level == "superuser":
                card.divider()
                card.actions(
                    Control(
                        "+ Administrator",
                        "identity_add",
                        "adminUserIds",
                        discord.ButtonStyle.primary,
                    ),
                    Control("+ Guest", "identity_add", "guestUserIds"),
                    Control("+ Superuser", "identity_add", "superuserIds"),
                )
                options = [
                    (
                        f"{kind.removesuffix('UserIds')} · {i}",
                        kind + ":" + i,
                        "Remove this access grant",
                    )
                    for kind in ("superuserIds", "adminUserIds", "guestUserIds")
                    for i in state[kind]
                    if i != owner_id
                ]
                if options:
                    card.actions(
                        Control("Remove an access grant…", "identity_remove", options=options[:25])
                    )
            card.divider()
            card.actions(
                Control("◀ Settings", "page", "settings"),
                Control("Home", "page", "panel"),
            )
            card.text(self.footer_line(TIPS["settings"]))
            return Screen([card], page="settings/access").fit()

        if category == "updates":
            hour = state["autoUpdateHour"]
            channel = state["releaseChannel"]
            tz = self.cfg.get("TIME_ZONE", "UTC")
            card = self.card(
                "Update Settings",
                subtitle=f"**{channel.title()} channel**  ·  Checks at `{hour:02d}:00 {tz}`",
                crumb="SETTINGS › UPDATES",
                kind="warn" if channel == "beta" else "normal",
                action=Control(
                    "↻ Refresh", "page", "settings/updates", discord.ButtonStyle.primary
                ),
            )
            lines = [
                f"**Current schedule**  `{state['autoUpdateMode']}`",
                "**Modes**\n"
                "• **Off** — install manually after confirmation\n"
                "• **Daily hotfixes** — letter hotfixes for your current release\n"
                "• **Daily checks** — stable releases and hotfixes daily\n"
                "• **Weekly checks** — stable releases Sundays, hotfixes daily",
            ]
            if channel == "beta":
                lines.append(
                    "> **Beta live-patch route**\n"
                    "> Beta receives stable and beta releases with required daily automatic updates. "
                    "Choose Stable below to return to manual schedules."
                )
            card.text("\n\n".join(lines))
            card.divider()
            card.actions(
                Control(
                    "Release channel",
                    "channel",
                    options=[
                        ("Stable channel", "stable", "Stable releases and letter hotfixes"),
                        (
                            "Beta channel",
                            "beta",
                            "Stable and beta releases; daily automatic updates",
                        ),
                    ],
                )
            )
            if channel != "beta":
                card.actions(
                    Control(
                        "Automatic update schedule",
                        "auto_mode",
                        options=[
                            ("Off · manual updates", "off", "Install only after confirmation"),
                            (
                                "Daily hotfixes",
                                "hotfix",
                                "Check and install current-line letter hotfixes daily",
                            ),
                            (
                                "Daily checks",
                                "daily",
                                "Check and install stable releases and hotfixes daily",
                            ),
                            ("Weekly checks", "weekly", "Stable releases Sundays, hotfixes daily"),
                        ],
                    )
                )
            card.divider()
            card.actions(
                Control("◀ Settings", "page", "settings"),
                Control("Updates", "page", "updates"),
                Control("Home", "page", "panel"),
            )
            card.text(self.footer_line(TIPS["settings"]))
            return Screen([card], page="settings/updates").fit()

        if category == "recovery":
            card = self.card(
                "Recovery & Maintenance",
                subtitle="Every action requires explicit confirmation before changing anything",
                crumb="SETTINGS › RECOVERY",
                kind="warn",
                action=Control(
                    "↻ Refresh", "page", "settings/recovery", discord.ButtonStyle.primary
                ),
            )
            rows = [
                (
                    "restart",
                    "Restart Controller",
                    "Restart bot and agent containers cleanly",
                    "Restart",
                    discord.ButtonStyle.secondary,
                ),
                (
                    "restore",
                    "Restore Settings Backup",
                    "Revert settings to the latest server backup",
                    "Restore",
                    discord.ButtonStyle.secondary,
                ),
                (
                    "fix-preserve",
                    "Repair (Keep Settings)",
                    "Rebuild controller containers while keeping data",
                    "Repair",
                    discord.ButtonStyle.secondary,
                ),
                (
                    "reset",
                    "Reset Settings",
                    "Reset runtime configuration after backing up",
                    "Reset",
                    discord.ButtonStyle.secondary,
                ),
            ]
            for action, title, desc, btn_label, style in rows:
                card.section(
                    f"**{title}**\n-# {desc}",
                    Control(btn_label, "maintenance", action, style),
                )
            if level == "superuser":
                card.section(
                    "**Fresh Reinstall**\n-# Wipe configuration and reinstall from scratch",
                    Control("Reinstall", "maintenance", "fix-fresh", discord.ButtonStyle.danger),
                )
            card.divider()
            card.actions(
                Control("◀ Settings", "page", "settings"),
                Control("Home", "page", "panel"),
            )
            card.text(self.footer_line("Settings backups stay on the server"))
            return Screen([card], page="settings/recovery").fit()

        raise ValueError("That settings page is not available")

    # --- Utility Screens (Help, Ping, Audit, Logs) ---

    def help_screen(self):
        card = self.card(
            "Command Guide",
            subtitle="Use /panel to launch the app, or jump directly with slash commands",
            crumb="HELP",
            kind="normal",
        )
        card.text(
            "**Inspect**\n"
            "`/panel` Home · `/status` Host · `/services` Containers\n"
            "`/tasks` CPU & RAM · `/storage` Drives · `/media` Playback\n"
            "`/minecraft` Servers · `/network` Connectivity\n\n"
            "**Maintain**\n"
            "`/updates` Releases, host updates & rollback\n"
            "`/controls` Inline container control toggles\n"
            "`/settings` Access, automatic updates & recovery\n\n"
            "**Tools**\n"
            "`/wake` Wake-on-LAN · `/health` Summary · `/report` Full report\n"
            "`/audit` Recent actions · `/ping` Latency"
        )
        card.divider()
        card.actions(
            Control("Home", "page", "panel", discord.ButtonStyle.primary),
            Control("Status", "page", "status"),
            Control("Services", "page", "services"),
            Control("Updates", "page", "updates"),
        )
        card.text(self.footer_line(TIPS["help"]))
        return Screen([card], page="help").fit()

    def ping_screen(self, gateway_ms, controller_ms, timing=None):
        card = self.card(
            "Response Time",
            subtitle="Live Discord gateway and controller round-trip timing",
            crumb="PING",
            kind="ok",
            action=Control("↻ Measure again", "page", "ping", discord.ButtonStyle.primary),
        )
        lines = [
            f"{A_MUTED}{'Discord':<14}{A_RST}{A_BOLD}{gateway_ms}{A_RST}",
            f"{A_MUTED}{'Controller':<14}{A_RST}{A_BGREEN}{controller_ms:.0f} ms{A_RST}",
        ]
        if timing:
            gw = (timing.get("gateway") or {}).get("latency_ms", "Not reported")
            lines.append(f"{A_MUTED}{'Gateway':<14}{A_RST}{A_BBLUE}{gw} ms{A_RST}")
        card.text(ansi_block(lines))
        card.divider()
        card.actions(
            Control("Home", "page", "panel"),
            Control("Network", "page", "network"),
            Control("Status", "page", "status"),
        )
        card.text(self.footer_line(TIPS["ping"]))
        return Screen([card], page="ping").fit()

    def audit_screen(self, events):
        card = self.card(
            "Audit Log",
            subtitle=f"Showing latest {min(15, len(events))} of {len(events)} recorded actions",
            crumb="AUDIT",
            kind="normal",
            action=Control("↻ Refresh", "page", "audit", discord.ButtonStyle.primary),
        )
        if events:
            text = "\n".join(
                f"• **{clean(e.get('actor_name'))}** · `{clean(e.get('action'))}` {clean(e.get('service'))} · {clean(e.get('result'))}"
                for e in events[-15:][::-1]
            )
            card.text(text)
        else:
            card.text("No controller actions recorded yet.")
        card.divider()
        card.actions(
            Control("Home", "page", "panel"),
            Control("Services", "page", "services"),
            Control("Updates", "page", "updates"),
        )
        card.text(self.footer_line(TIPS["audit"]))
        return Screen([card], page="audit").fit()

    def logs_screen(self, key, logs):
        card = self.card(
            f"Recent Logs · {clean(key, 50)}",
            subtitle="Tail of the last 35 lines (sensitive values redacted)",
            crumb="SERVICES › LOGS",
            kind="muted",
            action=Control("↻ Refresh logs", "logs", key, discord.ButtonStyle.primary),
        )
        content = safe_error("\n".join(logs))[:3200] or "No recent log output returned."
        card.text(f"```text\n{content}\n```")
        card.divider()
        card.actions(
            Control("◀ Container", "service_detail", key),
            Control("Services", "page", "services"),
            Control("Home", "page", "panel"),
        )
        card.text(self.footer_line("Logs are read-only and redacted"))
        return Screen([card], page="services").fit()

    # --- External Channel Webhook Weekly Summary (Classic Embed for webhook compatibility) ---

    def host_fields(self, embed, data, compact=False):
        mem = data.get("memory") or {}
        mem_pct = 100 * mem.get("used", 0) / mem["total"] if mem.get("total") else None
        system = f"**CPU** `{bar(data.get('cpu_percent'))}`\n**Memory** `{bar(mem_pct)}`\n{size(mem.get('used'))} / {size(mem.get('total'))}"
        temp = finite(data.get("temperature_c"))
        if temp is not None:
            system += f"\n**Temperature** `{temp:.0f}°C`"
        field(embed, "System", system, True)
        containers = data.get("containers") or {}
        field(
            embed,
            "Runtime",
            f"**Uptime** `{duration(data.get('uptime_seconds'))}`\n**Containers** `{containers.get('running', '?')}/{containers.get('total', '?')}` running",
            True,
        )
        disks = [
            f"**{clean(d.get('label'))}**\n`{bar(d.get('percent'))}`\n{size(d.get('used'))} / {size(d.get('total'))}"
            for d in data.get("storage", [])
        ]
        field(embed, "Storage", "\n\n".join(disks), compact)
        if not compact:
            field(embed, "Host OS", os_name(data), True)
            info = data.get("container_os") or {}
            if info.get("id") and info.get("id") != "unknown":
                field(
                    embed,
                    "Control container",
                    clean(info.get("pretty_name") or info.get("name") or info.get("id")),
                    True,
                )
        return embed

    def weekly(self, data, services, media, host, updates, summary):
        issues = self.assessment(data, services, media, summary)
        name = self.server_label(data)
        e = self.embed(
            name + " Weekly Health",
            "🟡 **Attention needed**\n" + "\n".join(f"• {i}" for i in issues[:3])
            if issues
            else "🟢 **All monitored systems healthy**",
            kind="warn" if issues else "ok",
            tip="Weekly health summary · Sundays at 20:00 " + self.cfg.get("TIME_ZONE", "UTC"),
        )
        self.host_fields(e, data, True)
        field(
            e,
            "Drive health",
            "\n".join(
                f"{'🔴' if d.get('critical') else '🟡' if d.get('warning') else '🟢'} **{clean(d.get('model'))}** · {clean(d.get('state'))}"
                + (f" · `{d['temperature_c']}°C`" if d.get("temperature_c") is not None else "")
                for d in data.get("drives", [])
            ),
        )
        field(e, "Updates", self.software(updates, host))
        return e
