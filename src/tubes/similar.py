"""Similar videos: the nearest neighbours of a video's text embedding (the Watch page's Similar list).

Each video's text (its channel, title and the start of its description) is turned into a vector by strata-models' `text-embed` role (the model MODEL, the
role's default), by `tubes embed` after each sync for the videos that have none, and kept in the `embeddings` table as a pgvector `vector(1024)` with an
HNSW index (strata_python.db.vectors; on SQLite, as in the tests, JSON text and a scan in Python). A video's neighbours are one indexed query, 10 to
30 ms, with nothing held in the server's memory and a new vector found at once. Rows of another model are ignored until embedded again.

Titles count twice: a sequel should come first (Toy Story 2 for Toy Story), which the embedding mostly does but not always, so the words two titles share add
TITLE_WEIGHT of their Dice overlap to the cosine.

Why this text and no more: tested against the watch history (the next video watched in a sitting, ranked among everything ever watched, across
channels), the sentence models beat TF-IDF about three times over, the four `text-embed` models served by strata-models differed by little (cross-channel
recall@10: embeddinggemma-300m 0.080, nomic-embed 0.080, bge-m3 0.075, qwen3-embedding-0.6b 0.062; the default, bge-m3, is kept for one model across the
apps), thumbnails (CLIP) added nothing, a description's boilerplate did no harm (its start helps, its end does not), and taking each channel's average out
hurt, as the channel is part of what is alike (docs, tubes log 2026-12-18).

What `similar` then does with the raw neighbours, which a list to watch from needs and a ranking does not:
  - only what the lists show (`library.shown`), never the video itself
  - near copies (a re-upload, a live stream and its recording, the same title in another language: cosine above NEAR_COPY to one already chosen)
    count once
  - at most PER_CHANNEL from one channel, this video's own channel included, so a list is not one channel's other episodes (a channel of templated
    titles can fill the whole first read: a second query reads the nearest of the other channels, and each channel keeps its best PRE_CAP before
    anything else is looked at)
"""

import datetime
import json
import logging
import re
from typing import Any

import numpy as np
from strata_python.clients import models as service

from tubes import db, library
from tubes.db import Row

LOG = logging.getLogger(__name__)
MODEL = "bge-m3"  # the `text-embed` role's default, named in every call so that a changed default cannot mix two models' vectors: follow it by changing this and embedding again
DIMENSIONS = 1024
BATCH = 64
SNIPPET = 300  # characters of the description that go into the text
NEAR_COPY = 0.98  # distinct episodes of one series reach 0.96, a re-upload 0.99 and up
PER_CHANNEL = 3
READ = 200  # nearest rows read: the index's work grows with it (100 rows 18 ms, 1000 rows 110 ms)
OTHER = 150  # and the nearest rows of other channels than this video's own, read separately
PRE_CAP = 30  # videos kept from one channel before the library's filters take theirs out (PER_CHANNEL of them stay)
TITLE_WEIGHT = 0.25  # what a title's shared words add to the cosine (tested on the watch history: a little better, and a sequel comes first)
TITLE_SKIP = frozenset(
    [
        "the",
        "a",
        "an",
        "of",
        "and",
        "to",
        "in",
        "on",
        "for",
        "with",
        "by",
        "at",
        "is",
        "it",
        "my",
        "me",
        "you",
        "i",
        "we",
        "our",
        "your",
        "his",
        "her",
        "their",
        "this",
        "that",
        "these",
        "those",
        "from",
        "as",
        "or",
        "vs",
        "full",
        "official",
        "video",
        "videos",
        "new",
        "best",
        "ii",
        "iii",
        "iv",
        "v",
        "vi",
        "vii",
        "viii",
        "ix",
        "x",
    ]
)  # words, and Roman numerals, that say nothing of which title it is


def text(channel: str | None, title: str, description: str | None) -> str:
    """What a video's embedding is made from."""
    return f"{channel or ''}: {title}. {(description or '')[:SNIPPET]}"


