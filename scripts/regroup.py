#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=2", "scipy>=1.14", "scikit-learn>=1.5", "igraph>=0.11", "leidenalg>=0.10", "strata-python[db]>=0.7.3,<0.8"]
# ///
"""Make the groups of videos again (src/tubes/groups.py), from what the videos say: `scripts/regroup.py OUT.json`, then `tubes groups renew
OUT.json`. Run now and then (weekly on the server), so a programme or a topic that is new gets a group; `tubes sort` places new videos in the
groups there are in between. It reads Tubes' database and writes only the file. Its libraries are its own (`uv run` fetches them), so the app
does not carry them.

No list of programmes goes in. Each video is the words of its title, tags and the start of its description, weighed by how rare they are; each is
joined to those most like it, and groups are where the joins are thick (Leiden). Those cut finer than a person would are joined again when the
same few words mark them; one held together by a style (a network, one channel) is cut again on its own, where what all of it says counts for
nothing. A group's name in words is the phrase its titles share; every title that says the phrase joins it, so groups overlap. A language model
(setting `sort_model`, through strata-models, counted against `sort_usd`) names those that are new, and says when a "group" is only a channel or a
mixture, which is left out, as is one it cannot make sense of; a group that was there keeps its name and kind, and is not asked about.

Videos are placed by meaning: the joins come from their text embeddings (similar.py: the `text-embed` role's bge-m3, kept by `tubes embed`), not from
their words, which still say how a group is cut again and what its phrases are; a video with no embedding yet is left to `tubes sort`. A new group
is named from its phrases and the titles nearest its centre; the name is kept while the group is much as it was (at least NAME_SAME of the union of its videos then and now are in both), and asked for again when it
has changed more. Two groups given one name are one only where their videos are near the larger
one's centre (TRIM); the rest are dropped.

A second pass makes the topics and occasions that run across shows (Christmas, Dinosaurs, Baking, Military History): each video's embedding, without
the direction of its show and of its channel, is clustered, and the clusters the model names a topic, occasion or activity become groups too. A video
can be in a show and in topics. Nothing in it comes from the groups there were; they only score the result (`compare`).

It is repeatable: the same library gives the same groups. Memory is about 4 GB for 90,000 videos, and a few minutes."""

import collections
import json
import os
import re
import sys
from collections.abc import Iterable, Sequence
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import igraph
import leidenalg
import numpy as np
import scipy.sparse as sp
from sklearn.cluster import AgglomerativeClustering
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize
from strata_python.clients import models as service

from tubes import db, groups, library, settings, similar, sorter

PLAIN = frozenset(
    [
        "full",
        "episode",
        "episodes",
        "kids",
        "cartoon",
        "cartoons",
        "children",
        "official",
        "video",
        "videos",
        "compilation",
        "season",
        "new",
        "best",
        "learn",
        "learning",
        "fun",
        "play",
        "watch",
        "more",
        "youtube",
        "subscribe",
        "live",
        "part",
        "minutes",
        "hour",
        "hours",
        "clip",
        "clips",
        "short",
        "shorts",
        "show",
        "shows",
        "games",
        "game",
        "series",
        "english",
        "free",
        "song",
        "songs",
        "tv",
        "channel",
        "make",
        "made",
    ]
)  # says nothing of what a video is about
EDGE = frozenset(
    [
        "the",
        "and",
        "of",
        "to",
        "in",
        "a",
        "for",
        "with",
        "on",
        "is",
        "from",
        "by",
        "at",
        "it",
        "its",
        "you",
        "your",
        "this",
        "that",
        "are",
        "how",
        "s",
        "w",
        "x",
        "ft",
        "vs",
        "or",
        "my",
        "me",
        "we",
        "our",
        "all",
    ]
)  # a phrase neither starts nor ends with one
STOP = sorted(PLAIN | EDGE)
NEIGHBOURS = 16
USEFUL = ("show or franchise", "topic", "occasion", "activity or format")
NAME_SAME = 0.7  # the share of a group's videos then and now that are in both, at least, for its name to stay
TRIM = 0.6  # cosine to the larger group's centre, at least, for a video of a second group of one name to stay
TOPIC_TYPES = ("topic", "occasion", "activity or format")  # what the second pass may make: shows were made by the first
TOPIC_LEAST = 30  # videos in a topic
LEAST = 15  # videos in a group
FEWEST = 300  # videos in the library
SAID = re.compile(r"[a-z0-9][a-z0-9']+")


