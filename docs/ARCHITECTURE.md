# CyberNotify architecture

The onboarding baseline is commit `a63e1fd` (tag `0.7`). This reference also covers the configurable notification text added since that baseline. The school-van alert uses the city supplied by CyberPass as a proxy for proximity. There is no home coordinate, radius, distance calculation, speed threshold or previous-position comparison. The first observation of a van already in the target city can trigger a message.

## System and repository

One foreground Python process performs scheduling, authentication, polling, selection and delivery in sequence. It needs outbound HTTPS access in service. The repository defines no inbound listener, web framework, database, job queue, cron job or separate notification worker.

| File | Responsibility |
|---|---|
| [cybernotify.py](../cybernotify.py) | Executable module. Import configures standard-library logging. Running the module as a script calls `main()`. |
| [test_cybernotify.py](../test_cybernotify.py) | Mocked HTTP tests for response parsing and Telegram fan-out. |
| [requirements.txt](../requirements.txt) | One direct Python dependency, `requests>=2.31,<3`. Time, logging, Unicode normalization and IANA zone lookup use the standard library. |
| [README.md](../README.md), [.env.example](../.env.example), [.gitignore](../.gitignore) | Operator setup, environment template and exclusion of the local `.env` from Git. |
| [Dockerfile](../Dockerfile), [docker-compose.yml](../docker-compose.yml) | Python runtime image and single-service deployment using the published image. |
| [.github/workflows/release.yml](../.github/workflows/release.yml) | Builds and publishes release images and their provenance. |

## Execution and data flow

```mermaid
flowchart TD
    A[Load config once] --> B[Read local date and clear old cooldown]
    B --> C{Inside an allowed window?}
    C -->|No| D[Sleep until next start or five minutes]
    D --> B
    C -->|Yes| E{Already notified in this window today?}
    E -->|Yes| S[Sleep poll interval]
    E -->|No| F[Log in if session absent]
    F --> G[Fetch and unwrap LiveData]
    G --> H{First record for tracker contains target city?}
    H -->|No match or no record| S
    H -->|Yes| I[POST message to each Telegram chat in order]
    I -->|Helper returns normally| J[Mark window notified for local date]
    J --> S
    S --> B
```

1. **Start and schedule.** `load_config()` reads the process environment. `main()` starts with no session and an empty set of notified windows. Each iteration reads the configured local time once, clears the set when the date changes and calls `active_window_start()` to identify the current window. Weekdays are Python weekday numbers (Monday 0 through Sunday 6). Start and end are on the same local date, both at second zero. The end instant is inclusive. The rest of the end minute is outside the window.
2. **Wait.** Outside the window, `seconds_until_next_window()` examines today through seven days ahead for an allowed start strictly in the future. If none qualifies it returns 60 seconds. The loop sleeps at most 300 seconds before rechecking. Inside a window, a cooldown for that window today skips all network calls and sleeps one poll interval. Otherwise the worker polls immediately. Normal and recovered-error iterations sleep the configured interval *after* the work finishes.
3. **Authenticate.** `login()` calls the CyberPass HTTPS `GET /APIWeb/Authentication` endpoint with `Username`, `Password` and `RememberMe=true` as query parameters (30-second request timeout). It raises on unsuccessful HTTP status and expects a JSON object with a nonempty `Session_ID`. The process reuses the session across polls and days until an error clears it or the process exits.
4. **Read positions.** `fetch_live_data()` calls `GET /APIWeb/LiveData/Select` with `Session_ID` and `LastUpdate` (30-second timeout). Every call computes a fresh query timestamp from naive process-local `datetime.now()` minus **3,603 seconds**, formatted as `YYYY-MM-DD HH:MM:SS`. The function receives a timezone argument but does not use it. It raises on unsuccessful HTTP status and parses the JSON. It accepts a top-level list or an object containing a `ListPosition` list, keeps only dictionary records and retains their order. A missing list yields an empty result. An invalid list or unexpected top-level type yields an empty result with a warning. Heartbeats, the returned update marker and other metadata are ignored.
5. **Select and match.** The loop compares each `Tracker_ID` directly to the configured integer. It stops after the first equal ID even if the city fails the match. `city_matches()` applies Unicode NFKD, removes combining characters of category `Mn`, lowercases both strings and tests whether the target occurs anywhere in `Position_CityName`. Letters such as `ħ` retain their stroke. The worker does not check coordinates, ordering or sample age. A missing city defaults to an empty string. A null or non-string city can raise during normalization.
6. **Deliver.** By default the HTML message includes the reported city, location label, position timestamp and speed (labelled km/h). Missing location and timestamp fields default to empty strings and missing speed to zero. Setting `NOTIFICATION_TEXT` replaces the entire body with plain text that can include `{city}`, `{location}`, `{time}` and `{speed}`. Each placeholder uses the selected record. The formatter escapes custom text and inserted values for display in Telegram. `send_telegram()` makes one synchronous HTTPS POST to Telegram's Bot API `sendMessage` per configured chat in order (15-second timeout each). The token is in the request path. The JSON body contains `chat_id`, `text` and `parse_mode="HTML"`. The helper checks `resp.ok`, logs the result, and continues after an unsuccessful HTTP response. A raised transport exception interrupts the sequence.
7. **Record cooldown.** When the helper returns normally, `main()` records the active window’s start time in the set for the local date captured at the start of the iteration, including when every POST was rejected. Each window can trigger independently. A raised exception skips this assignment. There is no per-recipient acknowledgement, delivery record or durable position history. Each process restart or additional instance begins with empty state.

