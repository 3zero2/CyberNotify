"""Offline tests for CyberNotify workers and Telegram notifications."""

import os
import threading
from collections import Counter
from contextlib import suppress
from datetime import datetime, time
from unittest.mock import MagicMock, call, patch
from zoneinfo import ZoneInfo

import pytest
import requests

from cybernotify import (
    active_window_start, fetch_live_data, load_accounts, load_config, main,
    run_accounts, seconds_until_next_window, send_telegram,
)


TZ = ZoneInfo("Europe/Malta")
TEST_ENV = {
    "CYBERPASS_USERNAME": "test-user", "CYBERPASS_PASSWORD": "test-password",
    "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "111",
    "TRACKER_ID": "123", "TARGET_CITY": "Town",
}
MORNING_WINDOW = {"NOTIFY_WINDOW_2_START": "07:00", "NOTIFY_WINDOW_2_END": "08:00"}


def _mock_response(json_data):
    resp = MagicMock()
    resp.json.return_value = json_data
    resp.raise_for_status = MagicMock()
    return resp


@patch("cybernotify.requests.get")
def test_last_update_uses_utc_in_winter_and_summer(mock_get):
    mock_get.return_value = _mock_response([])
    for local_now, expected in [
        (datetime(2026, 1, 12, 7, 30, tzinfo=TZ), "2026-01-12 06:29:00"),
        (datetime(2026, 7, 13, 7, 30, tzinfo=TZ), "2026-07-13 05:29:00"),
    ]:
        with patch("cybernotify.datetime") as clock:
            clock.now.side_effect = lambda tz: local_now.astimezone(tz)
            fetch_live_data("fake-session")
        assert mock_get.call_args.kwargs["params"]["LastUpdate"] == expected


@patch("cybernotify.requests.get")
def test_dict_response_extracts_list_position(mock_get):
    """API returns a dict with ListPosition — should extract position items."""
    mock_get.return_value = _mock_response({
        "LastUpdate": "2026-03-10 14:12:20",
        "ListPosition": [
            {"Tracker_ID": 123, "Position_CityName": "Ghaxaq"},
        ],
        "ListHeartbeat": [{"Tracker_ID": 123, "Heartbeat_State": 2}],
    })
    result = fetch_live_data("fake-session")
    assert result == [{"Tracker_ID": 123, "Position_CityName": "Ghaxaq"}]


@patch("cybernotify.requests.get")
def test_dict_response_empty_list_position(mock_get):
    """API returns a dict with empty ListPosition — should return empty list."""
    mock_get.return_value = _mock_response({
        "LastUpdate": "2026-03-10 14:12:20",
        "ListPosition": [],
        "ListHeartbeat": [{"Tracker_ID": 123}],
        "NoNewData": True,
    })
    result = fetch_live_data("fake-session")
    assert result == []


@patch("cybernotify.requests.get")
def test_dict_response_missing_list_position(mock_get):
    """API returns a dict without ListPosition key — should return empty list."""
    mock_get.return_value = _mock_response({
        "LastUpdate": "2026-03-10 14:12:20",
        "ListHeartbeat": [{"Tracker_ID": 123}],
    })
    result = fetch_live_data("fake-session")
    assert result == []


@patch("cybernotify.requests.get")
def test_list_response_still_works(mock_get):
    """Backward compat: if API returns a plain list, it should still work."""
    mock_get.return_value = _mock_response([
        {"Tracker_ID": 456, "Position_CityName": "Valletta"},
    ])
    result = fetch_live_data("fake-session")
    assert result == [{"Tracker_ID": 456, "Position_CityName": "Valletta"}]


@patch("cybernotify.requests.get")
def test_unexpected_type_returns_empty(mock_get):
    """API returns an unexpected type — should return empty list."""
    mock_get.return_value = _mock_response("unexpected string")
    result = fetch_live_data("fake-session")
    assert result == []


# ── send_telegram tests ───────────────────────────────────────────────────────

def _make_ok_response():
    resp = MagicMock()
    resp.ok = True
    return resp


def _make_error_response(status_code=400, text="Bad Request"):
    resp = MagicMock()
    resp.ok = False
    resp.status_code = status_code
    resp.text = text
    return resp


@patch("cybernotify.requests.post")
def test_send_telegram_single_chat_id(mock_post):
    """send_telegram sends to a single configured chat ID."""
    mock_post.return_value = _make_ok_response()
    cfg = {"telegram_token": "test-token", "telegram_chat_ids": ["111"]}
    send_telegram(cfg, "hello")
    mock_post.assert_called_once_with(
        "https://api.telegram.org/bottest-token/sendMessage",
        json={"chat_id": "111", "text": "hello", "parse_mode": "HTML"},
        timeout=15,
    )


