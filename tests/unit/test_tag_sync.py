"""tag_sync.py: automatic tags from Plex's and iPlayer's metadata, with a minimum per value, and the stats the admin page reads."""

from fastapi.testclient import TestClient
from library import seed

from tubes import cli, db, tag_sync, tagging
from tubes.server.app import create_app


def names(kind):
    return {t["name"] for t in tagging.listing() if t["type"] == kind}


def fill():
    """Six Plex films (one genre in all, an actor in four, another in one), a Plex show, an iPlayer programme and a one-off episode."""
    seed(channels=[], videos=[])
    with db.connect() as con:
        con.execute(
            "INSERT INTO channels (id, title, platform, kind, published, network, content_rating) VALUES ('plex-s', 'Show', 'plex', 'show', '2012-05-01', 'Net', 'TV-Y')"
        )
        con.execute(
            "INSERT INTO channels (id, title, platform, kind, published) VALUES ('bbc-p', 'Prog', 'iplayer', 'programme', '2020-01-01')"
        )
        con.execute(
            "INSERT INTO channels (id, title, platform, kind) VALUES ('bbc-n', 'BBC One', 'iplayer', 'network')"
        )
        for i in range(6):
            con.execute(
                "INSERT INTO videos (id, channel_id, title, published, platform, kind, year, network, content_rating) VALUES (?, 'plex-films', 'F', '2020-01-01', 'plex', 'film', ?, 'Studio', 'gb/PG')",
                (f"plex-{i}", 1990 + i),
            )
            con.execute(
                "INSERT INTO tags (owner, owner_id, kind, value) VALUES ('video', ?, 'genre', 'Drama')", (f"plex-{i}",)
            )
            if i < 4:
                con.execute(
                    "INSERT INTO credits (owner, owner_id, role, rank, name) VALUES ('video', ?, 'actor', 0, 'Big Name')",
                    (f"plex-{i}",),
                )
            if i == 0:
                con.execute(
                    "INSERT INTO credits (owner, owner_id, role, rank, name) VALUES ('video', 'plex-0', 'actor', 1, 'Rare Name')"
                )
        con.execute(
            "INSERT INTO videos (id, channel_id, title, published, platform, kind, network) VALUES ('bbc-e', 'bbc-p', 'E', '2020-01-01', 'iplayer', 'episode', 'BBC Two')"
        )
        for n in range(5):
            con.execute(
                "INSERT INTO channels (id, title, platform, kind) VALUES (?, 'P', 'iplayer', 'programme')",
                (f"bbc-{n}",),
            )
            con.execute(
                "INSERT INTO tags (owner, owner_id, kind, value) VALUES ('channel', ?, 'category', 'documentaries-history')",
                (f"bbc-{n}",),
            )
        con.execute("INSERT INTO tags (owner, owner_id, kind, value) VALUES ('channel', 'bbc-0', 'label', 'Nature')")
        con.execute("INSERT INTO tags (owner, owner_id, kind, value) VALUES ('video', 'plex-0', 'country', 'France')")


def test_a_value_needs_the_minimum_number_of_items():
    fill()
    r = tag_sync.sync(min_items=4)
    assert r["types"]["cast"] == 1  # Big Name (4 films) stays, Rare Name (1) goes
    assert names("cast") == {"Big Name"}
    assert names("genre") == {"Drama", "Documentaries"}
    assert names("topic") == {"Documentaries History"}  # Nature is on one only
    assert names("country") == set() and r["dropped"] > 0
    assert names("decade") == {"1990s"}  # six films from the one decade
    assert names("studio") == {"Studio"}
    assert names("rating") == {"PG"}


def test_a_rerun_replaces_its_own_tags_and_keeps_a_persons():
    fill()
    tagging.add_type("Theme")
    tagging.tag("video", "plex-0", "theme", "Space")
    tag_sync.sync(min_items=4)
    again = tag_sync.sync(min_items=6)
    assert names("cast") == set()  # the stricter minimum took Big Name away
    assert names("genre") == {"Drama"}
    assert [t["name"] for t in tagging.for_video("plex-0") if t["type"] == "theme"] == ["Space"] and again["values"] > 0


def test_a_dry_run_changes_nothing():
    fill()
    r = tag_sync.sync(min_items=4, apply=False)
    assert r["values"] > 0 and tagging.listing() == [] and tagging.types() == []


def test_the_stats_per_type(monkeypatch):
    fill()
    tag_sync.sync(min_items=4)
    s = tagging.stats()
    genre = next(t for t in s["types"] if t["type"] == "genre")
    assert genre["values"] == 2 and genre["single"] == 0 and genre["top"][0] == {"name": "Drama", "items": 6}
    assert s["sources"]["plex"] > 0 and s["sources"]["iplayer"] > 0 and s["videos"] == 7
    assert genre["videos"] >= 6
    got = TestClient(create_app()).get("/api/tag-stats").json()
    assert got["types"][0]["type"] == s["types"][0]["type"] and got["videos"] == 7


def test_the_command(capsys):
    fill()
    assert cli.main(["tag-sync", "--min-items", "4", "--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert cli.main(["tag-sync", "--min-items", "4", "--json"]) == 0
    assert '"values"' in capsys.readouterr().out


def test_a_type_with_many_values_asks_more_of_each():
    assert tag_sync.minimum([1, 1, 2, 5, 9], floor=2, cap=10) == 2
    assert tag_sync.minimum([1, 1, 2, 5, 9], floor=2, cap=2) == 3  # the 5 and the 9 pass 3
    assert tag_sync.minimum([], floor=2, cap=3) == 2


def test_the_cap_applies_to_each_type_alone():
    fill()
    r = tag_sync.sync(min_items=1, max_values=1)
    assert r["minimums"]["cast"] > r["minimums"]["rating"] - 1 and all(n <= 1 for n in r["types"].values())


def test_accessibility_and_children_channel_categories_are_not_genres():
    fill()
    with db.connect() as con:
        for n in range(5):
            for cat in ("signed", "cbeebies", "audio-described"):
                con.execute(
                    "INSERT INTO tags (owner, owner_id, kind, value) VALUES ('channel', ?, 'category', ?)",
                    (f"bbc-{n}", cat),
                )
            con.execute(
                "INSERT INTO tags (owner, owner_id, kind, value) VALUES ('channel', ?, 'label', 'CBBC')", (f"bbc-{n}",)
            )
    tag_sync.sync(min_items=4)
    assert names("genre") == {"Drama", "Documentaries"}
    assert {"Signed", "Audio Described"} <= names("topic") and names("network") >= {"CBeebies", "CBBC"}


def test_groups_become_tags_of_the_type_their_kind_names():
    fill()
    with db.connect() as con:
        con.execute(
            "INSERT INTO video_groups (id, name, kind) VALUES (1, 'Big Show', 'show or franchise'), (2, 'Odd One', 'something new')"
        )
        for gid in (1, 2):
            for i in range(2):
                con.execute(
                    "INSERT INTO video_group_members (group_id, video_id, score) VALUES (?, ?, 1.0)", (gid, f"plex-{i}")
                )
    tag_sync.sync(min_items=2)
    assert names("franchise") == {"Big Show"} and names("something-new") == {"Odd One"}
    assert any(t["type"] == "something-new" for t in tagging.types()) and tagging.stats()["sources"]["group"] == 4
    assert {t["name"] for t in tagging.for_video("plex-0")} >= {"Big Show", "Odd One"}
