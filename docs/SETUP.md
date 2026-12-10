# Setup

## 1. Create the Discord application

1. Open the [Discord Developer Portal](https://discord.com/developers/applications).
2. Select the Market Central application.
3. Open **Bot** and create or reset the bot token if needed.
4. Copy the token into your local `.env` file. Never paste it into GitHub, chat, screenshots, or source code.
5. Under **Installation**, configure the install contexts and scopes required by the features you actually plan to use.

For this starter, the bot uses Discord's default gateway intents and application commands. It does not need the privileged Message Content, Members, or Presence intents.

## 2. Install locally

Install Python 3.12, clone this repository, and run:

```powershell
git clone https://github.com/akahn30/Market-Central.git
cd Market-Central
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` and replace the sample token:

```dotenv
DISCORD_BOT_TOKEN=your_real_bot_token
DISCORD_GUILD_ID=your_test_server_id
```

The guild ID is optional. Set it while developing so slash commands are registered to one test server. Leave it blank to register commands globally.

## 3. Invite the bot

In the Developer Portal, open **Installation** and create an install link with the scopes and permissions needed for the current features:

- Scope: `bot`
- Scope: `applications.commands`
- Bot permissions: no additional permissions are needed for the starter's `/ping` and `/about` commands.

Do not grant Administrator as a shortcut. Add only the permissions required by a specific, implemented feature.

## 4. Run and test

```powershell
python bot.py
```

In the test server, run `/ping` and `/about`. Confirm the bot is online and commands respond.

## 5. Deployment

For a hosted deployment, add `DISCORD_BOT_TOKEN` as a secret or environment variable in the hosting provider. Add `DISCORD_GUILD_ID` only if guild-scoped command sync is intended. Do not upload your local `.env` file.

Use a process manager or the provider's worker/service process configuration to keep the bot running. Review logs for startup errors, command-sync errors, and gateway disconnects.

## Troubleshooting

- **Login failed:** verify the token in the Developer Portal and replace it if it was reset.
- **Commands do not appear:** check the install scopes, server installation, and `DISCORD_GUILD_ID`. Global command registration can take time to propagate.
- **Missing permissions:** grant only the specific permission required by the command.
- **Intent errors:** this starter does not enable privileged intents. Only enable one in the Developer Portal and code if a future feature truly requires it.
