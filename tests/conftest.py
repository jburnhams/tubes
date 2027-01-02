"""Shared pytest configuration. strata-python's pytest plugin makes every test hermetic (its own home and data folder, no network, the
variables in `strata_tuning_vars` removed and `strata_env` set: `[tool.pytest.ini_options]` in pyproject.toml), marks the tests under
tests/integration `integration`, and gives the `fake_urlopen`, `fake_popen`, `fake_run` and `db_*` fixtures. What is Tubes' own is here."""

import os
import sys

import pytest

FAKE_YTDLP = os.path.join(os.path.dirname(__file__), "utils", "fake_ytdlp.py")


@pytest.fixture(autouse=True)
def database(db_env):
    """Every test gets its own migrated database (strata_python.db's `db_env`: a SQLite copy of a template migrated once, or a throwaway
    Postgres database with `pytest --pg`), through the same TUBES_DATABASE_URL a deployment would set, so subprocesses (the integration
    suite) use it too. Tubes keeps an engine per URL (db.py), so it forgets them around each test."""
    from tubes import db, recommended, tagging

    db.reset()
    tagging._VALUES.clear()
    recommended.reset()
    yield db_env
    db.reset()
    tagging._VALUES.clear()
    recommended.reset()


@pytest.fixture(autouse=True)
def lists_in_order(monkeypatch):
    """The first page of a list in Recommended order is drawn through the shared engine (upnext.draw_list), which varies it; most tests want the order
    itself, so the draw is off here and the tests of the draw turn it on."""
    from tubes import upnext

    monkeypatch.setattr(upnext, "LIST_DRAW", False)


@pytest.fixture(autouse=True)
def no_stale_lists(monkeypatch):
    """A ranking past its TTL is rebuilt at once here (recommended.STALE shows it while a thread rebuilds it); the test of that turns it on."""
    from tubes import recommended

    monkeypatch.setattr(recommended, "STALE", 0.0)
    monkeypatch.setattr(
        recommended, "REFRESH", lambda work: None
    )  # a watch's remaking of the rankings is not started (the tests of it run it)


@pytest.fixture(autouse=True)
def no_fit_thread(monkeypatch):
    """The day's fit starts in a thread on the first list of each day (learned.ensure); here it is not started, and the tests of it run it."""
    from tubes import learned

    monkeypatch.setattr(learned, "SPAWN", lambda work: None)
    learned.reset()


@pytest.fixture(autouse=True)
def similar_last_at_once(monkeypatch):
    """Home's static list is made in a thread when a play newly counts as watched (upnext.refresh_later); here at once, so a test sees it."""
    from tubes import upnext

    monkeypatch.setattr(upnext, "SPAWN", lambda work: work())


@pytest.fixture(autouse=True)
def loudness_waits(monkeypatch):
    """Reading a stream's status starts measuring its copy's loudness in a thread (loudness.ensure), which would run ffmpeg over every test's
    stand-in segments while the test goes on. Here it is only noted (`loudness.START.started`); the loudness tests run it."""
    from tubes import loudness

    started: list[object] = []

    def note(work):
        started.append(work)

    note.started = started  # type: ignore[attr-defined]
    monkeypatch.setattr(loudness, "START", note)
    monkeypatch.setattr(loudness, "_measuring", set())


@pytest.fixture(autouse=True)
def checked_answers(monkeypatch):
    """Every 200 answer of a route that declares its model (server/answers.py) is validated against it, so the schema the web app's types
    come from cannot drift from what the server sends."""
    from tubes.server import answers

    monkeypatch.setattr(answers, "CHECK", True)


@pytest.fixture(autouse=True)
def http_without_waits(monkeypatch):
    """Tubes' web clients (strata-python's Http, one per service) keep their rules (retries, which statuses are errors) but wait for nothing
    between attempts or requests, and forget what an earlier test taught them (a host cooling down after a 429)."""
    from tubes import iplayer, plex, related, segments, youtube

    for module in (iplayer, plex, related, segments, youtube):
        monkeypatch.setattr(module.HTTP, "_sleep", lambda seconds: None)
        monkeypatch.setattr(module.HTTP, "min_interval", 0)
        module.HTTP._next.clear()
        module.HTTP._cool_until.clear()


@pytest.fixture
def fake_ytdlp(monkeypatch, tmp_path):
    """Point `ytdlp` at tests/utils/fake_ytdlp.py (a real process that answers like yt-dlp, without the network, making media with ffmpeg) and
    return a helper: `fake_ytdlp.seconds(n)` sets a video's length, `fake_ytdlp.fail('substring')` fails a matching call."""

    class Fake:
        def seconds(self, n):
            monkeypatch.setenv("FAKE_YTDLP_SECONDS", str(n))
            return self

        def fail(self, part):
            monkeypatch.setenv("FAKE_YTDLP_FAIL", part)
            return self

    script = tmp_path / ("yt-dlp.cmd" if os.name == "nt" else "yt-dlp")
    script.write_text(
        f'@"{sys.executable}" "{FAKE_YTDLP}" %*\n'
        if os.name == "nt"
        else f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_YTDLP}" "$@"\n',
        encoding="utf8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("TUBES_YTDLP", str(script))
    return Fake()


@pytest.fixture
def fake_youtube(monkeypatch):
    """A stand-in YouTube Data API on localhost (tests/utils/fake_youtube.py), with the key set in the environment as a deployment would; fill
    it with `fake_youtube.channel(id, title, handle=..., videos=n)` and `.uploads(id, n)`, then check `.calls`."""
    from fake_youtube import KEY, FakeYoutube

    y = FakeYoutube()
    monkeypatch.setenv("TUBES_YOUTUBE_API", y.api)
    monkeypatch.setenv("TUBES_YOUTUBE_WEB", y.web)
    monkeypatch.setenv("YOUTUBE_API_KEY", KEY)
    yield y
    y.close()


@pytest.fixture
def fake_iplayer(monkeypatch):
    """A stand-in for BBC iPlayer's catalogue and mediaselector on localhost (tests/utils/fake_iplayer.py); fill it with
    `fake_iplayer.programme(pid, title, episodes=n)`, then check `.calls`."""
    from fake_iplayer import FakeIplayer

    f = FakeIplayer()
    monkeypatch.setenv("TUBES_IPLAYER_API", f.ibl)
    monkeypatch.setenv("TUBES_MEDIASELECTOR", f.ms)
    yield f
    f.close()


@pytest.fixture
def fake_plex(monkeypatch):
    """A stand-in Plex Media Server on localhost (tests/utils/fake_plex.py), with PLEX_URL and PLEX_TOKEN pointing at it; fill it with
    `fake_plex.film(key, title)` or `fake_plex.show(key, title, episodes=n)`, then check `.calls`."""
    from fake_plex import TOKEN, FakePlex

    f = FakePlex()
    monkeypatch.setenv("PLEX_URL", f.url)
    monkeypatch.setenv("PLEX_TOKEN", TOKEN)
    yield f
    f.close()


@pytest.fixture
def fake_oak(monkeypatch):
    """Oak's API (tests/utils/fake_oak.py), and no ffmpeg looking at its videos."""
    from tests.utils.fake_oak import FakeOak
    from tubes import oak

    fake = FakeOak()
    monkeypatch.setenv("OAK_API_KEY", "test-key")
    monkeypatch.setattr(oak.HTTP, "request", fake.request)
    monkeypatch.setattr(oak.REDIRECTS, "request", fake.redirect)
    monkeypatch.setattr(oak.FILES, "request", fake.download)
    monkeypatch.setattr(oak, "look", lambda url, vid: (600.0, False))
    return fake
