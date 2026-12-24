"""Similar videos: the neighbours are found by the vectors alone, averaged over the seeds, leaving out the seeds and near copies of them."""

import numpy as np
import pytest
from library import CHANNELS, seed, video
from strata_python.clients import models as service

from tubes import similar


def vec(*xs: float) -> np.ndarray:
    v = np.zeros(similar.DIMENSIONS, dtype=np.float32)
    v[: len(xs)] = xs
    return v


def library(n: int, channel: int = 0, start: int = 0):
    return [video(f"vid{i:08d}", channel) for i in range(start, start + n)]


def test_nearness_is_the_cosine_and_the_seed_is_left_out():
    seed(channels=CHANNELS[:1], videos=library(4))
    similar.save(
        {"vid00000000": vec(1, 0), "vid00000001": vec(1, 0.3), "vid00000002": vec(1, 1), "vid00000003": vec(0, 1)}
    )
    near = similar.neighbours(["vid00000000"])
    assert set(near) == {"vid00000001", "vid00000002", "vid00000003"}
    assert near["vid00000001"] > near["vid00000002"] > near["vid00000003"]
    assert near["vid00000001"] == pytest.approx(1 / np.sqrt(1.09), abs=1e-3)  # nothing else (no title words) is added


def test_a_seed_without_a_vector_gives_nothing():
    seed(channels=CHANNELS[:1], videos=library(2))
    similar.save({"vid00000001": vec(1)})
    assert similar.neighbours(["vid00000000"]) == {} and similar.neighbours([]) == {}


def test_near_copies_of_a_seed_are_left_out():
    seed(channels=CHANNELS[:1], videos=library(4))
    similar.save(
        {"vid00000000": vec(1), "vid00000001": vec(1, 0.01), "vid00000002": vec(1, 1), "vid00000003": vec(1, 2)}
    )
    assert set(similar.neighbours(["vid00000000"])) == {"vid00000002", "vid00000003"}  # the re-upload is not "like" it


def test_several_seeds_are_averaged_and_one_near_both_beats_one_near_a_single_one():
    seed(channels=CHANNELS[:1], videos=library(5))
    similar.save(
        {
            "vid00000000": vec(1, 0),
            "vid00000001": vec(0, 1),
            "vid00000002": vec(1, 1),  # between the two seeds
            "vid00000003": vec(1, 0.4),  # very near the first only
            "vid00000004": vec(0.4, 1),  # very near the second only
        }
    )
    near = similar.neighbours(["vid00000000", "vid00000001"])
    assert set(near) == {"vid00000002", "vid00000003", "vid00000004"}  # the seeds are not offered
    assert near["vid00000002"] > near["vid00000003"] and near["vid00000002"] > near["vid00000004"]


def test_a_channel_that_fills_the_nearest_rows_does_not_hide_the_others(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        similar, "READ", 3
    )  # the three nearest are all channel 0's: the other channels are read separately
    seed(channels=CHANNELS[:2], videos=library(30) + library(2, channel=1, start=30))
    similar.save(
        {f"vid{i:08d}": vec(1, i * 0.001) for i in range(30)} | {"vid00000030": vec(0.2, 1), "vid00000031": vec(0.1, 1)}
    )
    assert {"vid00000030", "vid00000031"} <= set(similar.neighbours(["vid00000000"]))


def test_text_and_missing():
    assert similar.text("C", "T", "d" * 1000) == "C: T. " + "d" * similar.SNIPPET
    seed(channels=CHANNELS[:1], videos=library(3))
    similar.save({"vid00000001": vec(1)})
    assert {r["id"] for r in similar.missing(10)} == {"vid00000000", "vid00000002"}
    assert len(similar.missing(1)) == 1


def fake_service(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[int, str | None]]):
    def embed_text(texts, app, priority="normal", model=None, timeout=None, **_):
        assert timeout == similar.WAIT_SECONDS  # never without limit: the sync this runs in has one
        calls.append((len(texts), model))
        return service.TextEmbeddings([list(vec(1, len(t) % 7)) for t in texts], model, similar.DIMENSIONS)

    monkeypatch.setattr(service, "embed_text", embed_text)


def test_embed_missing_asks_the_service_for_the_models_vectors(monkeypatch: pytest.MonkeyPatch):
    seed(channels=CHANNELS[:1], videos=library(5))
    calls: list[tuple[int, str | None]] = []
    fake_service(monkeypatch, calls)
    assert similar.embed_missing(limit=3) == 3 and calls == [(3, similar.MODEL)]
    assert similar.embed_missing() == 2 and similar.embed_missing() == 0  # what is left, then nothing
    assert similar.missing(10) == []
    assert similar.vector_of("vid00000000") is not None


def test_embed_missing_keeps_what_was_made_when_the_service_goes(monkeypatch: pytest.MonkeyPatch):
    seed(channels=CHANNELS[:1], videos=library(2))
    fake_service(monkeypatch, [])
    assert similar.embed_missing(limit=1) == 1

    def down(*a: object, **k: object):
        raise service.Unavailable("no service")

    monkeypatch.setattr(service, "embed_text", down)
    with pytest.raises(service.Unavailable):
        similar.embed_missing()
    assert len(similar.missing(10)) == 1


def test_halfvector_column_types() -> None:
    from sqlalchemy.dialects import postgresql, sqlite

    from tubes.models import HalfVector

    assert HalfVector(1024).compile(dialect=postgresql.dialect()) == "public.halfvec(1024)"
    assert HalfVector(1024).compile(dialect=sqlite.dialect()) == "TEXT"


def test_cosine_of_any_two_vectors():
    assert similar.cosine(vec(2, 0), vec(1, 1)) == pytest.approx(0.7071, abs=1e-3)
    assert similar.cosine(vec(0, 0), vec(1, 1)) == 0.0
