"""A tag value's picture: chosen once, kept on disk, and not the one a sibling value shows."""

import os
import pathlib
import subprocess

import pytest
from fastapi.testclient import TestClient
from library import seed

from tubes import tag_images, tagging
from tubes.server.app import create_app


def _setup(monkeypatch):
    seed()
    fetched = []

    def fetch(source):
        fetched.append(source)
        return source.encode()

    def scale(data, out):
        with open(out, "wb") as f:
            f.write(data)

    monkeypatch.setattr(tag_images, "_fetch", fetch)
    monkeypatch.setattr(tag_images, "_scale", scale)
    tagging.add_type("Theme")
    return fetched


def _videos(n=2):
    with tagging.db.connect() as con:
        return [
            r["id"]
            for r in tagging.db.rows(
                con.execute("SELECT id FROM videos WHERE thumbnail IS NOT NULL ORDER BY id LIMIT ?", (n,))
            )
        ]


def test_a_picture_is_made_once_and_kept(monkeypatch):
    fetched = _setup(monkeypatch)
    (a,) = _videos(1)
    tagging.tag("video", a, "theme", "Winter")
    first = tag_images.image("theme", "winter")
    assert first and os.path.exists(first) and tag_images.image("theme", "winter") == first and len(fetched) == 1


def test_siblings_do_not_share_a_picture(monkeypatch):
    _setup(monkeypatch)
    a, b = _videos(2)
    for v in (a, b):
        tagging.tag("video", v, "theme", "Winter")
        tagging.tag("video", v, "theme", "Spring")
    one, two = tag_images.image("theme", "winter"), tag_images.image("theme", "spring")
    assert pathlib.Path(one).read_bytes() != pathlib.Path(two).read_bytes()


def test_a_value_with_one_video_shares_it_rather_than_go_without(monkeypatch):
    _setup(monkeypatch)
    (a,) = _videos(1)
    tagging.tag("video", a, "theme", "Winter")
    tagging.tag("video", a, "theme", "Spring")
    assert tag_images.image("theme", "winter") and tag_images.image("theme", "spring")


def test_a_failed_picture_tries_the_next_and_none_gives_nothing(monkeypatch):
    _setup(monkeypatch)
    a, b = _videos(2)
    tagging.tag("video", a, "theme", "Winter")
    tagging.tag("video", b, "theme", "Winter")
    calls = []

    def fetch(source):
        calls.append(source)
        if len(calls) == 1:
            raise OSError("down")
        return b"x"

    monkeypatch.setattr(tag_images, "_fetch", fetch)
    assert tag_images.image("theme", "winter") and len(calls) == 2
    monkeypatch.setattr(tag_images, "_fetch", lambda s: (_ for _ in ()).throw(OSError("down")))
    tagging.tag("video", a, "theme", "Summer")
    assert tag_images.image("theme", "summer") is None and tag_images.image("theme", "nothing") is None


def test_warm_makes_the_missing_and_forget_clears_the_gone(monkeypatch):
    _setup(monkeypatch)
    a, b = _videos(2)
    tagging.tag("video", a, "theme", "Winter")
    tagging.tag("video", b, "theme", "Spring")
    assert tag_images.warm() == 2 and tag_images.warm() == 0
    with tagging.db.connect() as con:
        con.execute("DELETE FROM tag_values WHERE key = 'spring'")
        con.execute("DELETE FROM item_tags WHERE key = 'spring'")
    assert tag_images.forget() == 1 and tag_images.warm() == 0


def test_the_picture_is_served(monkeypatch):
    _setup(monkeypatch)
    (a,) = _videos(1)
    tagging.tag("video", a, "theme", "Winter")
    c = TestClient(create_app())
    r = c.get("/api/tags/theme/winter/image")
    assert r.status_code == 200 and "max-age" in r.headers["cache-control"]
    assert c.get("/api/tags/theme/nope/image").status_code == 404


def test_address_is_escaped():
    assert tag_images.address("a b", "c/d") == "api/tags/a%20b/c%2Fd/image"


def test_fetch_reads_plex_by_path_and_the_rest_by_address(monkeypatch):
    monkeypatch.setattr(tag_images.plex, "image_bytes", lambda path: path.encode())
    assert tag_images._fetch("api/plex/image?path=%2Flibrary%2Fx&w=640") == b"/library/x"

    class Reply:
        def __init__(self, n):
            self.n = n

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, limit):
            return b"x" * min(self.n, limit)

    monkeypatch.setattr(tag_images.urllib.request, "urlopen", lambda req, timeout: Reply(5))
    assert tag_images._fetch("https://img.test/a.jpg") == b"xxxxx"
    monkeypatch.setattr(tag_images.urllib.request, "urlopen", lambda req, timeout: Reply(20_000_000))
    with pytest.raises(OSError, match="too big"):
        tag_images._fetch("https://img.test/a.jpg")
    with pytest.raises(OSError, match="address"):
        tag_images._fetch("file:///etc/passwd")


def test_scale_runs_ffmpeg(monkeypatch, tmp_path):
    out = str(tmp_path / "o.jpg")

    def run(cmd, **kw):
        assert kw["input"] == b"data" and f"scale='min({tag_images.WIDTH},iw)':-2" in cmd
        pathlib.Path(cmd[-1]).write_bytes(b"jpg")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(tag_images.subprocess, "run", run)
    tag_images._scale(b"data", out)
    assert pathlib.Path(out).read_bytes() == b"jpg"
    monkeypatch.setattr(tag_images.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1))
    os.remove(out)
    with pytest.raises(OSError, match="scaled"):
        tag_images._scale(b"data", out)


def test_a_broken_note_is_ignored_and_a_failed_scale_leaves_no_file(monkeypatch):
    _setup(monkeypatch)
    a, b = _videos(2)
    tagging.tag("video", a, "theme", "Winter")
    tagging.tag("video", b, "theme", "Spring")
    assert tag_images.image("theme", "winter")
    (note,) = (p for p in pathlib.Path(tag_images._path("theme", "winter")).parent.glob("*.json"))
    note.write_text("not json")
    left = []

    def scale(data, out):
        pathlib.Path(out).write_bytes(data)
        left.append(out)
        raise OSError("bad")

    monkeypatch.setattr(tag_images, "_scale", scale)
    assert tag_images.image("theme", "spring") is None and left and not any(os.path.exists(f) for f in left)


def test_values_at_a_given_time_are_not_remembered():
    seed()
    tagging.add_type("Theme")
    tagging.tag("video", _videos(1)[0], "theme", "Winter")
    assert [v["key"] for v in tagging.values("theme", now="2026-01-01T00:00:00Z")] == ["winter"]
