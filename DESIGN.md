# Discord App UI (Components V2)

Homelab Control renders as a native in-chat Discord application built on Discord's
**Components V2** layout system (`LayoutView`, `Container`, `Section`, `TextDisplay`,
`Separator`, `ActionRow`, `Button`, `Select`, and `Modal`). Visual direction takes
cues from Linear, Beszel, and Homepage: clean card chrome, restrained semantic accents,
crisp typographic hierarchy, segmented gauges, and inline clickable actions directly
inside the UI cards instead of detached buttons below legacy embeds.

## Principles

- **Native app surfaces**: Every screen is a `Container` with a semantic left accent
  (`#5E6AD2` indigo, `#23A55A` emerald, `#F0B232` amber, `#DA373C` crimson,
  `#00A8FC` live cyan, `#4E5058` muted slate) that automatically respects Discord's
  light/dark themes, font scaling, mobile reflow, and keyboard navigation.
- **Inline interaction inside cards**: List rows (Home modules, Services, Container
  Controls toggles, Task Manager rows, Minecraft servers, Updates, Rollback options,
  Wake-on-LAN favourites, Settings hub, and Recovery actions) use `Section` rows with
  an inline clickable button accessory directly beside each item's live status.
- **App header & breadcrumb chrome**: Every screen opens with a `Section` header
  featuring a subtle `-#` uppercase breadcrumb, bold `##` heading, live status pill,
  and a top-right primary action (`↻ Refresh`, `● Live 1m`, or `Custom wake`).
- **Clear scannability**: Ten-segment monospace usage gauges (`▰`/`▱`), compact
  semantic status dots (`🟢`/`🟡`/`🔴`/`⚪`/`🔒`), hairline `Separator` dividers,
  and native Discord relative timestamps (`<t:...:R>`) keep telemetry dense yet calm.
- **Strict Discord budget enforcement**: `Screen.fit()` guarantees every rendered
  view stays within Discord's 40-component and 4,000-character Components V2 limits,
  with 6-item inline pagination and quick-jump selectors for large lists.
- **Zero-flicker refresh**: In-flight refreshes retain the complete previous `Screen`
  and update only the subtle footer caption (`-# ◓ Refreshing …`).
- **Webhook compatibility**: External channel webhooks (Sunday weekly health report
  and host-back-online notice) remain polished classic embeds so arbitrary user-created
  channel webhooks work without requiring application-owned webhook flags.

Offline tests verify Components V2 structure, wire serialization, 40-component and
4,000-character limits, access control, inline callbacks, and workflow state transitions;
Discord owns final client pixel rendering and mobile reflow.
