# Telegram Daily Phrase Bot

Sends one phrase image per day at 10:00 Moscow time. The first image is sent immediately when the user sends `/start`.

## Files
- `bot.py` – Telegram bot + scheduler + image renderer
- `phrases.txt` – one phrase per line (numbered lines are OK)
- `requirements.txt` – dependencies
- `deploy/telegram-phrases.service` – example systemd unit

## Setup (VPS)
1. Create a bot with BotFather and get `TELEGRAM_BOT_TOKEN`.
2. Upload this repo to your VPS.
3. Install dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

4. Set environment variables:

```bash
export TELEGRAM_BOT_TOKEN="<your token>"
export BOT_TIMEZONE="Europe/Moscow"      # default
export SEND_HOUR="10"                    # default
export SEND_MINUTE="0"                   # default
```

5. Run the bot:

```bash
python bot.py
```

## systemd (recommended)
1. Edit `deploy/telegram-phrases.service` with your paths and token.
2. Copy it to `/etc/systemd/system/telegram-phrases.service`.
3. Enable and start:

```bash
sudo systemctl daemon-reload
sudo systemctl enable telegram-phrases.service
sudo systemctl start telegram-phrases.service
sudo systemctl status telegram-phrases.service
```

## Phrase file format
`phrases.txt` can be either plain phrases:

```
People with laugh lines.
Fresh-cut fruit.
Classic Disney movies.
```

Or numbered phrases (numbers will be stripped automatically):

```
1. People with laugh lines.
2. Fresh-cut fruit.
3. Classic Disney movies.
```

## Commands
- `/start` – subscribe and receive today’s phrase immediately
- `/status` – see progress
- `/stop` – unsubscribe
