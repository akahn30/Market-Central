# Contributing

Thanks for helping improve Market Central.

## Before opening a change

- Open an issue for significant bugs or feature ideas.
- Keep pull requests focused and explain the user-facing impact.
- Never include real tokens, webhook URLs, user data, or production secrets.
- For commands that need permissions or data, explain why and document the behavior.

## Local checks

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m compileall -q bot.py
```

## Pull requests

Include a summary, testing performed, any required Discord permission or intent changes, and documentation updates. Do not claim a feature is complete unless it has been tested in a Discord test server.
