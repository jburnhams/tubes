"""Oak National Academy's lessons as a source (`platform` 'oak'), through its open API (https://open-api.thenational.academy), whose key
comes from the environment only (`OAK_API_KEY`) and is never sent to a browser.

What Tubes keeps:
  a programme (a subject in a year, such as `maths-primary-year-1`)  a channel `oak-<programme>`, followed by adding `oak:<programme>`;
  a lesson    a video (kind `episode`; `season` is its unit's place in the year, `series` the unit's title, `episode` its place in the unit),
              and an episode of the channel's guide (episodes.py, source `oak`) saying what it teaches, its keywords, its quizzes with
              their answers and its resources.
Everything asked of a lesson is kept under `data_dir/oak/<video>`: `lesson.json`, a frame of the video as its picture, and its worksheets
and slides, so a sync asks only about lessons it does not have. A video is a plain MP4 the API redirects to, copied by ffmpeg when first
played (fetcher.py); its subtitles are the API's WebVTT (subtitles.py). Lessons are under the Open Government Licence, so each one's
description carries the credit the terms ask for. The API allows 1,000 requests an hour and Tubes makes at most PER_HOUR; a new lesson takes up to eight."""

import hashlib
import json
import os
import re
import subprocess
import urllib.request
from datetime import datetime, timedelta
from typing import Any

from strata_python import oslib
from strata_python.files import atomic_path, write_json_atomic
from strata_python.http import Http

from tubes import USER_AGENT, cache, settings
from tubes.db import Row
from tubes.shape import Json, arr, obj, objs

PREFIX = "oak-"
SOURCE = "oak"
API = "https://open-api.thenational.academy/api/v1"
LICENCE = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
PROGRAMME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+){1,8}$")
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,200}$")
ADD = re.compile(r"^oak:([a-z0-9-]+)$")
RESOURCES = dict(
    slideDeck="Slides",
    worksheet="Worksheet",
    worksheetAnswers="Worksheet answers",
    supplementaryResource="Additional material",
)
PICTURE = "picture.jpg"
PICTURE_AT = 60  # seconds in: past the title card
PER_HOUR = 750  # requests of the API in any hour: ours, under its 1,000
RECHECK = timedelta(days=7)  # a lesson with no video is asked about again


class OakError(RuntimeError):
    pass


class Later(OakError):
    """Our own hourly limit is used up: what is left waits for a later run, which is no fault."""


def _take() -> None:
    """Count a request against PER_HOUR, over every process (the server and the CLI), or raise Later."""
    path = os.path.join(settings.data_dir(), SOURCE, "requests.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a", encoding="utf8") as lock, oslib.file_lock(lock):
        now = cache.utcnow().timestamp()
        try:
            with open(path, encoding="utf8") as f:
                times = [t for t in arr(json.load(f)) if isinstance(t, float) and t > now - 3600]
        except (OSError, ValueError):
            times = []
        if len(times) >= PER_HOUR:
            raise Later(f"{PER_HOUR} requests were made of Oak in the last hour; the rest waits.")
        write_json_atomic(path, [*times, now])


class _Stay(urllib.request.HTTPRedirectHandler):
    """Do not follow: where a redirect points is what is wanted."""

    def redirect_request(self, *args: Any, **kw: Any) -> None:
        return None


_STAY = urllib.request.build_opener(_Stay)


def _open_stay(req: urllib.request.Request, timeout: float) -> Any:
    return _STAY.open(req, timeout=timeout)


HTTP = Http(USER_AGENT, min_interval=0.2, timeout=60)
REDIRECTS = Http(USER_AGENT, min_interval=0.2, opener=_open_stay)
FILES = Http(USER_AGENT, min_interval=0.2, timeout=300, max_bytes=300_000_000)


def configured() -> bool:
    return bool(os.environ.get("OAK_API_KEY"))


def _base() -> str:
    return os.environ.get("OAK_API_URL", API).rstrip("/")


def _headers() -> dict[str, str]:
    key = os.environ.get("OAK_API_KEY")
    if not key:
        raise OakError("Oak needs OAK_API_KEY in the server’s environment.")
    return {"Authorization": f"Bearer {key}"}


