# Security

- Store `DISCORD_BOT_TOKEN` only in Railway Variables or a local `.env` file.
- Never publish webhook URLs or tokens. `/webhooks create` reveals a new URL only in an ephemeral response and does not store it.
- Do not grant Market Central Administrator. Give only the permissions required by configured features and keep its role below human staff but above the roles it must manage.
- Ticket channels deny `@everyone` view access. The opener, Market Central and configured support staff receive explicit access. Ticket logs are private.
- Transcript files can contain personal information and attachment URLs. Restrict log-channel access and choose a suitable retention policy.
- SQLite stores ticket metadata, marketplace data, warnings, XP, referrals, temporary-room ownership, role allow-lists and partner/directory settings. Keep it on Railway's persistent `/app/data` volume.
- Marketplace reports are unverified claims and enter a human-review queue. The bot does not automatically punish sellers from a report.
- Seller verification is a staff decision. A verified badge is not an identity, payment or transaction guarantee.
- A sale counts as completed only after the buyer selected by the seller confirms it. The bot does not process payments, hold funds, escrow transactions or guarantee delivery.
- The repeated-message flood guard is opt-in and deliberately narrow: five identical messages in eight seconds. It may delete repeated messages and apply a two-minute timeout if the bot has permission and role hierarchy. Staff should supervise its use.
- Self-assign and level-reward roles are rejected when they are managed, above the bot, or carry elevated permissions such as Administrator, Manage Server, Manage Roles, Manage Channels, kick, ban, moderation or webhook management.
- Moderation commands enforce actor permissions, bot permissions and Discord role hierarchy. The bot must be above members it is expected to timeout, kick or ban.
- Server Members Intent is off by default. Enable it in the Discord Developer Portal, then set `ENABLE_MEMBER_INTENT=true` in Railway.
- Message Content Intent is off by default. Enable it in the Discord Developer Portal, then set `ENABLE_MESSAGE_CONTENT_INTENT=true` in Railway.
- The optional web panel is disabled until `PANEL_PASSWORD` is configured. Use a unique password, keep the listener on localhost unless needed, and only expose it behind HTTPS and network access controls. Its live feed includes messages in channels the bot can see (including private support channels); the most recent 200 messages are memory-only and are not logged or persisted. Access is available to anyone who has the panel password.
- Referral attribution is best effort. Vanity invites, deleted/unknown invites, missing access and races can produce an unknown inviter.
- The built-in partner rotation and directory only post to configured channels in this guild. They do not replace external DISBOARD or Guilds.me network reach.
