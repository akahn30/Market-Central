# Security

## Secrets

- Keep the real bot token in a local `.env` file or deployment secret store.
- Never commit `.env`, tokens, webhook URLs, private keys, or authorization headers.
- If a token is exposed, reset it immediately in the Discord Developer Portal and update deployment secrets.
- Treat database credentials and API keys as secrets too.

## Discord permissions

- Do not grant Administrator for convenience.
- Request only permissions needed by implemented features.
- Keep privileged gateway intents disabled unless a feature requires them.
- Review role hierarchy and channel overwrites when adding moderation or role-management features.

## Data and logs

- Do not log bot tokens, authorization headers, or full sensitive payloads.
- Collect only data required for a documented feature.
- Define retention and deletion behavior before storing user or server data.
- Restrict access to databases, backups, and hosting logs.

## Repository hygiene

- Keep dependencies updated.
- Review pull requests and generated changes before merging.
- Run the CI workflow before releasing.
- Do not publish real user data, production IDs that should remain private, or configuration exports containing credentials.

## Incident response

1. Disable or reset the affected credential.
2. Identify the affected service and rotate any dependent credentials.
3. Review relevant logs and repository history.
4. Remove exposed secrets from the current code and coordinate history cleanup where required.
5. Record the incident and verify the replacement credential works.
