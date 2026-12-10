# CyberNotify

CyberNotify is a single synchronous Python worker. It polls CyberPass for one school van during a local-time window and sends Telegram alerts when the reported city contains a configured substring.

- Read [the architecture reference](docs/ARCHITECTURE.md) before changing location matching, polling, session recovery, delivery or deployment. Read [the technical review](docs/TECHNICAL_REVIEW.md) for known failure cases and open product decisions.
- [cybernotify.py](cybernotify.py) contains the entire service. Follow its function-level organization for configuration, pure helpers, HTTP adapters and the main loop. Existing functions use snake_case, type hints, shared configuration dictionaries and the module logger.
- [test_cybernotify.py](test_cybernotify.py) contains plain assertion-based test functions. With Requests, IANA timezone data and pytest available, run `python -m pytest -q test_cybernotify.py` from the repository root. Mock `cybernotify.requests.get` and `cybernotify.requests.post` for offline tests. Use synthetic tracker, location and recipient data.
- For a configured **live** run, `python cybernotify.py` reads exported variables. `docker compose up -d` runs the published image with a local `.env`. The [README](README.md) covers setup, [.env.example](.env.example) lists the settings, and [.github/workflows/release.yml](.github/workflows/release.yml) defines image publication.
- Preserve both supported LiveData shapes (list or object with `ListPosition`) and single or comma-separated `TELEGRAM_CHAT_ID` values. Current selection stops at the first matching numeric tracker ID. The city rule uses normalized text. A home radius or a freshness limit would change the trigger.
- Scheduling and the daily cooldown use the configured local date. The session and cooldown belong to one running process. A send helper returning normally advances cooldown even when a recipient's HTTP request was rejected. Consult the review before changing retry semantics.
- Keep credentials, session identifiers, chat IDs and identifying journey details out of examples, fixtures and shared logs.
