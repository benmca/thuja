import unittest
from thuja.notegenerator import *
from thuja.itemstream import streammodes, notetypes
import numpy as np


class TestItemstreams(unittest.TestCase):
    def test_whitespace_delimited_strings(self):
        self.assertEqual(Itemstream('red  green\tblue').values, ['red', 'green', 'blue'])
        self.assertEqual(Itemstream('').values, [''])
        self.assertEqual(Itemstream('  ').values, ['  '])
        self.assertIsNone(Itemstream(None).values[0])
        values = ['red green']
        self.assertIs(Itemstream(values).values, values)

    def test_mappings(self):
        rhythms = 'h h w h h h'.split()
        indexes = [.769, 1.95, 3.175, 5.54, 6.67, 8.0]
        stream = Itemstream(mapping_keys=[keys.rhythm, keys.index], mapping_lists=[rhythms, indexes])
        self.assertTrue(stream.values == [
            {keys.rhythm: "h", keys.index: .769},
            {keys.rhythm: "h", keys.index: 1.95},
            {keys.rhythm: "w", keys.index: 3.175},
            {keys.rhythm: "h", keys.index: 5.54},
            {keys.rhythm: "h", keys.index: 6.67},
            {keys.rhythm: "h", keys.index: 8.0}])

        rhythms = 'h h w h h w q'.split()
        indexes = [.769, 1.95, 3.175, 5.54, 6.67, 8.0]
        stream = Itemstream(mapping_keys=[keys.rhythm, keys.index], mapping_lists=[rhythms, indexes])
        self.assertTrue(stream.values == [
            {keys.rhythm: "h", keys.index: .769},
            {keys.rhythm: "h", keys.index: 1.95},
            {keys.rhythm: "w", keys.index: 3.175},
            {keys.rhythm: "h", keys.index: 5.54},
            {keys.rhythm: "h", keys.index: 6.67},
            {keys.rhythm: "w", keys.index: 8.0},
            {keys.rhythm: "q", keys.index: .769}
        ])

        rhythms = 'h h w h h w q'.split()
        indexes = [.769, 1.95, 3.175, 5.54, 6.67, 8.0]
        amps = [1, 0]
        stream = Itemstream(mapping_keys=[keys.rhythm, keys.index, keys.amplitude],
                            mapping_lists=[rhythms, indexes, amps])
        self.assertTrue(stream.values == [
            {keys.rhythm: "h", keys.index: .769, keys.amplitude: 1},
            {keys.rhythm: "h", keys.index: 1.95, keys.amplitude: 0},
            {keys.rhythm: "w", keys.index: 3.175, keys.amplitude: 1},
            {keys.rhythm: "h", keys.index: 5.54, keys.amplitude: 0},
            {keys.rhythm: "h", keys.index: 6.67, keys.amplitude: 1},
            {keys.rhythm: "w", keys.index: 8.0, keys.amplitude: 0},
            {keys.rhythm: "q", keys.index: .769, keys.amplitude: 1}
        ])

    def test_basiccase(self):
        pitches = Itemstream(['c4', 'c', 'c', 'd', 'c5', 'c', 'c', 'd'], notetype=notetypes.pitch)
        g = NoteGenerator(
            streams=[
                (keys.instrument, 1),
                (keys.rhythm, Itemstream(['q'], 'sequence', tempo=[120, 60, 30], notetype=notetypes.rhythm)),
                (keys.duration, .1),
                (keys.amplitude, 1),
                (keys.frequency, pitches),
            ],
            note_limit=(16),
            gen_lines=[';sine', 'f 1 0 16384 10 1', ';saw', 'f 2 0 256 7 0 128 1 0 -1 128 0', ';pulse',
                       'f 3 0 256 7 1 128 1 0 -1 128 -1']
        )
        g.generate_notes()

        output = ""
        for x in range(len(g.gen_lines)):
            output += (g.gen_lines[x] + '\n')
        for x in range(len(g.notes)):
            output += g.notes[x]

        rhythms = Itemstream(['e'] * 12, 'sequence', tempo=[120, 60, 30], notetype=notetypes.rhythm)
        g.streams[keys.rhythm] = rhythms
        pitches = Itemstream(['fs6'], notetype=notetypes.pitch)
        g.streams[keys.frequency] = pitches
        g.note_limit = 32

        # reset time
        g.starttime = 0.0
        g.curtime = g.starttime
        g.instr = 3
        g.generate_notes()

        for x in range(len(g.notes)):
            output += g.notes[x]

        score = g.generate_score_string()
        # score should generate 54 lines + 1
        self.assertTrue(len(score.split('\n')) == 39)
        self.assertTrue(len(output.split('\n')) == 55)

    def test_tempo(self):
        g = NoteGenerator(
            streams=[
                (keys.instrument, 3),
                (keys.rhythm, Itemstream(['e'] * 60, 'sequence',
                                         tempo=np.linspace(120, 480, 32).tolist() + np.linspace(480, 120, 32).tolist(),
                                         notetype=notetypes.rhythm)),
                (keys.duration, .1),
                (keys.amplitude, 3),
                (keys.frequency, Itemstream(['c4', 'd', 'e', 'f', 'g'], notetype=notetypes.pitch)),
                (keys.pan, 0),
                (keys.distance, 10),
                (keys.percent, .1)
            ],
            note_limit=(240),
            gen_lines=[';sine', 'f 1 0 16384 10 1', ';saw', 'f 2 0 256 7 0 128 1 0 -1 128 0', ';pulse',
                       'f 3 0 256 7 1 128 1 0 -1 128 -1']
        )
        g.generate_notes()

        g.streams[keys.rhythm].tempo = np.linspace(480, 30, 32).tolist() + np.linspace(30, 480, 32).tolist()
        g.streams[keys.pan] = Itemstream([90])
        g.generate_notes()

        output = ""
        for x in range(len(g.gen_lines)):
            output += g.gen_lines[x]
        for x in range(len(g.notes)):
            output += g.notes[x]
        g.end_lines = ['i99 0 ' + str(g.score_dur)]

        score = g.generate_score_string()
        self.assertTrue(len(score.split('\n')) == 248)


    # ------------------------------------------------------------------ #
    # Tuple streams: mapping_keys/mapping_lists get_next_value  (#35)
    # ------------------------------------------------------------------ #

    def test_mapping_stream_get_next_value_returns_correct_dict(self):
        # Verifies #35: get_next_value() on a mapping stream returns a dict
        # whose keys match mapping_keys and values come from the corresponding list.
        rhythms = ['h', 'q', 'e']
        indexes = [1.0, 2.0, 3.0]
        stream = Itemstream(
            mapping_keys=[keys.rhythm, keys.index],
            mapping_lists=[rhythms, indexes]
        )
        first = stream.get_next_value()
        self.assertEqual(first[keys.rhythm], 'h')
        self.assertAlmostEqual(first[keys.index], 1.0)

    def test_mapping_stream_values_advance_in_sync(self):
        # Verifies #35: each call advances both lists together —
        # the nth call always returns the nth pair, never mixing pairs.
        rhythms = ['h', 'q', 'e']
        indexes = [1.0, 2.0, 3.0]
        stream = Itemstream(
            mapping_keys=[keys.rhythm, keys.index],
            mapping_lists=[rhythms, indexes]
        )
        results = [stream.get_next_value() for _ in range(3)]
        self.assertEqual(results[0][keys.rhythm], 'h')
        self.assertAlmostEqual(results[0][keys.index], 1.0)
        self.assertEqual(results[1][keys.rhythm], 'q')
        self.assertAlmostEqual(results[1][keys.index], 2.0)
        self.assertEqual(results[2][keys.rhythm], 'e')
        self.assertAlmostEqual(results[2][keys.index], 3.0)

    def test_mapping_stream_wraps_in_sequence_mode(self):
        # Verifies #35: after the last pair, the stream wraps back to the first.
        rhythms = ['h', 'q']
        indexes = [1.0, 2.0]
        stream = Itemstream(
            mapping_keys=[keys.rhythm, keys.index],
            mapping_lists=[rhythms, indexes],
            streammode=streammodes.sequence
        )
        # Exhaust + one more
        stream.get_next_value()
        stream.get_next_value()
        wrapped = stream.get_next_value()
        self.assertEqual(wrapped[keys.rhythm], 'h')
        self.assertAlmostEqual(wrapped[keys.index], 1.0)

    def test_mapping_stream_shorter_list_wraps_independently(self):
        # Verifies #35: when lists have different lengths, the shorter one
        # wraps to fill the longer one's length (constructor pads with wrap).
        rhythms = ['h', 'q', 'e', 'w']   # length 4
        indexes = [1.0, 2.0]              # length 2 — wraps: 1.0, 2.0, 1.0, 2.0
        stream = Itemstream(
            mapping_keys=[keys.rhythm, keys.index],
            mapping_lists=[rhythms, indexes]
        )
        results = [stream.get_next_value() for _ in range(4)]
        self.assertEqual([r[keys.rhythm] for r in results], ['h', 'q', 'e', 'w'])
        self.assertEqual([r[keys.index] for r in results], [1.0, 2.0, 1.0, 2.0])

    def test_mapping_stream_in_post_process_sets_pfields(self):
        # Verifies #29, #35: the dominant real-world pattern — a tuple stream
        # in context, read by a post_process to set note.rhythm and a custom
        # pfield. Proves mapping streams and stateful post_processes work
        # together end-to-end.
        rhythms = ['h', 'q', 'e']
        indexes = [0.5, 1.5, 2.5]
        tempo = 120

        def parse_tuple(note, context):
            item = context['tuplestream'].get_next_value()
            note.rhythm = utils.rhythm_to_duration(item[keys.rhythm], tempo)
            note.pfields[keys.index] = item[keys.index]

        gen = NoteGenerator(
            streams=OrderedDict([
                (keys.instrument, Itemstream([1])),
                (keys.duration, Itemstream([0.5])),
            ]),
            pfields=[keys.instrument, keys.start_time, keys.duration, keys.index],
            note_limit=3,
            post_processes=[parse_tuple],
            init_context={
                'tuplestream': Itemstream(
                    mapping_keys=[keys.rhythm, keys.index],
                    mapping_lists=[rhythms, indexes],
                    tempo=tempo
                )
            }
        )
        gen.generate_notes()

        # Each note should have the index from the corresponding tuple
        index_values = [float(note.split()[3]) for note in gen.notes]
        self.assertAlmostEqual(index_values[0], 0.5)
        self.assertAlmostEqual(index_values[1], 1.5)
        self.assertAlmostEqual(index_values[2], 2.5)

    # ------------------------------------------------------------------ #
    # streammode=random  (#31)
    # ------------------------------------------------------------------ #

    def test_random_streammode_values_come_from_defined_set(self):
        # Verifies #31: random mode only draws from the defined value set.
        allowed = {'a', 'b', 'c', 'd'}
        stream = Itemstream(list(allowed), streammode=streammodes.random)
        for _ in range(40):
            self.assertIn(stream.get_next_value(), allowed)

    def test_random_streammode_allows_value_repetition(self):
        # Verifies #31: unlike heap, random mode allows consecutive repeats.
        # With a 2-item list and 20 draws, repetition is statistically certain.
        stream = Itemstream(['x', 'y'], streammode=streammodes.random, seed=42)
        draws = [stream.get_next_value() for _ in range(20)]
        # If every adjacent pair were different, the list would perfectly alternate.
        # With random mode, at least one repeat must appear.
        has_repeat = any(draws[i] == draws[i + 1] for i in range(len(draws) - 1))
        self.assertTrue(has_repeat, "random mode should allow consecutive repeats")

    # ------------------------------------------------------------------ #
    # heap exhaustion and refill  (#31)
    # ------------------------------------------------------------------ #

    def test_heap_streammode_no_repeat_within_one_cycle(self):
        # Verifies #31: heap mode exhausts all values before repeating any.
        # Over exactly N draws from an N-item stream, each value appears exactly once.
        values = ['a', 'b', 'c', 'd', 'e']
        stream = Itemstream(values, streammode=streammodes.heap, seed=42)
        draws = [stream.get_next_value() for _ in range(len(values))]
        self.assertEqual(sorted(draws), sorted(values))

    def test_heap_streammode_refills_after_exhaustion(self):
        # Verifies #31: after all N values are drawn, the heap refills.
        # Both cycles contain all N values in (potentially different) random order.
        values = ['a', 'b', 'c']
        stream = Itemstream(values, streammode=streammodes.heap, seed=42)
        first_cycle = [stream.get_next_value() for _ in range(len(values))]
        second_cycle = [stream.get_next_value() for _ in range(len(values))]
        self.assertEqual(sorted(first_cycle), sorted(values))
        self.assertEqual(sorted(second_cycle), sorted(values))

    # ------------------------------------------------------------------ #
    # seed constructor param  (#31)
    # ------------------------------------------------------------------ #

    def test_seed_param_produces_same_heap_sequence(self):
        # Verifies #31: same seed → identical heap sequence (reproducibility).
        values = ['a', 'b', 'c', 'd', 'e', 'f']
        s1 = Itemstream(values, streammode=streammodes.heap, seed=42)
        s2 = Itemstream(values, streammode=streammodes.heap, seed=42)
        draws_1 = [s1.get_next_value() for _ in range(len(values) * 3)]
        draws_2 = [s2.get_next_value() for _ in range(len(values) * 3)]
        self.assertEqual(draws_1, draws_2)

    def test_seed_param_produces_same_random_sequence(self):
        # Verifies #31: same seed → identical random sequence (reproducibility).
        values = ['a', 'b', 'c', 'd']
        s1 = Itemstream(values, streammode=streammodes.random, seed=99)
        s2 = Itemstream(values, streammode=streammodes.random, seed=99)
        draws_1 = [s1.get_next_value() for _ in range(20)]
        draws_2 = [s2.get_next_value() for _ in range(20)]
        self.assertEqual(draws_1, draws_2)

    def test_different_seeds_produce_different_sequences(self):
        # Verifies #31: different seeds produce different orderings.
        values = ['a', 'b', 'c', 'd', 'e', 'f']
        s1 = Itemstream(values, streammode=streammodes.heap, seed=1)
        s2 = Itemstream(values, streammode=streammodes.heap, seed=9999)
        draws_1 = [s1.get_next_value() for _ in range(len(values) * 3)]
        draws_2 = [s2.get_next_value() for _ in range(len(values) * 3)]
        self.assertNotEqual(draws_1, draws_2)