def words(title: str) -> frozenset[str]:
    """The words of a title that tell it from others: letters only (no numbers, so a sequel's \"2\" is no difference), without TITLE_SKIP."""
    return frozenset(w for w in re.findall(r"[^\W\d_]{2,}", title.lower()) if w not in TITLE_SKIP)


def title_match(a: frozenset[str], b: frozenset[str]) -> float:
    """0 to 1: how much of two titles' words are shared (Dice), 1 for the same words, as a film and its sequel have."""
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def postgres() -> bool:
    """Whether the database is PostgreSQL (pgvector), not the SQLite of the tests."""
    return db.engine().dialect.name == "postgresql"


def _literal(vector: Any) -> str:
    """pgvector's text form of a vector (which is also JSON)."""
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


def save(vectors: dict[str, Any], now: str | None = None) -> int:
    """Keep these videos' vectors (made by MODEL, normalised here), replacing any earlier."""
    at = now or datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    marker = "CAST(? AS public.vector)" if postgres() else "?"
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


def similar(video_id: str, count: int = 12, now: str | None = None) -> list[Row]:
    """Up to `count` videos like this one, most alike first (each a library row, as every list's), each with its `similarity` 0 to 1; empty when the
    video has no vector yet."""
    with db.connect() as con:
        mine = con.execute("SELECT title, channel_id FROM videos WHERE id = ?", (video_id,)).fetchone()
    if mine is None:
        return []
    near = {i: (c, s) for i, c, s in _neighbours(video_id, READ)}
    if not near:
        return []
    for i, c, s in _neighbours(video_id, OTHER, mine[1]):
        near.setdefault(i, (c, s))
    top: list[str] = []
    taken: dict[str, int] = {}
    for i in sorted(near, key=lambda i: -near[i][1]):
        if taken.get(near[i][0], 0) < PRE_CAP:
            taken[near[i][0]] = taken.get(near[i][0], 0) + 1
            top.append(i)
    ok, args = library.shown(now)
    with db.connect() as con:
        found = {
            r["id"]: library.api_row(r)
            for r in db.rows(
                con.execute(
                    f"SELECT {library.VIDEO_COLUMNS} FROM videos v LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id"  # noqa: S608
                    f" WHERE {ok} AND v.id IN ({', '.join('?' * len(top))})",
                    [*args, *top],
                )
            )
        }
    mine_words = words(mine[0] or "")
    final = {
        i: near[i][1] + TITLE_WEIGHT * title_match(mine_words, words(found[i]["title"])) for i in top if i in found
    }
    per: dict[str, int] = {}
    chosen: list[np.ndarray[Any, Any]] = []
    out: list[Row] = []
    for i in sorted(final, key=lambda i: -final[i]):
        r = found[i]
        if per.get(r["channel_id"], 0) >= PER_CHANNEL:
            continue
        v = vector_of(i)
        if v is None or any(_cosine(v, c) > NEAR_COPY for c in chosen):
            continue
        per[r["channel_id"]] = per.get(r["channel_id"], 0) + 1
        chosen.append(v)
        out.append(dict(r, similarity=round(min(final[i], 1.0), 3)))
        if len(out) >= count:
            break
    return out


def embed_missing(limit: int = 0, now: str | None = None) -> int:
    """Embed videos that have no vector of MODEL yet, newest first, `limit` of them (0: all), through strata-models at low priority; how many were made.
    Raises service.Unavailable or service.JobFailed when the service gives no answer (what was made before it is kept)."""
    done = 0
    while not limit or done < limit:
        rows = missing(min(BATCH * 8, limit - done) if limit else BATCH * 8)
        if not rows:
            break
        made = service.embed_text(
            [text(r["channel"], r["title"], r["description"]) for r in rows], "tubes", "low", MODEL, batch=BATCH
        )
        done += save({r["id"]: np.asarray(v, dtype=np.float32) for r, v in zip(rows, made.vectors, strict=True)}, now)
    return done
