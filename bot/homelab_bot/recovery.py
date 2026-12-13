from __future__ import annotations

import asyncio
import logging
import re
import time

import aiohttp

from .api import safe_error
from .state import read_json, write_json
from .ui import COLORS, Card, Control, Screen, field

log = logging.getLogger(__name__)
FILES = {
    "release": "bot-release-interaction.json",
    "maintenance": "bot-maintenance-interaction.json",
    "host": "host-reboot-interaction.json",
}
TERMINAL = {
    "release": {"complete", "rolled_back", "failed"},
    "maintenance": {"complete", "failed"},
    "host": {"online", "failed"},
}
COMPONENTS_V2_FLAG = 1 << 15


class Recovery:
    def __init__(self, controller):
        self.controller = controller
        self.running = set()

    def path(self, kind):
        return self.controller.cfg.data_dir / FILES[kind]

    def stage(self, kind, interaction, action, target=None, job_id=""):
        timestamp = int(time.time() * 1000)
        state = {
            "schema": 1,
            "application_id": str(interaction.application_id),
            "interaction_token": interaction.token,
            "action": action,
            "target": target,
            "job_id": job_id,
            "created_at": timestamp,
            "expires_at": timestamp + 14 * 60 * 1000,
        }
        write_json(self.path(kind), state)
        return state

    def accepted(self, kind, accepted):
        state = read_json(self.path(kind))
        state["job_id"] = str(accepted.get("job_id") or state.get("job_id") or "")
        state["target"] = (
            accepted.get("version")
            or accepted.get("requested_version")
            or accepted.get("latest")
            or state.get("target")
        )
        write_json(self.path(kind), state)

    def clear(self, kind):
        self.path(kind).unlink(missing_ok=True)

    def _summary(self, kind, action, status):
        phase = str(status.get("phase") or "queued").lower()
        complete = phase in TERMINAL[kind] - {"failed"}
        failed = phase == "failed"
        title = (
            "Host restart"
            if kind == "host"
            else "Bot rollback"
            if action == "rollback"
            else "Bot update"
            if kind == "release"
            else "Bot maintenance"
        )
        if complete:
            text = "🟢 **Complete**\n" + (
                "The host returned after restart."
                if kind == "host"
                else "Both control services passed the host bridge's health checks."
            )
        elif failed:
            text = "🔴 **Action needs attention**\n" + str(
                status.get("detail") or "Open Updates for the current job status."
            )
        elif phase in {"restarting", "verifying_runtime", "rebooting"}:
            text = "◓ **Restarting**\nThis may take a few minutes. This card will update automatically after the replacement services return."
        else:
            text = "◓ **" + phase.replace("_", " ").title() + "**\nWaiting for the host bridge."
        version = status.get("current") or status.get("requested_version")
        if version:
            text += "\nVersion · **`" + str(version)[:40] + "`**"
        return title, text, complete, failed

    def panel(self, kind, action, status):
        title, text, complete, failed = self._summary(kind, action, status)
        ui = self.controller.ui
        card = Card(
            accent=COLORS["bad"] if failed else COLORS["ok"] if complete else COLORS["live"]
        )
        card.text(ui.header_text(title, crumb="MAINTENANCE"))
        card.divider()
        card.text(text)
        events = status.get("events") or []
        if events:
            card.divider()
            lines = [
                f"• {safe_error(e.get('message') or e.get('detail') or str(e))}"
                if isinstance(e, dict)
                else f"• {safe_error(e)}"
                for e in events[-4:]
            ]
            card.text("**Recent activity**\n" + "\n".join(lines))
        if complete or failed:
            card.divider()
            card.actions(
                Control("◀ Updates", "page", "updates", custom_id="nav:updates"),
                Control("Home", "page", "panel", custom_id="nav:panel"),
            )
        card.text(ui.footer_line("Open Updates for the current job status"))
        return Screen([card], page="updates").fit()

    def fallback_embed(self, kind, action, status):
        title, text, complete, failed = self._summary(kind, action, status)
        embed = self.controller.ui.embed(
            title,
            text,
            kind="bad" if failed else "ok" if complete else "warn",
            tip="Open Updates for the current job status",
        )
        events = status.get("events") or []
        if events:
            field(
                embed,
                "Recent activity",
                "\n".join(
                    safe_error(e.get("message") or e.get("detail") or str(e))
                    if isinstance(e, dict)
                    else safe_error(e)
                    for e in events[-4:]
                ),
            )
        return embed

    async def edit(self, state, screen: Screen):
        if time.time() * 1000 >= state.get("expires_at", 0):
            return False
        url = f"https://discord.com/api/v10/webhooks/{state['application_id']}/{state['interaction_token']}/messages/@original"
        try:
            async with self.controller.session.patch(
                url,
                json={
                    "flags": COMPONENTS_V2_FLAG,
                    "content": None,
                    "embeds": [],
                    "components": screen.to_wire_components(prefix="nav"),
                    "allowed_mentions": {"parse": []},
                },
                timeout=aiohttp.ClientTimeout(total=15),
                allow_redirects=False,
            ) as response:
                return response.status == 200
        except (TimeoutError, aiohttp.ClientError):
            return False

    async def resume_all(self):
        await asyncio.gather(*(self.resume(kind) for kind in FILES))

    async def resume(self, kind):
        if kind in self.running:
            return
        path = self.path(kind)
        if not path.exists():
            return
        try:
            state = read_json(path)
            if (
                not isinstance(state, dict)
                or not re.fullmatch(r"\d{15,25}", str(state.get("application_id", "")))
                or not re.fullmatch(
                    r"[A-Za-z0-9._-]{40,400}", str(state.get("interaction_token", ""))
                )
            ):
                self.clear(kind)
                return
        except (ValueError, OSError):
            log.warning("Invalid private recovery state; no webhook was called")
            return
        self.running.add(kind)
        try:
            status = {
                "phase": "rebooting" if kind == "host" else "restarting",
                "requested_version": state.get("target"),
            }
            while time.time() * 1000 < state.get("expires_at", 0):
                try:
                    if kind == "host":
                        status = await self.controller.agent.get("system-updates", True)
                    else:
                        snapshot = await self.controller.agent.get(
                            "updates", False, self.controller.settings.read()["releaseChannel"]
                        )
                        status = snapshot.get("bot") or {}
                    # A missing job ID must never turn an unrelated old completion into success.
                    same_job = bool(state.get("job_id") and status.get("job_id") == state["job_id"])
                    phase = str(status.get("phase", "")).lower()
                    if same_job and phase in TERMINAL[kind]:
                        if (
                            kind == "release"
                            and phase != "failed"
                            and state.get("target")
                            and status.get("current") != state["target"]
                        ):
                            status = {
                                **status,
                                "phase": "failed",
                                "detail": "The reported runtime version does not match the requested release.",
                            }
                        break
                    await self.edit(
                        state,
                        self.panel(
                            kind,
                            state.get("action"),
                            {**status, "phase": phase if same_job else "restarting"},
                        ),
                    )
                except (ValueError, OSError):
                    pass
                await asyncio.sleep(4)
            else:
                status = {
                    **status,
                    "phase": "failed",
                    "detail": "The Discord interaction expired before completion was verified. Open /updates for the current state.",
                }
            screen = self.panel(kind, state.get("action"), status)
            edited = await self.edit(state, screen)
            if not edited and getattr(self.controller, "scheduler", None):
                await self.controller.scheduler.post(
                    self.fallback_embed(kind, state.get("action"), status)
                )
            if kind == "host" and status.get("phase") == "online":
                write_json(
                    self.controller.cfg.data_dir / "host-reboot-last-online.json",
                    {
                        "key": f"{status.get('job_id', 'unknown')}:{status.get('boot_id', 'unknown')}"
                    },
                )
            self.clear(kind)
        finally:
            self.running.discard(kind)
