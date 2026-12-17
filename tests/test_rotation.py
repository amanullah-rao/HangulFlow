import random
from datetime import datetime, timedelta, timezone

from hangulflow.rotation import Candidate, WordSession, choose_next, long_recent_window, recent_window


class FakeSource:
    def __init__(self, ids):
        self.seen = {i: 0 for i in ids}
        self.views = []

    def candidates(self):
        return [Candidate(i, n) for i, n in self.seen.items()]

    def recent_view_ids(self, limit):
        out = []
        for vid in reversed(self.views):
            if vid not in out:
                out.append(vid)
        return out[:limit]

    def record_view(self, vocab_id):
        self.seen[vocab_id] += 1
        self.views.append(vocab_id)


def test_empty_deck_returns_none():
    assert choose_next([], [], random.Random(1)) is None


def test_recent_words_are_skipped():
    cands = [Candidate(i, 0) for i in range(1, 6)]
    for seed in range(50):
        assert choose_next(cands, [1, 2, 3, 4], random.Random(seed)) == 5


def test_never_repeats_last_word_when_everything_is_recent():
    cands = [Candidate(1, 0), Candidate(2, 0)]
    for seed in range(50):
        assert choose_next(cands, [1, 2], random.Random(seed)) == 2


def test_unseen_words_are_preferred():
    cands = [Candidate(1, 0), Candidate(2, 50)]
    rng = random.Random(7)
    picks = [choose_next(cands, [], rng) for _ in range(1000)]
    assert picks.count(1) > picks.count(2) * 10


NOW = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)


def test_due_words_come_first_even_if_recent():
    cands = [
        Candidate(1, 0),                                                  # new
        Candidate(2, 3, "learning", NOW - timedelta(minutes=5)),         # due
        Candidate(3, 3, "review", NOW - timedelta(days=2)),              # more overdue
        Candidate(4, 3, "review", NOW + timedelta(days=3)),              # not due
    ]
    assert choose_next(cands, [9], random.Random(1), NOW) == 3   # most overdue wins, beats the new word
    assert choose_next(cands, [3], random.Random(1), NOW) == 2   # 3 just shown: next-most-overdue, not back to 3


def test_overdue_backlog_rotates_past_the_two_most_overdue():
    """Regression: clicking Next repeatedly without rating must not loop
    between just the one or two most-overdue words forever - the due_at of
    an unrated word never changes, so the old code got stuck bouncing
    between the top two. The whole backlog (up to the recent window) should
    get a turn before anything repeats."""
    cands = [Candidate(i, 3, "review", NOW - timedelta(days=i)) for i in range(1, 7)]  # 6 overdue words
    recent: list[int] = []
    shown = []
    for _ in range(12):
        picked = choose_next(cands, recent, random.Random(1), NOW)
        shown.append(picked)
        recent.insert(0, picked)
        recent = recent[: recent_window(len(cands))]
    assert len(set(shown)) > 2


def test_overdue_words_all_recently_shown_make_room_for_new_words():
    """Regression: 18 overdue words that were all just shown (the recent window
    holds 20) used to fall back to the two most-overdue words, swapping forever."""
    cands = [Candidate(i, 3, "learning", NOW - timedelta(days=30 - i)) for i in range(1, 19)]
    cands += [Candidate(100 + i, 0) for i in range(200)]            # plenty of new words
    recent = list(range(18, 0, -1)) + [100, 101]                    # newest first, all overdue ones inside
    shown = []
    for _ in range(40):
        picked = choose_next(cands, recent, random.Random(len(shown)), NOW)
        shown.append(picked)
        recent = ([picked] + [r for r in recent if r != picked])[:20]
    assert len(set(shown)) > 20             # variety: overdue words and new ones, not two words
    assert any(s >= 100 for s in shown)     # new words get through
    assert all(a != b for a, b in zip(shown, shown[1:]))   # never the same word twice in a row


def test_tiny_deck_of_overdue_words_still_rotates():
    cands = [Candidate(i, 3, "learning", NOW - timedelta(days=10 - i)) for i in range(1, 5)]
    recent: list[int] = []
    shown = []
    for _ in range(12):
        picked = choose_next(cands, recent, random.Random(1), NOW)
        shown.append(picked)
        recent = ([picked] + [r for r in recent if r != picked])[: recent_window(len(cands))]
    assert len(set(shown)) >= 3
    assert all(a != b for a, b in zip(shown, shown[1:]))


def test_new_words_before_early_practice():
    cands = [Candidate(1, 5, "review", NOW + timedelta(days=1)), Candidate(2, 0)]
    assert choose_next(cands, [], random.Random(1), NOW) == 2


