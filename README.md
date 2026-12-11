# Market Central

Market Central is a Discord community bot with branded embeds, welcome messages, private support tickets, transcript logging, branded webhooks and basic moderation.

Features:
- Configurable welcome channel and join message.
- Persistent ticket panel with a short intake modal, private channels, one open ticket per member and close controls.
- Ticket transcript files delivered to a private log channel.
- Branded Discord webhook creation and a test post. The webhook URL is returned privately and not stored by the bot.
- Branded announcement embeds.
- Message purge and member timeout commands.
- SQLite configuration on Railway's persistent volume.

Run /setup in the server to create the welcome and support channels. Automatic join welcomes require Server Members Intent in the Discord Developer Portal and ENABLE_MEMBER_INTENT=true in Railway. The bot uses the least permissions needed for these features; do not grant Administrator.

See docs/SETUP.md, docs/COMMANDS.md and docs/SECURITY.md for configuration and safety details.
