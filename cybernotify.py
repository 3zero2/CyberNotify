"""CyberNotify — CyberPass van tracker with Telegram notifications."""

import logging
import os
import re
import signal
import threading
import time
import unicodedata
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from datetime import time as clock_time
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv.parser import parse_stream

logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s [%(levelname)s] [%(threadName)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("cybernotify")
log.setLevel(logging.INFO)
# HTTP debug output may contain credentials in request URLs.
logging.getLogger("urllib3").setLevel(logging.ERROR)

BASE_URL = "https://trak.cyberpass.com.mt/APIWeb"


def _worker_log() -> logging.Logger:
    return log.getChild(threading.current_thread().name)


# ── config ───────────────────────────────────────────────────────────────────

def _load_timezone(tz_name: str, source: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except Exception:
        log.warning("Invalid TZ in %r — falling back to 'Europe/Malta'.", source)
        return ZoneInfo("Europe/Malta")


def _load_windows(env: Mapping[str, str]) -> list[tuple[clock_time, clock_time]]:
    windows = []
    for prefix, default_start, default_end in (
        ("NOTIFY_WINDOW", "13:30", "14:30"),
        ("NOTIFY_WINDOW_2", "", ""),
    ):
        start = env.get(f"{prefix}_START", default_start).strip()
        end = env.get(f"{prefix}_END", default_end).strip()
        if prefix == "NOTIFY_WINDOW_2" and not (start or end):
            continue
        try:
            start_time = datetime.strptime(start, "%H:%M").time()
            end_time = datetime.strptime(end, "%H:%M").time()
        except ValueError:
            raise SystemExit(f"Set both {prefix}_START and {prefix}_END to local times in HH:MM format.")
        if end_time < start_time:
            raise SystemExit(f"{prefix}_END must be on the same day and at or after {prefix}_START.")
        windows.append((start_time, end_time))
    windows.sort()
    if len(windows) == 2 and windows[1][0] <= windows[0][1]:
        raise SystemExit("Notification windows overlap. Choose separate times for the two windows.")
    return windows


def load_config(env: Mapping[str, str] | None = None, *, source: str = "environment") -> dict:
    if env is None:
        env = os.environ
    required = ["CYBERPASS_USERNAME", "CYBERPASS_PASSWORD", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]
    missing = [k for k in required if not env.get(k, "").strip()]
    if missing:
        raise SystemExit(f"Missing required env vars: {', '.join(missing)}")
    try:
        tracker_id = int(env.get("TRACKER_ID", "45540"))
        interval = int(env.get("POLL_INTERVAL_SECONDS", "15"))
        days = [int(d) for d in env.get("NOTIFY_DAYS", "0,1,2,3,4").split(",")]
    except ValueError:
        raise SystemExit("Check integers in TRACKER_ID, POLL_INTERVAL_SECONDS and NOTIFY_DAYS.") from None
    if not 0 < interval <= threading.TIMEOUT_MAX:
        raise SystemExit("POLL_INTERVAL_SECONDS must be a positive, supported wait time.")
    if any(day not in range(7) for day in days):
        raise SystemExit("NOTIFY_DAYS must contain weekday numbers from 0 to 6.")
    chats = [cid.strip() for cid in env["TELEGRAM_CHAT_ID"].split(",") if cid.strip()]
    target_city = env.get("TARGET_CITY", "Ghaxaq")
    if not chats or not target_city.strip():
        raise SystemExit("TELEGRAM_CHAT_ID and TARGET_CITY must contain usable values.")
    level = env.get("LOG_LEVEL", "INFO").upper()
    return {
        "username": env["CYBERPASS_USERNAME"],
        "password": env["CYBERPASS_PASSWORD"],
        "telegram_token": env["TELEGRAM_BOT_TOKEN"],
        "notification_text": env.get("NOTIFICATION_TEXT", "").strip(),
        "telegram_chat_ids": chats,
        "tracker_id": tracker_id,
        "target_city": target_city,
        "poll_interval": interval,
        "windows": _load_windows(env),
        "notify_days": days,
        "timezone": _load_timezone(env.get("TZ", "Europe/Malta"), source),
        "log_level": level if level in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"} else "INFO",
    }


def _read_profile(path: Path) -> dict[str, str]:
    # Parse without interpolation or process environment changes. Reject partial files.
    values = {}
    with path.open(encoding="utf-8-sig") as stream:
        for binding in parse_stream(stream):
            if binding.error or (binding.key is not None and binding.value is None):
                raise SystemExit(f"Invalid assignment on line {binding.original.line}.")
            if binding.key is not None:
                values[binding.key] = binding.value
    return values


def load_accounts(directory: Path) -> dict[str, dict]:
    try:
        paths = sorted(directory.iterdir())
    except OSError:
        raise SystemExit("Cannot read ACCOUNTS_DIR.") from None
    accounts = {}
    for path in paths:
        if path.name.startswith(".") or path.suffix != ".env":
            continue
        try:
            if path.is_file():
                accounts[path.stem] = load_config(_read_profile(path), source=path.name)
        except (OSError, UnicodeError):
            log.error("Skipping %r. Cannot read UTF-8 profile.", path.name)
        except SystemExit as exc:
            log.error("Skipping %r. %s", path.name, exc)
    if not accounts:
        raise SystemExit("No valid *.env profiles in ACCOUNTS_DIR.")
    return accounts


# ── helpers ──────────────────────────────────────────────────────────────────

def strip_diacritics(text: str) -> str:
    """Remove combining diacritical marks."""
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if unicodedata.category(c) != "Mn")


def city_matches(position_city: str, target: str) -> bool:
    """Case-insensitive, diacritics-insensitive substring match."""
    return strip_diacritics(target).lower() in strip_diacritics(position_city).lower()


def format_notification(template: str, fields: dict) -> str:
    """Render supported position fields for Telegram's HTML parse mode."""
    body = escape(template, quote=False) if template else (
        "🚐 <b>Van approaching!</b>\n\n"
        "📍 <b>{city}</b> — {location}\n"
        "🕐 {time}\n"
        "💨 {speed} km/h"
    )
    return re.sub(
        r"\{(city|location|time|speed)\}",
        lambda match: escape(str(fields[match[1]]), quote=False),
        body,
    )


def active_window_start(cfg: dict, now: datetime) -> clock_time | None:
    if now.weekday() in cfg["notify_days"]:
        for start, end in cfg["windows"]:
            if start <= now.time() <= end:
                return start
    return None


def seconds_until_next_window(cfg: dict, now: datetime) -> float:
    """Return seconds until the next notify window opens."""
    for day_offset in range(8):  # check up to a week ahead
        day = now.date() + timedelta(days=day_offset)
        if day.weekday() in cfg["notify_days"]:
            for start, _ in cfg["windows"]:
                candidate = datetime.combine(day, start, tzinfo=cfg["timezone"])
                if candidate > now:
                    return (candidate - now).total_seconds()
    return 60.0  # fallback


# ── API calls ────────────────────────────────────────────────────────────────

def login(cfg: dict) -> str:
    """Authenticate and return Session_ID."""
    _worker_log().info("Logging in to CyberPass...")
    resp = requests.get(
        f"{BASE_URL}/Authentication",
        params={
            "Username": cfg["username"],
            "Password": cfg["password"],
            "RememberMe": "true",
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    session_id = data.get("Session_ID")
    if not session_id:
        raise RuntimeError("Login failed — missing session.")
    _worker_log().info("Logged in successfully.")
    return session_id


def fetch_live_data(session_id: str) -> list[dict]:
    """Fetch current positions from LiveData endpoint."""
    params = {
        "Session_ID": session_id,
        "LastUpdate": (datetime.now(timezone.utc) - timedelta(seconds=60)).strftime("%Y-%m-%d %H:%M:%S"),
    }

    resp = requests.get(
        f"{BASE_URL}/LiveData/Select",
        params=params,
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict):
        positions = data.get("ListPosition", [])
        if not isinstance(positions, list):
            _worker_log().warning("Invalid ListPosition type (%s).", type(positions).__name__)
            return []
        return [item for item in positions if isinstance(item, dict)]
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    _worker_log().warning("Unexpected LiveData response type (%s).", type(data).__name__)
    return []


def send_telegram(cfg: dict, message: str) -> None:
    """Send a Telegram message to all configured chat IDs."""
    for chat_id in cfg["telegram_chat_ids"]:
        resp = requests.post(
            f"https://api.telegram.org/bot{cfg['telegram_token']}/sendMessage",
            json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"},
            timeout=15,
        )
        if resp.ok:
            _worker_log().info("Telegram notification sent.")
        else:
            _worker_log().error("Telegram send failed (HTTP %s).", resp.status_code)


# ── main loop ────────────────────────────────────────────────────────────────

def run_account(cfg: dict, stop: threading.Event | None = None) -> None:
    logger = _worker_log()
    logger.setLevel(cfg["log_level"])
    sleep = stop.wait if stop is not None else time.sleep
    session_id: str | None = None
    notified_date = None
    notified_windows: set[clock_time] = set()

    logger.info("CyberNotify started.")
    while stop is None or not stop.is_set():
        try:
            now = datetime.now(tz=cfg["timezone"])
            if notified_date != now.date():
                notified_date = now.date()
                notified_windows.clear()

            # Sleep outside the window
            window_start = active_window_start(cfg, now)
            if window_start is None:
                wait = seconds_until_next_window(cfg, now)
                # Cap the sleep at 5 minutes so we stay responsive
                sleep_time = min(wait, 300)
                logger.info("Outside notify window. Sleeping %.0fs (next window in %.0fs).", sleep_time, wait)
                sleep(sleep_time)
                continue

            if window_start in notified_windows:
                sleep(cfg["poll_interval"])
                continue

            # Ensure we have a session
            if not session_id:
                session_id = login(cfg)

            # Poll live data
            positions = fetch_live_data(session_id)
            logger.debug("Received %d position(s).", len(positions))

            # Find our tracker
            for pos in positions:
                if pos.get("Tracker_ID") != cfg["tracker_id"]:
                    continue

                city = pos.get("Position_CityName", "")
                location = pos.get("Position_LocationName", "")
                pos_time = pos.get("Position_DateTime", "")
                speed = pos.get("Position_Speed", 0)

                if city_matches(city, cfg["target_city"]):
                    message = format_notification(
                        cfg["notification_text"],
                        {"city": city, "location": location, "time": pos_time, "speed": speed},
                    )
                    send_telegram(cfg, message)
                    notified_windows.add(window_start)
                    logger.info("Cooldown set for the current window.")
                break  # only check our tracker

        except requests.exceptions.HTTPError as e:
            if e.response is not None and e.response.status_code in (401, 403):
                logger.warning("Session expired — re-authenticating.")
                session_id = None
            else:
                status = e.response.status_code if e.response is not None else "unknown"
                logger.error("CyberPass HTTP error (%s).", status)
        except requests.exceptions.RequestException as e:
            logger.error("Network error (%s).", type(e).__name__)
            session_id = None  # force re-login on next iteration
        except Exception as e:
            logger.error("Unexpected error (%s).", type(e).__name__)

        sleep(cfg["poll_interval"])


def run_accounts(accounts: dict[str, dict], stop: threading.Event) -> None:
    """Run one independent polling loop per profile until shutdown."""
    workers = []
    try:
        for name, cfg in accounts.items():
            if stop.is_set():
                break
            label = name if name.isprintable() else repr(name)
            worker = threading.Thread(target=run_account, name=label, args=(cfg, stop))
            worker.start()
            workers.append(worker)
        for worker in workers:
            worker.join()
    except BaseException:
        # Wake sleeping threads on Ctrl-C or a failure to start another thread.
        stop.set()
        for worker in workers:
            worker.join()
        raise


def main() -> None:
    directory = os.environ.get("ACCOUNTS_DIR")
    if directory is None:
        run_account(load_config())
        return
    if not directory.strip():
        raise SystemExit("ACCOUNTS_DIR must name a directory.")
    accounts = load_accounts(Path(directory))
    stop = threading.Event()
    previous = signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        run_accounts(accounts, stop)
    finally:
        signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    main()