## Configuration and runtime

| Environment variable | Use and defaults |
|---|---|
| `CYBERPASS_USERNAME`, `CYBERPASS_PASSWORD` | Required login values. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Required bot credential and recipient setting. The latter splits on commas, trims whitespace and drops empty entries while preserving order and repeated values. |
| `NOTIFICATION_TEXT` | Optional plain-text replacement for the full alert. Unset, empty or whitespace-only values use the built-in message. |
| `TRACKER_ID`, `TARGET_CITY` | Integer selector and city substring. Deployment-specific defaults are present in the source and template. Set the intended pair explicitly for a deployment. |
| `POLL_INTERVAL_SECONDS` | Integer sleep duration, default 15. |
| `NOTIFY_WINDOW_START`, `NOTIFY_WINDOW_END` | Local 24-hour times, default 13:30 through 14:30. Overnight windows are unsupported. |
| `NOTIFY_WINDOW_2_START`, `NOTIFY_WINDOW_2_END` | Optional second window on the same weekdays and timezone. Leave both blank or unset to disable it. Startup validates both windows and rejects overlap, including shared endpoints. |
| `NOTIFY_DAYS` | Comma-separated integers, default Monday through Friday. |
| `TZ` | IANA timezone for scheduling and cooldown, default `Europe/Malta`. Invalid names log a warning and fall back to that zone. The fallback itself needs installed zone data. |
| `LOG_LEVEL` | Read at import. Accepts DEBUG, INFO, WARNING, ERROR and CRITICAL case-insensitively. Defaults and unrecognized values resolve to INFO. |

**Local execution.** Use a Python environment with Requests and IANA timezone data. The repository's runtime reference is Python 3.12. Export settings before running `python cybernotify.py`. The script reads `os.environ` and has no dotenv loader. The README covers setup and the command for following Compose logs.

**Container execution.** The Python 3.12 slim image installs OS `tzdata` and the Python requirements, copies the worker into `/app` and starts `python -u cybernotify.py`. Compose loads `.env`, uses the GHCR `latest` image and applies `restart: unless-stopped`. A Compose launch runs the published image, so local source edits require a separate build to exercise them. No ports, volumes or health check are declared. Runtime state lasts only for the process lifetime.

**Release.** Publishing a GitHub release triggers an Ubuntu runner with QEMU and Buildx. It logs in to GHCR with the workflow token, derives tags and labels with Docker metadata-action, builds and pushes Linux amd64, arm64 and arm/v7 images, then attests the resulting digest. The workflow has no test step. A release does not itself update a running Compose container.

## Failure handling and observability

| Signal | Current behavior |
|---|---|
| Startup configuration failure | Missing required variables cause `SystemExit` naming the variables. Invalid integer conversions can raise before that check. Startup is outside the loop's recovery block. |
| CyberPass HTTP 401 or 403 | Clear the session, sleep, then authenticate on the next eligible poll. Other HTTP status exceptions log an error and retain the current session. |
| Requests exception other than the handled HTTP status errors | Log and clear the session. A Telegram transport failure also reaches this path, forcing a CyberPass login on the next eligible poll. |
| Other exception inside the loop | Log a traceback, preserve current state and sleep before retry. The final poll-interval sleep itself is outside the exception handler. |
| Empty/unknown payload or absent tracker | No alert. The next eligible iteration tries again. A successful empty response does not trigger reauthentication. |
| Telegram HTTP rejection | Log the chat, status and response text, then try the next chat. Normal helper return still activates cooldown. |

The standard logging handler writes timestamped output to stderr. INFO includes the configured tracker and city, part of the session identifier, the selected position details and recipient IDs. DEBUG includes the full LiveData parameters and every returned position. Logged request exceptions may include sensitive URL components. There is no application-defined log retention, redaction, success metric or last-good-position health signal. See the [technical review](TECHNICAL_REVIEW.md) for the resulting risks.

## Architectural history

The following changes are visible in local Git history. The upstream service contract and actual production configuration are outside that evidence.

| Commit(s) | Decision visible in the change |
|---|---|
| `8193255` | Introduced a single Python poller, city-based detection, Telegram delivery and daily in-memory suppression. |
| `4b9ea1f`, `8364dbc` | Switched Compose to a published GHCR image and added multi-architecture builds. |
| `68a2eb5`, `9b91755`, `cb2377f` | Added explicit timezone data and zone-aware scheduling, handled non-record list items and added wrapped LiveData support alongside the original list shape. |
| `5f5c7cb`, `47f64b3`, `2739cc4`, `f6f2544` | Replaced a fixed query timestamp with a moving lookback, briefly used the passed timezone, returned to process-local time and increased the lookback from 3 to 3,603 seconds. The current code does not establish which timezone the provider expects. |
| `702774b`, `9b078ae`, `08986ac` | Made logging configurable, restricted accepted levels and moved detailed request logging to DEBUG. |
| `16fe886` | Extended the existing recipient variable to accept comma-separated chats with sequential sends. The daily marker remains shared by the batch. |
