"""Choosing which word to show next, plus Previous/Next history.

Priority (see choose_next):
1. Words that are due for review and have not been shown since they became
   due (most overdue first) - this is how difficult and unknown words come
   back quickly.
2. Due words that were already shown since then but not rated, the one shown
   longest ago first, once the last 50 words no longer include them.
3. New words, shuffle-bag style: every new word is shown once (in random
   order) before any new word is shown a second time.
4. If nothing is due and nothing is new: early practice with the word whose
   review is closest, preferring words not yet learned.

A long "recent" window (up to 300 words) keeps new words and early practice
from coming back too soon; due reviews return on time instead.

Kept free of Qt and SQL so it can be unit-tested directly.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Protocol

from .srs import LEARNED, NEW

MAX_HISTORY = 100
SHORT_WINDOW_MAX = 20
MID_WINDOW_MAX = 50
LONG_WINDOW_MAX = 300


@dataclass(frozen=True)
class Candidate:
    vocab_id: int
    times_seen: int
    status: str = NEW
    due_at: datetime | None = None
    last_seen_at: datetime | None = None


def recent_window(total_words: int) -> int:
    """Short window, for due reviews: up to 20, never more than half the deck."""
    return max(0, min(SHORT_WINDOW_MAX, total_words // 2))


def mid_recent_window(total_words: int) -> int:
    """Mid window, for due words clicked past without rating: up to 50."""
    return max(0, min(MID_WINDOW_MAX, total_words // 2))


def long_recent_window(total_words: int) -> int:
    """Long window, for new words and practice: up to 300, never more than half the deck."""
    return max(0, min(LONG_WINDOW_MAX, total_words // 2))


def _shown_since_due(c: Candidate) -> bool:
    return c.last_seen_at is not None and c.due_at is not None and c.last_seen_at >= c.due_at


def choose_next(
    candidates: list[Candidate],
    recent_ids: list[int],
    rng: random.Random | None = None,
    now: datetime | None = None,
) -> int | None:
    """recent_ids: most recently shown first; may be as long as the long window."""
    if not candidates:
        return None
    rng = rng or random.Random()
    now = now or datetime.now(timezone.utc)
    last = recent_ids[0] if recent_ids else None

    recent_short = set(recent_ids[: recent_window(len(candidates))])
    recent_long = set(recent_ids)
    far = datetime.max.replace(tzinfo=timezone.utc)
    never = datetime.min.replace(tzinfo=timezone.utc)

    due_all = [c for c in candidates if c.due_at is not None and c.due_at <= now]

    # 1. Due reviews win, the moment they fall due (an Unknown word really is
    #    back in 10 minutes). Words already shown since they fell due (clicked
    #    past without rating) wait for tier 2, so a backlog rotates instead of
    #    bouncing between the most-overdue words. When the last view time is
    #    unknown, the short recent window does that job instead.
    fresh = [
        c for c in due_all
        if c.vocab_id != last
        and not _shown_since_due(c)
        and not (c.last_seen_at is None and c.vocab_id in recent_short)
    ]
    if fresh:
        return min(fresh, key=lambda c: c.due_at).vocab_id

    # 2. Due words shown but not rated: back once out of the mid window
    #    (about 50 words, so hours rather than days), oldest shown first.
    recent_mid = set(recent_ids[: mid_recent_window(len(candidates))])
    stale = [c for c in due_all if c.vocab_id not in recent_mid and _shown_since_due(c)]
    if stale:
        return min(stale, key=lambda c: c.last_seen_at or never).vocab_id

    pool = [c for c in candidates if c.vocab_id not in recent_long]
    if not pool:
        # The window covers the whole deck (a small deck or level). Go
        # round-robin: due words first, then anything, the one shown longest
        # ago first - never the word that is on screen now.
        age = {vid: i for i, vid in enumerate(recent_ids)}  # newest first, so bigger = older
        oldest = lambda c: age.get(c.vocab_id, len(age))  # noqa: E731
        others = [c for c in due_all if c.vocab_id != last]
        if others:
            return max(others, key=oldest).vocab_id
        rest = [c for c in candidates if c.vocab_id != last] or list(candidates)
        return max(rest, key=oldest).vocab_id

    # 3. New words, shuffle-bag style: the least seen ones, in random order.
    new = [c for c in pool if c.status == NEW]
    if new:
        fewest = min(c.times_seen for c in new)
        return rng.choice([c for c in new if c.times_seen == fewest]).vocab_id

    # 4. Early practice: closest review first, learned words last.
    return min(pool, key=lambda c: (c.status == LEARNED, c.due_at or far)).vocab_id


class _Source(Protocol):
    def candidates(self) -> list[Candidate]: ...
    def recent_view_ids(self, limit: int) -> list[int]: ...
    def record_view(self, vocab_id: int) -> None: ...


class WordSession:
    """Tracks what is on screen and lets the user step back and forward."""

    def __init__(
        self,
        source: _Source,
        rng: random.Random | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._source = source
        self._rng = rng or random.Random()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._history: list[int] = []
        self._pos = -1

    @property
    def current_id(self) -> int | None:
        return self._history[self._pos] if self._pos >= 0 else None

    @property
    def can_go_back(self) -> bool:
        return self._pos > 0

    def start(self, preferred_id: int | None) -> int | None:
        """Resume on the word shown before the app closed, if it still exists."""
        if preferred_id is not None and any(c.vocab_id == preferred_id for c in self._source.candidates()):
            self._push(preferred_id)
            return preferred_id
        return self.next()

    def next(self) -> int | None:
        if self._pos < len(self._history) - 1:  # walking forward through history
            self._pos += 1
            return self.current_id
        candidates = self._source.candidates()
        chosen = choose_next(
            candidates,
            self._source.recent_view_ids(long_recent_window(len(candidates))),
            self._rng,
            self._clock(),
        )
        if chosen is not None:
            self._source.record_view(chosen)
            self._push(chosen)
        return chosen

    def show(self, vocab_id: int) -> int:
        """Jump to a specific word (e.g. one the learner just added)."""
        self._source.record_view(vocab_id)
        self._push(vocab_id)
        return vocab_id

    def previous(self) -> int | None:
        if self.can_go_back:
            self._pos -= 1
        return self.current_id

    def _push(self, vocab_id: int) -> None:
        self._history.append(vocab_id)
        if len(self._history) > MAX_HISTORY:
            self._history = self._history[-MAX_HISTORY:]
        self._pos = len(self._history) - 1
