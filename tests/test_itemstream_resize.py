import unittest

from thuja.itemstream import Itemstream, streammodes


class TestStreamEdits(unittest.TestCase):
    def test_sequence_wraps_to_start_after_shrinking(self):
        stream = Itemstream([1, 2, 3, 4])
        self.assertEqual([stream.get_next_value() for _ in range(3)], [1, 2, 3])
        del stream.values[2:]
        self.assertEqual([stream.get_next_value() for _ in range(3)], [1, 2, 1])

    def test_random_reselects_from_shorter_list(self):
        stream = Itemstream([1, 2, 3, 4], streammodes.random, seed=6)
        stream.get_next_value()
        self.assertEqual(stream.index, 3)
        del stream.values[2:]
        for _ in range(20):
            self.assertIn(stream.get_next_value(), [1, 2])

    def test_heap_preserves_used_indices_and_refills(self):
        stream = Itemstream([1, 2, 3, 4], streammodes.heap, seed=6)
        self.assertEqual(stream.get_next_value(), 1)
        self.assertEqual(stream.index, 3)
        stream.values.pop()
        self.assertCountEqual([stream.get_next_value() for _ in range(2)], [2, 3])
        self.assertCountEqual([stream.get_next_value() for _ in range(3)], [1, 2, 3])

    def test_heap_prunes_history_even_when_next_index_survives(self):
        stream = Itemstream([1, 2, 3, 4], streammodes.heap, seed=0)
        self.assertEqual(stream.get_next_value(), 4)
        stream.values.pop()
        first = stream.get_next_value()
        self.assertNotIn(3, stream.heapdict)
        self.assertCountEqual([first, stream.get_next_value(), stream.get_next_value()], [1, 2, 3])

    def test_removed_chord_does_not_leak_its_position(self):
        stream = Itemstream([[1, 2], [3, 4]])
        self.assertEqual([stream.get_next_value() for _ in range(3)], [1, 2, 3])
        stream.values.pop()
        self.assertEqual([stream.get_next_value() for _ in range(2)], [1, 2])
        self.assertFalse(stream.is_chording)

    def test_shortened_chord_restarts_and_empty_chord_advances(self):
        stream = Itemstream([[1, 2, 3], 4])
        self.assertEqual(stream.get_next_value(), 1)
        del stream.values[0][1:]
        self.assertEqual(stream.get_next_value(), 1)
        self.assertEqual(stream.get_next_value(), 4)
        stream.values[0].clear()
        self.assertIsNone(stream.get_next_value())
        self.assertEqual(stream.get_next_value(), 4)

    def test_empty_heap_resumes_when_values_return(self):
        stream = Itemstream([1, 2], streammodes.heap, seed=6)
        stream.get_next_value()
        stream.values.clear()
        self.assertIsNone(stream.get_next_value())
        stream.values.extend([3, 4, 5])
        self.assertCountEqual([stream.get_next_value() for _ in range(3)], [3, 4, 5])