@patch("cybernotify.requests.post")
def test_send_telegram_multiple_chat_ids(mock_post):
    """send_telegram sends to every chat ID in the list."""
    mock_post.return_value = _make_ok_response()
    cfg = {"telegram_token": "test-token", "telegram_chat_ids": ["111", "222", "333"]}
    send_telegram(cfg, "hello")
    assert mock_post.call_count == 3
    mock_post.assert_has_calls([
        call(
            "https://api.telegram.org/bottest-token/sendMessage",
            json={"chat_id": "111", "text": "hello", "parse_mode": "HTML"},
            timeout=15,
        ),
        call(
            "https://api.telegram.org/bottest-token/sendMessage",
            json={"chat_id": "222", "text": "hello", "parse_mode": "HTML"},
            timeout=15,
        ),
        call(
            "https://api.telegram.org/bottest-token/sendMessage",
            json={"chat_id": "333", "text": "hello", "parse_mode": "HTML"},
            timeout=15,
        ),
    ])


@patch("cybernotify.requests.post")
def test_send_telegram_no_chat_ids(mock_post):
    """send_telegram does nothing when chat ID list is empty."""
    cfg = {"telegram_token": "test-token", "telegram_chat_ids": []}
    send_telegram(cfg, "hello")
    mock_post.assert_not_called()


@patch("cybernotify.requests.post")
def test_send_telegram_partial_failure(mock_post):
    """send_telegram continues sending to remaining IDs after a failure."""
    mock_post.side_effect = [_make_error_response(), _make_ok_response()]
    cfg = {"telegram_token": "test-token", "telegram_chat_ids": ["111", "222"]}
    send_telegram(cfg, "hello")
    assert mock_post.call_count == 2


def test_notification_text_at_delivery():
    position = {
        "Tracker_ID": 123, "Position_CityName": "Town", "Position_LocationName": "Stop",
        "Position_DateTime": "13:45", "Position_Speed": 20,
    }
    default = "🚐 <b>Van approaching!</b>\n\n📍 <b>Town</b> — Stop\n🕐 13:45\n💨 20 km/h"
    for settings, expected in [
        ({}, default),
        ({"NOTIFICATION_TEXT": "  "}, default),
        ({"NOTIFICATION_TEXT": "Van <5 min away & approaching"}, "Van &lt;5 min away &amp; approaching"),
        (
            {"NOTIFICATION_TEXT": "{city} — {location}\n{time} at {speed} km/h"},
            "Town — Stop\n13:45 at 20 km/h",
        ),
    ]:
        with (
            patch.dict("os.environ", {**TEST_ENV, **settings}, clear=True),
            patch("cybernotify.datetime", wraps=datetime) as clock,
            patch("cybernotify.login", return_value="fake-session"),
            patch("cybernotify.fetch_live_data", return_value=[position]),
            patch("cybernotify.requests.post", return_value=_make_ok_response()) as post,
            patch("cybernotify.time.sleep", side_effect=StopIteration),
        ):
            clock.now.return_value = datetime(2024, 1, 8, 14, tzinfo=TZ)
            with suppress(StopIteration):
                main()
            post.assert_called_once()
            assert post.call_args.kwargs["json"]["text"] == expected


def test_window_schedule():
    with patch.dict("os.environ", TEST_ENV, clear=True):
        assert load_config()["windows"] == [(time(13, 30), time(14, 30))]
    with patch.dict("os.environ", {**TEST_ENV, **MORNING_WINDOW}, clear=True):
        cfg = load_config()
    for hour, minute, second, expected in [
        (6, 59, 59, None), (7, 0, 0, time(7)), (8, 0, 0, time(7)),
        (8, 0, 1, None), (13, 30, 0, time(13, 30)), (14, 30, 0, time(13, 30)),
        (14, 30, 1, None),
    ]:
        now = datetime(2024, 1, 8, hour, minute, second, tzinfo=TZ)
        assert active_window_start(cfg, now) == expected
    saturday = datetime(2024, 1, 13, 7, tzinfo=TZ)
    assert active_window_start(cfg, saturday) is None
    assert seconds_until_next_window(cfg, saturday) == 48 * 3600
    assert seconds_until_next_window(cfg, datetime(2024, 1, 8, 6, tzinfo=TZ)) == 3600
    assert seconds_until_next_window(cfg, datetime(2024, 1, 8, 13, tzinfo=TZ)) == 1800


