# Homelab Control UI Architecture

Homelab Control provides two synchronized, first-class interfaces backed by the same controller and host agent:

1. **Interactive Web App & Discord Activity** (`bot/homelab_bot/webapp.py`, `bot/homelab_bot/web/index.html`) — a real clickable dark web application served directly from the bot's HTTP server (port `3000`).
2. **Native Discord Components V2 Interface** (`bot/homelab_bot/ui.py`, `bot/homelab_bot/views.py`) — pure text-native, high-contrast Discord app cards with inline clickable buttons, selects, and modals. Zero rendered PNG images are ever posted in Discord chat.

## Design System

Visual direction is inspired by Linear, Vercel, and Raycast:

- **Flat dark architectural surfaces**: Deep charcoal layers (`#0f1013` canvas, `#17181d` surface, `#1e2027` elevated) with crisp uniform `1px` borders (`#262831`). No gradients, no neon glows, no top accent stripes above cards.
- **Typography**: `Inter` for interface hierarchy and `JetBrains Mono` (`tabular-nums`) for all telemetry, percentages, latencies, and logs.
- **Restrained semantic color**: Muted emerald (`#22c55e`) for healthy, amber (`#eab308`) for warning, crimson (`#ef4444`) for error/unhealthy, and single-tone blue (`#3b82f6`) for primary actions.

## Discord Components V2 Principles

- **Clean native typography**: Single-card screens use Discord's native font hierarchy (`##` title, `-#` subtle metadata, bold key-value metrics) with zero ` ```ansi ` terminal boxes, zero ASCII progress bars, zero backtick-pill clutter, and zero compressed PNG images.
- **Inline interaction inside cards**: List screens (Services, Container Controls, Task Manager, Minecraft servers, Updates, Rollback options, Wake-on-LAN favourites, Settings hub, and Recovery) pair rows with inline clickable `Section` buttons.
- **One-click Web App handoff**: When `DASHBOARD_URL` is configured, Home includes a native `Web App` link button opening the full interactive SPA directly.
- **Strict Discord budget enforcement**: `Screen.fit()` guarantees every view stays within Discord's 40-component and 4,000-character Components V2 limits, with 6-item inline pagination and quick-jump selectors.
- **Zero-flicker refresh**: In-flight refreshes retain the previous `Screen` and update only the subtle footer caption (`-# ◓ Refreshing …`).
- **Webhook compatibility**: External channel webhooks (Sunday weekly health report) remain classic embeds so arbitrary user-created webhooks work reliably.

Offline tests verify Components V2 structure, wire serialization, 40-component and 4,000-character limits, access control, inline callbacks, workflow state transitions, and Web App HTTP API + authentication behavior.
