from thuja import utils
import builtins
import random
import time
from collections import namedtuple

class Notetypes:
    """Values for initialization of notetype attribute of Itemstreams

    Attributes:
        rhythm: stream uses rhythm-string notation and stream tempo to generate numeric rhythm values.
        pitch: stream uses pitch-class notation (ie: c4, cs, cf) to generate numeric frequency values.
        number: stream uses numbers to generate numeric rhythm values.
    """

    def __init__(self):
        self.rhythm = 'rhythm'
        self.pitch = 'pitch'
        self.number = 'number'
        self.path = 'path'


class Streammodes:
    """Values for initialization of streammode attribute of Itemstreams

    Attributes:
        sequence: stream will generate values in sequence.
        random: for each call to get_next_value(), stream will return a random item from values.
        heap: for each call to get_next_value(), stream will return a random item from values. No value is
            repeated until all others have been returned.
    """

    def __init__(self):
        self.sequence = 'sequence'
        self.heap = 'heap'
        self.random = 'random'


streammodes = Streammodes()
notetypes = Notetypes()

# Where a drawn value came from: item_index is its position in the stream's values, and
#   chord_position its position within that item if the item is a chord, else None. element is
#   what was there when it was drawn, as written in values (the one note, for a chord): values
#   can be edited after the draw, so compare the two before trusting the position.
Draw = namedtuple('Draw', ['item_index', 'chord_position', 'element'])


