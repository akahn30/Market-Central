# Security

- Keep `DISCORD_BOT_TOKEN` only in Railway Variables or a local `.env` file.
- Treat Discord webhook URLs like passwords. Anyone holding one can post to its channel. If one leaks, delete it and create a replacement.
- `/webhooks create` returns its URL in an ephemeral response and the bot does not store it.
- Ticket channels deny `@everyone` view access. The opener, bot and optional support role receive explicit access.
- Ticket log channels deny `@everyone` view access and grant access to the bot and configured support role. Server administrators retain access through Administrator.
- Transcript files may contain personal information and attachment URLs. Limit access to ticket logs and use an appropriate retention policy.
- SQLite stores channel configuration, ticket metadata, seller profiles, listings, reports, favorites, reviews and staff audit records. Keep it on Railway's persistent `/app/data` volume.
- Marketplace reports are unverified claims. They are placed in a staff queue and must be reviewed by a human; the bot does not automatically accuse, suspend, or ban a seller based on a report.
- Seller verification is a staff decision. A verification badge is not a payment guarantee, identity guarantee, or guarantee that a transaction is safe.
- A sale is counted as completed only after the named buyer confirms it. Only that buyer can leave a review for the listing. The seller's mark-sold action by itself does not count as a completed transaction.
- The bot does not process or hold payments and does not provide escrow, chargebacks, delivery guarantees or dispute arbitration.
- The Market Central bot should use its own least-privilege role. Do not add Administrator. Do not expand shared roles used by unrelated bot accounts.
- Only trusted staff should receive Manage Channels, Manage Webhooks, Manage Messages, Moderate Members or Manage Server.
- The bot's role must be above any member it is expected to timeout.
- Server Members Intent remains disabled by default. Enable it in the Discord Developer Portal before setting `ENABLE_MEMBER_INTENT=true` in Railway.
