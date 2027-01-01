import json

import pytest
from fastapi.testclient import TestClient
from library import CHANNELS, seed, video

from tubes import db, episodes
from tubes.cli import main
from tubes.server.app import create_app

HOME, OTHER = CHANNELS


@pytest.fixture
def filled():
    seed(
        videos=[
            video("aaaaaaaaaaa", 0, title="Series 1: Red Kite", duration=300),
            video("bbbbbbbbbbb", 0, title="The Moon", duration=300),
            video("ccccccccccc", 1, title="@Show - Red Kite (aka 'Kites') | Full Episode", duration=305),
            video("ddddddddddd", 1, title="The Moon | Short", duration=60),
            video("eeeeeeeeeee", 1, title="Moonbeams | The Moon", duration=300),
        ]
    )


def guide_file(name="guide", rank=0, **over):
    return json.dumps(
        dict(
            channel=HOME["id"],
            also=[OTHER["id"]],
            source=dict(key=name, name=name.title(), url="https://example.org/", rank=rank),
            fields=[
                dict(field="teaches", label="Teaches", headline=True),
                dict(field="who", label="Who", kind="list", filter=True),
                dict(field="notes", label="Notes", kind="link"),
            ],
            episodes=[
                dict(
                    season=1,
                    number=2,
                    title="The Moon",
                    facts=dict(teaches="Halves", who=["10", "2"]),
                    url="https://example.org/moon",
                ),
                dict(
                    season=1,
                    number=1,
                    title="Red Kite",
                    facts=dict(
                        teaches="Counting",
                        who=["2"],
                        notes=[dict(text="Slides", url="https://example.org/s"), dict(url="x")],
                    ),
                ),
                dict(season=2, number=1, title="Not Yet Made"),
            ],
        )
        | over
    )


def test_a_guide_loads_and_finds_each_episodes_videos(filled):
    r = episodes.load(guide_file())
    assert (r["episodes"], r["linked"], r["videos"]) == (3, 2, 3)  # not the short one, nor the one only mentioning it
    g = episodes.guide(HOME["id"])
    assert [(e["season"], e["number"], e["title"]) for e in g["episodes"]] == [
        (1, 1, "Red Kite"),
        (1, 2, "The Moon"),
        (2, 1, "Not Yet Made"),
    ]
    assert [e["video"] and e["video"]["id"] for e in g["episodes"]] == ["aaaaaaaaaaa", "bbbbbbbbbbb", None]
    assert g["episodes"][1]["headline"] == "Halves"
    assert g["filters"] == [dict(field="who", label="Who", values=["2", "10"])]
    assert g["episodes"][1]["values"] == {"who": ["10", "2"]}


def test_a_copy_elsewhere_stands_in_when_the_programmes_own_has_gone(filled):
    episodes.load(guide_file())
    with db.connect() as con:
        con.execute("UPDATE videos SET gone = ? WHERE id = ?", ("2026-01-01", "aaaaaaaaaaa"))
    assert episodes.guide(HOME["id"])["episodes"][0]["video"]["id"] == "ccccccccccc"


def test_a_videos_episodes_say_what_each_source_says(filled):
    episodes.load(guide_file("zoo", rank=1))
    episodes.load(guide_file("first", episodes=[dict(season=1, number=1, title="Kites", facts=dict(teaches="Sums"))]))
    (e,) = episodes.for_video("ccccccccccc")
    assert (e["title"], [s["name"] for s in e["sources"]]) == ("Red Kite", ["First", "Zoo"])
    zoo = e["sources"][1]
    assert [f["field"] for f in zoo["facts"]] == ["teaches", "who", "notes"]
    assert zoo["facts"][2]["values"] == [dict(value="Slides", url="https://example.org/s")]
    (moon,) = episodes.for_video("bbbbbbbbbbb")
    assert moon["sources"][0]["url"] == "https://example.org/moon"  # its own page at the source
    assert episodes.for_video("eeeeeeeeeee") == []


def test_loading_a_source_again_replaces_only_its_own(filled):
    episodes.load(guide_file("zoo"))
    episodes.load(guide_file("other", rank=1))
    episodes.load(guide_file("zoo", episodes=[dict(season=1, number=1, title="Red Kite", facts=dict(teaches="New"))]))
    (e,) = episodes.for_video("aaaaaaaaaaa")
    assert [s["facts"][0]["values"][0]["value"] for s in e["sources"]] == ["New", "Counting"]


