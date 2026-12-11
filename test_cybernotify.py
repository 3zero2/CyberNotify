"""Tests for position parsing and Telegram notifications."""

from contextlib import suppress
from datetime import datetime, time
from unittest.mock import MagicMock, call, patch
from zoneinfo import ZoneInfo

from cybernotify import active_window_start, fetch_live_data, load_config, main, seconds_until_next_window, send_telegram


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