def words(text: str) -> list[str]:
    return SAID.findall(text.lower().replace("’", "'"))


def plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", text.lower().replace("&", "and").replace("’", ""))).strip()


def phrases(title: str) -> set[str]:
    w = title.split()
    return {" ".join(w[i : i + n]) for n in (1, 2, 3) for i in range(len(w) - n + 1)}


# --- the videos --------------------------------------------------------------------------------------------------------------------


def read() -> list[dict[str, Any]]:
    """The videos that may be in a group: shown, not known to be a clip or a promo, one of each exact repeat. With `said` (the words they are
    compared by) and `plain` (their title's)."""
    ok, args = library.shown()
    with db.connect() as con:
        found = db.rows(
            con.execute(
                f"""SELECT v.id, v.platform, v.channel_id, c.title AS channel, v.title, v.duration, v.views, v.series, v.description FROM videos v
                    LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id
                    WHERE {ok} AND v.id NOT IN (SELECT e.video_id FROM video_extents e WHERE e.extent IN ('clip', 'promo'))
                    ORDER BY v.id""",  # noqa: S608 (library's own SQL; every value is bound)
                args,
            )
        )
        tags: dict[str, list[str]] = {}
        for vid, value in con.execute(
            "SELECT owner_id, value FROM tags WHERE owner = 'video' AND kind IN ('keyword', 'genre') ORDER BY owner_id, rank, value"
        ):
            tags.setdefault(vid, []).append(value)
    extra = repeats(found)
    videos = [v for v in found if v["id"] not in extra]
    with db.connect() as con:
        vec = {
            r[0]: np.asarray(json.loads(r[1]), dtype=np.float32)
            for r in con.execute(
                "SELECT video_id, CAST(vector AS TEXT) FROM embeddings WHERE model = ?", (similar.MODEL,)
            )
        }
    left = [v for v in videos if v["id"] not in vec]
    if left:
        print(f"  {len(left)} videos have no embedding yet (tubes embed): left to `tubes sort`", flush=True)
    videos = [v for v in videos if v["id"] in vec]
    for v in videos:
        x = vec[v["id"]]
        v["vec"] = x / (np.linalg.norm(x) or 1.0)
    size = collections.Counter(v["channel_id"] for v in videos)
    used = collections.Counter((v["channel_id"], t) for v in videos for t in {t.lower() for t in tags.get(v["id"], ())})
    for v in videos:
        cid = v["channel_id"]
        own = [t for t in tags.get(v["id"], ()) if size[cid] < 30 or used[cid, t.lower()] < 0.6 * size[cid]][:15]
        opening = words(" ".join(re.sub(r"https?://\S+", "", v["description"] or "").split())[:600])[:25]
        v["said"] = " ".join([v["title"]] * 3 + own + [v["series"] or ""] + opening)
        v["plain"] = plain(v["title"])
        v["phrases"] = phrases(v["plain"])
    return videos


def repeats(videos: Sequence[dict[str, Any]]) -> set[str]:
    """The ids of exact repeats: the same title and length (within 3 s or 2%), all but the most viewed of each."""
    by: dict[str, list[dict[str, Any]]] = {}
    for v in videos:
        key = plain(re.sub(r"[#@]\w+", "", v["title"]))
        if len(key) > 5 and v["duration"]:
            by.setdefault(key, []).append(v)
    out: set[str] = set()
    for same in by.values():
        same.sort(key=lambda v: (v["duration"], v["id"]))
        run = [same[0]]
        for v in [*same[1:], None]:
            if v and v["duration"] - run[-1]["duration"] <= max(3, 0.02 * v["duration"]):
                run.append(v)
                continue
            best = max(run, key=lambda x: (x["views"] or 0, x["id"]))
            out |= {x["id"] for x in run if x is not best}
            run = [v] if v else []
    return out


# --- finding groups ------------------------------------------------------------------------------------------------------------------


