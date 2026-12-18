#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=2", "sentence-transformers>=3", "strata-python[db]>=1.0.11,<2"]
# ///
"""Embed the videos that have no text embedding yet (src/tubes/similar.py): `scripts/embed.py [--limit N] [--device cpu|cuda] [--all]`. A sync adds a few
hundred videos at most, which the CPU does in seconds; a first run over the whole library (220,000 videos) takes about 2 minutes on a GPU
(`--device cuda`, only when strata-models is not busy, as it owns the GPU) or an hour on the CPU. `--all` embeds again every video, as a new model needs.
It reads and writes Tubes' database only. Its libraries are its own (`uv run` fetches them), so the app does not carry them."""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from sentence_transformers import SentenceTransformer

from tubes import db, similar

BATCH = 2048


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--limit", type=int, default=0, help="stop after this many videos (default: all that are missing)")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--all", action="store_true", help="embed every video again")
    a = ap.parse_args()
    model = SentenceTransformer(
        similar.MODEL, device=a.device
    )  # loaded first: a failure here must not leave the table emptied
    if a.all:
        with db.connect() as con:
            con.execute("DELETE FROM embeddings")
    if a.device != "cpu":
        model.half()
    done = 0
    started = time.monotonic()
    while True:
        rows = similar.missing(min(BATCH, a.limit - done) if a.limit else BATCH)
        if not rows:
            break
        vectors = model.encode(
            [similar.text(r["channel"], r["title"], r["description"]) for r in rows],
            batch_size=128,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        done += similar.save({r["id"]: v for r, v in zip(rows, vectors, strict=True)})
        print(f"{done} embedded, {time.monotonic() - started:.0f} s", flush=True)
        if a.limit and done >= a.limit:
            break
    print(f"done: {done} videos embedded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
