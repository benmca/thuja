"""Tests for streaming note generation.

Covers:
  - generate_next_note() produces the same notes as generate_notes()
  - reset_cursor() rewinds correctly (with and without stream reset)
  - NoteGeneratorThread buffer fill, flush, and fast-forward helpers
  - Tempo change flushes stale buffer and notes regenerate at new BPM
  - gen() in streaming mode resets cursor immediately or at target beat
"""
from __future__ import print_function
import io
import threading
import unittest
from contextlib import redirect_stderr
from unittest.mock import MagicMock

from thuja.itemstream import Itemstream, notetypes, streammodes
from thuja.notegenerator import NoteGenerator, NoteGeneratorThread, Line
from thuja.streamkeys import keys
from collections import OrderedDict, deque


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _simple_line(note_limit=8):
    g = Line().with_instr(1).with_rhythm('q').with_amps(1).with_pitches('c4 d e f')
    g.note_limit = note_limit
    return g


def _simple_generator(note_limit=8, tempo=120):
    rhythms = Itemstream(['q'], notetype=notetypes.rhythm, tempo=tempo)
    g = NoteGenerator(
        streams=OrderedDict([
            (keys.instrument, Itemstream([1])),
            (keys.rhythm, rhythms),
            (keys.duration, Itemstream([0.1])),
            (keys.amplitude, Itemstream([1])),
            (keys.frequency, Itemstream([440])),
        ]),
        note_limit=note_limit,
    )
    g.pfields = [keys.instrument, keys.start_time, keys.duration, keys.amplitude, keys.frequency]
    return g


def _make_streaming_thread(g, current_score_time=0.0, link_follower=None):
    cs_mock = MagicMock()
    cs_mock.scoreTime.return_value = current_score_time
    cpt_mock = MagicMock()
    t = NoteGeneratorThread(g, cs_mock, cpt_mock, link_follower=link_follower, streaming=True)
    return t, cs_mock


def _link_stub():
    """A LinkFollower at 120 bpm whose next beat or bar boundary is at score time 2.0."""
    lf = MagicMock()
    lf.connected = False          # tick() doesn't poll for BPM changes
    lf.bpm = 120.0
    lf.quantum = 4
    lf.current_beat.return_value = 0.0
    lf.probe_sync.return_value = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    lf.next_boundary.return_value = 4.0
    lf.csound_time_for_beat.return_value = 2.0
    return lf


def _tick_through(t, cs, until=None, step=0.05, times=None):
    """Tick t at score times 0, step, 2*step, ... up to `until`, or at `times`.

    Returns every note sent to Csound as (absolute_start, message), where
    absolute_start is the tick's score time plus the note's relative p2.
    """
    sent = []
    now = [0.0]

    def record(msg):
        sent.append((now[0] + float(msg.split('\t')[1]), msg))
    t.cpt.inputMessage.side_effect = record

    if times is None:
        times = [i * step for i in range(int(round(until / step)) + 1)]
    for score_time in times:
        now[0] = score_time
        cs.scoreTime.return_value = score_time
        t.tick(score_time)
    return sent


# ---------------------------------------------------------------------------
# generate_next_note() equivalence with generate_notes()
# ---------------------------------------------------------------------------

class TestGenerateNextNote(unittest.TestCase):

    def test_next_note_matches_batch(self):
        """generate_next_note() one at a time == generate_notes() batch."""
        g_batch = _simple_generator(note_limit=8)
        g_stream = _simple_generator(note_limit=8)

        g_batch.generate_notes()
        batch_notes = list(g_batch.notes)

        stream_notes = []
        while True:
            n = g_stream.generate_next_note()
            if n is None:
                break
            stream_notes.append(n)

        self.assertEqual(batch_notes, stream_notes)

    def test_next_note_returns_none_when_exhausted(self):
        g = _simple_generator(note_limit=4)
        for _ in range(4):
            self.assertIsNotNone(g.generate_next_note())
        self.assertIsNone(g.generate_next_note())

    def test_voice_keeps_playing_after_live_edit_shrinks_a_stream(self):
        """#52: removing the item a stream is about to play mustn't crash the voice."""
        g = Line().with_instr(1).with_rhythm('q').with_amps(1).with_pitches(['c4', 'd', 'e', 'f'])
        freq = lambda note: float(note.split('\t')[4])
        played = [freq(g.generate_next_note()) for _ in range(3)]  # c4 d e
        g.streams[keys.frequency].values.pop()  # drop f, the next pitch due
        played += [freq(g.generate_next_note()) for _ in range(4)]
        expected = [261.63, 293.66, 329.63, 261.63, 293.66, 329.63, 261.63]
        for got, want in zip(played, expected):
            self.assertAlmostEqual(got, want, places=1)

    def test_chord_keeps_playing_after_live_edit_shrinks_the_rhythm_stream(self):
        """#52: chord notes re-read the rhythm stream's current item; it must be in range."""
        g = Line().with_instr(1).with_rhythm(['q', 'e', 's']).with_amps(1) \
            .with_pitches(['c4', ['d', 'f', 'a']])
        g.generate_next_note()  # c4, rhythm q
        g.generate_next_note()  # d, first chord note, rhythm e; rhythm position now on s
        del g.streams[keys.rhythm].values[1:]  # only q is left
        starts = [float(g.generate_next_note().split('\t')[1]) for _ in range(3)]  # f, a, c4
        self.assertEqual(starts[0], starts[1])  # rest of the chord sounds together
        self.assertGreater(starts[2], starts[1])

    def test_chord_cut_short_by_live_edit_still_advances_time(self):
        """#52 review: the item after a shrunk chord starts after the chord, not inside it."""
        g = Line().with_instr(1).with_rhythm(['q']).with_amps(1) \
            .with_pitches(['c4', ['d', 'f', 'a'], 'g'])
        start = lambda note: float(note.split('\t')[1])
        starts = [start(g.generate_next_note()) for _ in range(3)]  # c4, d, f
        g.streams[keys.frequency].values[1].pop()  # chord is now [d, f]: both played
        starts.append(start(g.generate_next_note()))  # g
        self.assertEqual(starts, [0.0, 0.5, 0.5, 1.0])

    def test_next_note_advances_cur_time(self):
        g = _simple_generator(note_limit=4, tempo=120)
        g.generate_next_note()
        # quarter note at 120bpm = 0.5s
        self.assertAlmostEqual(g.cur_time, 0.5, places=5)

    def test_next_note_with_time_limit(self):
        g = _simple_generator(tempo=120)
        g.time_limit = 2.0   # 4 quarter notes at 120bpm
        g.note_limit = 0

        batch = _simple_generator(tempo=120)
        batch.time_limit = 2.0
        batch.note_limit = 0
        batch.generate_notes()

        stream_notes = []
        while True:
            n = g.generate_next_note()
            if n is None:
                break
            stream_notes.append(n)

        self.assertEqual(batch.notes, stream_notes)

    def test_score_dur_matches_batch(self):
        g_batch = _simple_generator(note_limit=8)
        g_stream = _simple_generator(note_limit=8)
        g_batch.generate_notes()
        while g_stream.generate_next_note() is not None:
            pass
        self.assertAlmostEqual(g_batch.score_dur, g_stream.score_dur, places=5)


# ---------------------------------------------------------------------------
# reset_cursor()
# ---------------------------------------------------------------------------

class TestResetCursor(unittest.TestCase):

    def test_reset_cursor_rewinds_time(self):
        g = _simple_generator(note_limit=4)
        for _ in range(4):
            g.generate_next_note()
        self.assertGreater(g.cur_time, 0)
        g.reset_cursor()
        self.assertEqual(g.cur_time, g.start_time)

    def test_reset_cursor_resets_note_count(self):
        g = _simple_generator(note_limit=4)
        for _ in range(4):
            g.generate_next_note()
        g.reset_cursor()
        self.assertEqual(g.note_count, 0)

    def test_reset_cursor_keeps_stream_state_by_default(self):
        """Without reset_streams, stream index is preserved."""
        g = _simple_generator(note_limit=4)
        g.generate_next_note()
        idx_before = g.streams[keys.frequency].index
        g.reset_cursor()
        self.assertEqual(g.streams[keys.frequency].index, idx_before)

    def test_reset_cursor_with_reset_streams(self):
        """reset_streams=True resets stream indices to beginning."""
        g = _simple_generator(note_limit=8)
        for _ in range(4):
            g.generate_next_note()
        g.reset_cursor(reset_streams=True)
        self.assertEqual(g.streams[keys.frequency].index, 0)
        self.assertEqual(g.note_count, 0)

    def test_generate_after_reset_produces_same_first_note(self):
        """After reset_cursor(reset_streams=True) the first note matches the original."""
        g = _simple_generator(note_limit=4)
        first = g.generate_next_note()
        for _ in range(3):
            g.generate_next_note()
        g.reset_cursor(reset_streams=True)
        self.assertEqual(g.generate_next_note(), first)