def nearest(z: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """Each row's `k` most alike rows (itself left out) and how alike: exact, a block at a time."""
    at, how = np.empty((len(z), k), np.int64), np.empty((len(z), k), np.float32)
    for start in range(0, len(z), 2000):
        alike = z[start : start + 2000] @ z.T
        rows = np.arange(len(alike))
        alike[rows, start + rows] = -1
        top = np.argpartition(-alike, k - 1, axis=1)[:, :k]
        at[start : start + len(alike)], how[start : start + len(alike)] = top, np.take_along_axis(alike, top, 1)
    return at, how


def thick(z: np.ndarray, k: int, least: float, resolution: float) -> list[list[int]]:
    """Where the joins between alike rows are thick: lists of rows."""
    at, how = nearest(z, min(k, len(z) - 1))
    src = np.repeat(np.arange(len(z)), at.shape[1])
    keep = how.ravel() > least
    g = igraph.Graph(n=len(z), edges=np.c_[src[keep], at.ravel()[keep]].tolist())
    g.es["weight"] = how.ravel()[keep].tolist()
    g.simplify(combine_edges="max")
    found = leidenalg.find_partition(
        g,
        leidenalg.RBConfigurationVertexPartition,
        weights="weight",
        resolution_parameter=resolution,
        seed=1,
        n_iterations=2,
    )
    return [list(c) for c in found]


def vectors(matrix: Any, size: int) -> np.ndarray:
    return normalize(TruncatedSVD(size, random_state=0).fit_transform(matrix) + 1e-9).astype("float32")


class Finder:
    def __init__(self, videos: list[dict[str, Any]]) -> None:
        self.videos = videos
        tf = TfidfVectorizer(
            tokenizer=words,
            token_pattern=None,
            ngram_range=(1, 2),
            min_df=6,
            max_df=0.15,
            sublinear_tf=True,
            stop_words=STOP,
        )
        self.matrix = tf.fit_transform([v["said"] for v in videos])
        self.z = np.array(
            [v["vec"] for v in videos], dtype=np.float32
        )  # joined by meaning; the words still cut and name
        self.uses = collections.Counter(p for v in videos for p in v["phrases"])
        self.found: list[dict[str, Any]] = []
        self.build(self.joined(thick(self.z, NEIGHBOURS, 0.35, 10)))
        self.rejoin()

    def joined(self, fine: list[list[int]]) -> list[list[int]]:
        """Fine groups marked by the same few words, as one."""
        fine = [c for c in fine if len(c) >= 12]
        mean = sp.vstack([sp.csr_matrix(self.matrix[c].mean(0)) for c in fine]).tocsr()
        rare = np.log(1 / (np.asarray((mean > 0.02).mean(0)).ravel() + 1e-3))
        marked = mean.multiply(rare).tocsr()
        top = sp.lil_matrix(marked.shape)
        for r in range(marked.shape[0]):
            row = marked[r]
            for o in np.argsort(-row.data, kind="stable")[:8]:
                top[r, row.indices[o]] = row.data[o]
        unit = normalize(top.tocsr())
        alike = (unit @ unit.T).toarray()
        np.fill_diagonal(alike, 1)
        which = (
            AgglomerativeClustering(n_clusters=None, distance_threshold=0.6, metric="precomputed", linkage="average")
            .fit(np.clip(1 - alike, 0, 1))
            .labels_
        )
        out: dict[int, list[int]] = {}
        for c, label in zip(fine, which, strict=True):
            out.setdefault(int(label), []).extend(c)
        return [sorted(x) for x in out.values() if len(x) >= LEAST]

    def phrase(self, rows: Sequence[int], ban: frozenset[str] = frozenset()) -> list[tuple[float, str, float, float]]:
        """The phrases that mark these videos, best first: (how well, phrase, share of their titles that say it, share of its uses that are here)."""
        said = collections.Counter(p for i in rows for p in self.videos[i]["phrases"])
        out: list[tuple[float, str, float, float]] = []
        for p, n in said.items():
            w = p.split()
            if n < 0.2 * len(rows) or len(p) < 3 or p.isdigit() or ban & set(w) or not usable(w):
                continue
            share, here = n / len(rows), n / self.uses[p]
            if here >= 0.1:
                out.append((2 * share * here / (share + here) * (1 + 0.08 * (len(w) - 1)), p, share, here))
        return sorted(out, reverse=True)[:5]

    def cut(self, rows: list[int]) -> list[list[int]]:
        tf = TfidfVectorizer(
            tokenizer=words,
            token_pattern=None,
            ngram_range=(1, 2),
            min_df=max(4, len(rows) // 300),
            max_df=0.35,
            sublinear_tf=True,
            stop_words=STOP,
        )
        try:
            m = tf.fit_transform([self.videos[i]["said"] for i in rows])
        except ValueError:
            return [
                rows
            ]  # every word is in too many of them (a templated series), or in too few: nothing tells them apart, so no cut
        if m.shape[1] < 2:
            return [rows]  # one word left: nothing to cut by
        z = vectors(m, min(60, m.shape[1] - 1, len(rows) - 1))
        return [[rows[i] for i in c] for c in thick(z, 11, 0.3, 1.2)]

    def build(self, starts: list[list[int]]) -> None:
        """The groups, each mixed one cut again (twice at most) with its pieces beside it."""
        todo: list[tuple[list[int], int, frozenset[str]]] = [(x, 0, frozenset()) for x in starts]
        seen: dict[str, dict[str, Any]] = {}
        made: list[dict[str, Any]] = []
        while todo:
            rows, depth, ban = todo.pop()
            marks = self.phrase(rows, ban)
            made.append(dict(rows=rows, marks=marks))
            common = collections.Counter(w for i in rows for w in set(self.videos[i]["plain"].split()))
            ban = ban | {w for w, n in common.items() if n >= 0.5 * len(rows)}
            channel = collections.Counter(self.videos[i]["channel_id"] for i in rows).most_common(1)[0][1]
            style = bool(marks) and channel > 0.75 * len(rows) and marks[0][3] >= 0.9
            if depth < 2 and len(rows) >= 100:
                mixed = not marks or marks[0][2] < 0.6 or marks[0][0] < 0.55 or (style and len(rows) >= 250)
                if mixed:
                    pieces = [p for p in self.cut(rows) if len(p) >= 20]
                    good = [p for p in pieces if (m := self.phrase(p, ban)) and m[0][0] > 0.4 and m[0][2] > 0.45]
                    if len(good) >= 2:
                        todo += [(p, depth + 1, ban) for p in good]
        for g in sorted(made, key=lambda g: (-len(g["rows"]), g["rows"][0])):
            m = g["marks"]
            g["phrase"] = m[0][1] if m and m[0][0] > 0.35 and m[0][2] > 0.4 else None
            g["all"] = set(g["rows"]) | (self.saying(g["phrase"]) if g["phrase"] else set())
            if g["phrase"] in seen and g["phrase"]:
                seen[g["phrase"]]["all"] |= g["all"]
                continue
            if g["phrase"]:
                seen[g["phrase"]] = g
            self.found.append(g)

    def saying(self, phrase: str) -> set[int]:
        return {i for i, v in enumerate(self.videos) if phrase in v["phrases"]}

    def rejoin(self) -> None:
        """Something cut into pieces (its toys, its compilations, one channel's style): a phrase most titles of two groups or more say, and mostly
        said in them, makes a group of every title that says it, beside the pieces."""
        have = {g["phrase"] for g in self.found}
        by: dict[str, list[int]] = {}
        for j, g in enumerate(self.found):
            said = collections.Counter(p for i in g["rows"] for p in self.videos[i]["phrases"])
            for p, n in said.items():
                if n >= 0.5 * len(g["rows"]) and len(p) > 3 and not p.isdigit() and usable(p.split()):
                    by.setdefault(p, []).append(j)
        made: list[dict[str, Any]] = []
        for p, where in sorted(by.items(), key=lambda x: (-len(x[0].split()), x[0])):
            if len(where) < 2 or p in have or self.uses[p] < 80:
                continue
            core = {i for j in where for i in self.found[j]["rows"] if p in self.videos[i]["phrases"]}
            share = len(core) / self.uses[p]
            if share < (0.5 if " " in p else 0.65) or len(core) < 60:
                continue
            every = self.saying(p)
            if any(len(every & g["all"]) > 0.8 * len(every | g["all"]) for g in [*self.found, *made]):
                continue
            made.append(dict(rows=sorted(core), marks=[(share, p, 1.0, share)], phrase=p, all=every, again=True))
        made.sort(key=lambda g: (-len(g["all"]), g["phrase"]))
        for g in made:
            if not any(x.get("again") and len(g["all"] & x["all"]) >= 0.7 * len(g["all"]) for x in self.found):
                self.found.append(g)

    def scores(self, g: dict[str, Any]) -> list[tuple[str, float]]:
        """Its videos, those that represent it best first: how near each is to its centre, more for a title that says its phrase."""
        rows = sorted(g["all"])
        centre = self.z[rows].mean(0)
        near = self.z[rows] @ (centre / np.linalg.norm(centre))
        says = np.array([0.25 if g["phrase"] and g["phrase"] in self.videos[i]["phrases"] else 0.0 for i in rows])
        scored = [(self.videos[i]["id"], round(float(x), 4)) for i, x in zip(rows, near + says, strict=True)]
        return sorted(scored, key=lambda x: (-x[1], x[0]))


def usable(w: Sequence[str]) -> bool:
    """Whether words make a phrase that says something: not all plain, and not starting or ending on a small word."""
    return bool(set(w) - PLAIN - EDGE) and w[0] not in EDGE and w[-1] not in EDGE


# --- names ---------------------------------------------------------------------------------------------------------------------------

SYSTEM = """Groups of videos came out of automatic clustering of a home video library. For each group you get its most distinctive phrases, the titles nearest its centre (marked *) and a few other titles (marked -). Give: name, the short plain name a person would use as a tag for what these videos share (a show's proper name, a topic, an occasion), 1 to 4 words, title case, the show, franchise or topic itself, without words that only say its format (Compilation, Episodes, Mega Mix, Learn, Explores) and without the channel's boilerplate; type; coherent: true if at least 80% of the titles clearly fit the name. A real person or creator is type "person or creator". If the videos only share a channel, network or style, type is "channel or network"; if nothing, "mixed". Use only what the titles show."""
TYPES = [*USEFUL, "person or creator", "channel or network", "mixed"]
SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["groups"],
    "properties": {
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["i", "name", "type", "coherent"],
                "properties": {
                    "i": {"type": "integer"},
                    "name": {"type": "string"},
                    "type": {"type": "string", "enum": TYPES},
                    "coherent": {"type": "boolean"},
                },
            },
        }
    },
}
CENTRE = 12  # titles nearest a group's centre that are shown to the model
OTHERS = 4