def call(path: str, body: object = None, missing: bool = False) -> Any:
    """The API's JSON answer; None for a 404 when `missing` allows it."""
    headers = _headers()
    _take()
    r = HTTP.request(
        "GET" if body is None else "POST", f"{_base()}/{path}", json_body=body, headers=headers, idempotent=True
    )
    if missing and r.status == 404:
        return None
    if not r.ok:
        raise OakError(f"Oak answered {r.status} for {path.split('?')[0]}." if r.status else f"Oak: {r.error}")
    return r.json()


def location(slug: str, kind: str = "video") -> str | None:
    """Where an asset is downloaded from (a signed address that soon expires, but for a video); None when the lesson has none to give."""
    headers = _headers()
    _take()
    r = REDIRECTS.request("GET", f"{_base()}/lessons/{slug}/assets/{kind}", headers=headers)
    if r.status in (400, 404):  # blocked for copyright, or no such asset
        return None
    to = r.headers.get("location", "")
    if r.status not in (301, 302, 303, 307, 308) or not to.startswith(("https://", "http://")):
        raise OakError(f"Oak answered {r.status} for the {kind} of {slug}.")
    return to


def video_id(slug: str) -> str:
    """A lesson's id here, within the 64 characters ids have."""
    full = PREFIX + slug
    if len(full) <= 64:
        return full
    return f"{full[:51]}-{hashlib.sha1(slug.encode(), usedforsecurity=False).hexdigest()[:12]}"


def channel_id(programme: str) -> str:
    return video_id(programme)


def parse(text: str) -> str | None:
    """The programme of `oak:<programme>`, else None."""
    m = ADD.match(text.strip())
    return m[1] if m and PROGRAMME.match(m[1]) else None


def folder(vid: str) -> str:
    return os.path.join(settings.data_dir(), SOURCE, cache.folder_name(vid))


def file(vid: str, name: str) -> str | None:
    """A kept file of a lesson (its picture, a resource), or None."""
    if not re.match(r"^oak-[a-z0-9-]{1,60}$", vid) or not re.match(r"^[A-Za-z]+\.[a-z0-9]{1,5}$", name):
        return None
    f = os.path.join(folder(vid), name)
    return f if os.path.isfile(f) else None


def held(vid: str) -> Row | None:
    """What was kept of a lesson, or None."""
    try:
        with open(os.path.join(folder(vid), "lesson.json"), encoding="utf8") as f:
            found = obj(json.load(f))
    except (OSError, ValueError):
        return None
    none = found.get("none")
    return None if none and cache.utcnow() - datetime.fromisoformat(str(none)) >= RECHECK else found


def video_url(vid: str, slug: str) -> str:
    """A lesson's video address: the one kept, else asked once and kept."""
    found = held(vid) or {}
    if url := found.get("video"):
        return str(url)
    url = location(slug)
    if url is None:
        raise OakError("Oak no longer gives this lesson's video.")
    if found:
        write_json_atomic(os.path.join(folder(vid), "lesson.json"), dict(found, video=url))
    return url


def forget_url(vid: str) -> None:
    """A fetch from the kept address failed: ask for it again next time, in case Oak moved the video."""
    if (found := held(vid)) and found.pop("video", None):
        write_json_atomic(os.path.join(folder(vid), "lesson.json"), found)


def programme(name: str) -> Row:
    """`{subject, year, units: [{slug, title, order, lessons: [{slug, title, order}]}]}` of a programme."""
    if not PROGRAMME.match(name):
        raise OakError(f"{name!r} is not an Oak programme.")
    about = call(f"programmes/{name}", missing=True)
    if about is None:
        raise OakError(f"Oak has no programme {name}.")
    units: list[Row] = []
    for u in objs(call(f"programmes/{name}/units")):
        summary = obj(call(f"units/{u['unitSlug']}/summary"))
        lessons = [
            dict(slug=str(x["lessonSlug"]), title=str(x["lessonTitle"]), order=int(x.get("lessonOrder") or n))
            for n, x in enumerate(objs(summary.get("unitLessons")), 1)
            if x.get("state") == "published" and SLUG.match(str(x.get("lessonSlug")))
        ]
        units.append(dict(slug=u["unitSlug"], title=u["unitTitle"], order=int(u["unitOrder"]), lessons=lessons))
    return dict(subject=obj(about).get("subjectTitle"), year=obj(about).get("yearTitle"), units=units)


