from __future__ import annotations

import secrets
import time

import discord

from .ui import (
    ActionBar,
    Control,
    Divider,
    MediaBlock,
    Screen,
    SectionRow,
    TextBlock,
    _bar_rows,
    navigation,
)


class AppView(discord.ui.LayoutView):
    """Compiles a declarative Components V2 Screen into an interactive Discord LayoutView."""

    def __init__(self, controller, screen: Screen, *, owner=None, timeout=840):
        super().__init__(timeout=timeout)
        self.controller = controller
        self.owner = owner
        self.screen = screen.fit()
        self.nonce = secrets.token_hex(6)
        self.interactive_items: list[tuple[discord.ui.Item, Control]] = []
        controller.active_views.add(self.nonce)

        index = 0

        def make_widget(control: Control):
            nonlocal index
            cid = control.custom_id or f"hc:{self.nonce}:{index}"
            index += 1
            if control.options:
                seen = set()
                options = []
                for label, value, description in control.options[:25]:
                    val = str(value)[:100]
                    if not val or val in seen:
                        continue
                    seen.add(val)
                    options.append(
                        discord.SelectOption(
                            label=(label or val)[:100],
                            value=val,
                            description=description[:100] if description else None,
                        )
                    )
                item = discord.ui.Select(
                    custom_id=cid[:100],
                    placeholder=control.label[:150],
                    options=options,
                    disabled=control.disabled,
                )
            else:
                item = discord.ui.Button(
                    custom_id=cid[:100],
                    label=control.label[:80],
                    style=control.style,
                    disabled=control.disabled,
                )

            async def callback(interaction, definition=control, widget=item):
                value = (
                    widget.values[0] if isinstance(widget, discord.ui.Select) else definition.value
                )
                await controller.dispatch(interaction, definition.key, value)

            item.callback = callback
            self.interactive_items.append((item, control))
            return item

        for card in self.screen.cards:
            container = discord.ui.Container(accent_colour=card.accent, spoiler=card.spoiler)
            for block in card.blocks:
                if isinstance(block, TextBlock):
                    container.add_item(discord.ui.TextDisplay(block.content))
                elif isinstance(block, MediaBlock):
                    container.add_item(
                        discord.ui.MediaGallery(
                            discord.MediaGalleryItem(
                                f"attachment://{block.filename}",
                                description=block.description or None,
                            )
                        )
                    )
                elif isinstance(block, Divider):
                    container.add_item(
                        discord.ui.Separator(visible=block.visible, spacing=block.spacing)
                    )
                elif isinstance(block, SectionRow):
                    widget = make_widget(block.action)
                    container.add_item(
                        discord.ui.Section(discord.ui.TextDisplay(block.text), accessory=widget)
                    )
                elif isinstance(block, ActionBar):
                    for row in _bar_rows(block.controls):
                        action_row = discord.ui.ActionRow()
                        for ctrl in row:
                            action_row.add_item(make_widget(ctrl))
                        container.add_item(action_row)
            self.add_item(container)

    async def interaction_check(self, interaction):
        try:
            level = self.controller.settings.access(interaction)
        except ValueError:
            level = "none"
        if level == "none" or (self.owner is not None and interaction.user.id != self.owner):
            await interaction.response.send_message(
                "This control is restricted to its authorised user.", ephemeral=True
            )
            return False
        return True

    async def on_error(self, interaction, error, item):
        await self.controller.fail(interaction, error)

    async def on_timeout(self):
        self.controller.active_views.discard(self.nonce)


# Legacy name alias for clean imports across tests and extensions.
PanelView = AppView


class Confirmation(AppView):
    def __init__(self, controller, user_id, action, screen: Screen | None = None):
        if screen is None or not screen.cards:
            screen = controller.ui.confirmation("Confirm action", "Proceed with this action?")
        super().__init__(controller, screen, owner=user_id, timeout=60)
        self.action = action
        self.expires = time.monotonic() + 60
        self.used = False
        self.confirm_button = None

        for widget, control in self.interactive_items:
            if control.key not in {"confirm", "cancel", "page"}:
                continue
            choice = "home" if control.key == "page" else control.key
            if choice == "confirm":
                self.confirm_button = widget

            async def callback(interaction, selected=choice):
                if self.used or time.monotonic() >= self.expires:
                    await interaction.response.send_message(
                        "Confirmation expired. Request the action again.", ephemeral=True
                    )
                    return
                self.used = True
                self.stop()
                if selected == "home":
                    await controller.show(interaction, "panel")
                elif selected == "cancel":
                    cancelled = controller.ui.message_screen(
                        "Cancelled",
                        "No action was taken.",
                        kind="muted",
                        crumb="CANCELLED",
                        nav=navigation("updates"),
                        page="updates",
                    )
                    await interaction.response.edit_message(
                        content=None, embeds=[], view=AppView(controller, cancelled)
                    )
                else:
                    await controller.execute(interaction, self.action)

            widget.callback = callback


class InputModal(discord.ui.Modal):
    def __init__(self, controller, key, value=None):
        titles = {
            "console": "Minecraft Console",
            "identity": "Add Authorised User",
            "wake": "Wake-on-LAN Device",
        }
        super().__init__(title=titles.get(key, "Input"), timeout=180)
        self.controller, self.key, self.value = controller, key, value

        if key == "wake":
            self.entry = discord.ui.TextInput(
                label="MAC Address",
                placeholder="AA:BB:CC:DD:EE:FF",
                max_length=32,
                required=True,
            )
            self.label_input = discord.ui.TextInput(
                label="Save as favourite (optional, admins only)",
                placeholder="Workstation",
                max_length=60,
                required=False,
            )
            self.broadcast_input = discord.ui.TextInput(
                label="Broadcast address (optional)",
                placeholder="255.255.255.255",
                max_length=64,
                required=False,
            )
            self.add_item(self.entry)
            self.add_item(self.label_input)
            self.add_item(self.broadcast_input)
        else:
            self.entry = discord.ui.TextInput(
                label="Command (no leading slash)" if key == "console" else "Discord user ID",
                placeholder="say Hello from Homelab Control"
                if key == "console"
                else "123456789012345678",
                max_length=200 if key == "console" else 25,
                required=True,
            )
            self.add_item(self.entry)

    async def on_submit(self, interaction):
        if self.key == "wake":
            await self.controller.submit(
                interaction,
                "wake",
                {
                    "label": str(self.label_input).strip() or None,
                    "broadcast": str(self.broadcast_input).strip() or None,
                },
                str(self.entry).strip(),
            )
        else:
            await self.controller.submit(interaction, self.key, self.value, str(self.entry))

    async def on_error(self, interaction, error):
        await self.controller.fail(interaction, error)
