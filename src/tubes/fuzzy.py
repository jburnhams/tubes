"""Words a search may have meant: a typed word that few or no titles hold is also searched as the title words close to it, by edit distance
(Damerau-Levenshtein) or by sound, and a word that plenty of titles hold but a far commoner near word exists is offered as "did you mean".
The words are those of the shown videos' titles, so nothing is suggested that would find nothing, and there is no dictionary to keep."""

import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Hashable
from typing import NamedTuple

from tubes import db

WORD = re.compile(r"[^\W_]+")
MIN_LENGTH = 4  # a shorter word is one letter from too many others
FEW = 12  # in fewer titles than this, the near words are searched too
COMMONER = 5  # else a near word in this many times more titles is offered
MOST = 3  # near words taken for one typed word
TTL = 600.0  # a list's vocabulary is read again after this
KEPT = 8  # vocabularies held at once: the whole library's and the lately searched channels', tags' and filters'


class Fuzzed(NamedTuple):
    words: list[list[str]]  # each typed word, then the near words searched for with it
    also: list[str]  # the near words searched for
    did_you_mean: str | None  # the search with its rarer words swapped for far commoner near ones
    ranked: str  # what titles are ranked against: a word no title holds is its nearest


class Vocabulary(NamedTuple):
    words: Counter[str]  # how many titles hold each word
    sounds: dict[str, list[str]]  # the words by how they sound
    titles: list[str]  # each title's words, once each, space-joined


_LOCK = threading.Lock()
_KEPT: dict[tuple[str, Hashable], tuple[float, Vocabulary]] = {}  # by database and list


def clear() -> None:
    with _LOCK:
        _KEPT.clear()


def sound(word: str) -> str:
    """A rough key for how an English word sounds: alike spellings (ph/f, c/k/s, vowels, doubled letters) share one."""
    w = re.sub(r"^(kn|gn|pn)", "n", re.sub(r"^wr", "r", word.lower()))
    for spelt, said in (("ph", "f"), ("sch", "sk"), ("ck", "k"), ("dg", "j"), ("gh", ""), ("x", "ks"), ("q", "k")):
        w = w.replace(spelt, said)
    w = re.sub(r"c(?=[eiy])", "s", w).replace("c", "k").replace("z", "s")
    first, rest = w[:1], re.sub(r"[aeiouyhw]", "", w[1:])
    return re.sub(r"(.)\1+", r"\1", ("a" if first in "aeiou" else first) + rest)


def distance(a: str, b: str, most: int) -> int:
    """Edits from `a` to `b` (a swap of neighbours counts one), or `most` + 1 if more than `most`."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    before: list[int] = []
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            d = min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                d = min(d, before[j - 2] + 1)
            new.append(d)
        if min(new) > most and min(row) > most:
            return most + 1
        before, row = row, new
    return min(row[-1], most + 1)


def _vocabulary(name: Hashable, read: Callable[[], list[str]]) -> Vocabulary:
    """The words of the titles `read` gives, kept under the list's `name` for TTL."""
    key = (db.engine().url.render_as_string(hide_password=True), name)
    with _LOCK:
        found = _KEPT.get(key)
    if found and time.monotonic() - found[0] < TTL:
        return found[1]
    held = [set(WORD.findall(title.lower())) for title in read()]
    words = Counter(w for title in held for w in title)
    sounds: dict[str, list[str]] = {}
    for w in words:
        if len(w) >= MIN_LENGTH and w.isalpha():
            sounds.setdefault(sound(w), []).append(w)
    made = Vocabulary(words, sounds, [" ".join(title) for title in held])
    with _LOCK:
        _KEPT.pop(key, None)
        while len(_KEPT) >= KEPT:
            del _KEPT[next(iter(_KEPT))]  # the oldest read
        _KEPT[key] = (time.monotonic(), made)
    return made


def _near(word: str, held: int, words: Counter[str], sounds: dict[str, list[str]]) -> list[tuple[int, str]]:
    """Every title word near `word`, as (edits, word), closest then commonest first: within one edit (two from eight letters), or
    sounding the same and not far off. A word holding `word` is left out, the substring search finds it already. A four-letter word
    some title holds keeps its first letter, or its neighbours would be every rhyme."""
    most = 2 if len(word) >= 8 else 1
    alike = set(sounds.get(sound(word), ()))
    found: list[tuple[int, int, str]] = []
    letters = set(word)
    for other, count in words.items():
        if len(other) < MIN_LENGTH or not other.isalpha() or word in other:
            continue
        if held and len(word) == MIN_LENGTH and other[0] != word[0]:
            continue
        # most words are ruled out cheaply: by length, or by needing more letters changed than the edits allowed
        sounds_alike = other in alike
        if not sounds_alike and (abs(len(other) - len(word)) > most or len(letters.difference(other)) > most):
            continue
        d = distance(word, other, most)
        if d > most:
            if not sounds_alike or distance(word, other, len(word) // 2) > len(word) // 2:
                continue
            d = most
        found.append((d, -count, other))
    return [(d, w) for d, _, w in sorted(found)]


def expand(search: str, name: Hashable, read: Callable[[], list[str]]) -> Fuzzed:
    """What `search` may have meant among the titles of one list (`read`, kept under `name`), so that nothing is offered that the
    list's filters would hide."""
    typed = search.split()
    out = Fuzzed([[w] for w in typed], [], None, search)
    if not any(len(w) >= MIN_LENGTH and w.isalpha() for w in typed):
        return out
    vocabulary = _vocabulary(name, read)
    words = vocabulary.words
    also: list[str] = []
    meant, ranked = list(typed), list(typed)
    searched: list[list[str]] = []
    for i, raw in enumerate(typed):
        word = raw.lower()
        searched.append([raw])
        if len(word) < MIN_LENGTH or not word.isalpha():
            continue
        held = sum(word in title for title in vocabulary.titles)
        near = _near(word, held, words, vocabulary.sounds)
        if held < FEW:
            closest = [w for d, w in near if d == near[0][0]][:MOST]
            searched[i] += closest
            also += [w for w in closest if w not in also]
            if closest and not held:
                ranked[i] = closest[0]
        elif commoner := [
            w for _, w in near if words[w] >= COMMONER * held
        ]:  # any distance: rarer near words hide none
            meant[i] = max(commoner, key=lambda w: words[w])
    did_you_mean = " ".join(meant) if meant != typed else None
    return Fuzzed(searched, also, did_you_mean, " ".join(ranked))
