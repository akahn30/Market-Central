# Security

- Keep DISCORD_BOT_TOKEN only in Railway Variables or a local .env file.
- Treat Discord webhook URLs like passwords. Anyone holding one can post to its channel. If one leaks, delete it and create a replacement.
- /webhooks create returns its URL in an ephemeral response and the bot does not store it.
- Ticket channels deny @everyone view access. The opener, bot and optional support role receive explicit access.
- Ticket log channels deny @everyone view access and grant access to the bot and configured support role. Server administrators retain access through Administrator.
- Transcript files may contain personal information and attachment URLs. Limit access to ticket logs and use an appropriate retention policy.
- SQLite stores channel configuration and ticket metadata. Keep it on Railway's persistent /app/data volume.
- Do not grant the bot Administrator. Only trusted users should get Manage Channels, Manage Webhooks, Manage Messages or Moderate Members.
- The bot's role must be above any member it is expected to timeout.
- Server Members Intent remains disabled by default. Enable it in the Discord Developer Portal before setting ENABLE_MEMBER_INTENT=true in Railway.
