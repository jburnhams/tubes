"""Similar videos: the nearest neighbours of a video's text embedding, which Up next and Home's "Similar to last watched" blend with what is recommended
(upnext.py; similarity is the embeddings' match and nothing else).

Each video's text (its channel, title and the start of its description) is turned into a vector by strata-models' `text-embed` role (the model MODEL, the
role's default), by `tubes embed` after each sync for the videos that have none, and kept in the `embeddings` table as a pgvector `halfvec(1024)` with an
HNSW index (strata_python.db.vectors; on SQLite, as in the tests, JSON text and a scan in Python). A video's neighbours are one indexed query, 10 to
30 ms, with nothing held in the server's memory and a new vector found at once. Rows of another model are ignored until embedded again.

Why this text and no more: tested against the watch history (the next video watched in a sitting, ranked among everything ever watched, across
channels), the sentence models beat TF-IDF about three times over, the four `text-embed` models served by strata-models differed by little (cross-channel
recall@10: embeddinggemma-300m 0.080, nomic-embed 0.080, bge-m3 0.075, qwen3-embedding-0.6b 0.062; the default, bge-m3, is kept for one model across the
apps), thumbnails (CLIP) added nothing, a description's boilerplate did no harm (its start helps, its end does not), and taking each channel's average out
hurt, as the channel is part of what is alike (docs, tubes log 2026-12-18).

What `neighbours` does with the raw neighbours of one or several seed videos (the last ones watched): averages each video's cosine to the seeds, and leaves out
the seeds and near copies of them (a re-upload, a live stream and its recording, the same title in another language: cosine above NEAR_COPY). What the
lists show (`library.shown`) is up to the caller, which reads the videos.
"""

import datetime
import json
import logging
from typing import Any

import numpy as np
from strata_python.clients import models as service
from strata_python.recommend import rank

from tubes import db
from tubes.db import Row

LOG = logging.getLogger(__name__)
MODEL = "bge-m3"  # the `text-embed` role's default, named in every call so that a changed default cannot mix two models' vectors: follow it by changing this and embedding again
DIMENSIONS = 1024
BATCH = 64
SNIPPET = 300  # characters of the description that go into the text
NEAR_COPY = 0.98  # distinct episodes of one series reach 0.96, a re-upload 0.99 and up
READ = 200  # nearest rows read: the index's work grows with it (100 rows 18 ms, 1000 rows 110 ms)
OTHER = 150  # and the nearest rows of other channels than this video's own, read separately


def text(channel: str | None, title: str, description: str | None) -> str:
    """What a video's embedding is made from."""
    return f"{channel or ''}: {title}. {(description or '')[:SNIPPET]}"


def postgres() -> bool:
    """Whether the database is PostgreSQL (pgvector), not the SQLite of the tests."""
    return db.engine().dialect.name == "postgresql"


def _literal(vector: Any) -> str:
    """pgvector's text form of a vector (which is also JSON)."""
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


def save(vectors: dict[str, Any], now: str | None = None) -> int:
    """Keep these videos' vectors (made by MODEL, normalised here), replacing any earlier."""
    at = now or datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    marker = "CAST(? AS public.halfvec)" if postgres() else "?"
    with db.connect() as con:
        for video_id, vector in vectors.items():
            v = np.asarray(vector, dtype=np.float64)
            v = v / (float(np.sqrt(float((v * v).sum()))) or 1.0)
            con.execute("DELETE FROM embeddings WHERE video_id = ?", (video_id,))
            con.execute(
                f"INSERT INTO embeddings (video_id, model, vector, at) VALUES (?, ?, {marker}, ?)",  # noqa: S608
                (video_id, MODEL, _literal(v), at),
            )
    return len(vectors)


def missing(limit: int) -> list[Row]:
    """Up to `limit` videos the library still offers (not gone) that have no vector of MODEL: `{id, channel, title, description}`, newest first."""
    with db.connect() as con:
        return db.rows(
            con.execute(
                "SELECT v.id, c.title AS channel, v.title, v.description FROM videos v LEFT JOIN channels c ON c.id = v.channel_id"
                " LEFT JOIN embeddings e ON e.video_id = v.id AND e.model = ? WHERE v.gone IS NULL AND e.video_id IS NULL"
                " ORDER BY v.published DESC, v.id LIMIT ?",
                (MODEL, limit),
            )
        )


def _cosine(a: np.ndarray[Any, Any], b: np.ndarray[Any, Any]) -> float:
    """The cosine of two unit vectors."""
    return float((a * b).sum())


def cosine(a: np.ndarray[Any, Any], b: np.ndarray[Any, Any]) -> float:
    """The cosine of any two vectors (0 if either has no length)."""
    size = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum()) / size if size else 0.0


