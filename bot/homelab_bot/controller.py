from __future__ import annotations

import asyncio
import logging
import math
import time
from urllib.parse import quote

import discord

from .api import optional, safe_error
from .recovery import Recovery
from .ui import Control, Screen, clean, os_name, size
from .views import AppView, Confirmation, InputModal
from .wake import Wake

log = logging.getLogger(__name__)


class Controller:
    def __init__(self, cfg, settings, agent, minecraft, renderer, session):
        self.cfg, self.settings, self.agent, self.minecraft, self.ui, self.session = (
            cfg,
            settings,
            agent,
            minecraft,
            renderer,
            session,
        )
        self.recovery, self.wake = Recovery(self), Wake(cfg)
        self.live, self.background, self.revisions = {}, set(), {}
        self.active_views = set()
        self.last_screens: dict[int, Screen] = {}
        self.scheduler = None

    def spawn(self, coro):
        task = asyncio.create_task(coro)
        self.background.add(task)
        task.add_done_callback(self.background.discard)

        def completed(result):
            if not result.cancelled() and result.exception():
                log.error("Background workflow failed: %s", safe_error(result.exception()))

        task.add_done_callback(completed)
        return task

    def remember(self, message_id: int | None, screen: Screen) -> None:
        if message_id is None:
            return
        if len(self.last_screens) > 512:
            self.last_screens.pop(next(iter(self.last_screens)))
        self.last_screens[message_id] = screen

    async def render(
        self,
        interaction,
        screen: Screen,
        *,
        view=None,
        ephemeral: bool = True,
        record: bool = True,
    ):
        screen = screen.fit()
        active_view = view if view is not None else AppView(self, screen)
        files = screen.attachments()
        if interaction.response.is_done():
            message = await interaction.edit_original_response(
                content=None, embeds=[], attachments=files, view=active_view
            )
            msg_id = getattr(message, "id", None) or getattr(
                getattr(interaction, "message", None), "id", None
            )
            if record:
                self.remember(msg_id, screen)
            return message
        kwargs = {"view": active_view, "ephemeral": ephemeral}
        if files:
            kwargs["files"] = files
        await interaction.response.send_message(**kwargs)
        return None

    def require(self, interaction, *, superuser=False):
        level = self.settings.access(interaction)
        if (
            level == "none"
            or (superuser and level != "superuser")
            or (not superuser and level not in {"admin", "superuser"})
        ):
            raise ValueError(
                "Superuser access is required"
                if superuser
                else "Administrator access is required for this action"
            )

    async def fail(self, interaction, error):
        screen = self.ui.error(error)
        try:
            await self.render(interaction, screen, ephemeral=True, record=False)
        except discord.HTTPException:
            log.warning("Could not send the request error to Discord")

    def stop_live(self, message_id):
        task = self.live.pop(message_id, None)
        if task and task is not asyncio.current_task():
            task.cancel()

    async def close(self):
        tasks = list(self.background)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def payload(self, page, interaction, page_number=0):
        level = self.settings.access(interaction)
        if level == "none":
            raise ValueError("Access is restricted to the configured Discord users and roles")
        admin = level in {"admin", "superuser"}
        channel = self.settings.read()["releaseChannel"]
        if page in {"panel", "status", "health", "report"}:
            status = await self.agent.get("status")
            if page == "status":
                return self.ui.overview(page, status)
            services, media, updates, summary = await asyncio.gather(
                self.agent.get("services"),
                self.agent.get("media"),
                optional(self.agent.get("updates", False, channel)),
                optional(self.agent.get("media-summary")),
            )
            if page == "panel":
                return self.ui.home(
                    status,
                    services,
                    media,
                    updates,
                    summary,
                    admin=admin,
                    show_media=bool(media),
                    show_minecraft=self.cfg.get("MINECRAFT_BACKEND", "auto") != "none",
                )
            if page == "report":
                host = await optional(self.agent.get("system-updates", True))
                return self.ui.report(status, services, media, updates, host, summary)
            return self.ui.overview(page, status, services, media, updates, summary)
        if page == "storage":
            return self.ui.storage(await self.agent.get("status"))
        if page in {"services", "controls"}:
            if page == "controls":
                policy = await self.agent.get("control-policy")
                return self.ui.services(policy.get("services", []), page_number, policy, admin)
            return self.ui.services(await self.agent.get("services"), page_number, admin=admin)
        if page == "tasks":
            return self.ui.tasks(await self.agent.get("tasks", True), page_number)
        if page == "minecraft":
            return self.ui.minecraft(await self.minecraft.servers(), admin=admin, page=page_number)
        if page == "media":
            values = await asyncio.gather(
                self.agent.get("media"),
                optional(self.agent.get("jellyfin")),
                optional(self.agent.get("plex")),
                optional(self.agent.get("status")),
                optional(self.agent.get("media-resources")),
                optional(self.agent.get("media-summary")),
            )
            return self.ui.media(*values)
        if page == "network":
            values = await asyncio.gather(
                self.agent.get("network"),
                optional(self.agent.get("network-summary")),
                optional(self.agent.get("status"), {}),
                optional(self.agent.get("network-connectivity")),
            )
            return self.ui.network(*values)
        if page == "updates":
            snapshot, host = await asyncio.gather(
                self.agent.get("updates", True, channel),
                optional(self.agent.get("system-updates", True), {"available": False}),
            )
            return self.ui.updates(snapshot, host, admin)
        if page == "wake":
            return self.ui.wake_panel(self.wake.favorites())
        if page == "help":
            return self.ui.help_screen()
        if page == "ping":
            start = time.monotonic()
            timing = await optional(self.agent.get("ping"))
            elapsed = (time.monotonic() - start) * 1000
            latency = interaction.client.latency
            gateway_ms = f"{latency * 1000:.0f} ms" if math.isfinite(latency) else "Connecting"
            return self.ui.ping_screen(gateway_ms, elapsed, timing)
        if page == "audit":
            return self.ui.audit_screen(await self.agent.get("audit"))
        if page.startswith("settings"):
            self.require(interaction)
            return self.ui.settings(
                page, self.settings.read(), level, self.cfg.get("DISCORD_OWNER_ID")
            )
        raise ValueError("That page is not available")

    async def show(self, interaction, page, *, public=False, page_number=0, notice=False):
        try:
            if self.settings.access(interaction) == "none":
                raise ValueError("Access is restricted to configured users and roles")
        except (ValueError, OSError) as exc:
            await self.fail(interaction, exc)
            return
        message_id = getattr(getattr(interaction, "message", None), "id", interaction.id)
        self.stop_live(message_id)
        if len(self.revisions) > 2048:
            self.revisions.pop(next(iter(self.revisions)))
        revision = self.revisions.get(message_id, 0) + 1
        self.revisions[message_id] = revision
        if not interaction.response.is_done():
            await interaction.response.defer(
                ephemeral=not public, thinking=interaction.type != discord.InteractionType.component
            )
        try:
            instant_pages = {
                "help",
                "wake",
                "settings",
                "settings/access",
                "settings/updates",
                "settings/recovery",
            }
            if page not in instant_pages:
                previous = self.last_screens.get(message_id)
                screen = await self.with_loading(
                    interaction,
                    page,
                    self.payload(page, interaction, page_number),
                    previous,
                    lambda: self.revisions.get(message_id) == revision,
                )
            else:
                screen = await self.payload(page, interaction, page_number)
            if self.revisions.get(message_id) != revision:
                return
            if notice:
                value = self.settings.consume_notice()
                if value:
                    screen = screen.clone()
                    screen.cards.append(
                        self.ui.notice_card(
                            "Update complete",
                            "Running **"
                            + clean(value.get("version"))
                            + "** after the scheduled update.",
                            kind="ok",
                        )
                    )
            await self.render(interaction, screen, ephemeral=not public)
        except (ValueError, discord.HTTPException, OSError) as exc:
            if self.revisions.get(message_id) == revision:
                await self.fail(interaction, exc)

    async def with_loading(self, interaction, page, operation, previous=None, alive=lambda: True):
        async def animate():
            tick = 0
            while alive():
                loading_screen = self.ui.loading(page, tick, previous)
                await interaction.edit_original_response(
                    content=None,
                    embeds=[],
                    attachments=loading_screen.attachments(),
                    view=AppView(self, loading_screen),
                )
                tick += 1
                await asyncio.sleep(2)

        task = asyncio.create_task(animate())
        try:
            return await operation
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def confirm(self, interaction, action, title, description, notes=None):
        self.require(interaction, superuser=action.get("action") == "fix-fresh")
        screen = self.ui.confirmation(title, description, notes=notes)
        view = Confirmation(self, interaction.user.id, action, screen)
        await self.render(interaction, screen, view=view, ephemeral=True, record=False)

    async def release(self):
        return (await self.agent.get("updates", True, self.settings.read()["releaseChannel"])).get(
            "bot"
        ) or {}

    async def dispatch(self, interaction, key, value=None):
        try:
            if self.settings.access(interaction) == "none":
                raise ValueError("Access is restricted to configured users and roles")
            if key == "page":
                return await self.show(interaction, value)
            if key in {"tasks_page", "services_page", "controls_page", "mc_page"}:
                return await self.show(
                    interaction,
                    {
                        "tasks_page": "tasks",
                        "services_page": "services",
                        "controls_page": "controls",
                        "mc_page": "minecraft",
                    }[key],
                    page_number=int(value),
                )
            if key in {"identity_add", "mc_console", "wake_custom"}:
                if key in {"identity_add", "mc_console"}:
                    self.require(interaction, superuser=key == "identity_add")
                modal_kind = {
                    "mc_console": "console",
                    "identity_add": "identity",
                    "wake_custom": "wake",
                }[key]
                await interaction.response.send_modal(InputModal(self, modal_kind, value))
                return
            # Acknowledge before API reads, so slow integrations cannot expire the click.
            private = key in {
                "logs",
                "bot_update",
                "rollback_version",
                "rollback_retained",
                "host_update",
                "host_reboot",
                "apps_update",
                "app_update",
                "maintenance",
                "service_action",
                "mc_action",
                "channel",
                "wake_send",
            }
            await interaction.response.defer(ephemeral=private, thinking=private)
            message_id = getattr(getattr(interaction, "message", None), "id", interaction.id)
            self.stop_live(message_id)
            admin = self.settings.access(interaction) in {"admin", "superuser"}
            screen = None
            if key in {"service_detail", "control_detail"}:
                rows = (
                    (await self.agent.get("control-policy")).get("services", [])
                    if key == "control_detail"
                    else await self.agent.get("services")
                )
                item = next((s for s in rows if s.get("key") == value), None)
                if not item:
                    raise ValueError("Container no longer exists. Refresh the list.")
                screen = self.ui.service_detail(item, admin, key == "control_detail")
            elif key == "logs":
                self.require(interaction)
                logs = await self.agent.logs(value)
                screen = self.ui.logs_screen(value, logs)
            elif key in {"control_toggle", "control_mode"}:
                self.require(interaction)
                body = (
                    {"mode": value}
                    if key == "control_mode"
                    else {"key": value[0], "enabled": value[1]}
                )
                await self.agent.post("control-policy", interaction.user, body)
                if key == "control_mode":
                    self.settings.update(serviceControlMode=value)
                screen = await self.payload("controls", interaction)
            elif key == "identity_remove":
                self.require(interaction, superuser=True)
                kind, identity = value.split(":", 1)
                self.settings.identity(kind, identity, remove=True)
                screen = await self.payload("settings/access", interaction)
            elif key == "auto_mode":
                self.require(interaction)
                if value not in {"off", "daily", "weekly", "hotfix"}:
                    raise ValueError("Choose a valid automatic update schedule")
                if self.settings.read()["releaseChannel"] == "beta":
                    raise ValueError(
                        "Beta requires daily automatic updates. Choose Stable for manual schedules."
                    )
                self.settings.update(autoUpdateMode=value)
                screen = await self.payload("settings/updates", interaction)
            elif key == "channel":
                self.require(interaction)
                if value not in {"stable", "beta"}:
                    raise ValueError("Unknown release channel")
                if value == "beta":
                    return await self.confirm(
                        interaction,
                        {"type": "beta"},
                        "Join the Beta channel?",
                        "The beta live-patch route receives stable and beta releases and automatically installs verified updates daily. Confirm to enable this route; choose Stable later to disable it.",
                    )
                self.settings.update(
                    releaseChannel="stable", betaAutoUpdateConfirmed=False, autoUpdateMode="off"
                )
                screen = await self.payload("settings/updates", interaction)
            elif key == "wake_send":
                favorites = self.wake.favorites()
                match = next(
                    (v for k, v in favorites.items() if k.lower() == str(value or "").lower()),
                    None,
                )
                if not match:
                    raise ValueError("Wake favourite was not found")
                await self.wake.send(match["mac"], match.get("broadcast"))
                screen = self.ui.message_screen(
                    "Wake signal sent",
                    f"Magic packet sent to **{clean(value)}** (`{clean(match['mac'])}`).\n"
                    "The device may take a moment to power on.",
                    kind="ok",
                    crumb="Wake-on-LAN",
                    nav=[
                        Control("Back to Wake", "page", "wake"),
                        Control("Home", "page", "panel"),
                    ],
                    page="wake",
                )
            elif key == "task_detail":
                snapshot = await self.agent.get("tasks")
                task = next(
                    (s for s in snapshot.get("containers", []) if s.get("id") == value), None
                )
                if not task:
                    raise ValueError("That task is no longer running. Refresh the list.")
                screen = self.ui.task_detail(task)
            elif key in {"tasks_live", "tasks_stop"}:
                snapshot = await self.agent.get("tasks", key == "tasks_live")
                screen = self.ui.tasks(snapshot, live=key == "tasks_live")
                if key == "tasks_live":
                    message = await self.render(interaction, screen)
                    live_id = getattr(message, "id", message_id)
                    self.live[live_id] = self.spawn(self.live_tasks(interaction, live_id, snapshot))
                    return
            elif key == "mc_detail":
                server = next((s for s in await self.minecraft.servers() if s["id"] == value), None)
                if not server:
                    raise ValueError("Minecraft server no longer exists")
                screen = self.ui.minecraft([], server, admin)
            elif key in {"service_action", "mc_action"}:
                self.require(interaction)
                return await self.confirm(
                    interaction,
                    {
                        "type": "service" if key == "service_action" else "minecraft",
                        "id": value[0],
                        "action": value[1],
                    },
                    "Confirm " + value[1],
                    "Run **" + value[1] + "** on **" + clean(value[0]) + "**?",
                )
            elif key == "bot_update":
                self.require(interaction)
                release = await self.release()
                if not all(
                    release.get(k)
                    for k in ("update_available", "asset_verified", "update_supported")
                ):
                    raise ValueError(
                        "No installable verified release is available. Refresh Updates."
                    )
                return await self.confirm(
                    interaction,
                    {"type": "release", "action": "update", "target": release.get("latest")},
                    "Update bot to " + clean(release.get("latest")) + "?",
                    "**Download** "
                    + size(release.get("asset_size"))
                    + "\nThe controller restarts during installation and reports back after verification.",
                    notes=str(
                        release.get("release_notes")
                        or release.get("changelog")
                        or release.get("body")
                        or "No release notes supplied."
                    ),
                )
            elif key == "rollback":
                self.require(interaction)
                screen = self.ui.rollback(await self.release())
            elif key in {"rollback_version", "rollback_retained"}:
                self.require(interaction)
                release = await self.release()
                options = (
                    release.get("rollback_options") or release.get("github_rollback_options") or []
                )
                selected = next((o for o in options if o.get("version") == value), None)
                retained = key == "rollback_retained"
                if (
                    not release.get("update_supported")
                    or (
                        retained
                        and not (
                            release.get("rollback_available")
                            and release.get("rollback_source") == "local"
                        )
                    )
                    or (not retained and not selected)
                ):
                    raise ValueError("Rollback target is no longer available. Refresh the options.")
                target = release.get("rollback_version") if retained else value
                return await self.confirm(
                    interaction,
                    {
                        "type": "release",
                        "action": "rollback",
                        "target": target,
                        "selected_version": "" if retained else value,
                    },
                    "Rollback to " + clean(target or "retained legacy images") + "?",
                    "Only the owner-approved golden version is recommended. Other versions may be broken, obsolete or incompatible with current data.\n**Download** "
                    + ("Retained locally" if retained else size(selected.get("asset_size"))),
                )
            elif key in {"host_update", "host_reboot"}:
                self.require(interaction)
                host = await self.agent.get("system-updates", True)
                if key == "host_reboot" and (
                    host.get("phase") != "ready_for_reboot" or not host.get("reboot_required")
                ):
                    raise ValueError("Host is not waiting for a confirmed reboot")
                if key == "host_update" and (
                    not host.get("maintenance_available")
                    or host.get("update_supported") is False
                    or (host.get("pending_count") or 0) <= 0
                ):
                    raise ValueError("No supported host updates can be applied")
                return await self.confirm(
                    interaction,
                    {"type": key, "job_id": host.get("job_id")},
                    "Confirm "
                    + os_name(host)
                    + (" restart" if key == "host_reboot" else " updates"),
                    "Restart the host and report after the next boot?"
                    if key == "host_reboot"
                    else f"Apply {host['pending_count']} pending packages? A reboot requires a separate confirmation.",
                )
            elif key in {"apps_update", "app_update"}:
                self.require(interaction)
                return await self.confirm(
                    interaction,
                    {"type": "apps", "id": value if key == "app_update" else "all"},
                    "Confirm Runtipi updates",
                    "Request the normal Runtipi backup, then update and verify eligible apps one at a time. The controller remains protected.",
                )
            elif key == "maintenance":
                self.require(interaction, superuser=value == "fix-fresh")
                if value not in {"restart", "reset", "restore", "fix-preserve", "fix-fresh"}:
                    raise ValueError("Unsupported recovery action")
                return await self.confirm(
                    interaction,
                    {"type": "maintenance", "action": value},
                    "Confirm controller " + value,
                    "Back up settings and perform this recovery action?"
                    + (
                        " A fresh reinstall resets configuration; Discord must be configured again."
                        if value == "fix-fresh"
                        else " The controller will report its result after verification."
                    ),
                )
            else:
                raise ValueError("That control has expired. Open the command again.")
            if screen:
                await self.render(interaction, screen)
        except (ValueError, OSError, discord.HTTPException) as exc:
            await self.fail(interaction, exc)

    async def live_tasks(self, interaction, message_id, snapshot):
        deadline = time.monotonic() + 60
        try:
            while time.monotonic() < deadline:
                await asyncio.sleep(5)
                current = self.ui.tasks(snapshot, live=True)
                await self.render(
                    interaction, self.ui.loading("tasks", previous=current), record=False
                )
                owner_task = asyncio.current_task()
                snapshot = await self.with_loading(
                    interaction,
                    "tasks",
                    self.agent.get("tasks", True),
                    current,
                    lambda: self.live.get(message_id) is owner_task,
                )
                if self.live.get(message_id) is not asyncio.current_task():
                    return
                current = self.ui.tasks(snapshot, live=True)
                await self.render(interaction, current)
            current = self.ui.tasks(snapshot)
            await self.render(interaction, current)
        except (ValueError, discord.HTTPException):
            current = self.ui.tasks(snapshot).with_footer(
                "Live refresh stopped. Press Refresh to try again."
            )
            try:
                await self.render(interaction, current)
            except discord.HTTPException:
                pass
        finally:
            if self.live.get(message_id) is asyncio.current_task():
                self.live.pop(message_id, None)

    async def execute(self, interaction, action):
        kind = action["type"]
        accepted = None
        recovery_kind = None
        try:
            self.require(interaction, superuser=action.get("action") == "fix-fresh")
            await interaction.response.defer()
            await self.render(
                interaction,
                self.ui.working("Working", "Waiting for the confirmed action to finish."),
                record=False,
            )
            user = interaction.user
            if kind == "beta":
                self.settings.update(
                    releaseChannel="beta", betaAutoUpdateConfirmed=True, autoUpdateMode="daily"
                )
                return await self.show(interaction, "settings/updates")
            if kind in {"release", "maintenance", "host_reboot"}:
                recovery_kind = "host" if kind == "host_reboot" else kind
                self.recovery.stage(
                    recovery_kind,
                    interaction,
                    action.get("action", "restart"),
                    action.get("target"),
                    action.get("job_id", ""),
                )
                channel = self.settings.read()["releaseChannel"]
                if kind == "release":
                    if action["action"] == "update":
                        latest = await self.release()
                        if latest.get("latest") != action.get("target") or not all(
                            latest.get(k)
                            for k in ("asset_verified", "update_available", "update_supported")
                        ):
                            raise ValueError(
                                "The release changed after confirmation. Review the latest notes in Updates."
                            )
                    endpoint = "bot-release/" + action["action"]
                    body = {"channel": channel}
                    if action["action"] == "rollback":
                        body["selected_version"] = action.get("selected_version", "")
                    accepted = await self.agent.post(endpoint, user, body)
                elif kind == "maintenance":
                    name = action["action"]
                    endpoint = {
                        "restart": "bot-release/restart",
                        "reset": "settings/reset",
                        "restore": "settings/restore",
                        "fix-preserve": "bot-release/repair",
                        "fix-fresh": "bot-release/repair",
                    }[name]
                    accepted = await self.agent.post(
                        endpoint,
                        user,
                        {"fresh": name == "fix-fresh"} if name.startswith("fix-") else None,
                    )
                else:
                    accepted = await self.agent.post(
                        "system-updates/reboot?job_id="
                        + quote(action.get("job_id") or "", safe=""),
                        user,
                    )
                self.recovery.accepted(recovery_kind, accepted)
                screen = self.recovery.panel(
                    recovery_kind, action.get("action"), {**accepted, "phase": "queued"}
                )
                await self.render(interaction, screen, record=False)
                self.spawn(self.recovery.resume(recovery_kind))
                return
            if kind == "host_update":
                accepted = await self.agent.post("system-updates/apply", user)
                self.spawn(self.host_progress(interaction, accepted))
                return
            if kind == "service":
                await self.agent.action(action["id"], action["action"], user)
            elif kind == "minecraft":
                await self.minecraft.action(action["id"], action["action"], user)
            elif kind == "apps":
                result = await self.with_loading(
                    interaction,
                    "updates",
                    self.agent.post("updates/" + quote(action["id"], safe=""), user, timeout=780),
                    self.ui.working(
                        "Updating Runtipi apps",
                        "Waiting for Runtipi to finish the backup, update and app verification.",
                    ),
                )
                rows = result.get("results", [result])
                lines = []
                for row in rows[:20]:
                    latency = (row.get("verification") or {}).get("latency_ms")
                    lat_str = f" · `{latency} ms`" if latency is not None else ""
                    detail = f"\n-# {safe_error(row['detail'])}" if row.get("detail") else ""
                    lines.append(
                        f"• **{clean(row.get('label') or row.get('id') or 'App')}** · "
                        f"{clean(row.get('status') or 'Result')}{lat_str}{detail}"
                    )
                screen = self.ui.message_screen(
                    "Application Update Result",
                    "\n".join(lines) or "Update completed.",
                    kind="ok",
                    crumb="Runtipi updates",
                    tip="Verified by Docker and app probes",
                    nav=[
                        Control("Back to Updates", "page", "updates"),
                        Control("Home", "page", "panel"),
                    ],
                    page="updates",
                )
                await self.render(interaction, screen)
                return
            else:
                raise ValueError("Unsupported confirmed action")
            dest = "minecraft" if kind == "minecraft" else "services"
            screen = self.ui.message_screen(
                "Request accepted",
                f"Accepted **{clean(action['action'])}**.\n"
                "Open the section below to verify its resulting state.",
                kind="ok",
                crumb=dest.title(),
                nav=[
                    Control(
                        "Back to Minecraft" if dest == "minecraft" else "Back to Services",
                        "page",
                        dest,
                    ),
                    Control("Home", "page", "panel"),
                ],
                page=dest,
            )
            await self.render(interaction, screen)
        except (ValueError, OSError, discord.HTTPException) as exc:
            if recovery_kind and accepted:
                # Preserve the durable handoff if Discord editing fails during restart.
                self.spawn(self.recovery.resume(recovery_kind))
                return
            if recovery_kind:
                self.recovery.clear(recovery_kind)
            await self.fail(interaction, exc)

    async def host_progress(self, interaction, accepted):
        deadline = time.monotonic() + 780
        try:
            while time.monotonic() < deadline:
                status = await self.agent.get("system-updates", True)
                if status.get("job_id") == accepted.get("job_id") and status.get("phase") in {
                    "complete",
                    "ready_for_reboot",
                    "failed",
                }:
                    snapshot = await self.agent.get(
                        "updates", False, self.settings.read()["releaseChannel"]
                    )
                    screen = self.ui.updates(snapshot, status, True)
                    await self.render(interaction, screen)
                    return
                phase = clean(status.get("phase", "queued"))
                detail = safe_error(status.get("detail") or "Waiting for the host bridge.")
                await self.render(
                    interaction,
                    self.ui.working("Host Updates", f"**{phase}**\n{detail}"),
                    record=False,
                )
                await asyncio.sleep(4)
            raise ValueError(
                "The host update is still running. Open /updates for its current state."
            )
        except (ValueError, discord.HTTPException) as exc:
            await self.fail(interaction, exc)

    async def submit(self, interaction, key, value, text):
        try:
            if key == "wake":
                if self.settings.access(interaction) == "none":
                    raise ValueError("Access is restricted to configured users and roles")
            else:
                self.require(interaction, superuser=key == "identity")
            await interaction.response.defer(ephemeral=True, thinking=True)
            if key == "identity":
                self.settings.identity(value, text.strip())
                await self.show(interaction, "settings/access")
            elif key == "wake":
                meta = value or {}
                label = meta.get("label")
                broadcast = meta.get("broadcast")
                await self.wake.send(text, broadcast)
                if label and self.settings.access(interaction) in {"admin", "superuser"}:
                    self.wake.save(label, text, broadcast)
                screen = self.ui.message_screen(
                    "Wake signal sent",
                    f"Magic packet sent to **{clean(label or text)}**.\n"
                    "The device may take a moment to power on.",
                    kind="ok",
                    crumb="Wake-on-LAN",
                    nav=[
                        Control("Back to Wake", "page", "wake"),
                        Control("Home", "page", "panel"),
                    ],
                    page="wake",
                )
                await self.render(interaction, screen)
            else:
                await self.minecraft.command(value, text)
                screen = self.ui.message_screen(
                    "Command sent",
                    "The Minecraft panel accepted the console command.",
                    kind="ok",
                    crumb="Minecraft console",
                    nav=[
                        Control("Back to Server", "mc_detail", value),
                        Control("Minecraft", "page", "minecraft"),
                        Control("Home", "page", "panel"),
                    ],
                    page="minecraft",
                )
                await self.render(interaction, screen)
        except (ValueError, OSError, discord.HTTPException) as exc:
            await self.fail(interaction, exc)
