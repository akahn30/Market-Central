# Market Central

**Market Central** is the home for the Market Central Discord bot and its project documentation.

[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/)
[![discord.py](https://img.shields.io/badge/discord.py-2.x-5865F2.svg)](https://discordpy.readthedocs.io/)
[![Status](https://img.shields.io/badge/status-starter%20scaffold-orange.svg)](#project-status)

## Project status

This repository is the initial, security-conscious starter scaffold. It currently includes a minimal Discord application with:

- `/ping` to check bot responsiveness.
- `/about` to identify the bot.
- Environment-based configuration.
- Setup, security, and launch documentation.
- Draft Terms of Service and Privacy Policy pages.

**The full Market Central feature set is not implemented yet.** Add and test the intended commands, moderation behavior, storage, and integrations before describing the bot as production-ready.

## Quick start

Requires Python 3.12 or newer in the supported 3.12 series.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Open `.env`, set `DISCORD_BOT_TOKEN`, and optionally set `DISCORD_GUILD_ID` for fast development command registration. Then run:

```powershell
python bot.py
```

See [the setup guide](docs/SETUP.md) for the complete instructions.

## Documentation

| Document | Purpose |
| --- | --- |
| [Setup](docs/SETUP.md) | Create, configure, and run the bot |
| [Commands](docs/COMMANDS.md) | Starter slash commands |
| [Security](docs/SECURITY.md) | Token handling and least-privilege guidance |
| [Launch checklist](docs/LAUNCH_CHECKLIST.md) | Checks before inviting users |
| [Terms of Service draft](docs/TERMS_OF_SERVICE.md) | Draft that must be completed before publication |
| [Privacy Policy draft](docs/PRIVACY_POLICY.md) | Draft that must match the bot's actual data practices |

## Public documentation site

The `docs/` folder contains a small static website. To publish it with GitHub Pages:

1. Open this repository's **Settings**.
2. Select **Pages**.
3. Under **Build and deployment**, choose **Deploy from a branch**.
4. Select branch `main` and folder `/docs`, then save.

After GitHub Pages finishes publishing, the site will be available at:

`https://akahn30.github.io/Market-Central/`

The legal pages will be at `terms.html` and `privacy.html`. **Do not enter these URLs into Discord until the drafts are completed and accurately describe the deployed bot.**

## Configuration

Copy `.env.example` to `.env`. Never commit `.env`, bot tokens, webhook URLs, private keys, or other credentials.

## Contributing

Open an issue for bugs or feature ideas. Keep changes focused, document new commands, and do not request broad Discord permissions unless a feature genuinely needs them.

## License

No open-source license has been selected yet. All rights are reserved by default until a license is added.