def test_invalid_second_window():
    for settings in [
        {"NOTIFY_WINDOW_2_START": "07:00"}, {"NOTIFY_WINDOW_2_END": "08:00"},
        {**MORNING_WINDOW, "NOTIFY_WINDOW_2_END": "25:00"},
        {**MORNING_WINDOW, "NOTIFY_WINDOW_2_END": "06:00"},
        {**MORNING_WINDOW, "NOTIFY_WINDOW_2_END": "13:30"},
    ]:
        with patch.dict("os.environ", {**TEST_ENV, **settings}, clear=True):
            try:
                load_config()
            except SystemExit as exc:
                assert "window" in str(exc).lower()
            else:
                raise AssertionError(f"Accepted invalid window settings: {settings}")


def test_cooldown_per_window_and_local_date():
    times = [
        datetime(2024, 1, 8, 7, 30, tzinfo=TZ),
        datetime(2024, 1, 8, 7, 31, tzinfo=TZ),
        datetime(2024, 1, 8, 11, tzinfo=TZ),
        datetime(2024, 1, 8, 14, tzinfo=TZ),
        datetime(2024, 1, 8, 14, 1, tzinfo=TZ),
        datetime(2024, 1, 9, 7, 30, tzinfo=TZ),
    ]
    position = {"Tracker_ID": 123, "Position_CityName": "Town"}
    with (
        patch.dict("os.environ", {**TEST_ENV, **MORNING_WINDOW}, clear=True),
        patch("cybernotify.datetime", wraps=datetime) as clock,
        patch("cybernotify.login", return_value="fake-session") as login,
        patch("cybernotify.fetch_live_data", return_value=[position]) as fetch,
        patch("cybernotify.requests.post", return_value=_make_error_response()) as post,
        patch("cybernotify.time.sleep"),
    ):
        clock.now.side_effect = [*times, KeyboardInterrupt]
        with suppress(KeyboardInterrupt):
            main()
        login.assert_called_once()
        assert fetch.call_count == post.call_count == 3


def _write_profile(path, **overrides):
    settings = {**TEST_ENV, **overrides}
    path.write_text("\n".join(f"{key}={value}" for key, value in settings.items()), encoding="utf-8")


def test_profiles_are_self_contained(tmp_path):
    _write_profile(
        tmp_path / "alpha.env", TZ="UTC", NOTIFY_DAYS="1,3", **MORNING_WINDOW,
        TELEGRAM_CHAT_ID="first, second  # two recipients", LOG_LEVEL="debug",
        NOTIFICATION_TEXT='"Literal ${TARGET_CITY} #1: {city}"',
    )
    _write_profile(tmp_path / "beta.env")
    _write_profile(tmp_path / ".hidden.env")
    _write_profile(tmp_path / "backup.env.old")
    (tmp_path / "nested.env").mkdir()
    env = {"ACCOUNTS_DIR": str(tmp_path), "TZ": "UTC", "TARGET_CITY": "Elsewhere"}
    with patch.dict(os.environ, env, clear=True), patch("cybernotify.run_accounts") as start:
        before = os.environ.copy()
        main()
        assert os.environ == before
    start.assert_called_once()
    accounts, _ = start.call_args.args
    assert set(accounts) == {"alpha", "beta"}
    alpha = accounts["alpha"]
    assert alpha["timezone"] == ZoneInfo("UTC")
    assert alpha["notify_days"] == [1, 3]
    assert alpha["windows"] == [(time(7), time(8)), (time(13, 30), time(14, 30))]
    assert alpha["telegram_chat_ids"] == ["first", "second"]
    assert alpha["notification_text"] == "Literal ${TARGET_CITY} #1: {city}"
    assert alpha["log_level"] == "DEBUG"
    assert accounts["beta"] == load_config(TEST_ENV)


def test_invalid_profiles_are_skipped_without_environment_fallback(tmp_path, caplog):
    with (
        patch.dict(os.environ, {**TEST_ENV, "ACCOUNTS_DIR": str(tmp_path)}, clear=True),
        patch("cybernotify.run_accounts") as start,
        patch("cybernotify.run_account") as single,
    ):
        with pytest.raises(SystemExit, match="No valid"):
            main()
        (tmp_path / "missing.env").write_text("TRACKER_ID=123")
        _write_profile(tmp_path / "bad.env", TRACKER_ID="private-invalid-value")
        _write_profile(tmp_path / "partial.env", NOTIFICATION_TEXT='"unclosed')
        _write_profile(tmp_path / "interval.env", POLL_INTERVAL_SECONDS="0")
        _write_profile(tmp_path / "window.env", NOTIFY_WINDOW_2_END="09:00")
        with pytest.raises(SystemExit, match="No valid"):
            main()
        start.assert_not_called()
        single.assert_not_called()
        _write_profile(tmp_path / "valid.env")
        assert list(load_accounts(tmp_path)) == ["valid"]
    assert "private-invalid-value" not in caplog.text
    assert "missing.env" in caplog.text and "CYBERPASS_USERNAME" in caplog.text
    with pytest.raises(SystemExit, match="Cannot read"):
        load_accounts(tmp_path / "absent")


