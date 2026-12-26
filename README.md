# Market Central

**A Discord community and marketplace bot.** Market Central brings listings, support tickets, onboarding and community activities into one project.

[Setup](#setup) · [Command reference](docs/COMMANDS.md) · [Contribution guide](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

## Start with the community workflow

| When you need to… | Use |
| --- | --- |
| Bring members into the server | Welcome messages, onboarding panels and role menus |
| Run a marketplace | Listings, seller profiles, buyer-confirmed sales and reviews |
| Handle a support request | Categorized tickets, staff claims, transcripts and ratings |
| Plan community activity | Events, reminders, check-ins and leaderboards |

## Feature reference

### Marketplace and support

- Marketplace listings, seller profiles, buyer-confirmed sales, reviews, favorites and human-reviewed reports.
- Private support tickets with categories, claims, staff actions, durable transcripts, ratings, and a dashboard queue.

### Joining and participating

- Welcome messages and branded embeds.
- Persistent onboarding panels with a safe member-role button and optional introductions channel.
- XP leveling, leaderboards and safe level role rewards.
- Invite attribution and referral leaderboards.
- Private temporary voice rooms with owner controls and automatic cleanup.
- Staff-approved self-assign role menus.
- XP levels, safe level-up role rewards, and daily check-ins with streak bonuses.
- Hourly community partner spotlights and a first-party in-server server directory.
- Starboard, sticky channel messages, and opt-in per-channel auto-threads.
- Opt-in birthdays, scheduled community events with reminders, and reusable embed/welcome/rules templates.
- A server-local virtual coin wallet with daily claims and a coin-flip mini-game.

### Staff operations

- Moderation: purge, timeout, warnings, kick, ban, staff logs and a conservative repeat-message flood guard.
- Branded webhook creation and announcement embeds.
- A password-protected web operations panel with live chat, ticket search and management, transcript viewing, announcement publishing, XP activity, check-ins, role visibility, guided community posts, retained event logs, and community analytics.

## Setup
Run `/setup` to initialize welcome and tickets, then use `/community-status` and the feature-specific setup commands in [docs/COMMANDS.md](docs/COMMANDS.md). The bot uses the existing SQLite database on Railway's persistent `/app/data` volume. Marketplace and community tables are added without deleting existing ticket configuration or listings.

To enable the private web panel, set a unique `PANEL_PASSWORD` of at least 14 characters. It listens on `127.0.0.1:8080` locally and automatically uses Railway's public interface and assigned port when deployed there; see [docs/SETUP.md](docs/SETUP.md#private-web-panel) for setup.

## Privileged intents
The Developer Portal and Railway must both be configured for the features that need gateway data:
- Server Members Intent: `ENABLE_MEMBER_INTENT=true`, required for automatic join welcomes and invite attribution.
- Message Content Intent: `ENABLE_MESSAGE_CONTENT_INTENT=true`, required for message XP and repeated-message flood protection.

Do not set the Railway flags until the matching privileged intent is enabled in the Discord Developer Portal.

## Deliberate boundaries
Market Central does not process payments, hold funds, provide escrow, guarantee delivery, or automatically punish sellers based on marketplace reports. DISBOARD and Guilds.me have their own external discovery networks; the built-in directory can publish and bump a listing inside this server, but it cannot reproduce or post to those third-party networks. Existing webhook URLs are credentials and are not migrated or deleted by this release.

Social-feed alerts for Twitch, YouTube, X, and TikTok and music playback are not included: they need provider-specific API access/credentials or a separate supported audio backend. Market Central does not claim to implement or post to those services.

See [docs/SETUP.md](docs/SETUP.md), [docs/COMMANDS.md](docs/COMMANDS.md), [docs/FULL_BOT_REPLACEMENT.md](docs/FULL_BOT_REPLACEMENT.md) and [docs/SECURITY.md](docs/SECURITY.md).