class TestItemstreamRange(unittest.TestCase):
    """Optional (min, max, step) editing range on Itemstream (#51)."""

    def test_range_is_unset_by_default(self):
        self.assertIsNone(Itemstream([1]).range)

    def test_range_set_in_constructor(self):
        self.assertEqual(Itemstream([1], range=(0, 1, .1)).range, (0, 1, .1))

    def test_range_set_as_attribute(self):
        s = Itemstream([45])
        s.range = (0, 90, 1)
        self.assertEqual(s.range, (0, 90, 1))

    def test_range_leaves_notetype_and_values_alone(self):
        s = Itemstream([.25, .5], range=(0, 1, .1))
        self.assertEqual(s.notetype, notetypes.number)
        self.assertEqual([s.get_next_value(), s.get_next_value(), s.get_next_value()], [.25, .5, .25])

    def test_mapping_streams_still_build_with_range_param(self):
        # The constructor's mapping-list code loops with the builtin range().
        s = Itemstream(mapping_keys=['a', 'b'], mapping_lists=[[1, 2], [3]], range=(0, 10, 1))
        self.assertEqual(s.values, [{'a': 1, 'b': 3}, {'a': 2, 'b': 3}])


class ShrinksAfterLengthCheck(list):
    """Stands in for the console thread popping between the note thread's length check
    and its read: once armed, the next len() returns the old length, then pops."""
    armed = False

    def __len__(self):
        n = super().__len__()
        if self.armed:
            self.armed = False
            self.pop()
        return n


