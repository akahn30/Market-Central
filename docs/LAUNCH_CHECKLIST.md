# Launch checklist

## Discord Developer Portal

- [ ] Confirm the application name, icon, and description.
- [ ] Confirm the bot user and profile.
- [ ] Configure Installation scopes for the intended install contexts.
- [ ] Review bot permissions. Do not grant Administrator by default.
- [ ] Keep privileged intents disabled unless required by implemented code.
- [ ] Add support/contact information.
- [ ] Complete Terms of Service and Privacy Policy using the actual deployed behavior.
- [ ] Confirm the age-restriction label accurately reflects the bot and its content.
- [ ] Test the install link in a separate test server.

## Code and hosting

- [ ] Replace all starter-only behavior with the intended, reviewed feature set.
- [ ] Store the bot token in deployment secrets.
- [ ] Verify `.env` is ignored by Git.
- [ ] Verify startup, command registration, and reconnect behavior.
- [ ] Test permission failures and unauthorized command use.
- [ ] Define database backups, retention, and deletion behavior if storage is added.
- [ ] Confirm logs do not expose secrets or unnecessary personal data.
- [ ] Run the GitHub Actions workflow successfully.

## Public release

- [ ] Replace every bracketed placeholder in the policy drafts.
- [ ] Check that policies match the exact data collected, processors used, and retention periods.
- [ ] Enable GitHub Pages from `main` and `/docs` if using the included documentation site.
- [ ] Verify the public Terms and Privacy URLs in a logged-out browser.
- [ ] Add the verified URLs to the Discord Developer Portal.
- [ ] Announce only features that are actually available.
