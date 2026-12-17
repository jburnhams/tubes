"""tagging.py: curated tag types and values, on videos and channels, listed with a picture each, and `tubes tag`."""

import pytest
from fastapi.testclient import TestClient
from library import CHANNELS, VIDEOS, seed

from tubes import cli, library, tagging
from tubes.server.app import create_app

A, B, C, D = (v["id"] for v in VIDEOS)
WS, NIGHT = (c["id"] for c in CHANNELS)


def test_a_type_is_curated_and_takes_the_next_colour():
    one = tagging.add_type("Franchise or universe")
    two = tagging.add_type("Occasion")
    assert (one["slug"], one["name"], one["colour"], two["colour"]) == (
        "franchise-or-universe",
        "Franchise or universe",
        0,
        1,
    )
    assert (
        tagging.add_type("occasion", colour=11)["colour"] == 3
    )  # the same type, its colour changed (wrapped into range)
    assert [t["type"] for t in tagging.types()] == ["franchise-or-universe", "occasion"]
    with pytest.raises(tagging.TagError, match="start with a letter"):
        tagging.add_type("12")
    seed()
    with pytest.raises(tagging.TagError, match="no tag type “theme”"):
        tagging.tag("video", A, "theme", "space")


def test_values_fold_to_one_tag_and_a_video_has_many():
    seed()
    tagging.add_type("Theme")
    first = tagging.tag("video", A, "theme", "Dinosaurs")
    again = tagging.tag("video", B, "theme", "the dinosaur")
    assert first.key == again.key == "dinosaur" and again.name == "Dinosaurs"  # the first spelling is the name
    tagging.tag("video", A, "theme", "Space")
    tagging.tag("video", A, "theme", "space")  # twice: still one
    assert [t["name"] for t in tagging.for_video(A)] == ["Dinosaurs", "Space"]
    assert [t["type"] for t in tagging.types()] == ["theme"] and tagging.types()[0]["values"] == 2
    assert next((r["owner_id"], r["key"]) for r in tagging.listing()) == (A, "dinosaur")


def test_a_channels_tag_counts_for_each_of_its_videos():
    seed()
    tagging.add_type("Theme")
    tagging.tag("channel", WS, "theme", "Woodwork", source="rule")
    assert {t["name"] for t in tagging.for_video(A)} == {"Woodwork"} == {t["name"] for t in tagging.for_video(B)}
    assert tagging.for_video(C) == []
    got = library.videos(tag=("theme", "woodwork"))["videos"]
    assert {v["id"] for v in got} == {A, B}


def test_the_videos_of_a_tag_and_its_value_page(monkeypatch):
    seed()
    tagging.add_type("Theme")
    tagging.tag("video", C, "theme", "Winter")
    tagging.tag("channel", NIGHT, "theme", "Space")
    vals = tagging.values("theme")
    assert [(v["key"], v["items"]) for v in vals] == [("space", 2), ("winter", 1)]  # the most videos first
    assert (
        vals[1]["thumbnail"] == "api/tags/theme/winter/image"
        and vals[1]["thumbnail_item"] is None
        and vals[0]["colour"] == 0
    )
    assert tagging.value("theme", "winter")["name"] == "Winter" and tagging.value("theme", "nope") is None
    assert {v["id"] for v in library.videos(tag=("theme", "space"))["videos"]} == {C, D}
    assert library.videos(tag=("theme", "winter"), search="stars")["videos"][0]["id"] == C
    assert library.videos(tag=("theme", "winter"), search="moon")["videos"] == []


def test_a_value_whose_videos_are_all_hidden_is_found_without_a_picture():
    seed()
    tagging.add_type("Theme")
    tagging.tag("video", A, "theme", "Shelves")
    with tagging.db.connect() as con:
        con.execute("UPDATE videos SET gone = '2026-01-01T00:00:00Z' WHERE id = ?", (A,))
    assert tagging.values("theme") == []
    found = tagging.value("theme", "shelve")
    assert found["items"] == 0 and found["thumbnail"] is None


def test_an_alias_joins_what_folding_cannot_and_moves_tags():
    seed()
    tagging.add_type("Occasion")
    tagging.tag("video", A, "occasion", "Xmas")
    tagging.tag("video", B, "occasion", "Christmas")
    tagging.tag("video", B, "occasion", "Xmas")  # B is Christmas already; both are joined below
    tagging.alias("occasion", "Xmas", "Christmas")
    assert [t["key"] for t in tagging.for_video(A)] == ["christmas"] and [t["key"] for t in tagging.for_video(B)] == [
        "christmas"
    ]
    assert tagging.tag("video", C, "occasion", "xmas").key == "christmas"  # new tags follow it
    assert tagging.untag("video", C, "occasion", "XMAS") and not tagging.untag("video", C, "occasion", "xmas")
    with pytest.raises(tagging.TagError, match="loop"):
        tagging.alias("occasion", "Christmas", "Xmas")
    with pytest.raises(tagging.TagError, match="no tag type"):
        tagging.alias("nope", "a", "b")