# ---------------------------------------------------------------------------
# Buffer fill and dispatch helpers
# ---------------------------------------------------------------------------

class TestBufferHelpers(unittest.TestCase):

    def test_tick_sends_only_notes_within_dispatch_window(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 10.0
        t, cs = _make_streaming_thread(g)
        sent = _tick_through(t, cs, until=2.0)
        # Quarters at 120 bpm; by score time 2.0 the 100 ms window reaches 2.1.
        self.assertEqual([round(s, 6) for s, _ in sent], [0.0, 0.5, 1.0, 1.5, 2.0])

    def test_tick_generates_one_lookahead_ahead(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 100.0
        t, cs = _make_streaming_thread(g)
        t.tick(0.0)
        # Lookahead is 2 s: the cursor is at or just past 2.0
        self.assertGreaterEqual(g.cur_time, 2.0)
        self.assertLess(g.cur_time, 2.5)

    def test_flush_stale_buffer_removes_future_notes(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 10.0
        t, cs = _make_streaming_thread(g, current_score_time=1.0)
        t._fill_buffer(3.0)
        pre_count = len(t._buffer)
        cs.scoreTime.return_value = 1.0
        t._flush_stale_buffer()
        # Only notes at or before score_time=1.0 remain
        for note in t._buffer:
            self.assertLessEqual(note.start, 1.0)

    def test_fast_forward_advances_cur_time(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 10.0
        t, cs = _make_streaming_thread(g)
        t._fast_forward_to(2.0)
        self.assertGreaterEqual(g.cur_time, 2.0)

    def test_fast_forward_does_not_add_to_buffer(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 10.0
        t, cs = _make_streaming_thread(g)
        t._fast_forward_to(2.0)
        self.assertEqual(len(t._buffer), 0)


# ---------------------------------------------------------------------------
# Tempo change: buffer flushed and notes regenerate at new BPM
# ---------------------------------------------------------------------------

class TestStreamingTempoChange(unittest.TestCase):

    def test_tempo_change_flushes_buffer(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 10.0
        lf = MagicMock()
        lf.connected = True
        lf.poll.return_value = 80.0
        lf.current_beat.return_value = 0.0
        lf.csound_time_for_beat.return_value = 1.5
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 1.0
        cpt_mock = MagicMock()
        t = NoteGeneratorThread(g, cs_mock, cpt_mock, link_follower=lf, streaming=True)
        t._fill_buffer(3.0)
        self.assertGreater(len(t._buffer), 0)
        t._poll_link()
        # Notes past score_time=1.0 should be gone
        for note in t._buffer:
            self.assertLessEqual(note.start, 1.0)

    def test_tempo_change_updates_rhythm_stream(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 10.0
        lf = MagicMock()
        lf.connected = True
        lf.poll.return_value = 80.0
        lf.current_beat.return_value = 0.0
        lf.csound_time_for_beat.return_value = 0.75
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 0.0
        cpt_mock = MagicMock()
        t = NoteGeneratorThread(g, cs_mock, cpt_mock, link_follower=lf, streaming=True)
        t._poll_link()
        self.assertAlmostEqual(g.streams[keys.rhythm].tempo, 80.0)

    def test_new_notes_after_tempo_change_use_new_bpm(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 10.0
        lf = MagicMock()
        lf.connected = True
        lf.poll.return_value = 60.0   # 1 beat/sec
        lf.current_beat.return_value = 2.0   # exactly on beat 2
        lf.csound_time_for_beat.return_value = 3.0  # next beat (3) is at score_time 3.0
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 2.0
        cpt_mock = MagicMock()
        t = NoteGeneratorThread(g, cs_mock, cpt_mock, link_follower=lf, streaming=True)
        t._poll_link()   # updates tempo, snaps g.cur_time to next beat boundary (3.0)
        self.assertAlmostEqual(g.cur_time, 3.0, places=5)
        # Next note should start at the snapped beat boundary
        note_str = g.generate_next_note()
        self.assertIsNotNone(note_str)
        start = float(note_str.split()[1])
        self.assertAlmostEqual(start, 3.0, places=5)
        # cur_time should have advanced by 1.0 (quarter at 60bpm)
        self.assertAlmostEqual(g.cur_time, 4.0, places=5)


# ---------------------------------------------------------------------------
# gen() in streaming mode
# ---------------------------------------------------------------------------

class TestStreamingGen(unittest.TestCase):

    def _make_thread(self, score_time=5.0):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 100.0
        lf = MagicMock()
        lf.connected = True
        lf.next_boundary.return_value = 8.0
        lf.current_beat.return_value = 7.0    # floor(7.0)+1 = 8 → next beat
        lf.csound_time_for_beat.return_value = 5.5   # next beat is at score 5.5
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = score_time
        cpt_mock = MagicMock()
        t = NoteGeneratorThread(g, cs_mock, cpt_mock, link_follower=lf, streaming=True)
        return t, lf

    def test_gen_immediate_resets_cursor(self):
        t, lf = self._make_thread(score_time=5.0)
        # advance the cursor a bit
        t._fill_buffer(5.0)
        self.assertGreater(t.g.cur_time, 0)
        t.gen()   # no quantize — immediate
        # cursor should be snapped to the next beat boundary
        self.assertAlmostEqual(t.g.cur_time, 5.5, places=5)

    def test_gen_quantize_sets_pending_swap(self):
        t, lf = self._make_thread()
        t.gen(quantize=4)
        self.assertIsNotNone(t._pending_swap)
        self.assertAlmostEqual(t._pending_swap.target_beat, 8.0)
        self.assertIsNone(t._pending_swap.notes)   # streaming: no pre-baked notes

    def test_gen_quantize_bar_uses_link_follower_quantum(self):
        t, lf = self._make_thread(score_time=5.0)
        lf.quantum = 3
        t.gen(quantize='bar')
        lf.next_boundary.assert_called_with(5.0, quantum=3)

    def test_gen_quantize_bar_batch_mode_uses_link_follower_quantum(self):
        g = _simple_generator(note_limit=4, tempo=120)
        lf = MagicMock()
        lf.connected = True
        lf.quantum = 3
        lf.next_boundary.return_value = 6.0
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 2.0
        t = NoteGeneratorThread(g, cs_mock, MagicMock(), link_follower=lf, streaming=False)
        t.gen(quantize='bar')
        lf.next_boundary.assert_called_with(2.0, quantum=3)

    def test_gen_quantize_fires_at_target_beat(self):
        t, lf = self._make_thread(score_time=5.0)
        t._fill_buffer(5.0)
        t.gen(quantize=4)
        lf.current_beat.return_value = 8.0   # target reached
        t._check_pending_swap()
        self.assertIsNone(t._pending_swap)   # fired and cleared


# ---------------------------------------------------------------------------
# Streaming with child generators
# ---------------------------------------------------------------------------

def _parent_with_child(parent_note_limit=0, child_note_limit=0,
                       parent_time_limit=10.0, child_time_limit=0,
                       child_start_time=0.0, child_generator_dur=0):
    """Create a parent generator with one child, both using quarter notes at 120bpm."""
    parent = _simple_generator(note_limit=parent_note_limit, tempo=120)
    parent.time_limit = parent_time_limit
    child = NoteGenerator(
        streams=OrderedDict([
            (keys.instrument, Itemstream([2])),
            (keys.rhythm, Itemstream(['q'], notetype=notetypes.rhythm, tempo=120)),
            (keys.duration, Itemstream([0.2])),
            (keys.amplitude, Itemstream([0.5])),
            (keys.frequency, Itemstream([880])),
        ]),
        note_limit=child_note_limit,
    )
    child.pfields = [keys.instrument, keys.start_time, keys.duration, keys.amplitude, keys.frequency]
    child.time_limit = child_time_limit
    child.start_time = child_start_time
    child.generator_dur = child_generator_dur
    parent.add_generator(child)
    return parent, child


class TestStreamingChildBasic(unittest.TestCase):

    def test_parent_and_child_interleaved(self):
        parent, child = _parent_with_child(parent_time_limit=3.0)
        t, cs = _make_streaming_thread(parent)
        sent = _tick_through(t, cs, until=3.0)
        self.assertGreater(len(sent), 0)
        instruments = set()
        for _, note_str in sent:
            instruments.add(note_str.split()[0])
        self.assertIn('i1', instruments)
        self.assertIn('i2', instruments)

    def test_notes_in_start_time_order(self):
        parent, child = _parent_with_child(parent_time_limit=3.0)
        t, cs = _make_streaming_thread(parent)
        sent = _tick_through(t, cs, until=3.0)
        times = [start for start, _ in sent]
        self.assertEqual(times, sorted(times))

    def test_child_offset_start_time(self):
        parent, child = _parent_with_child(
            parent_time_limit=5.0, child_start_time=2.0)
        t, cs = _make_streaming_thread(parent)
        sent = _tick_through(t, cs, until=5.0)
        child_starts = [start for start, n in sent if n.startswith('i2')]
        parent_starts = [start for start, n in sent if n.startswith('i1')]
        self.assertGreater(len(child_starts), 0)
        self.assertGreater(len(parent_starts), 0)
        self.assertGreaterEqual(child_starts[0], 2.0 - 1e-9)
        self.assertTrue(any(s < 2.0 for s in parent_starts))

    def test_child_inherits_parent_time_limit(self):
        parent, child = _parent_with_child(parent_time_limit=2.0)
        t, cs = _make_streaming_thread(parent)
        sent = _tick_through(t, cs, until=5.0)
        child_starts = [start for start, n in sent if n.startswith('i2')]
        if child_starts:
            self.assertLess(max(child_starts), 2.0 + 1e-9)

    def test_child_with_generator_dur(self):
        parent, child = _parent_with_child(
            parent_time_limit=10.0, child_start_time=1.0, child_generator_dur=2.0)
        t, cs = _make_streaming_thread(parent)
        sent = _tick_through(t, cs, until=10.0)
        child_starts = [start for start, n in sent if n.startswith('i2')]
        self.assertGreater(len(child_starts), 0)
        # generator_dur=2 means time_limit = start_time + 2 = 3.0
        self.assertLess(max(child_starts), 3.0 + 1e-9)

    def test_streaming_matches_batch(self):
        """Streaming output should match batch generate_notes() for the same tree."""
        parent_batch, child_batch = _parent_with_child(parent_time_limit=4.0)
        parent_batch.generate_notes()
        batch_notes = sorted(parent_batch.notes, key=lambda n: float(n.split()[1]))

        parent_stream, child_stream = _parent_with_child(parent_time_limit=4.0)
        t, cs = _make_streaming_thread(parent_stream)
        sent = _tick_through(t, cs, until=4.0)

        self.assertEqual(len(batch_notes), len(sent))
        for b, (start, msg) in zip(batch_notes, sent):
            b_fields = b.strip().split()
            self.assertEqual(b_fields[0], msg.split()[0])
            self.assertAlmostEqual(float(b_fields[1]), start, places=5)


class TestStreamingChildNested(unittest.TestCase):

    def _make_grandchild(self, start_time=0.0):
        gc = NoteGenerator(
            streams=OrderedDict([
                (keys.instrument, Itemstream([3])),
                (keys.rhythm, Itemstream(['q'], notetype=notetypes.rhythm, tempo=120)),
                (keys.duration, Itemstream([0.3])),
                (keys.amplitude, Itemstream([0.25])),
                (keys.frequency, Itemstream([1760])),
            ]),
            note_limit=0,
        )
        gc.pfields = [keys.instrument, keys.start_time, keys.duration, keys.amplitude, keys.frequency]
        gc.time_limit = 0
        gc.start_time = start_time
        return gc

    def test_three_level_nesting(self):
        """parent -> child -> grandchild, each a different instrument."""
        parent, child = _parent_with_child(
            parent_time_limit=5.0, child_start_time=0.5)
        child.add_generator(self._make_grandchild(start_time=1.0))
        t, cs = _make_streaming_thread(parent)
        sent = _tick_through(t, cs, until=5.0)
        instruments = set(n.split()[0] for _, n in sent)
        self.assertIn('i1', instruments)
        self.assertIn('i2', instruments)
        self.assertIn('i3', instruments)

    def test_three_level_start_time_chaining(self):
        """Grandchild start_time accumulates: parent(0) + child(1) + grandchild(0.5) = 1.5."""
        parent, child = _parent_with_child(
            parent_time_limit=5.0, child_start_time=1.0)
        child.add_generator(self._make_grandchild(start_time=0.5))
        t, cs = _make_streaming_thread(parent)
        sent = _tick_through(t, cs, until=5.0)
        gc_starts = [start for start, n in sent if n.startswith('i3')]
        self.assertGreater(len(gc_starts), 0)
        self.assertAlmostEqual(gc_starts[0], 1.5, places=5)

    def test_three_level_limit_inheritance(self):
        """Grandchild with no time_limit inherits from child, which inherits from parent."""
        parent, child = _parent_with_child(parent_time_limit=3.0)
        child.add_generator(self._make_grandchild(start_time=0.0))
        t, cs = _make_streaming_thread(parent)
        sent = _tick_through(t, cs, until=10.0)
        gc_starts = [start for start, n in sent if n.startswith('i3')]
        if gc_starts:
            self.assertLess(max(gc_starts), 3.0 + 1e-9)


class TestStreamingChildReset(unittest.TestCase):

    def test_gen_resets_all_cursors(self):
        parent, child = _parent_with_child(parent_time_limit=10.0)
        t, _ = _make_streaming_thread(parent, current_score_time=0.0)
        t._fill_buffer(3.0)
        self.assertGreater(len(t._buffer), 0)
        old_parent_time = parent.cur_time
        old_child_time = child.cur_time
        t.gen()
        self.assertLess(parent.cur_time, old_parent_time)
        self.assertLess(child.cur_time, old_child_time)

    def test_gen_flushes_future_notes(self):
        parent, child = _parent_with_child(parent_time_limit=10.0)
        # score_time=1.0: notes before 1.0 are "past" (kept), notes after are stale (flushed)
        t, _ = _make_streaming_thread(parent, current_score_time=1.0)
        t._fill_buffer(5.0)
        total_before = len(t._buffer)
        future_before = sum(1 for note in t._buffer if note.start > 1.0)
        self.assertGreater(future_before, 0)
        t.gen()
        future_after = sum(1 for note in t._buffer if note.start > 1.0)
        self.assertEqual(future_after, 0)

    def test_fill_after_reset_produces_notes(self):
        parent, child = _parent_with_child(parent_time_limit=10.0)
        t, _ = _make_streaming_thread(parent, current_score_time=0.0)
        t._fill_buffer(2.0)
        t.gen()
        t._fill_buffer(2.0)
        self.assertGreater(len(t._buffer), 0)


# ---------------------------------------------------------------------------
# Tempo ratio (#46)
# ---------------------------------------------------------------------------

class TestTempoRatio(unittest.TestCase):

    def test_default_ratio_is_one(self):
        g = _simple_generator()
        self.assertEqual(g.tempo_ratio, 1.0)

    def test_ratio_applied_on_tempo_update(self):
        parent = _simple_generator(note_limit=0, tempo=120)
        parent.time_limit = 10.0
        child = _simple_generator(note_limit=0, tempo=120)
        child.time_limit = 10.0
        child.tempo_ratio = 0.5
        parent.add_generator(child)
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 0.0
        cpt_mock = MagicMock()
        t = NoteGeneratorThread(parent, cs_mock, cpt_mock, streaming=True)
        t._update_tempos(100.0)
        self.assertAlmostEqual(parent.streams[keys.rhythm].tempo, 100.0)
        self.assertAlmostEqual(child.streams[keys.rhythm].tempo, 50.0)

    def test_ratio_composes_through_hierarchy(self):
        parent = _simple_generator(note_limit=0, tempo=120)
        parent.time_limit = 10.0
        child = _simple_generator(note_limit=0, tempo=120)
        child.time_limit = 0
        child.tempo_ratio = 0.5
        grandchild = _simple_generator(note_limit=0, tempo=120)
        grandchild.time_limit = 0
        grandchild.tempo_ratio = 2.0
        child.add_generator(grandchild)
        parent.add_generator(child)
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 0.0
        cpt_mock = MagicMock()
        t = NoteGeneratorThread(parent, cs_mock, cpt_mock, streaming=True)
        t._update_tempos(120.0)
        # parent: 120 * 1.0 = 120
        # child: 120 * 0.5 = 60
        # grandchild: 120 * 0.5 * 2.0 = 120
        self.assertAlmostEqual(parent.streams[keys.rhythm].tempo, 120.0)
        self.assertAlmostEqual(child.streams[keys.rhythm].tempo, 60.0)
        self.assertAlmostEqual(grandchild.streams[keys.rhythm].tempo, 120.0)

    def test_ratio_one_is_identity(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 10.0
        g.tempo_ratio = 1.0
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 0.0
        cpt_mock = MagicMock()
        t = NoteGeneratorThread(g, cs_mock, cpt_mock, streaming=True)
        t._update_tempos(90.0)
        self.assertAlmostEqual(g.streams[keys.rhythm].tempo, 90.0)


# ---------------------------------------------------------------------------
# Multiple top-level generators (#47)
# ---------------------------------------------------------------------------

class TestMultiGenerator(unittest.TestCase):

    def test_accepts_single_generator(self):
        g = _simple_generator(note_limit=4)
        t, _ = _make_streaming_thread(g)
        self.assertEqual(len(t._generators), 1)
        self.assertIs(t._generators[0], g)

    def test_accepts_list_of_generators(self):
        g1 = _simple_generator(note_limit=4)
        g2 = _simple_generator(note_limit=4)
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 0.0
        cpt_mock = MagicMock()
        t = NoteGeneratorThread([g1, g2], cs_mock, cpt_mock, streaming=True)
        self.assertEqual(len(t._generators), 2)

    def test_multiple_generators_interleaved(self):
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 2.0
        g1.streams[keys.instrument] = Itemstream([1])
        g2 = _simple_generator(note_limit=0, tempo=120)
        g2.time_limit = 2.0
        g2.streams[keys.instrument] = Itemstream([2])
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 0.0
        cpt_mock = MagicMock()
        t = NoteGeneratorThread([g1, g2], cs_mock, cpt_mock, streaming=True)
        t._fill_buffer(2.0)
        instruments = set(n.note_str.split()[0] for n in t._buffer)
        self.assertIn('i1', instruments)
        self.assertIn('i2', instruments)

    def test_add_generator_mid_run(self):
        # After adding g2, g1 keeps its current position (not reset).
        # Fill further to get notes from both.
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        g1.streams[keys.instrument] = Itemstream([1])
        t, _ = _make_streaming_thread(g1)
        t._fill_buffer(2.0)
        instruments_before = set(n.note_str.split()[0] for n in t._buffer)
        self.assertIn('i1', instruments_before)
        self.assertNotIn('i2', instruments_before)

        g2 = _simple_generator(note_limit=0, tempo=120)
        g2.time_limit = 10.0
        g2.streams[keys.instrument] = Itemstream([2])
        t.add_generator(g2)
        t._buffer.clear()
        # Fill to 4.0 — g1 continues from ~2.0, g2 starts fresh at 0.0
        t._fill_buffer(4.0)
        instruments_after = set(n.note_str.split()[0] for n in t._buffer)
        self.assertIn('i1', instruments_after)
        self.assertIn('i2', instruments_after)

    def test_add_generator_does_not_reset_existing(self):
        # Regression: add_generator used to call _rebuild_cursors which reset
        # ALL generators, causing existing ones to replay from the beginning
        # (burst of past notes on next fill).
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        t, _ = _make_streaming_thread(g1)
        t._fill_buffer(3.0)
        g1_time_after_first_fill = g1.cur_time

        g2 = _simple_generator(note_limit=0, tempo=120)
        g2.time_limit = 10.0
        t.add_generator(g2)
        # g1's cursor should NOT have been reset
        self.assertEqual(g1.cur_time, g1_time_after_first_fill)

    def test_remove_generator(self):
        # After removing g2, g1 keeps its position (not reset).
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        g1.streams[keys.instrument] = Itemstream([1])
        g2 = _simple_generator(note_limit=0, tempo=120)
        g2.time_limit = 10.0
        g2.streams[keys.instrument] = Itemstream([2])
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 0.0
        cpt_mock = MagicMock()
        t = NoteGeneratorThread([g1, g2], cs_mock, cpt_mock, streaming=True)
        t._fill_buffer(2.0)
        g1_time_before_remove = g1.cur_time
        t._buffer.clear()
        t.remove_generator(g2)
        # g1 should keep its position
        self.assertEqual(g1.cur_time, g1_time_before_remove)
        t._fill_buffer(4.0)
        instruments = set(n.note_str.split()[0] for n in t._buffer)
        self.assertIn('i1', instruments)
        self.assertNotIn('i2', instruments)

    def test_selective_gen_resets_only_target(self):
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        g2 = _simple_generator(note_limit=0, tempo=120)
        g2.time_limit = 10.0
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 0.0
        cpt_mock = MagicMock()
        t = NoteGeneratorThread([g1, g2], cs_mock, cpt_mock, streaming=True)
        t._fill_buffer(3.0)
        g1_time_before = g1.cur_time
        g2_time_before = g2.cur_time
        t.gen(generator=g1)
        # g1 should be reset (cur_time back to start_time)
        self.assertLess(g1.cur_time, g1_time_before)
        # g2 should NOT be reset
        self.assertEqual(g2.cur_time, g2_time_before)

    def test_add_generator_syncs_tempo_to_link_bpm(self):
        # Regression: add_generator didn't sync the new generator's rhythm
        # streams to the current Link BPM. The generator kept its constructor
        # tempo until the next BPM change in the Link session — so initial
        # playback was at the wrong tempo.
        from thuja.link_follower import LinkFollower
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        lf = MagicMock(spec=LinkFollower)
        lf.connected = True
        lf.bpm = 73.0
        lf.current_beat.return_value = 0.0
        lf.csound_time_for_beat.return_value = 0.5
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 0.0
        cpt_mock = MagicMock()
        t = NoteGeneratorThread(cs=cs_mock, cpt=cpt_mock, link_follower=lf, streaming=True)
        # Constructor tempo is 120, Link is at 73
        t.add_generator(g1, quantize='beat')
        self.assertAlmostEqual(g1.streams[keys.rhythm].tempo, 73.0)

    def test_add_generator_twice_is_noop(self):
        # Calling add_generator with the same generator object a second time
        # should be a no-op — not add a duplicate that shares stream state.
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        t, _ = _make_streaming_thread(g1)
        self.assertEqual(len(t._generators), 1)
        t.add_generator(g1)
        self.assertEqual(len(t._generators), 1)

    def test_add_generator_starts_at_score_time(self):
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 3.5
        cpt_mock = MagicMock()
        t = NoteGeneratorThread(g1, cs_mock, cpt_mock, streaming=True)
        g2 = _simple_generator(note_limit=0, tempo=120)
        g2.time_limit = 10.0
        t.add_generator(g2)
        self.assertAlmostEqual(g2.start_time, 3.5)

    def test_add_generator_quantize_beat(self):
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        lf = MagicMock()
        lf.connected = True
        lf.next_boundary.return_value = 8.0
        lf.csound_time_for_beat.return_value = 4.0
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 3.5
        cpt_mock = MagicMock()
        t = NoteGeneratorThread(g1, cs_mock, cpt_mock, link_follower=lf, streaming=True)
        g2 = _simple_generator(note_limit=0, tempo=120)
        g2.time_limit = 10.0
        t.add_generator(g2, quantize='beat')
        lf.next_boundary.assert_called_with(3.5, quantum=1)
        self.assertAlmostEqual(g2.start_time, 4.0)

    def test_add_generator_quantize_bar(self):
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        lf = MagicMock()
        lf.connected = True
        lf.quantum = 4   # LinkFollower default (4/4)
        lf.next_boundary.return_value = 12.0
        lf.csound_time_for_beat.return_value = 6.0
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 3.5
        cpt_mock = MagicMock()
        t = NoteGeneratorThread(g1, cs_mock, cpt_mock, link_follower=lf, streaming=True)
        g2 = _simple_generator(note_limit=0, tempo=120)
        g2.time_limit = 10.0
        t.add_generator(g2, quantize='bar')
        lf.next_boundary.assert_called_with(3.5, quantum=4)
        self.assertAlmostEqual(g2.start_time, 6.0)

    def test_add_generator_quantize_bar_uses_link_follower_quantum(self):
        # 'bar' must follow lf.quantum (e.g. 3 for a 3/4 session), not a hard-coded 4.
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        lf = MagicMock()
        lf.connected = True
        lf.quantum = 3
        lf.next_boundary.return_value = 6.0
        lf.csound_time_for_beat.return_value = 3.0
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 1.0
        t = NoteGeneratorThread(g1, cs_mock, MagicMock(), link_follower=lf, streaming=True)
        g2 = _simple_generator(note_limit=0, tempo=120)
        g2.time_limit = 10.0
        t.add_generator(g2, quantize='bar')
        lf.next_boundary.assert_called_with(1.0, quantum=3)

    def test_add_generator_quantize_bar_follows_live_quantum_change(self):
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        lf = MagicMock()
        lf.connected = True
        lf.quantum = 4
        lf.next_boundary.return_value = 8.0
        lf.csound_time_for_beat.return_value = 4.0
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 1.0
        t = NoteGeneratorThread(g1, cs_mock, MagicMock(), link_follower=lf, streaming=True)
        lf.quantum = 7   # changed mid-performance
        g2 = _simple_generator(note_limit=0, tempo=120)
        g2.time_limit = 10.0
        t.add_generator(g2, quantize='bar')
        lf.next_boundary.assert_called_with(1.0, quantum=7)

    def test_add_generator_quantize_int_is_beats_not_bars(self):
        # An explicit integer is a beat count and is not affected by lf.quantum.
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        lf = MagicMock()
        lf.connected = True
        lf.quantum = 3
        lf.next_boundary.return_value = 8.0
        lf.csound_time_for_beat.return_value = 4.0
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 1.0
        t = NoteGeneratorThread(g1, cs_mock, MagicMock(), link_follower=lf, streaming=True)
        g2 = _simple_generator(note_limit=0, tempo=120)
        g2.time_limit = 10.0
        t.add_generator(g2, quantize=8)
        lf.next_boundary.assert_called_with(1.0, quantum=8)

    def test_tempo_update_applies_to_all_generators(self):
        g1 = _simple_generator(note_limit=0, tempo=120)
        g1.time_limit = 10.0
        g2 = _simple_generator(note_limit=0, tempo=120)
        g2.time_limit = 10.0
        g2.tempo_ratio = 0.5
        cs_mock = MagicMock()
        cs_mock.scoreTime.return_value = 0.0
        cpt_mock = MagicMock()
        t = NoteGeneratorThread([g1, g2], cs_mock, cpt_mock, streaming=True)
        t._update_tempos(100.0)
        self.assertAlmostEqual(g1.streams[keys.rhythm].tempo, 100.0)
        self.assertAlmostEqual(g2.streams[keys.rhythm].tempo, 50.0)



# ---------------------------------------------------------------------------
# tick(score_time): one pass of the thread loop, stepped deterministically
# ---------------------------------------------------------------------------

class TestTick(unittest.TestCase):

    def test_tick_sends_due_notes_with_relative_start(self):
        # Quarters at 120 bpm: notes at 0.0, 0.5, 1.0, ...
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 10.0
        t, cs = _make_streaming_thread(g)
        cs.scoreTime.return_value = 0.45
        t.tick(0.45)
        # The note at 0.0 is overdue (sent at offset 0), the note at 0.5 is
        # within the 100 ms dispatch window (sent at offset 0.05).
        msgs = [c.args[0].split('\t') for c in t.cpt.inputMessage.call_args_list]
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0][0], 'i1')
        self.assertAlmostEqual(float(msgs[0][1]), 0.0)
        self.assertAlmostEqual(float(msgs[1][1]), 0.05)

    def test_ticking_sends_every_note_at_its_scheduled_time(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 3.0
        t, cs = _make_streaming_thread(g)
        sent = _tick_through(t, cs, until=5.0)
        starts = [round(s, 6) for s, _ in sent]
        self.assertEqual(starts, [0.0, 0.5, 1.0, 1.5, 2.0, 2.5])

    def test_run_sends_the_same_notes_as_ticking(self):
        times = [i * 0.05 for i in range(80)]

        def make():
            g = _simple_generator(note_limit=0, tempo=120)
            g.time_limit = 3.0
            return _make_streaming_thread(g)

        ran, ran_cs = make()
        ticks = iter(times)

        def next_score_time():
            try:
                return next(ticks)
            except StopIteration:
                ran.stop_event.set()
                return times[-1]
        ran_cs.scoreTime.side_effect = next_score_time
        ran.sleep_interval = 0
        ran.run()

        ticked, ticked_cs = make()
        # run() makes one more pass after the times run out
        _tick_through(ticked, ticked_cs, times=times + [times[-1]])

        self.assertEqual(ran.cpt.inputMessage.call_args_list,
                         ticked.cpt.inputMessage.call_args_list)
        self.assertEqual(len(ran.cpt.inputMessage.call_args_list), 6)

    def test_tick_in_batch_mode_sends_notes_once_at_offset_zero(self):
        g = _simple_generator(note_limit=4, tempo=120)   # notes at 0, .5, 1, 1.5
        g.generate_notes()
        cs = MagicMock()
        t = NoteGeneratorThread(g, cs, MagicMock(), streaming=False)
        sent = _tick_through(t, cs, times=[0.0, 0.6, 0.7, 2.0])
        # Each note goes out once, on the first tick past its start, at p2 = 0,
        # so its absolute send time is the tick's score time.
        self.assertEqual([s for s, _ in sent], [0.6, 0.6, 2.0, 2.0])
        self.assertTrue(all(msg.split('\t')[1] == '0.0' for _, msg in sent))


# ---------------------------------------------------------------------------
# Edit queue: submit() runs functions on the note thread between picks (#53)
# ---------------------------------------------------------------------------

class TestEditQueue(unittest.TestCase):

    def test_submitted_edit_runs_before_the_next_fill(self):
        # The pitch change is submitted before the first tick, so every note
        # the thread generates already has the new frequency.
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 2.0
        t, cs = _make_streaming_thread(g)
        t.submit(g.set_stream, keys.frequency, Itemstream([220]))
        sent = _tick_through(t, cs, until=3.0)
        self.assertEqual(len(sent), 4)
        self.assertTrue(all(msg.split('\t')[4] == '220' for _, msg in sent))


    def test_edit_submitted_from_another_thread_runs_on_tick(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 1.0
        t, cs = _make_streaming_thread(g)
        other = threading.Thread(
            target=t.submit, args=(g.set_stream, keys.frequency, Itemstream([220])))
        other.start()
        other.join()
        sent = _tick_through(t, cs, until=2.0)
        self.assertEqual([msg.split('\t')[4] for _, msg in sent], ['220', '220'])

    def test_edits_run_in_submission_order(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 1.0
        t, cs = _make_streaming_thread(g)
        t.submit(g.set_stream, keys.frequency, Itemstream([220]))
        t.submit(g.set_stream, keys.frequency, Itemstream([330]))
        sent = _tick_through(t, cs, until=2.0)
        self.assertEqual([msg.split('\t')[4] for _, msg in sent], ['330', '330'])

    def test_edit_submitted_by_an_edit_waits_for_the_next_tick(self):
        # An edit that re-submits itself must not spin inside one tick.
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 1.0
        t, cs = _make_streaming_thread(g)
        runs = []

        def again():
            runs.append(len(runs))
            t.submit(again)
        t.submit(again)
        t.tick(0.0)
        self.assertEqual(len(runs), 1)
        t.tick(0.05)
        self.assertEqual(len(runs), 2)

    def test_add_submitted_before_the_first_tick_keeps_the_constructor_voice(self):
        # Regression (PR #63 review): the add ran before the thread had
        # collected cursors, so only the added voice got one and the
        # constructor's voice never played.
        g1, g2 = self._voice(1), self._voice(2)
        t, cs = _make_streaming_thread(g1)
        t.submit(t.add_generator, g2)
        sent = _tick_through(t, cs, until=2.0)
        self.assertEqual(sorted(set(msg.split('\t')[0] for _, msg in sent)), ['i1', 'i2'])

    def test_add_called_before_the_first_tick_keeps_the_constructor_voice(self):
        g1, g2 = self._voice(1), self._voice(2)
        t, cs = _make_streaming_thread(g1)
        t.add_generator(g2)
        sent = _tick_through(t, cs, until=2.0)
        self.assertEqual(sorted(set(msg.split('\t')[0] for _, msg in sent)), ['i1', 'i2'])

    def test_failing_edit_is_reported_and_later_edits_still_run(self):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 1.0
        t, cs = _make_streaming_thread(g)

        def broken():
            raise ValueError('bad edit')
        t.submit(broken)
        t.submit(g.set_stream, keys.frequency, Itemstream([220]))
        with redirect_stderr(io.StringIO()) as err:
            sent = _tick_through(t, cs, until=2.0)
        self.assertIn('ValueError: bad edit', err.getvalue())
        self.assertEqual([msg.split('\t')[4] for _, msg in sent], ['220', '220'])


    # add_generator / remove_generator: the same notes whether called directly
    # or submitted. The direct call is made at the score time of the tick that
    # would run the submitted one, so the two runs see the same clock.

    def _voice(self, instr):
        g = _simple_generator(note_limit=0, tempo=120)
        g.time_limit = 4.0
        g.streams[keys.instrument] = Itemstream([instr])
        return g

    def _play(self, edit, submitted, with_link=False, edit_at=1.0):
        """Tick to edit_at, make the edit (directly or by submit), tick on to 5 s.

        edit(t, g1, g2) makes the edit; g1 starts playing, g2 is a spare voice.
        Returns the notes sent and g2.
        """
        g1, g2 = self._voice(1), self._voice(2)
        lf = _link_stub() if with_link else None
        t, cs = _make_streaming_thread(g1, link_follower=lf)
        before = [i * 0.05 for i in range(int(round(edit_at / 0.05)))]
        after = [edit_at + i * 0.05 for i in range(int(round((5.0 - edit_at) / 0.05)) + 1)]
        sent = _tick_through(t, cs, times=before)
        cs.scoreTime.return_value = edit_at
        if submitted:
            t.submit(edit, t, g1, g2)
        else:
            edit(t, g1, g2)
        sent += _tick_through(t, cs, times=after)
        return [(round(s, 6), msg) for s, msg in sent], g2

    def _assert_same_via_queue(self, edit, with_link=False):
        direct, _ = self._play(edit, submitted=False, with_link=with_link)
        queued, g2 = self._play(edit, submitted=True, with_link=with_link)
        self.assertEqual(queued, direct)
        return queued, g2

    # The add tests check g2's start time rather than when its first notes
    # are sent: a voice added mid-run is currently sent late (see Open Bugs
    # in tests/todos.md), however it's added.

    def test_add_generator_via_queue_matches_direct(self):
        sent, g2 = self._assert_same_via_queue(lambda t, g1, g2: t.add_generator(g2))
        self.assertEqual(g2.start_time, 1.0)
        self.assertTrue(any(msg.startswith('i2') for _, msg in sent))

    def test_add_generator_quantized_via_queue_matches_direct(self):
        sent, g2 = self._assert_same_via_queue(
            lambda t, g1, g2: t.add_generator(g2, quantize='bar'), with_link=True)
        self.assertEqual(g2.start_time, 2.0)   # the stubbed next bar
        self.assertTrue(any(msg.startswith('i2') for _, msg in sent))

    def test_remove_generator_via_queue_matches_direct(self):
        def remove(t, g1, g2):
            t.remove_generator(g1)
        sent, _ = self._assert_same_via_queue(remove)
        i1_starts = [s for s, msg in sent if msg.startswith('i1')]
        # Notes due by 1.1 s were already dispatched; nothing after that plays.
        self.assertEqual(i1_starts, [0.0, 0.5, 1.0])


# ---------------------------------------------------------------------------
# add_generator and cursor setup (PR #63 review)
# ---------------------------------------------------------------------------

class TestAddGeneratorCursorSetup(unittest.TestCase):

    def test_batch_add_leaves_existing_generators_alone(self):
        # Batch playback doesn't use cursors, so an add must not set them up
        # for the existing tree: that offsets children's start_time a second
        # time and resets the parent's generated state.
        parent = _simple_generator(note_limit=4)
        parent.start_time = 2.0
        child = _simple_generator(note_limit=4)
        child.start_time = 1.0
        parent.add_generator(child)
        parent.generate_notes()
        t = NoteGeneratorThread(parent, MagicMock(), MagicMock(), streaming=False)
        t.cs.scoreTime.return_value = 0.0

        def state():
            return (child.start_time, parent.note_count, parent.score_dur, parent.cur_time)
        before = state()
        self.assertEqual(before[:2], (3.0, 4))
        t.add_generator(_simple_generator(note_limit=4))
        self.assertEqual(state(), before)

    def _add_while_note_thread_ticks(self, existing):
        """Add a voice while another thread ticks partway through the add.

        The tick starts when add_generator first collects cursors, and gets
        time to finish there unless add_generator keeps it out. Returns the
        (instrument, start) of every note sent or buffered.
        """
        added = _simple_generator(note_limit=2)
        added.streams[keys.instrument] = Itemstream([2])
        t, _ = _make_streaming_thread(existing)
        note_thread = threading.Thread(target=t.tick, args=(0.0,))
        collect = t._collect_cursors

        def collect_during_tick(generator, parent):
            if note_thread.ident is None:
                note_thread.start()
                note_thread.join(timeout=0.2)
            collect(generator, parent)
        t._collect_cursors = collect_during_tick
        t.add_generator(added)
        note_thread.join(timeout=5)
        self.assertFalse(note_thread.is_alive())
        t.tick(0.0)   # pick up the added voice if the racing tick missed it

        sent = [c.args[0].split('\t') for c in t.cpt.inputMessage.call_args_list]
        buffered = [note.note_str.split() for note in t._buffer]
        return sorted((n[0], float(n[1])) for n in sent + buffered)

    def test_add_during_first_fill_plays_every_note_once(self):
        notes = self._add_while_note_thread_ticks(_simple_generator(note_limit=2))
        self.assertEqual(notes, [('i1', 0.0), ('i1', 0.5), ('i2', 0.0), ('i2', 0.5)])

    def test_add_to_empty_thread_during_fill_plays_every_note_once(self):
        # The usual live setup: ko() with no generator, then add_generator.
        notes = self._add_while_note_thread_ticks(None)
        self.assertEqual(notes, [('i2', 0.0), ('i2', 0.5)])


# ---------------------------------------------------------------------------
# Draw reports: which items made each note, reported when it's sent (#54)
# ---------------------------------------------------------------------------

class TestDrawReports(unittest.TestCase):

    def _voice(self, freqs, rhythms=('q',), streammode=streammodes.sequence, seed=1):
        g = _simple_generator(note_limit=0)
        g.time_limit = 4.0
        g.streams[keys.rhythm] = Itemstream(list(rhythms), notetype=notetypes.rhythm, tempo=120)
        g.streams[keys.frequency] = Itemstream(list(freqs), streammode=streammode, seed=seed)
        return g

    def _listen(self, t):
        """Register a listener on t; returns the list its (generator, start, draws) land in."""
        reports = []
        t.add_draw_listener(lambda *report: reports.append(report))
        return reports

    def test_each_sent_note_reports_generator_start_time_and_item_indices(self):
        g = self._voice([220, 330, 440], rhythms=['q', 'e'])
        t, cs = _make_streaming_thread(g)
        reports = self._listen(t)
        sent = _tick_through(t, cs, until=1.2)
        self.assertEqual([start for _, start, _ in reports], [0.0, 0.5, 0.75, 1.25])
        self.assertEqual([round(s, 6) for s, _ in sent], [0.0, 0.5, 0.75, 1.25])
        self.assertTrue(all(voice is g for voice, _, _ in reports))
        indices = [{key: draw.item_index for key, draw in draws.items()} for _, _, draws in reports]
        constant = {keys.instrument: 0, keys.duration: 0, keys.amplitude: 0}
        self.assertEqual(indices, [
            {keys.frequency: 0, keys.rhythm: 0, **constant},
            {keys.frequency: 1, keys.rhythm: 1, **constant},
            {keys.frequency: 2, keys.rhythm: 0, **constant},
            {keys.frequency: 0, keys.rhythm: 1, **constant},
        ])

    def test_chord_notes_report_item_index_and_chord_position(self):
        g = self._voice([220, [330, 440, 550], 660], rhythms=['q', 'e', 's'])
        t, cs = _make_streaming_thread(g)
        reports = self._listen(t)
        _tick_through(t, cs, until=0.75)
        self.assertEqual(
            [(start, draws[keys.frequency], draws[keys.rhythm]) for _, start, draws in reports], [
                (0.0, (0, None, 220), (0, None, 'q')),
                (0.5, (1, 0, 330), (1, None, 'e')),   # every chord note lasts the same rhythm item
                (0.5, (1, 1, 440), (1, None, 'e')),
                (0.5, (1, 2, 550), (1, None, 'e')),
                (0.75, (2, None, 660), (2, None, 's')),
            ])

    def _stale(self, stream, draw):
        """The check add_draw_listener() documents: does the drawn place still hold what was drawn?"""
        try:
            now = stream.values[draw.item_index]
            if draw.chord_position is not None:
                now = now[draw.chord_position]
        except IndexError:
            return True
        return now != draw.element

    def _staleness_after(self, values, edit):
        """Play values, make the edit at 1.0 s, and return (start, stale?) as each note is reported."""
        g = self._voice(values)
        t, cs = _make_streaming_thread(g)
        stream = g.streams[keys.frequency]
        seen = []
        t.add_draw_listener(lambda _, start, draws: seen.append((start, self._stale(stream, draws[keys.frequency]))))
        _tick_through(t, cs, times=[0.0, 0.5])
        t.submit(edit, stream.values)
        _tick_through(t, cs, times=[1.0 + i * 0.05 for i in range(51)])
        return seen

    def test_listener_can_tell_that_a_shrunk_list_made_an_index_stale(self):
        def keep_two(values):
            del values[2:]
        # Notes up to 2.0 were drawn before the edit. Those after it draw from the short list.
        self.assertEqual(
            self._staleness_after([110, 220, 330, 440, 550, 660, 770, 880], keep_two),
            [(0.0, False), (0.5, False), (1.0, True), (1.5, True), (2.0, True), (2.5, False),
             (3.0, False), (3.5, False)])

    def test_listener_can_tell_that_an_insert_moved_the_drawn_item(self):
        seen = self._staleness_after([110, 220, 330, 440, 550, 660, 770, 880], lambda values: values.insert(0, 55))
        self.assertEqual([start for start, stale in seen if stale], [1.0, 1.5, 2.0])

    def test_listener_can_tell_that_a_chord_was_edited_in_place(self):
        def change_the_top_note(values):
            values[2][1] = 999
        seen = self._staleness_after([110, 220, [330, 440], 550, 660, 770], change_the_top_note)
        self.assertEqual([stale for start, stale in seen if start == 1.0], [False, True])

    def test_tuple_stream_reports_under_its_own_key(self):
        g = self._voice([220])
        del g.streams[keys.rhythm], g.streams[keys.amplitude]
        g.streams['rhy|amp'] = Itemstream(
            mapping_keys=[keys.rhythm, keys.amplitude], mapping_lists=[['q', 'e'], [.1, .2]])
        t, cs = _make_streaming_thread(g)
        reports = self._listen(t)
        _tick_through(t, cs, until=0.75)
        first, second = {keys.rhythm: 'q', keys.amplitude: .1}, {keys.rhythm: 'e', keys.amplitude: .2}
        self.assertEqual([(start, draws['rhy|amp']) for _, start, draws in reports],
                         [(0.0, (0, None, first)), (0.5, (1, None, second)), (0.75, (0, None, first))])
        self.assertTrue(all(keys.rhythm not in draws for _, _, draws in reports))

    def test_tuple_rhythm_applies_to_each_chord_note(self):
        for separate_rhythm in (False, True):
            with self.subTest(separate_rhythm=separate_rhythm):
                g = self._voice([[220, 330], 440], rhythms=['h'])
                if not separate_rhythm:
                    del g.streams[keys.rhythm]
                del g.streams[keys.amplitude]
                g.streams['rhy|amp'] = Itemstream(
                    mapping_keys=[keys.rhythm, keys.amplitude], mapping_lists=[['q', 'e', 'q'], [.1, .2, .3]])
                g.streams[keys.duration] = lambda note: 2 * note.rhythm
                t, cs = _make_streaming_thread(g)
                reports = self._listen(t)
                sent = _tick_through(t, cs, until=0.25)
                self.assertEqual([start for _, start, _ in reports], [0.0, 0.0, 0.25])
                self.assertEqual([float(msg.split()[2]) for _, msg in sent], [1.0, 0.5, 1.0])
                self.assertEqual([draws['rhy|amp'].item_index for _, _, draws in reports], [0, 1, 2])
                self.assertTrue(all(keys.rhythm not in draws for _, _, draws in reports))

    def test_stream_overridden_by_a_tuple_stream_is_not_reported(self):
        # The tuple supplies the amplitude after the amp stream drew one, so
        # only the tuple's item made the note.
        g = self._voice([220])
        g.streams['amp|pan'] = Itemstream(
            mapping_keys=[keys.amplitude, keys.pan], mapping_lists=[[.1, .2], [10, 80]])
        t, cs = _make_streaming_thread(g)
        reports = self._listen(t)
        sent = _tick_through(t, cs, until=0.5)
        self.assertEqual([msg.split('\t')[3] for _, msg in sent], ['0.1', '0.2'])
        self.assertEqual([draws['amp|pan'].item_index for _, _, draws in reports], [0, 1])
        self.assertTrue(all(keys.amplitude not in draws for _, _, draws in reports))

    def test_chord_cut_short_by_live_edit_reports_the_notes_that_played(self):
        g = self._voice([[220, 330, 440], 550], rhythms=['q', 'e', 's'])

        def drop_the_last_chord_note(note):   # a post_process, so the edit lands mid-chord
            if note.pfields[keys.frequency] == 330:
                g.streams[keys.frequency].values[0].pop()
        g.post_processes = [drop_the_last_chord_note]
        t, cs = _make_streaming_thread(g)
        reports = self._listen(t)
        _tick_through(t, cs, until=0.5)
        self.assertEqual(
            [(start, draws[keys.frequency], draws[keys.rhythm]) for _, start, draws in reports],
            [(0.0, (0, 0, 220), (0, None, 'q')), (0.0, (0, 1, 330), (0, None, 'q')),
             (0.5, (1, None, 550), (1, None, 'e'))])

    def test_listener_added_twice_gets_each_report_once(self):
        t, cs = _make_streaming_thread(self._voice([220]))
        starts = []

        def listener(generator, start, draws):
            starts.append(start)
        t.add_draw_listener(listener)
        t.add_draw_listener(listener)
        _tick_through(t, cs, until=0.5)
        self.assertEqual(starts, [0.0, 0.5])

    def test_batch_mode_sends_notes_without_reports(self):
        g = _simple_generator(note_limit=2)
        g.generate_notes()
        t = NoteGeneratorThread(g, MagicMock(), MagicMock(), streaming=False)
        reports = self._listen(t)
        sent = _tick_through(t, t.cs, times=[0.0, 1.0])
        self.assertEqual(len(sent), 2)
        self.assertEqual(reports, [])

    def test_removed_listener_gets_no_more_reports(self):
        t, cs = _make_streaming_thread(self._voice([220]))
        once, always = [], []

        def unregister_after_first(generator, start, draws):
            once.append(start)
            t.remove_draw_listener(unregister_after_first)
        t.add_draw_listener(unregister_after_first)
        t.add_draw_listener(lambda generator, start, draws: always.append(start))
        _tick_through(t, cs, until=1.0)
        self.assertEqual(once, [0.0])
        # The removal happened partway through a report; the next listener still got it.
        self.assertEqual(always, [0.0, 0.5, 1.0])
        t.remove_draw_listener(unregister_after_first)   # already gone: no error

    def test_raising_listener_does_not_stop_dispatch_or_other_listeners(self):
        t, cs = _make_streaming_thread(self._voice([220]))

        def broken(generator, start, draws):
            raise ValueError('bad listener')
        t.add_draw_listener(broken)
        reports = self._listen(t)
        with redirect_stderr(io.StringIO()) as err:
            sent = _tick_through(t, cs, until=1.0)
        self.assertIn('ValueError: bad listener', err.getvalue())
        self.assertEqual([round(s, 6) for s, _ in sent], [0.0, 0.5, 1.0])
        self.assertEqual([start for _, start, _ in reports], [0.0, 0.5, 1.0])

    # The tests below check reports against what Csound received: looking each
    # reported index up in the pitch list must give the frequency that was sent.

    PITCHES = [220, 330, 440, 550, 660]

    def _assert_reports_match_sent(self, reports, sent):
        self.assertEqual(
            [(round(start, 6), str(self.PITCHES[draws[keys.frequency].item_index]))
             for _, start, draws in reports],
            [(round(start, 6), msg.split('\t')[4]) for start, msg in sent])

    def test_reported_indices_match_the_notes_sent_in_every_mode(self):
        for mode in (streammodes.sequence, streammodes.random, streammodes.heap):
            with self.subTest(mode=mode):
                t, cs = _make_streaming_thread(self._voice(self.PITCHES, rhythms=['s'], streammode=mode))
                reports = self._listen(t)
                sent = _tick_through(t, cs, until=4.0)
                self.assertGreater(len(sent), 2 * len(self.PITCHES))
                self._assert_reports_match_sent(reports, sent)

    def test_notes_discarded_by_gen_are_not_reported(self):
        t, cs = _make_streaming_thread(self._voice(self.PITCHES))
        reports = self._listen(t)
        sent = _tick_through(t, cs, times=[0.0, 0.5, 0.7])
        t.gen()   # drops the buffered notes up to 2.7, keeping stream positions
        sent += _tick_through(t, cs, times=[0.75 + i * 0.05 for i in range(60)])
        self.assertGreater(len(sent), 5)
        self._assert_reports_match_sent(reports, sent)

    def test_notes_discarded_by_a_tempo_change_are_not_reported(self):
        lf = _link_stub()
        lf.connected = True
        lf.poll.return_value = None
        t, cs = _make_streaming_thread(self._voice(self.PITCHES), link_follower=lf)
        reports = self._listen(t)
        sent = _tick_through(t, cs, times=[0.0, 0.5, 1.0])
        lf.poll.side_effect = [60.0] + [None] * 60   # one change; the next beat is stubbed at 2.0
        sent += _tick_through(t, cs, times=[1.05 + i * 0.05 for i in range(60)])
        self.assertEqual([round(s, 6) for s, _ in sent], [0.0, 0.5, 1.0, 2.0, 3.0])
        self._assert_reports_match_sent(reports, sent)

    def test_notes_discarded_by_remove_generator_are_not_reported(self):
        kept, removed = self._voice(self.PITCHES), self._voice(self.PITCHES)
        t, cs = _make_streaming_thread([kept, removed])
        reports = self._listen(t)
        sent = _tick_through(t, cs, times=[0.0, 0.5, 1.0])
        t.remove_generator(removed)
        sent += _tick_through(t, cs, times=[1.05 + i * 0.05 for i in range(60)])
        self.assertEqual([start for voice, start, _ in reports if voice is removed], [0.0, 0.5, 1.0])
        self._assert_reports_match_sent(reports, sent)

    def test_child_notes_are_reported_with_the_child(self):
        parent, child = _parent_with_child(parent_time_limit=2.0, child_start_time=1.0)
        t, cs = _make_streaming_thread(parent)
        reports = self._listen(t)
        _tick_through(t, cs, until=2.0)
        self.assertEqual([start for voice, start, _ in reports if voice is parent], [0.0, 0.5, 1.0, 1.5])
        self.assertEqual([start for voice, start, _ in reports if voice is child], [1.0, 1.5])
        self.assertEqual(len(reports), 6)


# ---------------------------------------------------------------------------
# Muted generators: generated and reported, but not sent (#55)
# ---------------------------------------------------------------------------

class TestMuted(unittest.TestCase):

    PITCHES = [220, 330, 440, 550, 660]

    def _voice(self, instr=1):
        """Quarter notes at 120 bpm, so one every 0.5 s, cycling through PITCHES."""
        g = _simple_generator(note_limit=0)
        g.streams[keys.instrument] = Itemstream([instr])
        g.streams[keys.frequency] = Itemstream(list(self.PITCHES))
        return g

    def _play(self, t, cs, start, end):
        """Tick every 0.25 s from start up to, not including, end. Returns (start, instr, freq) per note sent."""
        times = [start + i * 0.25 for i in range(int((end - start) / 0.25))]
        sent = []
        for at, msg in _tick_through(t, cs, times=times):
            fields = msg.split('\t')
            sent.append((round(at, 6), fields[0], int(fields[4])))
        return sent

    def test_muted_voice_is_reported_but_not_sent(self):
        g = self._voice()
        g.muted = True
        t, cs = _make_streaming_thread(g)
        reports = []
        t.add_draw_listener(lambda voice, start, draws: reports.append((voice, start, draws[keys.frequency].element)))
        self.assertEqual(self._play(t, cs, 0.0, 1.5), [])
        self.assertEqual(reports, [(g, 0.0, 220), (g, 0.5, 330), (g, 1.0, 440)])

    def test_mute_and_unmute_take_effect_on_the_next_note_with_the_pattern_in_place(self):
        g = self._voice()
        t, cs = _make_streaming_thread(g)
        self.assertEqual(self._play(t, cs, 0.0, 1.0), [(0.0, 'i1', 220), (0.5, 'i1', 330)])
        g.muted = True    # the notes up to 2.5 are already in the lookahead buffer
        self.assertEqual(self._play(t, cs, 1.0, 2.0), [])
        g.muted = False
        self.assertEqual(self._play(t, cs, 2.0, 3.0), [(2.0, 'i1', 660), (2.5, 'i1', 220)])

    def test_muting_a_voice_mutes_its_descendants_only(self):
        parent, child, grandchild, other = [self._voice(instr) for instr in (1, 2, 3, 4)]
        child.add_generator(grandchild)
        parent.add_generator(child)
        t, cs = _make_streaming_thread([parent, other])
        parent.muted = True
        self.assertEqual([instr for _, instr, _ in self._play(t, cs, 0.0, 0.5)], ['i4'])
        parent.muted, child.muted = False, True
        self.assertEqual([instr for _, instr, _ in self._play(t, cs, 0.5, 1.0)], ['i1', 'i4'])
        child.muted = False
        self.assertEqual([instr for _, instr, _ in self._play(t, cs, 1.0, 1.5)], ['i1', 'i2', 'i3', 'i4'])

    def test_child_of_a_muted_voice_is_still_reported(self):
        parent, child = self._voice(1), self._voice(2)
        parent.add_generator(child)
        parent.muted = True
        t, cs = _make_streaming_thread(parent)
        reports = []
        t.add_draw_listener(lambda voice, start, draws: reports.append((voice, start)))
        self.assertEqual(self._play(t, cs, 0.0, 1.0), [])
        self.assertEqual(reports, [(parent, 0.0), (child, 0.0), (parent, 0.5), (child, 0.5)])

    def test_removing_a_muted_voice_late_does_not_sound_its_children(self):
        parent, child = self._voice(1), self._voice(2)
        parent.add_generator(child)
        parent.muted = True
        t, cs = _make_streaming_thread(parent)
        self._play(t, cs, 0.0, 0.25)
        t.submit(t.remove_generator, parent)
        # The thread stalls until 1.0, so the child's notes at 0.5 and 1.0 are due when it's removed.
        self.assertEqual(self._play(t, cs, 1.0, 1.5), [])

    def test_unmuting_a_parent_leaves_a_muted_child_muted(self):
        parent, child = self._voice(1), self._voice(2)
        parent.add_generator(child)
        parent.muted = child.muted = True
        t, cs = _make_streaming_thread(parent)
        self.assertEqual(self._play(t, cs, 0.0, 0.5), [])
        parent.muted = False
        self.assertEqual(self._play(t, cs, 0.5, 1.0), [(0.5, 'i1', 330)])

    def test_batch_mode_ignores_muted(self):
        g = self._voice()
        g.note_limit = 2
        g.muted = True
        g.generate_notes()
        t = NoteGeneratorThread(g, MagicMock(), MagicMock(), streaming=False)
        self.assertEqual(len(_tick_through(t, t.cs, times=[0.0, 1.0])), 2)


if __name__ == '__main__':
    unittest.main()
