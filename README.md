# CyberNotify

CyberNotify monitors one or more CyberPass accounts in one container. Each account tracks one van and sends Telegram alerts when the reported city contains the configured text during either of up to two notification windows.

For one account, keep using `.env` and `docker compose up -d`. For multiple accounts, follow [the profile setup](#multiple-accounts-in-one-container).

## Multiple accounts in one container

1. Create an `accounts/` directory next to [docker-compose.accounts.yml](docker-compose.accounts.yml). Copy each existing deployment's `.env` there under a distinct filename such as `alpha.env` or `beta.env`. For new accounts, copy [.env.example](.env.example) once per account and fill in the [settings](#2-configure-environment).
2. Check each file's credentials, tracker, target city, schedule and Telegram settings. When sharing a Telegram chat, a distinct `NOTIFICATION_TEXT` in each file helps identify the alert. Use neutral filenames because the names appear in logs. Keep these files private.
3. Stop the old containers before switching to avoid duplicate alerts. Ideally switch outside all active windows. Run these commands from the repository root.

```bash
docker compose -f docker-compose.accounts.yml up -d --build
docker compose -f docker-compose.accounts.yml logs -f
```

This standalone Compose file builds the local source and mounts `./accounts` read-only. It sets `ACCOUNTS_DIR=/app/accounts`. No root `.env` is required. To run locally after installing the requirements, use `ACCOUNTS_DIR=./accounts python cybernotify.py`.

CyberNotify starts one thread per valid profile. There is no fixed account limit. Each thread has its own CyberPass session, poll interval, schedule, log level and cooldown. Windows can overlap across accounts. More profiles use more threads and make more requests.

- Only non-hidden `*.env` files directly inside the directory are loaded. Keep backups elsewhere. Use UTF-8 and literal values. Quoting and comments are supported. Shell variables such as `${NAME}` are left as written. Each file uses its own settings and the defaults below, with no inheritance from other profiles or the process environment.
- Check the startup logs for skipped profiles. A configuration error in one profile lets the others start. An unreadable directory or zero valid profiles stops startup. A failed login retries independently during that account's window.
- After adding, removing or editing files, run `docker compose -f docker-compose.accounts.yml restart`. Restarting clears **all** in-memory cooldowns and can repeat alerts in an active window.

## Setup

### 1. Create a Telegram Bot

1. Message [@BotFather](https://t.me/BotFather) on Telegram
2. Send `/newbot` and follow the prompts
3. Copy the **bot token**
4. Message your new bot (send anything), then visit `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` to find your **chat ID** in the response JSON under `result[0].message.chat.id`

### 2. Configure environment

For one account, create the environment file in the project root.

```bash
cp .env.example .env
```

Use these settings in `.env` or in each profile.

| Variable | Description | Default |
|---|---|---|
| `CYBERPASS_USERNAME` | CyberPass login username | *(required)* |
| `CYBERPASS_PASSWORD` | CyberPass login password | *(required)* |
| `TELEGRAM_BOT_TOKEN` | Telegram bot token from BotFather | *(required)* |
| `TELEGRAM_CHAT_ID` | Telegram chat ID(s) to notify — comma-separated for multiple recipients | *(required)* |
| `NOTIFICATION_TEXT` | Optional plain text for the entire alert. Use `{city}`, `{location}`, `{time}` (reported position timestamp) and `{speed}` (value in km/h). | Unset or blank uses the usual alert with city, location, time and speed. |
| `TRACKER_ID` | Tracker ID of the van to monitor | `45540` |
| `TARGET_CITY` | City name to trigger notification (diacritics-insensitive) | `Ghaxaq` |
| `POLL_INTERVAL_SECONDS` | Positive integer seconds to wait between polls | `15` |
| `NOTIFY_WINDOW_START` | Start of notification window (24h) | `13:30` |
| `NOTIFY_WINDOW_END` | End of notification window (24h) | `14:30` |
| `NOTIFY_WINDOW_2_START`, `NOTIFY_WINDOW_2_END` | Start and end of an optional second window (24h) | Disabled when both are unset or blank |
| `NOTIFY_DAYS` | Days to monitor (0=Mon … 4=Fri) | `0,1,2,3,4` |
| `TZ` | IANA timezone for notification windows, weekdays and daily cooldown | `Europe/Malta` |
| `LOG_LEVEL` | Log verbosity level | `INFO` |

For example, to add a morning window alongside the default afternoon window, set both values in `.env`:

```dotenv
NOTIFY_WINDOW_2_START=07:00
NOTIFY_WINDOW_2_END=08:00
```

Enter both windows in 24-hour local time for `TZ`. With `TZ=Europe/Malta`, a `07:00` start follows the Malta clock year-round, including daylight-saving changes. Both windows use `NOTIFY_DAYS`. Each must start and end on the same local day. Their times can be configured in either order and must be separate, including their endpoints.

### 3. Run one account with Docker

```bash
docker compose up -d
```

Check logs:

```bash
docker compose logs -f
```

### 4. Run one account without Docker

```bash
pip install -r requirements.txt
# Export the settings into the process environment before starting
python cybernotify.py
```

## How it works

1. During an active window, the worker authenticates with CyberPass when it needs a session and requests positions. Each SELECT request sets `LastUpdate` to the current UTC time minus 60 seconds. Telegram’s `{time}` displays the returned `Position_DateTime` as supplied by CyberPass.
2. It checks the first record for the configured tracker. A city substring match triggers a Telegram send attempt to each configured chat. This also applies if the first observed position is already in the city.
3. When the send function returns, the worker suppresses further alerts for that window on that local date. A match in a later window can trigger another alert. An HTTP rejection can still activate the window's cooldown. Restarting the process clears it.
4. The worker sleeps between polls and outside the window. CyberPass HTTP 401 or 403 clears the session so the next eligible poll can log in again.

City matching ignores case and strips combining marks. For example, `cafe` matches `Café`. A letter with a stroke, such as `ħ`, remains distinct from `h`.

For the polling sequence, deployment and failure handling, see the [architecture reference](docs/ARCHITECTURE.md). The [technical review](docs/TECHNICAL_REVIEW.md) records known limitations and the scope of the offline tests.