def _answer(a: Json) -> str:
    def said(x: object) -> str:
        return str(obj(x).get("content")) if obj(x).get("type") == "text" else "(picture)"

    if "matchOption" in a:
        return f"{said(a['matchOption'])} → {said(a.get('correctChoice'))}"
    right = "" if a.get("distractor", False) or "order" in a else " ✓" if "distractor" in a else ""
    return said(a) + right


def quiz(questions: object) -> list[str]:
    """Each question with its answers under it: the right choice ticked, an order in its order."""
    out: list[str] = []
    for n, q in enumerate(objs(questions), 1):
        answers = objs(q.get("answers"))
        if q.get("questionType") == "order":
            answers = sorted(answers, key=lambda a: a.get("order") or 0)
        text = str(q.get("question") or "").replace("{{}}", "____")
        out.append("\n".join([f"{n}. {text}", *(f"   • {_answer(a)}" for a in answers)]))
    return out


def _download(url: str, vid: str, name: str) -> str | None:
    r = FILES.request("GET", url)
    if not r.ok or not r.body:
        return None
    ext = os.path.splitext(url.split("?")[0])[1].lstrip(".").lower()
    out = os.path.join(folder(vid), f"{name}.{ext if re.match(r'^[a-z0-9]{1,5}$', ext) else 'bin'}")
    with atomic_path(out) as tmp, open(tmp, "wb") as f:
        f.write(r.body)
    return os.path.basename(out)


