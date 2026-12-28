# Test Coverage Gaps - Thuja

This document tracks outstanding test coverage gaps. Items are removed as tests are written.

**NOTE:** Priorities reflect real-world usage frequency across ~62 files in `../csound-pieces/thuja-ep/`.

Last updated: 2026-12-28 (whitespace-delimited Itemstream strings, #57; plain stream values become Itemstreams, #64; earlier: muted flag on generators, #55; draw reports at send time, #54; edit queue on NoteGeneratorThread, #53; Itemstream survives a shrinking list, #52; earlier: generator name and Itemstream range, #51)

---

## Already Covered

The following were gaps at the start of the `thuja-language` session and are now tested:

**PR #28 (initial coverage push):**
- `time_limit` — stops generation, zero means no limit, all notes within boundary
- `deepcopy()` — streams independent, children cleared, original unaffected, context independent
- `deepcopy_tree()` — children included
- Chording — simultaneous notes at same start_time, time advances once per chord
- Child generator inheritance — inherits time_limit, note_limit, start_time offset, notes sorted

**PR #37 (#29, #30):**
- `post_process(note, context)` 2-param signature — funcsigs detects params, context injected
- Context dict persists and mutates correctly across all notes in a `generate_notes()` call
- Chained post_processes run in order
- `init_context` pre-populates context before generation
- `score_dur` — equals last note start + duration; extends to cover child generators; max across all children

**PR #38 (#31) — includes bug fix:**
- Bug fixed: heap and random Itemstreams always returned `values[0]` as first draw
- `streammode=random` — values come from defined set; allows consecutive repeats
- Heap — no repeat within one cycle; refills correctly after exhaustion
- Itemstream `seed` constructor param — same seed → same sequence; different seeds → different sequences
- `set_streams_to_seed()` — two generators with same seed produce identical output; context streams also reseeded

**PR #39 (#32):**
- Lambda on pan, amplitude, percent — return value appears at correct score position
- Lambda receives note object with rhythm set (can compute tempo-aware values)
- Lambda called fresh per note (distinct values across notes)

**PR #41 (#33):**
- `'r'` in pitch stream → frequency 0
- `'r'` does not zero amplitude (documented as bug #40)
- Octave persistence — bare note name inherits previous octave; resets on new octave
- Octave state is per-stream
- Chord and rest coexist in same pitch stream

**PR #42 (#34):**
- `with_instr(n)` — instrument embedded as `i<n>` in score line
- `with_index(n)` — value appears at correct column when key appended to pfields
- `notetypes.path` — value returned as `"<path>"` (quoted string, no conversion)
- Custom pfield via `set_stream()` + `pfields.append()` appears in score
- Custom stream key NOT in pfields produces no extra column
- `pfields += [...]` pattern — multiple custom columns

**PR #43 (#35):**
- Tuple stream `get_next_value()` returns dict with correct keys
- Values from both mapping lists advance in sync
- Wraps after exhaustion (sequence mode)
- Shorter list wraps independently to fill longer list's length
- End-to-end: tuplestream in context, post_process reads it, correct values in score

**PR #44 (#36):**
- `generator_dur` limits child to relative duration from its own start_time
- `generator_dur > 0` makes start_time absolute (not offset by parent)
- Explicit contrast: `time_limit` (absolute) vs `generator_dur` (relative)

**Other (already covered from before):**
- `set_stream()` — Itemstream, string, list, callable coercion
- `with_streams()` — OrderedDict, plain dict, returns self
- Mutable default args (#13)
- `get_tempo()` / `Line.tempo()` setter (#14)
- `g()` and `randomize()` on NoteGenerator
- `Line.pitches()` string/list/Itemstream (#12)
- `setup_index_params()` utility (#18)
- Tuple streams — dict-of-dicts form
- `gen_lines` and `end_lines`
- Tempo as list
- Heap streammode — basic usage
- Lambda on duration
- Multiple `generate_notes()` calls

**feature/link-follower (streaming generation):**
- `generate_next_note()` — equivalence with batch `generate_notes()`; exhaustion returns None; `cur_time` advances; `time_limit` respected; `score_dur` matches batch
- `reset_cursor()` — rewinds `cur_time` and `note_count`; preserves stream state by default; `reset_streams=True` resets indices and octave state
- `NoteGeneratorThread._fill_buffer()` — generates notes up to target time; stops at target
- `NoteGeneratorThread._flush_stale_buffer()` — removes notes with start_time > score_time
- `NoteGeneratorThread._fast_forward_to()` — advances cur_time without filling buffer
- Tempo change via `_poll_link()` — flushes buffer; updates rhythm stream tempo; new notes use new BPM
- `gen()` immediate in streaming mode — resets cursor, fast-forwards to score_time
- `gen(quantize=N)` in streaming mode — sets `_pending_swap` with `notes=None` and correct `target_beat`
- `_check_pending_swap()` in streaming mode — fires and clears at `target_beat`

---

**feature/link-follower (LinkFollower + NoteGeneratorThread integration):**
- `LinkFollower.connect()` — parses BPM and beat from carabiner initial status
- `LinkFollower.establish_sync()` — stores (csound_time, link_beat, bpm) sync point
- `LinkFollower.current_beat()` — correct math; survives tempo change + re-sync
- `LinkFollower.csound_time_for_beat()` — inverse of current_beat; round-trip verified
- `LinkFollower.next_boundary()` — strictly-next quantum boundary; beat/bar/exactly-on cases
- `LinkFollower.poll()` — returns None when no change; returns new BPM on change
- `NoteGeneratorThread._update_tempos()` — sets tempo on all rhythm-notetype streams
- `NoteGeneratorThread._poll_link()` — calls _update_tempos when poll returns new BPM
- `NoteGeneratorThread.gen(quantize=...)` — sets _pending_swap with correct target_beat
- `NoteGeneratorThread._check_pending_swap()` — fires swap at target_beat; doesn't fire early
- `target_beat` survives tempo change (stored as Link beat number, not Csound time)

**feature/link-follower (sync accuracy — 2026-04-11):**
- `LinkFollower.establish_sync_via_probe()` — anchors from fresh status; drains stale pre-send; prefers latest post-recv; returns RTT; uses csound_time_fn
- `LinkFollower.probe_sync()` — returns 6-tuple; delta = model - probe; drain counts correct; sends status request; RTT non-negative
- `LinkFollower.latency_offset_secs` — identity at offset=0; current_beat shifted forward; csound_time_for_beat shifted earlier; round-trip with offset; live-mutable; constructor default 0; constructor accepts offset

**feature/streaming-children (2026-04-11):**
- Streaming parent + child: interleaved notes; notes in start-time order; child offset start_time honored; parent time_limit inherited; generator_dur respected; streaming matches batch output
- 3-level nesting: all instruments appear; start_time chains correctly across levels; limit inheritance cascades
- Cursor reset: gen() resets all cursors; future notes flushed; fill after reset produces notes

**feature/multi-generator-tempo-ratio (2026-04-11):**
- `tempo_ratio`: default 1.0; applied on tempo update; composes through hierarchy; identity at 1.0
- Multi-generator thread: accepts single or list; multiple generators interleaved; add_generator mid-run (immediate, quantize=beat, quantize=bar); remove_generator; selective gen() resets only target; tempo update applies to all with ratios

**quantize='bar' follows LinkFollower.quantum (2026-12-11):**
- `add_generator(quantize='bar')` passes `lf.quantum` (3/4 case); picks up a live `lf.quantum` change; integer quantize stays a beat count
- `gen(quantize='bar')` passes `lf.quantum` in streaming and batch mode

**NoteGeneratorThread.tick(score_time) (#50, 2026-12-14):**
- `tick` sends due notes with p2 relative to score time (overdue notes at 0, notes in the 100 ms window at their offset)
- Ticking at increasing score times sends every note once, at its scheduled time; `run()` sends exactly the same messages as the same tick sequence
- Batch mode: each pre-baked note goes out once, on the first tick past its start, at p2 = 0
- Core buffer-fill/dispatch tests (`TestBufferHelpers` fill tests, `TestStreamingChildBasic`, `TestStreamingChildNested`) now step the thread with `tick` via the `_tick_through` helper instead of calling `_fill_buffer` and reading `_buffer`

**Generator `name` and Itemstream `range` (#51, 2026-12-14):**
- `name`: None by default; set via `NoteGenerator(name=...)`, `Line(name=...)` or as an attribute; carried by `deepcopy()` and by `deepcopy_tree()` (parent and children)
- `range`: None by default; set via the Itemstream constructor or as an attribute; leaves notetype and values alone; mapping-list streams still build when `range` is passed
- `range` on a generator's streams doesn't change `generate_notes()` output; carried by `deepcopy()` and `deepcopy_tree()` (including children's streams)

**Itemstream survives a shrinking values list (#52, 2026-12-14):**
- Sequence: shrinking the list in place under the position wraps the next draw to the start
- Random: after reassigning `values` to a shorter list, draws stay within it
- Heap: after shrinking, the interrupted pass finishes with distinct items and each later pass visits every remaining item once (previously an infinite loop)
- Chords: a chord shrunk under its chord position counts as finished and the stream moves on; a list shrunk mid-chord restarts cleanly at the chord the position wraps to
- A `Line` voice keeps generating notes after a live edit drops the pitch it was about to play
- A chord keeps playing (remaining notes share a start time) after the rhythm stream shrinks under its position
- A chord cut short by a live edit still advances time: the next item starts after the chord, not inside it
- A shrink between the note thread's length check and its read (simulated with a list that pops itself after `len()`) doesn't raise, for plain items, chord notes and `current_item()`
- Polling `current_item()` after a shrink doesn't shift seeded random/heap draws

**Edit queue on NoteGeneratorThread (#53, 2026-12-14):**
- A function passed to `t.submit()` runs on the next `tick` before the buffer fills: every generated note reflects it
- Submitted functions run in submission order
- An edit submitted by an edit waits for the next `tick` (no spinning inside one tick)
- A submit from another thread runs on the next `tick`
- A submitted function that raises is reported on stderr; the thread keeps ticking and later edits still run
- `add_generator` (immediate and `quantize='bar'`) and `remove_generator` send the same notes submitted as called directly at the same score time; the added voice's `start_time` is exact
- An `add_generator` before the first tick, direct or submitted, keeps the constructor's voices playing (PR #63 review)
- A batch-mode `add_generator` leaves the existing generators' state and their children's `start_time` alone
- An `add_generator` from one thread while another is in its first fill plays every note once, with a constructor voice and with an empty thread (the `ko()` case)

**Draw reports at send time (#54, 2026-12-15):**
- Each sent note gives one report with its generator, scheduled start and the item index every Itemstream drew
- Reported pitch indices look up to the frequency Csound received, in sequence, random and heap modes
- Chord notes report the item index and chord position, and share one rhythm item
- A tuple stream reports under its own key; `keys.rhythm` has no entry when the tuple supplies the rhythm, and a stream whose p-field a later tuple stream overrides isn't reported
- A chord cut short by a live edit reports only the notes that played, and the next note its own rhythm item
- A listener can tell from the drawn `element` that an index went stale: after a list shrinks, after an insert, and after a chord note is replaced in place
- A listener added twice gets each report once; batch mode sends notes without reports
- Notes discarded by `gen()`, a Link tempo change or `remove_generator` are never reported
- A child's notes are reported with the child
- A removed listener gets no more reports (including when it removes itself mid-report); a raising listener is printed and stops neither dispatch nor the other listeners

**Muted generators (#55, 2026-12-15):**
- `muted`: False by default; carried by `deepcopy()` and by `deepcopy_tree()` (parent and children), and independent of the original afterwards
- A muted voice's notes aren't sent, but their draws are reported at the same times with the same items
- Muting and unmuting apply to the next note due, including notes already in the lookahead buffer, and the pattern resumes where it would have been
- Muting a voice silences its children and grandchildren but not other voices; muting a child leaves its parent playing; unmuting a parent leaves a child that's muted itself silent
- A muted voice's children are still reported
- Removing a muted voice while the thread is running late doesn't let its children's overdue notes sound
- Batch mode ignores the flag

**Plain stream values become Itemstreams (#64, 2026-12-15):**
- A number, `0`, `None`, string, empty string or list is wrapped by every way of setting a stream: constructor, `with_streams`, `update_stream`, `set_stream`, `g.streams[k] = v`, `g.streams = {...}`, `streams.update` and `streams.setdefault`
- Itemstreams and callables are stored unchanged
- `deepcopy()` and `deepcopy_tree()` copies (children included) keep wrapping
- A generator built from plain values gives the same notes as before the change

---

**Issue #57 — whitespace-delimited Itemstream strings:**
- A non-empty string splits on whitespace in `Itemstream` and in the `Line` pitch/rhythm builders.
- Empty and whitespace-only strings remain one item, while lists and scalar values keep their existing behavior.

## Outstanding Gaps

**`LinkFollower.establish_sync()` elapsed-time correction is untested.** No test checks that beats elapsed since the last status are added. `test_link_follower.py` runs on a frozen clock, so a test can set `_last_beat_wall_time` a known time in the past and check the exact beat.

### Live-coding sharp edges (found in the 2026-12-11 doc audit)

These are behaviors of the streaming `NoteGeneratorThread` that live-coding snippets in `csound-pieces/thuja-ep/olallan` can hit. They're documented in `doc/LiveCoding.md`. Each one needs a test that pins the current behavior, or a fix plus a test.

**A. Child added to a running parent isn't picked up.** `parent.add_generator(child)` after the thread has collected cursors: `t.gen()` only re-collects when `_cursors` is empty, so the child never plays. Verified with a fake Csound. Options: have `gen()` re-collect, or document `t.add_generator(child)` as the only supported path.

**B. Suspected: re-collecting cursors re-applies the child start_time offset.** `_collect_cursors()` does `child.start_time += parent.start_time` on every walk, and `remove_generator()` → `_rebuild_cursors_no_reset()` walks the tree again. Children of remaining voices whose parent has `start_time > 0` (every `add_generator(..., quantize=...)` voice) may drift later on each removal. Not yet verified; write a test first.

**C. Replaced rhythm stream ignores Link BPM until `update_tempos()`.** `a.rhythms(...)` on a live voice installs a stream at its constructor tempo. Consider syncing in `Line.rhythms()`/`set_stream()` when `thread_started`, or keep it documented.

**D. `reset_cursor()` called directly on a live voice.** Known to cause a burst of past notes (`olallan/260-live-ableton.py` does this). Could become a guard or warning when `thread_started`.

**E. Remaining streaming tests still reach into private buffer methods.** `TestStreamingTempoChange`, `TestStreamingGen`, `TestStreamingChildReset` and `TestMultiGenerator` call `_fill_buffer()` and read `_buffer`. They could step the thread with `tick` (#50) and assert on what reaches `cpt.inputMessage`. The `TestBufferHelpers` flush and fast-forward tests also use them, but they test those helpers directly, so they may be worth keeping as they are.


**F. `submit()` in batch mode is untested.** Edits run before the batch send loop, but no test covers it. A submitted batch `gen()` would also run `generate_notes()` on the note thread and hold up dispatch until it finishes.

**G. Direct `gen()` and `remove_generator()` calls can interleave with the buffer fill (#65).** `_cursor_lock` covers `add_generator()` and `_fill_buffer()` only. `gen()`, `remove_generator()` and the tempo/beat-snap paths also replace `_cursors`, `_cursor_heap` or `_buffer` without it, so a console call landing mid-fill could lose or double a voice. A direct `gen()` without Link also generates notes on the console thread, so it could swap `last_draws` before the fill reads it and make one draw report wrong (#54). Reproduced by forcing a direct `gen()` between a note's generation and its buffering: one report was wrong, and an extra note was sent out of order (details in #65). No test yet. Going through `submit()` avoids it.

### Lower Priority (0–4 files in wild)

**1. String args to Itemstream constructor**
4 files use shorthand string streammode/notetype args: `Itemstream(['q'], 'sequence', notetype='rhythm')`. Tests the Itemstream constructor string coercion, distinct from `with_pitches('c4 d e')`.

**2. Heap exhaustion/refill cycle edge case**
The heap bug fix (PR #38) ensures correct behavior, but no test verifies the boundary between cycles when the heap's internal `heapdict` clears mid-sequence.

**3. `generate_score()` with filename argument**
1 file. Very rare. Verify score is written to disk correctly.

**4. `add_bars_to_starttime()`**
0 files in wild. Low value until it sees real usage.

**5. `clear_notes()`**
0 files in wild. Low value.

---

## Not Worth Testing Now

- **NoteGeneratorThread run loop** — requires live Csound; _poll_link/_check_pending_swap are tested directly
- **Tempo as callable** — 0 files in wild
- **UDP send methods** — 0 files in wild
- **csound_utils** — integration-only; requires Csound installed

---

## Open Bugs

- **#57: String values aren't split (found during #52)**: `Itemstream('c4 e g')` holds one item, `['c4 e g']`, instead of three. `__init__` splits the string, but the `if/else` right after it overwrites the result with `[values]`. So `a.pitches('a3 c e g')` and `Line().with_pitches('c4 d e f')` play one pitch (16.35 Hz) on every note, even though `doc/LiveCoding.md` and `CLAUDE.md` say the string form works. The bug dates to the first builder-syntax commit. Fixing it changes how any piece that passes a string sounds, so it needs its own issue. The `_simple_line()` test helper hits it too.
- **#61: Voice added mid-run plays late, in a burst (found during #53)**: `_fill_buffer()` appends to `_buffer`, and `tick` sends from the head only while the head is due, so the buffer has to stay in time order. A voice added with `t.add_generator(g)` while other voices are already buffered `lookahead_secs` ahead gets its first notes appended behind theirs. In a test with one voice of quarters at 120 bpm, a second voice added at 1.0 s sent its 1.0, 1.5 and 2.0 s notes together at 2.4 s. The same applies to a quantized add whose boundary falls inside the lookahead. Reproduced on master, independent of `submit()`. A likely fix is to insert by time (or re-sort) when filling, or to flush future notes on add as `remove_generator` does.
- **#67: Removing a voice silences the others for up to `lookahead_secs` (found during #54)**: `remove_generator()` flushes every voice's future notes, but the remaining cursors stay where they were, at the end of the lookahead, so those notes are never regenerated. With two quarter-note voices at 120 bpm, removing one at 1.0 s leaves the other silent until 3.0 s. Buffered notes now carry their generator (#54), so a likely fix is to drop only the removed tree's notes.
- **#62: An edit that leaves bad state still stops the note thread (found during #53)**: `submit()` catches exceptions raised by the submitted function only. If the edit succeeds but leaves state that fails later (for example a stream emptied, #58), the error comes from `_fill_buffer()` in the same `tick()`, and `run()` has no handler, so the thread dies. Needs a decision on whether `run()` should catch, report and keep ticking.
- **#58: Empty values list**: shrinking a stream to `[]` still raises in `get_next_value()` (the #52 fix needs at least one item). Needs a decision on what an empty stream yields.

- **#27** — Parent/child `time_limit` and `note_limit` semantics: limits are defaults not constraints; child notes are never filtered; `score_dur` can exceed parent's `time_limit`. Documented as intentional behavior; no code change planned unless a `constrain_children` flag is requested.

## Closed Bugs

- **quantize='bar' ignored quantum** ✅ — `'bar'` was hard-coded to 4 beats in `add_generator()` and both `gen()` paths. It now resolves to `link_follower.quantum` via `NoteGeneratorThread._resolve_quantum()`.

- **#40** ✅ — Rest ('r') now zeros amplitude in addition to frequency. Fixed in `generate_next_note()`.
