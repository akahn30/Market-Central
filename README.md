# Market Central

Market Central is the first-party Discord community and marketplace bot. It consolidates core features that were previously split across welcome, ticket, moderation, leveling, referral, temporary voice, partnership and directory bots.

## Features
- Marketplace listings, seller profiles, buyer-confirmed sales, reviews, favorites and human-reviewed reports.
- Welcome messages and branded embeds.
- Persistent onboarding panels with a safe member-role button and optional introductions channel.
- Private support tickets with categories, claims, staff actions, durable transcripts, ratings, and a dashboard queue.
- Moderation: purge, timeout, warnings, kick, ban, staff logs and a conservative repeat-message flood guard.
- XP leveling, leaderboards and safe level role rewards.
- Invite attribution and referral leaderboards.
- Private temporary voice rooms with owner controls and automatic cleanup.
- Staff-approved self-assign role menus.
- XP levels, safe level-up role rewards, and daily check-ins with streak bonuses.
- Hourly community partner spotlights and a first-party in-server server directory.
- Starboard, sticky channel messages, and opt-in per-channel auto-threads.
- Opt-in birthdays, scheduled community events with reminders, and reusable embed/welcome/rules templates.
- A server-local virtual coin wallet with daily claims and a coin-flip mini-game.
- Branded webhook creation and announcement embeds.
- A password-protected web operations panel with live chat, ticket search and management, transcript viewing, announcement publishing, XP activity, check-ins, role visibility, guided community posts, retained event logs, community analytics, limited channel/role/member management, scheduled posts, member-join automations, bot name/status controls, configuration backup/restore, and a basic health score.

## Setup
Run `/setup` to initialize welcome and tickets, then use `/community-status` and the feature-specific setup commands in [docs/COMMANDS.md](docs/COMMANDS.md). The bot uses the existing SQLite database on Railway's persistent `/app/data` volume. Marketplace and community tables are added without deleting existing ticket configuration or listings.

To enable the private web panel, set a unique `PANEL_PASSWORD` of at least 14 characters. It listens on `127.0.0.1:8080` locally and automatically uses Railway's public interface and assigned port when deployed there; see [docs/SETUP.md](docs/SETUP.md#private-web-panel) for setup.

The management section creates text channels and roles, and applies one role to up to 25 selected cached members. Scheduled announcements/reminders and member-join message automations are persisted in SQLite. Configuration backup/restore covers selected Market Central bot settings only; it is not a full Discord server backup.

## Privileged intents
The Developer Portal and Railway must both be configured for the features that need gateway data:
- Server Members Intent: `ENABLE_MEMBER_INTENT=true`, required for automatic join welcomes and invite attribution.
- Message Content Intent: `ENABLE_MESSAGE_CONTENT_INTENT=true`, required for message XP and repeated-message flood protection.

Do not set the Railway flags until the matching privileged intent is enabled in the Discord Developer Portal.

## Deliberate boundaries
Market Central does not process payments, hold funds, provide escrow, guarantee delivery, or automatically punish sellers based on marketplace reports. DISBOARD and Guilds.me have their own external discovery networks; the built-in directory can publish and bump a listing inside this server, but it cannot reproduce or post to those third-party networks. Existing webhook URLs are credentials and are not migrated or deleted by this release.

Social-feed alerts for Twitch, YouTube, X, and TikTok and music playback are not included: they need provider-specific API access/credentials or a separate supported audio backend. Market Central does not claim to implement or post to those services.

See [docs/SETUP.md](docs/SETUP.md), [docs/COMMANDS.md](docs/COMMANDS.md), [docs/FULL_BOT_REPLACEMENT.md](docs/FULL_BOT_REPLACEMENT.md) and [docs/SECURITY.md](docs/SECURITY.md).