def test_no_guide_is_an_empty_one(filled):
    assert episodes.guide(HOME["id"]) == dict(filters=[], episodes=[])
    assert episodes.link() == dict(linked=0, videos=0)


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("nonsense", "not JSON"),
        ("{}", "names no"),
        (guide_file(fields=[dict(field="x", kind="odd")]), "kind"),
        (guide_file(episodes=[dict(season=1, title="x")]), "no `season`"),
        (guide_file(episodes=[dict(season=1, number=1, title="x", facts=dict(nope=1))]), "no field"),
        (guide_file(episodes=[]), "no episodes"),
        (guide_file(source=dict(key="x", rank="first")), "whole number"),
        (guide_file(source=dict(key="x", rank=False)), "whole number"),
        (guide_file(episodes=[dict(season=True, number=1, title="x")]), "no `season`"),
        (guide_file(channel="UCnone"), "no channel"),
    ],
)
def test_a_bad_file_says_what_is_wrong(filled, text, said):
    with pytest.raises(episodes.BadFile, match=said):
        episodes.load(text)


def test_the_command_loads_files_and_links_again(filled, tmp_path, capsys):
    path = tmp_path / "guide.json"
    path.write_text(guide_file(), encoding="utf8")
    assert main(["episodes", "load", str(path)]) == 0
    assert "3 episode(s)" in capsys.readouterr().out
    assert main(["episodes", "link"]) == 0
    assert "2 episode(s) with a video" in capsys.readouterr().out
    assert main(["episodes", "load"]) == 2
    assert main(["episodes", "load", str(tmp_path / "none.json")]) == 1


def test_a_programme_with_no_video_takes_no_copy_on_a_title_alone(filled):
    with db.connect() as con:
        con.execute("DELETE FROM videos WHERE channel_id = ?", (HOME["id"],))
    assert episodes.load(guide_file())["videos"] == 0
    assert episodes.for_video("ccccccccccc") == []


def test_the_routes_answer_with_the_guide_and_a_videos_episodes(filled):
    episodes.load(guide_file())
    client = TestClient(create_app(recover=False))
    assert len(client.get(f"/api/channels/{HOME['id']}/episodes").json()["episodes"]) == 3
    assert client.get("/api/videos/aaaaaaaaaaa/episodes").json()[0]["title"] == "Red Kite"


def test_a_copy_is_judged_by_its_own_series_length(filled):
    seed(
        channels=[],
        videos=[
            video("fffffffffff", 0, title="Short One", duration=180),
            video("ggggggggggg", 1, title="Short One | Full Episode", duration=181),
            video("hhhhhhhhhhh", 1, title="Short One | Again", duration=305),  # the other series' length, not its own
            video("iiiiiiiiiii", 1, title="Unmade | Full Episode", duration=240),  # near the programme's usual length
        ],
        synced=None,
    )
    episodes.load(
        guide_file(
            episodes=[
                dict(season=1, number=1, title="Red Kite"),
                dict(season=0, number=1, title="Short One"),
                dict(season=2, number=1, title="Unmade"),  # none of its series is in the programme's own channel
            ]
        )
    )
    assert [e["title"] for e in episodes.for_video("ggggggggggg")] == ["Short One"]
    assert episodes.for_video("hhhhhhhhhhh") == []
    assert [e["title"] for e in episodes.for_video("iiiiiiiiiii")] == ["Unmade"]


@pytest.mark.parametrize(
    ("values", "ordered"),
    [
        (["10", "2"], ["2", "10"]),
        (["Level 10", "Level 2"], ["Level 2", "Level 10"]),
        (["-2", "-10"], ["-2", "-10"]),
        (["Red", "Blue"], ["Red", "Blue"]),
        (["Part 2", "Level 1"], ["Part 2", "Level 1"]),
    ],
)
def test_numbered_values_are_offered_by_number(filled, values, ordered):
    episodes.load(guide_file(episodes=[dict(season=1, number=1, title="Red Kite", facts=dict(who=values))]))
    assert episodes.guide(HOME["id"])["filters"][0]["values"] == ordered