def look(url: str, vid: str) -> tuple[float | None, bool]:
    """(the video's running time, whether its picture was kept), read from the file where it is."""
    ffmpeg = settings.get("ffmpeg")
    ffprobe = os.path.join(os.path.dirname(ffmpeg), os.path.basename(ffmpeg).replace("ffmpeg", "ffprobe"))
    try:
        p = subprocess.run(  # noqa: S603 - the configured ffprobe, and an https address from Oak
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", url],
            capture_output=True,
            text=True,
            timeout=90,
        )
        duration = float(p.stdout.strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        duration = None
    out = os.path.join(folder(vid), PICTURE)
    at = min(PICTURE_AT, (duration or 0) / 2)
    try:
        with atomic_path(out) as tmp:
            subprocess.run(  # noqa: S603 - as above
                [
                    ffmpeg,
                    "-v",
                    "error",
                    "-y",
                    "-ss",
                    str(at),
                    "-i",
                    url,
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=640:-2",
                    "-f",
                    "image2",
                    str(tmp),
                ],
                check=True,
                capture_output=True,
                timeout=90,
            )
    except (OSError, subprocess.SubprocessError):
        return duration, False
    return duration, True


def lesson(slug: str) -> Row | None:
    """Ask all that is kept of a lesson and keep it; None when it has no video to give (noted, and asked again after a week)."""
    vid = video_id(slug)
    url = location(slug)
    if url is None:
        os.makedirs(folder(vid), exist_ok=True)
        write_json_atomic(os.path.join(folder(vid), "lesson.json"), dict(none=cache.utcnow().isoformat()))
        return None
    summary = obj(call(f"lessons/{slug}/summary"))
    quizzes = obj(call(f"lessons/{slug}/quiz", missing=True))
    assets = obj(call(f"lessons/{slug}/assets", missing=True))
    os.makedirs(folder(vid), exist_ok=True)
    resources: dict[str, str] = {}
    for a in objs(assets.get("assets")):
        kind = str(a.get("type"))
        if kind in RESOURCES and (to := location(slug, kind)) and (name := _download(to, vid, kind)):
            resources[kind] = name
    duration, picture = look(url, vid)
    found = dict(
        slug=slug,
        video=url,  # a public address that does not expire, so a play asks the API nothing
        url=summary.get("canonicalUrl"),
        outcome=summary.get("pupilLessonOutcome"),
        points=[p.get("keyLearningPoint") for p in objs(summary.get("keyLearningPoints"))],
        keywords=[f"{k.get('keyword')}: {k.get('description')}" for k in objs(summary.get("lessonKeywords"))],
        keyword_names=[k.get("keyword") for k in objs(summary.get("lessonKeywords"))],
        misconceptions=[
            f"{m.get('misconception')}\n{m.get('response')}"
            for m in objs(summary.get("misconceptionsAndCommonMistakes"))
        ],
        tips=[t.get("teacherTip") for t in objs(summary.get("teacherTips"))],
        starter=quiz(quizzes.get("starterQuiz")),
        exit=quiz(quizzes.get("exitQuiz")),
        attribution=[str(x) for x in arr(assets.get("attribution"))],
        resources=resources,
        duration=duration,
        picture=picture,
    )
    write_json_atomic(os.path.join(folder(vid), "lesson.json"), found)
    return found


def credit(subject: str, found: Row) -> str:
    return "\n".join(
        [
            f"A {subject} lesson by Oak National Academy licensed under Open Government Licence (OGL): {LICENCE}",
            *found.get("attribution", []),
        ]
    )


def channel_row(name: str, about: Row, now: str) -> Row:
    return dict(
        id=channel_id(name),
        platform=SOURCE,
        title=f"Oak {about['subject']}, Year {about['year']}",
        description=f"Oak National Academy's {about['subject']} lessons for Year {about['year']}.",
        country="GB",
        language="en",
        kind="programme",
        network="Oak National Academy",
        kids=True,
        source=name,
        added=now,
    )


def video_row(found: Row, about: Row, unit: Row, item: Row, channel: str, title: str, now: str) -> Row:
    vid = video_id(item["slug"])
    points = "\n".join(f"• {p}" for p in found.get("points", []))
    return dict(
        id=vid,
        platform=SOURCE,
        channel_id=channel,
        title=title,
        published=now,
        duration=found.get("duration"),
        thumbnail=f"api/oak/file/{vid}/{PICTURE}" if found.get("picture") else None,
        description="\n\n".join(x for x in (found.get("outcome"), points, credit(about["subject"], found)) if x),
        language="en",
        captions=True,
        kind="episode",
        series=unit["title"],
        season=unit["order"],
        episode=item["order"],
        tagline=found.get("outcome"),
        network="Oak National Academy",
        kids=True,
        source=item["slug"],
        added=now,
        meta=dict(
            tags=[
                dict(kind="genre", value=about["subject"]),
                dict(kind="label", value=unit["title"]),
                dict(kind="label", value=f"Year {about['year']}"),
                *(dict(kind="keyword", value=k) for k in found.get("keyword_names", []) if k),
            ]
        ),
    )


FIELDS = (  # (field, label, kind)
    ("outcome", "Learning outcome", "text"),
    ("unit", "Unit", "list"),
    ("resources", "Resources", "link"),
    ("points", "Key learning points", "text"),
    ("keywords", "Keywords", "text"),
    ("starter", "Starter quiz", "text"),
    ("exit", "Exit quiz", "text"),
    ("misconceptions", "Common mistakes", "text"),
    ("tips", "Teaching tips", "text"),
)


def guide(channel: str, lessons: list[tuple[Row, Row, str, Row]]) -> str:
    """The channel's guide as `episodes.load` reads it, from (unit, lesson, title here, what is kept)."""
    episodes: list[Row] = []
    for unit, item, title, found in lessons:
        vid = video_id(item["slug"])
        links = [
            dict(text=RESOURCES[k], url=f"api/oak/file/{vid}/{name}") for k, name in found.get("resources", {}).items()
        ]
        if found.get("url"):
            links.append(dict(text="Lesson at Oak", url=found["url"]))
        facts = {f: found.get(f) for f, _, _ in FIELDS}
        facts.update(unit=[unit["title"]], resources=links, outcome=found.get("outcome"))
        episodes.append(
            dict(
                season=unit["order"],
                number=item["order"],
                title=title,
                url=found.get("url"),
                facts={k: v for k, v in facts.items() if v},
            )
        )
    return json.dumps(
        dict(
            channel=channel,
            source=dict(key=SOURCE, name="Oak National Academy", url="https://www.thenational.academy"),
            fields=[
                dict(field=f, label=label, kind=kind, headline=f == "outcome", filter=f == "unit")
                for f, label, kind in FIELDS
            ],
            episodes=episodes,
        )
    )
