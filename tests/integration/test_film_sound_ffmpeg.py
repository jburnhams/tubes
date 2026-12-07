"""What the real ffmpeg does with fetcher.SOUND, the filters a Plex file's sound goes through: where each channel of a 5.1 file ends up in
stereo, stereo and mono left as they were laid out, and the range between quiet and loud narrowed. Skipped where ffmpeg is not on PATH."""

import re
import shutil
import subprocess

import pytest

from tubes import fetcher

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg on PATH")


def levels(layout, channels, filters=fetcher.SOUND):
    """The (left, right) RMS in dB after `filters`, for a tone of the given amplitude in each channel of `layout` (None: silent)."""
    exprs = "|".join("0" if a is None else f"{a}*sin(2*PI*440*t)" for a in channels)
    err = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-nostats", "-f", "lavfi", "-i", f"aevalsrc={exprs}:c={layout}:s=48000:d=4",
            "-af", f"{filters},atrim=start=2,astats=measure_overall=none:measure_perchannel=RMS_level", "-f", "null", "-",
        ],
        check=True, capture_output=True, text=True,
    ).stderr  # fmt: skip
    found = re.findall(r"RMS level dB: (-?[\d.]+|-inf)", err)
    assert len(found) == 2, err
    return tuple(float(v) for v in found)


QUIET = 0.02  # well under the compressor's threshold: only the mix and the make-up gain apply
RMS = -37.0  # that tone's own level, dB
MAKEUP = 7.0


def only(i, n=6, a=QUIET):
    return [a if c == i else None for c in range(n)]


def test_a_5_1_file_is_mixed_with_the_centre_forward():
    front, centre, side = (levels("5.1(side)", only(i))[0] for i in (0, 2, 4))
    assert front == pytest.approx(RMS + MAKEUP, abs=0.5)
    assert centre == pytest.approx(front + 3, abs=0.3)  # speech: 3 dB over the front pair
    assert side == pytest.approx(front - 3, abs=0.3)
    assert levels("5.1(side)", only(3)) == (float("-inf"), float("-inf"))  # the LFE is dropped


def test_stereo_stays_as_it_was_laid_out_and_mono_fills_both_sides():
    left, right = levels("stereo", [QUIET, None])
    assert left == pytest.approx(RMS + MAKEUP, abs=0.5) and right == float("-inf")
    left, right = levels("mono", [QUIET])
    assert left == right == pytest.approx(RMS + MAKEUP + 3, abs=0.5)


def test_loud_parts_come_closer_to_quiet_ones_and_nothing_reaches_full_scale():
    quiet = levels("stereo", [QUIET, QUIET])[0]
    loud = levels("stereo", [0.8, 0.8])[0]
    assert loud - quiet < 22  # 32 dB apart going in
    assert loud < -4  # a sine held at the limiter's -1.5 dBFS has an RMS of -4.5