def test_bad_tags_are_said_in_words():
    seed()
    tagging.add_type("Theme")
    with pytest.raises(tagging.TagError, match="a video or a channel"):
        tagging.tag("play", A, "theme", "x")
    with pytest.raises(tagging.TagError, match="source"):
        tagging.tag("video", A, "theme", "x", source="gut")
    with pytest.raises(tagging.TagError, match="no video zzz"):
        tagging.tag("video", "zzz", "theme", "x")
    with pytest.raises(tagging.TagError, match="no channel zzz"):
        tagging.tag("channel", "zzz", "theme", "x")
    with pytest.raises(tagging.TagError, match="no letters"):
        tagging.tag("video", A, "theme", "!!")
    with pytest.raises(tagging.TagError, match="no letters"):
        tagging.untag("video", A, "theme", "!!")
    with pytest.raises(tagging.TagError, match="type:value"):
        tagging.ref("nonsense")
    assert tagging.ref("theme:space") == ("theme", "space")


def test_prune_removes_values_nothing_is_tagged_with():
    seed()
    tagging.add_type("Theme")
    tagging.tag("video", A, "theme", "Space")
    tagging.untag("video", A, "theme", "space")
    assert tagging.prune() == 1 and tagging.types()[0]["values"] == 0


def test_the_api_lists_types_values_and_filters_videos_by_tag():
    seed()
    tagging.add_type("Theme")
    tagging.tag("video", A, "theme", "Shelves")
    tagging.tag("video", B, "theme", "Shelves")
    c = TestClient(create_app(recover=False))
    assert c.get("/api/tag-types").json() == [dict(type="theme", name="Theme", colour=0, values=1)]
    v = c.get("/api/tag-types/theme/values").json()
    assert [(x["key"], x["items"], x["colour"]) for x in v] == [("shelve", 2, 0)]
    assert c.get("/api/tag-types/nope/values").status_code == 404
    assert c.get("/api/tags/theme/shelve").json()["name"] == "Shelves"
    assert c.get("/api/tags/theme/none").status_code == 404 and c.get("/api/tags/nope/x").status_code == 404
    assert {x["id"] for x in c.get("/api/videos?tag=theme:shelve").json()["videos"]} == {A, B}
    assert c.get("/api/videos?tag=bad").status_code == 422
    page = c.get(f"/api/videos/{A}").json()
    assert page["tags"] == [dict(type="theme", key="shelve", name="Shelves", colour=0)]


def test_tubes_tag_by_hand(capsys):
    seed()
    assert cli.main(["tag"]) == 0 and "no tag types yet" in capsys.readouterr().out
    assert cli.main(["tag", "type", "Theme", "--colour", "3"]) == 0 and "colour 3" in capsys.readouterr().out
    assert (
        cli.main(["tag", "add", "theme", "Space", "--channel", NIGHT]) == 0 and "theme:space" in capsys.readouterr().out
    )
    assert cli.main(["tag", "add", "theme", "Winter", "--video", C]) == 0
    capsys.readouterr()
    assert cli.main(["tag", "list"]) == 0 and "2 value(s)" in capsys.readouterr().out
    assert cli.main(["tag", "list", "--all"]) == 0 and "channel" in capsys.readouterr().out
    assert cli.main(["tag", "alias", "theme", "cosmos", "space"]) == 0 and "now means" in capsys.readouterr().out
    assert cli.main(["tag", "remove", "theme", "Winter", "--video", C]) == 0 and "removed" in capsys.readouterr().out
    assert (
        cli.main(["tag", "remove", "theme", "Winter", "--video", C]) == 0 and "was not there" in capsys.readouterr().out
    )
    assert cli.main(["tag", "prune"]) == 0 and "1 unused" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="Say what to tag"):
        cli.main(["tag", "add", "theme", "x"])
    with pytest.raises(SystemExit, match="no tag type"):
        cli.main(["tag", "add", "nope", "x", "--video", A])


def test_values_are_remembered_for_a_while(monkeypatch):
    seed()
    tagging.add_type("Theme")
    tagging.tag("video", A, "theme", "Winter")
    calls = []
    real = tagging._values
    monkeypatch.setattr(tagging, "_values", lambda *a: calls.append(a) or real(*a))
    first = tagging.values("theme")
    first.append({})  # a caller's change must not reach the copy kept
    assert tagging.values("theme") != first and len(calls) == 1
    tagging.tag("video", B, "theme", "Spring")  # the tags changed: counted again
    assert len(tagging.values("theme")) == 2 and len(calls) == 2
    monkeypatch.setattr(tagging.time, "monotonic", lambda: 1e12)  # an hour later: again
    tagging.values("theme")
    assert len(calls) == 3