class TestItemstreamShrink(unittest.TestCase):
    """#52: a live edit can shrink a stream's values under its current position."""

    def test_shrink_between_length_check_and_read_doesnt_raise(self):
        s = Itemstream(ShrinksAfterLengthCheck([1, 2, 3, 4]))
        self.assertEqual([s.get_next_value() for _ in range(3)], [1, 2, 3])
        s.values.armed = True
        self.assertEqual([s.get_next_value() for _ in range(4)], [1, 2, 3, 1])

    def test_chord_shrink_between_length_check_and_read_doesnt_raise(self):
        s = Itemstream([0, ShrinksAfterLengthCheck([1, 2, 3])])
        self.assertEqual([s.get_next_value() for _ in range(3)], [0, 1, 2])
        s.values[1].armed = True  # 3 disappears just after the chord's length is checked
        self.assertEqual([s.get_next_value() for _ in range(3)], [0, 1, 2])

    def test_current_item_survives_shrink_between_length_check_and_read(self):
        s = Itemstream(ShrinksAfterLengthCheck(['a', 'b', 'c']))
        s.get_next_value()
        s.get_next_value()
        s.values.armed = True
        self.assertEqual(s.current_item(), 'a')

    def test_sequence_wraps_to_start_when_list_shrinks_under_position(self):
        s = Itemstream([1, 2, 3, 4])
        self.assertEqual([s.get_next_value() for _ in range(3)], [1, 2, 3])
        # position is now on 4; remove it in place
        s.values.pop()
        self.assertEqual([s.get_next_value() for _ in range(4)], [1, 2, 3, 1])

    def test_random_draws_stay_within_shrunk_list(self):
        # Across seeds, the random position usually lands past the new end.
        for seed in range(20):
            s = Itemstream(list(range(10)), streammode=streammodes.random, seed=seed)
            s.get_next_value()
            s.values = ['x', 'y']
            draws = {s.get_next_value() for _ in range(50)}
            self.assertTrue(draws <= {'x', 'y'}, f'seed {seed}: {draws}')

    def assertHeapPasses(self, draws, items):
        """draws = the rest of an interrupted pass (distinct items), then whole passes,
        each visiting every item once."""
        n = len(items)
        for offset in range(n + 1):
            head, rest = draws[:offset], draws[offset:]
            if len(set(head)) != len(head):
                continue
            chunks = [rest[i:i + n] for i in range(0, len(rest), n)]
            if all(sorted(c) == sorted(items) for c in chunks if len(c) == n) \
                    and all(len(set(c)) == len(c) for c in chunks):
                return
        self.fail(f'not heap passes over {items}: {draws}')

    def test_heap_visits_each_remaining_item_once_per_pass_after_shrink(self):
        for seed in range(20):
            s = Itemstream(['a', 'b', 'c', 'd', 'e', 'f'], streammode=streammodes.heap, seed=seed)
            for _ in range(4):
                s.get_next_value()
            del s.values[3:]
            draws = [s.get_next_value() for _ in range(15)]
            self.assertTrue(set(draws) <= {'a', 'b', 'c'}, f'seed {seed}: {draws}')
            self.assertHeapPasses(draws, ['a', 'b', 'c'])

    def test_polling_current_item_after_shrink_doesnt_shift_seeded_draws(self):
        for mode in (streammodes.heap, streammodes.random):
            for seed in range(10):
                polled = Itemstream(list('abcdef'), streammode=mode, seed=seed)
                plain = Itemstream(list('abcdef'), streammode=mode, seed=seed)
                for s in (polled, plain):
                    for _ in range(4):
                        s.get_next_value()
                    del s.values[3:]
                peeks = [polled.current_item() for _ in range(5)]
                self.assertEqual(len(set(peeks)), 1)  # a peek doesn't move on
                self.assertEqual([polled.get_next_value() for _ in range(12)],
                                 [plain.get_next_value() for _ in range(12)], f'{mode} seed {seed}')

    def test_chord_shrunk_under_its_chord_position_finishes_and_moves_on(self):
        s = Itemstream([[1, 2, 3], 4])
        self.assertEqual([s.get_next_value(), s.get_next_value()], [1, 2])
        s.values[0].pop()  # chord is now [1, 2]; both already played
        self.assertEqual([s.get_next_value() for _ in range(4)], [4, 1, 2, 4])

    def test_list_shrunk_mid_chord_restarts_at_wrapped_chord(self):
        s = Itemstream([5, [1, 2, 3]])
        self.assertEqual([s.get_next_value() for _ in range(3)], [5, 1, 2])
        s.values[:] = [[7, 8]]  # position 1 is gone; 3 was mid-chord
        self.assertEqual([s.get_next_value() for _ in range(4)], [7, 8, 7, 8])


if __name__ == '__main__':
    unittest.main()
