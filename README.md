# CyberNotify

Monitors a CyberPass van tracker and sends a Telegram notification when its reported city contains the configured target text during either of up to two notification windows.

## Setup

### 1. Create a Telegram Bot

1. Message [@BotFather](https://t.me/BotFather) on Telegram
2. Send `/newbot` and follow the prompts
3. Copy the **bot token**
4. Message your new bot (send anything), then visit `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` to find your **chat ID** in the response JSON under `result[0].message.chat.id`

### 2. Configure environment

```bash
cp .env.example .env
```

Edit `.env` with your values:

| Variable | Description | Default |
|---|---|---|
| `CYBERPASS_USERNAME` | CyberPass login username | *(required)* |
| `CYBERPASS_PASSWORD` | CyberPass login password | *(required)* |
| `TELEGRAM_BOT_TOKEN` | Telegram bot token from BotFather | *(required)* |
| `TELEGRAM_CHAT_ID` | Telegram chat ID(s) to notify — comma-separated for multiple recipients | *(required)* |
| `NOTIFICATION_TEXT` | Optional plain text for the entire alert. Use `{city}`, `{location}`, `{time}` (reported position timestamp) and `{speed}` (value in km/h). | Unset or blank uses the usual alert with city, location, time and speed. |
| `TRACKER_ID` | Tracker ID of the van to monitor | `45540` |
| `TARGET_CITY` | City name to trigger notification (diacritics-insensitive) | `Ghaxaq` |
| `POLL_INTERVAL_SECONDS` | How often to check in seconds | `15` |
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

### 3. Run with Docker

```bash
docker compose up -d
```

Check logs:

```bash
docker compose logs -f
```

### 4. Run without Docker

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