def centre(videos: Sequence[dict[str, Any]], rows: Sequence[int]) -> np.ndarray:
    """A group's centre: the mean of its videos' embeddings, as a unit vector."""
    c = np.mean([videos[i]["vec"] for i in rows], axis=0)
    return (c / (np.linalg.norm(c) or 1.0)).astype(np.float32)


def nearest_centre(videos: Sequence[dict[str, Any]], rows: Sequence[int]) -> list[int]:
    """The group's rows, nearest its centre first."""
    c = centre(videos, rows)
    return sorted(rows, key=lambda i: (-float(videos[i]["vec"] @ c), i))


def name(
    new: Sequence[dict[str, Any]], videos: Sequence[dict[str, Any]], space: np.ndarray | None = None
) -> list[dict[str, Any]]:
    """What the language model calls each of these groups: `{name, type, coherent}`, `{}` for one it left out.
    The titles shown are the ones nearest the group's centre in `space` (one row per video; the embeddings when not given)."""
    out: list[dict[str, Any]] = [{} for _ in new]
    for start in range(0, len(new), 8):
        lines: list[str] = []
        for n, g in enumerate(new[start : start + 8]):
            rows = sorted(g["all"])
            if space is None:
                rows = nearest_centre(videos, rows)
            else:
                c = space[rows].mean(0)
                c /= np.linalg.norm(c) or 1.0
                rows.sort(key=lambda i: (-float(space[i] @ c), i))
            others = rows[CENTRE :: max(1, (len(rows) - CENTRE) // OTHERS)][:OTHERS]
            top = collections.Counter(videos[i]["channel"] or "" for i in rows).most_common(3)
            lines.append(
                f"[{n}] {len(rows)} videos; phrases: {', '.join(m[1] for m in g['marks'])}; channels: {', '.join(f'{c} ({k})' for c, k in top)}"
            )
            lines += [f"   * {videos[i]['title'][:95]}" for i in rows[:CENTRE]]
            lines += [f"   - {videos[i]['title'][:95]}" for i in others]
        if sorter.spent() >= settings.get_float("sort_usd"):
            print(
                "  the month's dollars for the language model are spent (sort_usd): the rest of the new groups wait",
                file=sys.stderr,
            )
            break
        r = service.run(
            "text",
            dict(prompt="\n".join(lines), system=SYSTEM, schema=SCHEMA, max_tokens=4000, effort="low"),
            app="tubes",
            priority="low",
            model=settings.get("sort_model"),
            timeout=1800,
        )
        sorter.spend(float(r.get("cost_usd") or 0))
        for x in (r.get("json") or {}).get("groups", []):
            if isinstance(x.get("i"), int) and 0 <= x["i"] < min(8, len(new) - start):
                out[start + x["i"]] = x
    return out


def key(text: str) -> str:
    return plain(text).replace(" videos", "").replace("the ", "")


def settle(
    found: Sequence[dict[str, Any]], finder: Finder, kept: dict[int, tuple[str, str | None]]
) -> list[dict[str, Any]]:
    """The groups to keep, named: one that was there under its name and kind while it is much as it was (NAME_SAME), else, and for a new one, the
    model's name when it makes sense of the group. Two of one name are one, where the second's videos are near the first's centre (TRIM)."""
    old = groups.members()
    ids = groups.same([dict.fromkeys((finder.videos[i]["id"] for i in g["all"]), 1.0) for g in found], old)
    asked = bool(settings.get("sort_model"))
    again: set[int] = set()  # indexes of the found groups to be named now: new, or named before and no longer fitting
    if asked:
        for n, gid in enumerate(ids):
            if gid is not None:
                now = {finder.videos[i]["id"] for i in found[n]["all"]}
                if len(now & old[gid]) < NAME_SAME * len(now | old[gid]):
                    again.add(n)  # changed enough that the name may no longer say what it holds
        if again:
            print(f"  {len(again)} kept groups changed too much to keep their names: named again", flush=True)
        again |= {n for n, gid in enumerate(ids) if gid is None}
    todo = sorted(again)
    said = dict(zip(todo, name([found[n] for n in todo], finder.videos), strict=True)) if todo else {}
    out: dict[str, dict[str, Any]] = {}
    for n, (g, gid) in sorted(enumerate(zip(found, ids, strict=True)), key=lambda p: -len(p[1][0]["all"])):
        if n in again or gid is None:
            x = said.get(n)
            if not x or x["type"] not in USEFUL or not x["coherent"] or not str(x["name"]).strip():
                continue
            g["name"], g["kind"] = str(x["name"]).strip(), x["type"]
        else:
            g["name"], g["kind"] = kept[gid]
        g["new"] = gid is None
        k = key(g["name"])
        if k in out:
            if g.get("again") and plain(g["name"]) != g["phrase"]:
                continue  # a word like "friends" gathers too much under a show's name
            rows = sorted(out[k]["all"])
            c = centre(finder.videos, rows)
            out[k]["all"] |= {i for i in g["all"] if float(finder.videos[i]["vec"] @ c) >= TRIM}
            out[k]["new"] = out[k]["new"] and g["new"]
        else:
            out[k] = g
    return [g for g in out.values() if len(g["all"]) >= LEAST]


def residual(finder: Finder, shows: Sequence[dict[str, Any]]) -> np.ndarray:
    """Each video's embedding without the direction of its show (the smallest show group it is in) and of its channel (when it has 30 videos),
    as unit vectors: what is left says what a video is about, not whose it is."""
    videos, r = finder.videos, finder.z.copy()
    home: dict[int, set[int]] = {}
    for g in sorted(shows, key=lambda g: -len(g["all"])):
        for i in g["all"]:
            home[i] = g["all"]  # the smaller group is set last
    by_show: dict[int, list[int]] = {}
    for i, rows in home.items():
        by_show.setdefault(id(rows), []).append(i)
    by_channel: dict[str, list[int]] = {}
    for i, v in enumerate(videos):
        by_channel.setdefault(v["channel_id"], []).append(i)
    for rows in [*by_show.values(), *(c for c in by_channel.values() if len(c) >= 30)]:
        at = np.array(rows)
        c = r[at].mean(0)
        size = float(np.linalg.norm(c))
        if size > 0:
            c /= size
            r[at] -= (r[at] @ c)[:, None] * c
    return (r / (np.linalg.norm(r, axis=1, keepdims=True) + 1e-9)).astype(np.float32)


def topics(finder: Finder, shows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The topics, occasions and activities that run across the shows, named by the model: `{name, kind, videos}`. A name a show already has is left to it."""
    r = residual(finder, shows)
    found = [
        dict(all=set(c), marks=finder.phrase(sorted(c)), phrase=None)
        for c in thick(r, NEIGHBOURS, -1.0, 10)
        if len(c) >= TOPIC_LEAST
    ]
    if not settings.get("sort_model") or not found:
        return []
    taken = {key(g["name"]) for g in shows}
    out: dict[str, dict[str, Any]] = {}
    for g, x in sorted(zip(found, name(found, finder.videos, r), strict=True), key=lambda p: -len(p[0]["all"])):
        if not x or x["type"] not in TOPIC_TYPES or not str(x["name"]).strip() or key(str(x["name"])) in taken:
            continue  # the model's "coherent" is not asked of a topic: one holds what runs through many shows
        rows = sorted(g["all"])
        c = r[rows].mean(0)
        c /= np.linalg.norm(c) or 1.0
        scored = sorted(
            ((finder.videos[i]["id"], round(float(r[i] @ c), 4)) for i in rows), key=lambda t: (-t[1], t[0])
        )
        k = key(str(x["name"]))
        if k not in out:
            out[k] = dict(name=str(x["name"]).strip(), kind=x["type"], videos=scored, centre=c)
        else:  # the same topic split in two: the second's videos near the first's centre join it
            have = {vid for vid, _ in out[k]["videos"]}
            first = out[k]["centre"]
            for i in rows:
                near = round(float(r[i] @ first), 4)
                if finder.videos[i]["id"] not in have and near >= TRIM:
                    out[k]["videos"].append((finder.videos[i]["id"], near))
    return [{a: b for a, b in g.items() if a != "centre"} for g in out.values()]


RESCUE_PLATFORMS = ("iplayer", "plex")  # the curated sources: their videos are worth a group of three
RESCUE_SAME = 0.8  # cosine of a proposed group's centre to an existing group's for them to be the same group
RESCUE_BATCH = 80
RESCUE_LEAST = 3
RESCUE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["groups"],
    "properties": {
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "type", "members"],
                "properties": {
                    "name": {"type": "string"},
                    "type": {"type": "string", "enum": [*TOPIC_TYPES, "show or franchise", "none"]},
                    "members": {"type": "array", "items": {"type": "integer"}},
                },
            },
        }
    },
}
RESCUE_SYSTEM = (
    "These videos fit none of a library's existing groups. Propose groups for the ones that belong together: a show or franchise "
    "(episodes of one programme, or films of one series), a topic, an occasion or an activity. Give each group a short plain name "
    "(1 to 4 words, title case) that is the show, franchise or topic itself, without words that only say its format (Episodes, Films, Series, Days), its type and the numbers of its videos. One show is one group, however many videos it has. Put a video in no group if it stands alone. "
    "Use only what the titles and channels show."
)


def rescue(finder: Finder, made: list[dict[str, Any]]) -> None:
    """Groups for the curated videos that are in none: the model groups them in batches. A proposal that is the same as a group there already (RESCUE_SAME) joins it; any other of RESCUE_LEAST or more is a new group. Adds the groups it makes to `made`."""
    videos = finder.videos
    at = {v["id"]: i for i, v in enumerate(videos)}
    held = {vid for g in made for vid, _ in g["videos"]}
    left = [i for i, v in enumerate(videos) if v["platform"] in RESCUE_PLATFORMS and v["id"] not in held]
    if not left:
        return
    if not settings.get("sort_model"):
        return
    centres: list[np.ndarray | None] = [
        centre(videos, [at[vid] for vid, _ in g["videos"] if vid in at] or [0]) if g["videos"] else None for g in made
    ]
    print(f"  {len(left)} curated videos in no group", flush=True)
    stray = sorted(
        left, key=lambda i: (videos[i]["channel"] or "", videos[i]["title"])
    )  # a show's episodes fall in one batch
    fresh: list[dict[str, Any]] = []
    where = {key(g["name"]): n for n, g in enumerate(made)}

    def join(group: dict[str, Any], c: np.ndarray, rows: Sequence[int]) -> None:
        """Add the videos not yet in `group`, scored by how near they are to its centre `c`."""
        have = {vid for vid, _ in group["videos"]}
        group["videos"] += [
            (videos[i]["id"], round(float(videos[i]["vec"] @ c), 4)) for i in rows if videos[i]["id"] not in have
        ]

    for start in range(0, len(stray), RESCUE_BATCH):
        if sorter.spent() >= settings.get_float("sort_usd"):
            print("  the month's budget for the model is spent: the rest are left", file=sys.stderr)
            break
        chunk = stray[start : start + RESCUE_BATCH]
        prompt = "\n".join(f"{n}. {videos[i]['title'][:90]} | {videos[i]['channel']}" for n, i in enumerate(chunk))
        said = service.run(
            "text",
            dict(prompt=prompt, system=RESCUE_SYSTEM, schema=RESCUE_SCHEMA, max_tokens=6000, effort="low"),
            app="tubes",
            priority="low",
            model=settings.get("sort_model"),
            timeout=1800,
        )
        sorter.spend(float(said.get("cost_usd") or 0))
        for p in (said.get("json") or {}).get("groups", []):
            rows = sorted({chunk[n] for n in p["members"] if isinstance(n, int) and 0 <= n < len(chunk)})
            label = str(p["name"]).strip()
            if len(rows) < RESCUE_LEAST or p["type"] == "none" or not label:
                continue
            c = centre(videos, rows)
            near = [(float(x @ c), n) for n, x in enumerate(centres) if x is not None]
            best = max(near, default=(0.0, -1))
            if best[0] >= RESCUE_SAME:
                join(made[best[1]], centres[best[1]], rows)
            elif key(label) in where:  # the name of a group there is: they are the same group
                n = where[key(label)]
                if centres[n] is not None:
                    join(made[n], centres[n], rows)
                else:
                    join(made[n], c, rows)
            else:
                kind = p["type"] if p["type"] in (*TOPIC_TYPES, "show or franchise") else "topic"
                group = dict(name=label, kind=kind, videos=[])
                join(group, c, rows)
                where[key(label)] = len(made)
                made.append(group)
                centres.append(c)
                fresh.append(group)
    print(
        f"  the model proposed {len(fresh)} new groups for what was left: {', '.join(g['name'] for g in fresh)}",
        flush=True,
    )
    return fresh


def compare(videos: Sequence[dict[str, Any]], made: Sequence[dict[str, Any]]) -> None:
    """The groups there are, as a score for the new ones: how many hold at least 60% of their shown videos in one new group. They steer nothing."""
    shown = {v["id"] for v in videos}
    sets = [{vid for vid, _ in g["videos"]} for g in made]
    names = {g["id"]: g["name"] for g in groups.every()}
    good, missed = 0, []
    for gid, members in groups.members().items():
        mine = members & shown
        if len(mine) < 30:
            continue
        if max((len(mine & s) for s in sets), default=0) >= 0.6 * len(mine):
            good += 1
        else:
            missed.append(names[gid])
    print(
        f"  the groups there are: {good} of {good + len(missed)} are held 60% by one new group; not: {', '.join(missed[:40])}"
    )


def main(argv: Iterable[str]) -> int:
    args = list(argv)
    if len(args) != 1:
        print("usage: regroup.py OUT.json", file=sys.stderr)
        return 2
    videos = read()
    print(f"  {len(videos)} videos", flush=True)
    if len(videos) < FEWEST:
        print(f"  Too few to make groups of (under {FEWEST}): nothing is written.", file=sys.stderr)
        return 1
    finder = Finder(videos)
    kept = {g["id"]: (g["name"], g["kind"]) for g in groups.every()}
    done = settle(finder.found, finder, kept)
    out = [dict(name=g["name"], kind=g["kind"], videos=finder.scores(g)) for g in done]
    out += topics(finder, [g for g in done if g["kind"] == "show or franchise"])
    rescue(finder, out)
    compare(videos, out)
    with open(args[0], "w", encoding="utf8") as f:
        json.dump(dict(groups=out, seen=[v["id"] for v in videos]), f, ensure_ascii=False)
    fresh = sorted(g["name"] for g in done if g["new"])
    print(f"  {len(finder.found)} found, {len(done)} kept, {len(fresh)} new: {', '.join(fresh)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