def test_concurrent_accounts_isolate_sessions_cooldowns_and_delivery(tmp_path, caplog):
    names = ("alpha", "beta", "gamma")
    for index, name in enumerate(names):
        _write_profile(
            tmp_path / f"{name}.env", CYBERPASS_USERNAME=f"user-{name}",
            TELEGRAM_BOT_TOKEN=f"token-{name}", TELEGRAM_CHAT_ID=f"recipient-{name}",
            TRACKER_ID=str(100 + index), TARGET_CITY=f"Town-{name}",
            POLL_INTERVAL_SECONDS=str(10 + index), NOTIFICATION_TEXT=f"{name} {{city}}",
            LOG_LEVEL="DEBUG",
        )
    accounts = load_accounts(tmp_path)
    stop = threading.Event()
    waits = {name: [] for name in names}
    logins = {name: [] for name in names}
    sessions = {name: [] for name in names}
    # All three threads must finish each iteration before any worker polls again.
    def finish_round():
        if len(waits["alpha"]) == 3:
            stop.set()

    barrier = threading.Barrier(len(names), action=finish_round, timeout=5)

    def wait(seconds):
        name = threading.current_thread().name
        waits[name].append(seconds)
        barrier.wait()

    def get(url, params, timeout):
        name = threading.current_thread().name
        if url.endswith("/Authentication"):
            logins[name].append(params["Username"])
            return _mock_response({"Session_ID": f"synthetic-{name}-{len(logins[name])}"})
        sessions[name].append(params["Session_ID"])
        if len(sessions[name]) == 1:
            if name == "alpha":
                raise requests.HTTPError("private-url", response=_make_error_response(401))
            if name == "beta":
                return _mock_response([])
        return _mock_response([
            {"Tracker_ID": 100 + i, "Position_CityName": f"Town-{n}"}
            for i, n in enumerate(names)
        ])

    with (
        patch.object(stop, "wait", side_effect=wait),
        patch("cybernotify.datetime", wraps=datetime) as clock,
        patch("cybernotify.requests.get", side_effect=get),
        patch("cybernotify.requests.post", return_value=_make_error_response(text="private-body")) as post,
    ):
        clock.now.return_value = datetime(2024, 1, 8, 14, tzinfo=TZ)
        run_accounts(accounts, stop)

    assert waits == {name: [10 + i] * 3 for i, name in enumerate(names)}
    assert logins == {"alpha": ["user-alpha"] * 2, "beta": ["user-beta"], "gamma": ["user-gamma"]}
    assert sessions == {
        "alpha": ["synthetic-alpha-1", "synthetic-alpha-2"],
        "beta": ["synthetic-beta-1"] * 2,
        "gamma": ["synthetic-gamma-1"],
    }
    assert Counter(
        (c.args[0], c.kwargs["json"]["chat_id"], c.kwargs["json"]["text"])
        for c in post.call_args_list
    ) == Counter(
        (f"https://api.telegram.org/bottoken-{n}/sendMessage", f"recipient-{n}", f"{n} Town-{n}")
        for n in names
    )
    assert {record.threadName for record in caplog.records} == set(names)
    for sensitive in ("user-", "token-", "recipient-", "synthetic-", "Town-", "private-"):
        assert sensitive not in caplog.text


def test_workers_follow_their_own_local_time_and_wake_on_stop():
    accounts = {
        "idle": load_config({**TEST_ENV, "TZ": "UTC"}),
        "active": load_config({**TEST_ENV, "TZ": "Europe/Malta"}),
    }
    now = datetime(2024, 1, 8, 14, tzinfo=TZ)
    stop = threading.Event()
    waiting = threading.Event()
    delays = {}
    real_wait = stop.wait

    def wait(seconds):
        name = threading.current_thread().name
        delays[name] = seconds
        if name == "idle":
            waiting.set()
            if not real_wait(timeout=5):
                stop.set()
                delays["timeout"] = True
        else:
            waiting.wait(timeout=5)
            stop.set()

    with (
        patch.object(stop, "wait", side_effect=wait),
        patch("cybernotify.datetime", wraps=datetime) as clock,
        patch("cybernotify.requests.get", side_effect=requests.Timeout("mock timeout")) as get,
        patch("cybernotify.requests.post") as post,
    ):
        clock.now.side_effect = lambda tz: now.astimezone(tz)
        run_accounts(accounts, stop)
    assert delays == {"idle": 300, "active": 15}
    get.assert_called_once()
    post.assert_not_called()
