"""Similar videos: the neighbours are found by the vectors, and the list leaves out the video itself, what the library does not show, near copies, and
a channel's videos past PER_CHANNEL."""

import numpy as np
import pytest
from library import CHANNELS, seed, video

from tubes import db, similar


def vec(*xs: float) -> np.ndarray:
    v = np.zeros(similar.DIMENSIONS, dtype=np.float32)
    v[: len(xs)] = xs
    return v


@pytest.fixture(autouse=True)
def fresh():
    similar.forget()
    yield
    similar.forget()


def library(n: int, channel: int = 0, start: int = 0):
    return [video(f"vid{i:08d}", channel) for i in range(start, start + n)]


def test_nearest_first_without_itself():
    seed(channels=CHANNELS[:1], videos=library(4))
    similar.save(
        {"vid00000000": vec(1, 0), "vid00000001": vec(1, 0.1), "vid00000002": vec(1, 1), "vid00000003": vec(0, 1)}
    )
    out = similar.similar("vid00000000", 10)
    assert [v["id"] for v in out] == ["vid00000001", "vid00000002", "vid00000003"][: similar.PER_CHANNEL]
    assert out[0]["similarity"] > out[1]["similarity"]


def test_a_video_without_a_vector_has_no_list():
    seed(channels=CHANNELS[:1], videos=library(2))
    similar.save({"vid00000001": vec(1)})
    assert similar.similar("vid00000000") == []


def test_what_the_library_hides_is_left_out():
    seed(channels=CHANNELS[:1], videos=library(3))
    similar.save({f"vid{i:08d}": vec(1, i * 0.1) for i in range(3)})
    with db.connect() as con:
        con.execute("UPDATE videos SET gone = '2026-01-01T00:00:00+00:00' WHERE id = 'vid00000001'")
    assert [v["id"] for v in similar.similar("vid00000000")] == ["vid00000002"]


def test_near_copies_count_once():
    seed(channels=CHANNELS[:1], videos=library(4))
    similar.save(
        {"vid00000000": vec(1), "vid00000001": vec(1, 0.5), "vid00000002": vec(1, 0.5), "vid00000003": vec(1, 2)}
    )
    ids = [v["id"] for v in similar.similar("vid00000000")]
    assert (
        len(ids) == 2 and ids[1] == "vid00000003" and ids[0] in ("vid00000001", "vid00000002")
    )  # one of the identical pair


def test_a_channel_fills_only_part_of_the_list():
    seed(channels=CHANNELS[:2], videos=library(6) + library(2, channel=1, start=6))
    similar.save({f"vid{i:08d}": vec(np.cos(i * 0.4), np.sin(i * 0.4)) for i in range(8)})
    ids = [v["id"] for v in similar.similar("vid00000000", 10)]
    assert len([i for i in ids if int(i[3:]) < 6]) == similar.PER_CHANNEL
    assert {"vid00000006", "vid00000007"} <= set(ids)


def test_text_and_missing():
    assert similar.text("C", "T", "d" * 1000) == "C: T. " + "d" * similar.SNIPPET
    seed(channels=CHANNELS[:1], videos=library(3))
    similar.save({"vid00000001": vec(1)})
    assert {r["id"] for r in similar.missing(10)} == {"vid00000000", "vid00000002"}
    assert len(similar.missing(1)) == 1


def test_a_channel_that_fills_the_nearest_rows_does_not_hide_the_others(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(similar, "PRE_CAP", 2)
    monkeypatch.setattr(similar, "CANDIDATES", 3)  # without the per-channel cap the three nearest are all channel 0's
    monkeypatch.setattr(similar, "PRE_COPIES", 0)
    seed(channels=CHANNELS[:2], videos=library(30) + library(2, channel=1, start=30))
    similar.save(
        {f"vid{i:08d}": vec(1, i * 0.001) for i in range(30)} | {"vid00000030": vec(0.2, 1), "vid00000031": vec(0.1, 1)}
    )
    ids = [v["id"] for v in similar.similar("vid00000000", 10)]
    assert any(i in ids for i in ("vid00000030", "vid00000031"))  # the other channel's (one of two near copies)


def test_words_and_title_match():
    assert similar.words("Toy Story 2") == similar.words("Toy Story") == frozenset({"toy", "story"})
    assert similar.words("The Jungle Book II") == frozenset({"jungle", "book"})
    assert similar.title_match(similar.words("Toy Story"), similar.words("Toy Story 2")) == 1.0
    assert similar.title_match(similar.words("Toy Story"), similar.words("Car Wash")) == 0.0
    assert similar.title_match(frozenset(), similar.words("Toy Story")) == 0.0


def test_a_sequel_comes_before_a_nearer_vector():
    seed(
        channels=CHANNELS[:2],
        videos=[
            dict(video("vid00000000", 0), title="Toy Story"),
            dict(video("vid00000001", 1), title="Space Cars Compilation"),
            dict(video("vid00000002", 0), title="Toy Story 2"),
        ],
    )
    similar.save({"vid00000000": vec(1, 0), "vid00000001": vec(1, 0.3), "vid00000002": vec(1, 0.9)})
    assert [v["id"] for v in similar.similar("vid00000000")] == ["vid00000002", "vid00000001"]