def test_early_practice_prefers_unlearned_soonest():
    cands = [
        Candidate(1, 5, "learned", NOW + timedelta(hours=1)),
        Candidate(2, 5, "review", NOW + timedelta(days=4)),
        Candidate(3, 5, "review", NOW + timedelta(days=2)),
    ]
    assert choose_next(cands, [], random.Random(1), NOW) == 3


def test_recent_window_is_bounded():
    assert recent_window(0) == 0
    assert recent_window(10) == 5
    assert recent_window(500) == 20


def test_session_previous_and_next_walk_history():
    source = FakeSource(range(1, 11))
    session = WordSession(source, random.Random(3))
    first = session.next()
    second = session.next()
    assert first != second
    assert session.previous() == first
    assert not session.can_go_back
    assert session.next() == second          # forward through history, no new pick
    assert len(source.views) == 2            # ...and no extra view recorded


def test_session_resumes_preferred_word():
    source = FakeSource([1, 2, 3])
    assert WordSession(source).start(2) == 2
    assert WordSession(source).start(99) in {1, 2, 3}


def test_long_window_is_bounded():
    assert long_recent_window(10) == 5
    assert long_recent_window(5000) == 300


def test_every_new_word_once_before_any_repeat():
    """Shuffle bag: in a 200-word deck the first 200 picks are all different."""
    source = FakeSource(range(1, 201))
    session = WordSession(source, random.Random(5))
    shown = [session.next() for _ in range(200)]
    assert len(set(shown)) == 200
    assert shown != sorted(shown)                 # random order, not the list order


def test_no_repeat_within_long_window_in_a_big_deck():
    source = FakeSource(range(1, 3001))
    session = WordSession(source, random.Random(9))
    shown = [session.next() for _ in range(1500)]
    gaps = {}
    last_at = {}
    for i, vid in enumerate(shown):
        if vid in last_at:
            gaps[vid] = i - last_at[vid]
        last_at[vid] = i
    assert not gaps                               # 1,500 picks from 3,000 words: nothing twice


def test_small_deck_cycles_through_every_word():
    source = FakeSource(range(1, 7))
    session = WordSession(source, random.Random(2))
    shown = [session.next() for _ in range(30)]
    assert all(a != b for a, b in zip(shown, shown[1:]))
    for start in range(0, 24, 6):
        assert len(set(shown[start:start + 6])) >= 4   # each word gets a turn, no two-word ping-pong


def test_due_word_skipped_after_shown_unrated_but_rated_word_returns():
    """A due word clicked past without rating waits for the long window; a word
    rated Unknown (due after it was last shown) comes straight back when due."""
    shown_unrated = Candidate(1, 2, "review", NOW - timedelta(days=1), last_seen_at=NOW - timedelta(minutes=1))
    rated_unknown = Candidate(2, 2, "learning", NOW - timedelta(minutes=1), last_seen_at=NOW - timedelta(minutes=11))
    new_words = [Candidate(100 + i, 0) for i in range(50)]
    recent = [1] + [100 + i for i in range(30)] + [2]   # 2 is outside the short window
    assert choose_next([shown_unrated, rated_unknown] + new_words, recent, random.Random(1), NOW) == 2
    # Without the rated word, the unrated one does not come back; a new word does.
    picked = choose_next([shown_unrated] + new_words, recent[:10], random.Random(1), NOW)
    assert picked >= 100


def test_shown_unrated_due_word_returns_after_mid_window():
    word = Candidate(1, 2, "review", NOW - timedelta(days=1), last_seen_at=NOW - timedelta(hours=5))
    new_words = [Candidate(100 + i, 1) for i in range(200)]
    still_recent = [100 + i for i in range(30)] + [1]
    assert choose_next([word] + new_words, still_recent, random.Random(1), NOW) != 1
    out_of_mid = [100 + i for i in range(60)] + [1]          # 60 words since: past the 50-word window
    assert choose_next([word] + new_words, out_of_mid, random.Random(1), NOW) == 1


def test_unknown_word_returns_as_soon_as_due_even_if_recent():
    """Rated Unknown 10 minutes ago, shown 3 words ago: it is due, so it comes back now."""
    word = Candidate(1, 1, "learning", NOW - timedelta(seconds=30), last_seen_at=NOW - timedelta(minutes=10))
    new_words = [Candidate(100 + i, 0) for i in range(50)]
    assert choose_next([word] + new_words, [100, 101, 1], random.Random(1), NOW) == 1
    assert choose_next([word] + new_words, [1, 100], random.Random(1), NOW) != 1   # never twice in a row