def vector_of(video_id: str) -> np.ndarray[Any, Any] | None:
    """A video's vector of MODEL, or None."""
    with db.connect() as con:
        r = con.execute(
            "SELECT CAST(vector AS TEXT) FROM embeddings WHERE video_id = ? AND model = ?", (video_id, MODEL)
        ).fetchone()
    return np.array(json.loads(r[0]), dtype=np.float64) if r else None


def _neighbours(video_id: str, k: int, own_channel: str | None = None) -> list[tuple[str, str, float]]:
    """The `k` videos nearest to this one by cosine, closest first, as `(id, channel, cosine)`: from the HNSW index on Postgres; elsewhere (SQLite, the
    tests) every row is compared here. With `own_channel`, that channel's videos are left out."""
    skip = " AND v.channel_id <> ?" if own_channel else ""
    extra: tuple[Any, ...] = (own_channel,) if own_channel else ()
    if postgres():
        with db.connect() as con:
            con.execute(
                f"SET LOCAL hnsw.ef_search = {max(40, min(k, 1000))}"
            )  # the index finds this many before it answers
            con.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")  # a filtered scan still fills k
            sql = (
                "SELECT e.video_id, v.channel_id, 1 - (e.vector OPERATOR(public.<=>) (SELECT vector FROM embeddings WHERE video_id = ? AND model = ?)) AS cosine"  # noqa: S608
                f" FROM embeddings e JOIN videos v ON v.id = e.video_id WHERE e.model = ? AND e.video_id <> ?{skip}"
                " ORDER BY e.vector OPERATOR(public.<=>) (SELECT vector FROM embeddings WHERE video_id = ? AND model = ?) LIMIT ?"
            )
            rows = con.execute(sql, (video_id, MODEL, MODEL, video_id, *extra, video_id, MODEL, k)).fetchall()
        return [(r[0], r[1], float(r[2])) for r in rows if r[2] is not None]  # no cosine: this video has no vector
    q = vector_of(video_id)
    if q is None:
        return []
    with db.connect() as con:
        found = con.execute(
            "SELECT e.video_id, v.channel_id, e.vector FROM embeddings e JOIN videos v ON v.id = e.video_id"  # noqa: S608
            f" WHERE e.model = ? AND e.video_id <> ?{skip}",
            (MODEL, video_id, *extra),
        ).fetchall()
    scored = [(r[0], r[1], _cosine(q, np.array(json.loads(r[2]), dtype=np.float64))) for r in found]
    return sorted(scored, key=lambda t: -t[2])[:k]


def neighbours(seeds: list[str]) -> dict[str, float]:
    """The videos near these ones, each with how near, 0 to 1: its cosine to a seed, averaged over the seeds (a video not among a seed's nearest counts
    as the weakest of that seed's nearest, so one near several seeds beats one very near a single one). The seeds themselves, and near copies of a
    seed (a re-upload of what was watched), are left out, and so are seeds with no vector; the result is empty with none. Only the embeddings
    count: not the title's words, nor the channel (the channel's name is in the text embedded already)."""
    each: list[dict[str, float]] = []
    for seed in dict.fromkeys(seeds):
        with db.connect() as con:
            mine = con.execute("SELECT channel_id FROM videos WHERE id = ?", (seed,)).fetchone()
        near = {i: s for i, _, s in _neighbours(seed, READ)}
        if not near:
            continue
        for i, _, s in _neighbours(seed, OTHER, mine[0] if mine else None):
            near.setdefault(i, s)
        each.append(near)
    return rank.average_near(each, set(seeds), NEAR_COPY)


# `tubes embed` runs inside the sync, which has a time limit: a graphics card taken up by something else leaves the job queued for hours
WAIT_SECONDS = 300.0


def embed_missing(limit: int = 0, now: str | None = None) -> int:
    """Embed videos that have no vector of MODEL yet, newest first, `limit` of them (0: all), through strata-models at low priority; how many were made.
    Raises service.Unavailable, service.JobFailed or, after WAIT_SECONDS, TimeoutError when the service gives no answer (what was made before it is
    kept)."""
    done = 0
    while not limit or done < limit:
        rows = missing(min(BATCH * 8, limit - done) if limit else BATCH * 8)
        if not rows:
            break
        made = service.embed_text(
            [text(r["channel"], r["title"], r["description"]) for r in rows],
            "tubes",
            "low",
            MODEL,
            batch=BATCH,
            timeout=WAIT_SECONDS,
        )
        done += save({r["id"]: np.asarray(v, dtype=np.float32) for r, v in zip(rows, made.vectors, strict=True)}, now)
    return done