class Itemstream:
    """A container for streams of musical data.

    Attributes:
        values: (:obj:`list` of :obj:`str`):
        streammode (str): See Streammode doc. Default is streammodes.sequence
        notetype (str): See Notetype doc. Default is notetypes.number
        tempo=120 (int): tempo value used in streams generating rhythms
        tag (str, optional): optional tag for identifying the stream
        mapping_keys (:obj:`dict` of :obj:`str`):
        mapping_lists=None
        range (tuple, optional): (min, max, step), the sensible editing range for a number
            stream, for live tools. Metadata only: it doesn't change values or the notetype.
            Default None (unset).
        last_draw (Draw): where the last value from get_next_value() came from. None until
            the first draw.
    """

    def __init__(self, values=None,
                 streammode=streammodes.sequence,
                 notetype=notetypes.number,
                 tempo=120,
                 tag='',
                 mapping_keys=None,
                 mapping_lists=None,
                 seed=int(time.time()),
                 range=None):

        """Constructor"""
        # 2025.03.23: todo resolve this with calls to ItemStream ctor.

        # if string, assume it's space-delimited items when creating item-streams
        if isinstance(values, str) and values.strip():
            self.values = values.split()
        elif values and isinstance(values, list):
            self.values = values
        else:
            # assume this is an atomic item - single item stream.
            self.values = [values]

        self.index = 0
        self.streammode = streammode
        self.notetype = notetype
        self.heapdict = set()

        # used for rhythm streams
        self.tempo = tempo
        # used for pitches etc
        self.is_chording = False
        self.chording_index = 0
        self.current_octave = 0
        self.note_count = 0
        self.tag = tag
        self.range = range

        self.current_value = None
        self.last_draw = None
        # save seed to repeat random operations
        self.seed = seed
        self.rand = random.Random()
        self.rand.seed(self.seed)


        # 2025.11.06: Itemstreams composed of mapping lists are used by post processes to set multiple pfields
        #   at once.  For example, a post process might set both the frequency, rhythm and amplitude of a note
        #   at once, and the mapping lists correlate those three p-fields into a compound value.
        #   This case isn't supported in the generate_notes algorithm, but can be called by post processes to
        #   iterate through the values of the mapped lists.  See tests/test_itemstream.py->test_mappings
        #   for the best example.
        if mapping_keys is not None and mapping_lists is not None:
            self.values = []
            map_length = 0
            map_index = 0
            # find the longest list provided in mapping lists
            # builtins.range: the `range` parameter shadows the builtin here.
            for x in builtins.range(len(mapping_lists)):
                if len(mapping_lists[x]) > map_length:
                    map_length = len(mapping_lists[x])
                    map_index = x

            # create a list of dictionaries, each with the same keys as mapping_keys, and the same length as the
            #   longest list provided in mapping lists.
            for i in builtins.range(map_length):
                item = {}
                for keydx in builtins.range(len(mapping_keys)):
                    key = mapping_keys[keydx]
                    item[key] = mapping_lists[keydx][i % len(mapping_lists[keydx])]
                self.values.append(item)

        # For random-order modes, start at a random index so the first draw is not
        # always values[0]. For heap mode, mark that index as used so it won't be
        # drawn again until the heap refills.
        if self.values and self.streammode in (streammodes.heap, streammodes.random):
            self.index = self.rand.randrange(0, len(self.values))
            if self.streammode == streammodes.heap:
                self.heapdict.add(self.index)

    # Random seeds can be set after copying a generator, so that random processes (streammodes == heap or random,
    #   for example) produce fresh values. Likewise, reusing a seed on a generator ensures repeatable results
    #   from the generator's random- or heap-mode streams.
    def set_seed(self, seed):
        self.rand = random.Random()
        if seed is None:
            self.seed = self.rand.random()
        else:
            self.seed = seed
        self.rand.seed(self.seed)

    def fit_position(self):
        """Bring the position back inside values if a live edit shrank the list (#52).

        Returns True if this ended a chord in progress (the chord shrank under its chord
        position, or the list shrank out from under it). A generator uses that to advance
        time, as it would have after the chord's last note.
        """
        n = len(self.values)
        if self.streammode == streammodes.heap and any(i >= n for i in self.heapdict):
            # drop history for items that no longer exist, so the heap can still refill
            self.heapdict = {i for i in self.heapdict if i < n}
        try:
            # a try, not an index < n check: the list can shrink again after len() above
            item = self.values[self.index]
        except IndexError:
            pass
        else:
            if self.is_chording and (not isinstance(item, list) or self.chording_index >= len(item)):
                self.is_chording = False
                self.chording_index = 0
                if isinstance(item, list):
                    # the chord shrank under its chord position: every note left was played
                    self._advance_position()
                return True
            return False
        # the position fell off the end: any chord in progress is gone. Re-pick it the way
        #   the mode would (sequence wraps to 0, random/heap draw within the new list).
        was_chording = self.is_chording
        self.is_chording = False
        self.chording_index = 0
        self._advance_position()
        return was_chording

    def current_item(self):
        """The raw item at the current position, without drawing it. Safe after a live edit shrank values.

        Not a pure read: if the position has fallen off the end, this re-picks it first (for
        random and heap streams that uses a random draw and, for heap, a history entry). The
        next get_next_value() would make that same re-pick, and once made it isn't repeated,
        so polling doesn't shift a seeded sequence: it only moves the re-pick earlier.
        """
        return self._read_current()[0]

    def _advance_position(self):
        """Move the position to the next item according to the streammode."""
        # Read the length once. If the list shrank partway through, a heap whose history
        #   covers the new length could never pick an unused index and would spin forever.
        #   A position that lands past the end is fitted on the next read.
        n = len(self.values)
        if self.streammode == streammodes.sequence:
            if self.index < n - 1:
                self.index = self.index + 1
            else:
                self.index = 0
        elif self.streammode == streammodes.heap:
            added = False
            if len(self.heapdict) >= n:
                self.heapdict.clear()
            while not added:
                self.index = self.rand.randrange(0, n)
                if not (self.index in self.heapdict):
                    added = True
                    self.heapdict.add(self.index)
        elif self.streammode == streammodes.random:
            self.index = self.rand.randrange(0, n)

    def _read_current(self):
        """Fit the position, then read the item at it, and the chord note if it's a chord, once each.

        The console thread can shrink values (or a chord) between any two reads the note
        thread makes, so callers use these copies and never index values again (#52). If a
        read misses because the list shrank after the fit, fit again and retry; after a few
        misses in a row, let the IndexError through.

        Returns (item, element, draw): element is the chord note to play if item is a list,
        else item, and draw is the Draw saying where element was read from.
        """
        attempts = 4
        for attempt in builtins.range(attempts):
            self.fit_position()
            try:
                index = self.index
                item = self.values[index]
                if isinstance(item, list):
                    position = self.chording_index if self.is_chording else 0
                    element = item[position]
                    return item, element, Draw(index, position, element)
                return item, item, Draw(index, None, item)
            except IndexError:
                if attempt == attempts - 1:
                    raise

    def get_next_value(self):
        ret = None
        item, element, draw = self._read_current()

        # this first case is for chording. If the current item is a list (i.e. [e3, g, b] for a minor triad),
        #   this stream click forward through the list, setting is_chording to true in the process.
        #   the generator calling get_next_value will keep the other pfields constant (including rhythm)
        #   until is_chording is false.  For example, the start time of each of the chorded notes stays the same
        #   until is_chording is false.
        if isinstance(item, list):
            if not self.is_chording:
                # initial case - we flip to true and set the chording index to 0
                self.is_chording = True
                self.chording_index = 0

            # you can make chords of any type, not just pitch.
            if self.notetype == notetypes.number:
                ret = element
            elif self.notetype == notetypes.pitch:
                result = utils.pc_to_freq(element, self.current_octave)
                ret = result["value"]
                self.current_octave = result["octave"]
            elif self.notetype == notetypes.path:
                ret = '"' + element + '"'
                pass
            elif self.notetype == notetypes.rhythm:
                if isinstance(self.tempo, list):
                    ret = utils.rhythm_to_duration(element,
                                                   self.tempo[self.note_count % len(self.tempo)])
                else:
                    ret = utils.rhythm_to_duration(element, self.tempo)

            # job done, increment the chording_index - the index in the list
            self.chording_index = self.chording_index + 1

            # >= not ==: the chord may have shrunk since it was read
            if self.chording_index >= len(item):
                # the terminal case
                self.is_chording = False
                self.chording_index = 0

                # done with the list, we'll increment the index according to the streammode.
                self._advance_position()

        elif isinstance(item, Itemstream):
            # nested stream case
            # todo - work through nested itemstream until 'complete' then move ahead to next item.
            # 2025.03.23 until I implement this, this stream will be return None in this case.
            self.is_chording = False
            pass
        else:
            # proactively setting this to False.  I don't think this actually needs to happen, but at one point it
            #   probably addressed a hole in this algorithm.
            self.is_chording = False

            # default case - just give me the next value in the stream.
            #   todo refactor - this is the same as one of the conditions above.
            if self.notetype == notetypes.number:
                ret = item
            elif self.notetype == notetypes.path:
                # ret = '"' + result["value"] + '"'
                ret = '"' + item + '"'
            elif self.notetype == notetypes.pitch:
                result = utils.pc_to_freq(item, self.current_octave)
                ret = result["value"]
                self.current_octave = result["octave"]
            elif self.notetype == notetypes.rhythm:
                if isinstance(self.tempo, list):
                    ret = utils.rhythm_to_duration(item,
                                                   self.tempo[self.note_count % len(self.tempo)])
                elif callable(self.tempo):
                    ret = utils.rhythm_to_duration(item,
                                                   self.tempo())
                else:
                    ret = utils.rhythm_to_duration(item, self.tempo)

            self._advance_position()

        self.note_count += 1
        self.current_value = ret
        self.last_draw = draw
        return ret
