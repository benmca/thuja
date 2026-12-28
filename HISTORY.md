# Thuja Change History

This file tracks significant changes, decisions, and context behind work done on this codebase — more than commit messages can hold.

---

## 2026-12-28 — Whitespace-delimited Itemstream strings (#57)

`Itemstream` now splits a non-empty string on whitespace as its constructor documentation describes. A second independent type check previously wrapped the split list as one item, so strings such as `c4 e g` never advanced through the intended values. `Line.pitches()` and `Line.rhythms()` now work with the same direct string form.

Decisions:
- Empty and whitespace-only strings remain atomic values, preserving their existing constructor behavior.
- Lists and scalar values are unchanged.
- Existing code that intentionally used a multiword string as one item should pass a one-element list instead.

Tests: 3 new regressions cover direct string splitting, the pitch/rhythm builders and the streaming line helper.

---

## 2026-12-15 — Plain stream values become Itemstreams (#64)

`set_stream()` wrapped a plain value such as `80` in an Itemstream, but the constructor, `with_streams()`, `update_stream()` and `g.streams[k] = 80` stored it as it was. Anything that reads `streams` had to handle a third kind of stream, and thuja-gui leaves those off its voice cards. Now every stream is an Itemstream or a callable, however it's set.

How it works: `NoteGenerator.streams` is a property holding a `Streams`, an OrderedDict whose `__setitem__` does the conversion `set_stream()` used to do. The plain-value branch in `generate_next_note()` is gone.

Decisions and side effects:
- Pieces with plain numbers generate the same notes: a one-item sequence returns its item every time.
- A plain string with spaces is now split into items, as `set_stream()` always did. Before, `g.streams[k] = 'a b'` sent the whole string on every note.
- An empty string stays a single empty item. `set_stream(k, '')` used to make a stream whose only item was an empty list.
- A mapping passed to a generator is copied, so later changes to the original don't reach it. `test_with_streams_ordered_dict` checked that it was the same object and now checks that it's equal. Nothing in csound-pieces passes a mapping it keeps.
- Draw reports (#54) now include these streams, because they're Itemstreams.
- `None` is wrapped too, as `set_stream()` did. A rhythm of `None` set another way used to mean "no rhythm" and now raises when a note is generated; leave the key out instead. No piece does this.

Tests: 4 new (`TestPlainValueStreams` in `test_generator.py`). 264 tests, all passing.

---

## 2026-12-15 — Muted flag on generators (#55)

Dropping a voice out of the mix used to mean overwriting `amps`, which loses the amplitude stream, or removing the voice, which loses its place. Generators now have a `muted` attribute, False by default. While it's True, a streaming `NoteGeneratorThread` keeps generating the generator's notes and reporting their draws, but doesn't send them to Csound, so thuja-gui's playhead (benmca/thuja-gui#1) keeps moving on a muted voice.

Decisions:
- The flag is read in `tick()` when a note is due, not when the note is generated. Muting and unmuting therefore apply to the next note instead of waiting out the lookahead, and nothing has to be flushed.
- Muting a parent silences its whole tree, but doesn't write to the children's flags. A child muted on its own stays muted when its parent is unmuted.
- `_is_muted()` walks the trees from the thread's roots for each note sent. A parent reference on each generator would be faster to check, but `deepcopy()` would follow it and copy the parent too.
- A voice started with `t.add_generator(child)` is independent and needs its own `muted`. An earlier version of this change advised also attaching it to the playing parent, so that it followed the parent's mute. That was withdrawn in review: `remove_generator()` collects cursors from every root's whole tree, so a voice that is both a root and a child can keep playing after it's removed, or be collected twice when another voice is removed.
- `remove_generator()` now discards all the removed tree's buffered notes, overdue ones included (found in review). Before, if the note thread had fallen more than 100 ms behind, removing a muted parent let its child's overdue notes sound, because the child could no longer be found under a muted parent. A direct console call can still interleave with dispatch (#65); `submit()` avoids that.
- Batch output ignores the flag (decided on the issue). Batch notes are pre-baked strings that don't record their generator.
- It's an attribute only, like `tempo_ratio`, with no constructor argument or `Line` setter.

Tests: 10 new (`TestMuted` in `test_streaming.py`, `TestGeneratorMuted` in `test_generator.py`). 260 tests, all passing.

Also fixed a flaky Link test. `test_identity_at_zero_offset` failed once because `establish_sync()` adds the beats elapsed on the real clock since the last status, and at 120 bpm 2.5 µs is enough to miss a 5-decimal check. `test_link_follower.py` now runs on a frozen `time.monotonic`, which covers every test there with the same pattern. No library change.

---

## 2026-12-15 — Draw reports at send time (#54)

thuja-gui's playhead (benmca/thuja-gui#1) has to light the item that's sounding now. Stream positions can't tell it that: they run up to `lookahead_secs` ahead of the music, and some of the notes they produced get discarded. `NoteGeneratorThread.add_draw_listener(fn)` now calls `fn(generator, start_time, draws)` right after each note goes to Csound, and `remove_draw_listener(fn)` stops it. `draws` maps each Itemstream's stream key to a `Draw(item_index, chord_position, element)`.

How it works: `Itemstream.get_next_value()` leaves a `Draw` in `last_draw`, taken from the same read that produced the value. `generate_next_note()` collects them into a new dict per note, `last_draws`. `_fill_buffer()` stores that dict and the generator with the note, so `_buffer` now holds `_BufferedNote(start, note_str, generator, draws)` instead of `(start, note_str)` pairs. Discarding a note discards its report with it.

Decisions:
- Every mapping value is a `Draw`, with `chord_position` None outside chords, rather than an int that becomes a tuple for chords. Listeners don't have to check types.
- A `Draw` carries `element`, the raw item it drew (found in review). Notes are drawn up to `lookahead_secs` before they're reported, so after a live edit an index can point at another item or past the end: cutting an 8-item list to 2 gave indices 3, 4 and 5. Listeners compare `element` with what `values` holds there now. For a chord it's the one note and not the list, because an in-place edit would change the list in the report too. Equal items can't be told apart, so a playhead could light a neighbour with the same value.
- All notes of a chord report the same rhythm item: the one that sets their `note.rhythm`. The generator only draws that item on the chord's last note and peeks at it before then.
- Only Itemstreams in `generator.streams` are reported. Functions and constants draw nothing. Itemstreams that a post_process draws from `context` aren't reported either.
- If a tuple stream overrides a p-field that an earlier stream already drew, the earlier stream isn't reported: its item didn't make the note.
- `start_time` is the scheduled start, not the send time, so a note sent late reports a time in the past.
- Batch mode doesn't report. Its notes are pre-baked strings with no buffer entry to carry the record.
- A raising listener is printed to stderr and skipped, like a failing `submit()` edit. Both now go through `_call_reporting_errors()`.
- `generate_next_note()` still returns a string, so batch mode and existing callers are unchanged.

Found along the way, not fixed here (Open Bugs in `tests/todos.md`): `remove_generator()` silences the remaining voices for up to `lookahead_secs`, because it flushes their buffered notes too and nothing regenerates them.

Tests: 17 new (`TestDrawReports` in `test_streaming.py`). Existing tests that unpacked `_buffer` pairs now read the named fields. 250 tests, all passing.

---

## 2026-12-14 — Edit queue on NoteGeneratorThread (#53)

thuja-gui (benmca/thuja-gui#1) edits generators from its own thread while the note thread is generating. An edit that lands partway through `generate_next_note()` can see half-changed state. `NoteGeneratorThread.submit(fn, *args, **kwargs)` queues a call for the note thread to make at the start of its next `tick()`, before Link polling and before the buffer fills, so an edit always falls between two notes. thuja-gui is meant to send all its edits this way. This holds in batch mode too, where edits run before notes are sent. REPL usage is unchanged: direct calls from the console work as before.

Decisions:
- The queue is a `queue.SimpleQueue`, which is safe from any thread and FIFO. Each `tick()` runs only the edits queued when its drain began. An edit submitted during the drain, by another edit or from another thread, waits for the next tick. The first version drained until the queue was empty, so an edit that re-submitted itself would spin inside `tick()` forever (found in review).
- Edits run first in `tick()`, ahead of `_poll_link()` and `_check_pending_swap()`, so an edit sees the same thread state a direct call made just before the tick would.
- An edit that raises is caught, printed to stderr with its traceback, and skipped. The edits after it still run. A GUI edit with a bad value shouldn't stop the music.
- `submit()` returns nothing, and the function's return value is discarded. Nothing asked for a result yet; a future could be added if one is needed.
- `add_generator` and `remove_generator` need no change. They already run safely on the note thread, and they read the clock through `cs.scoreTime()`. The tests compare a direct call and a submitted one at the same score time and check that the notes sent match, both with and without `quantize`. A direct call is a weak oracle on its own, because of the late-voice bug below, so the add tests also pin the new voice's `start_time` exactly.
- Only an exception raised by the submitted function itself is caught. An edit that succeeds but leaves state the generator can't use (an emptied stream, #58) raises later in the same `tick()`, during the buffer fill, and `run()` has no handler there, so the thread still dies. That's outside #53 and filed as #62.

Changes from the PR #63 review: an `add_generator` before the first tick silenced the voices passed to the constructor. `_fill_buffer()` only collects cursors while `_cursors` is empty, and the add had already put the new voice's cursor there, so the constructor's voices never got one. A direct call had the same problem, but `submit()` before the thread starts made it easy to hit. `add_generator` now collects the existing voices' cursors first when there are none yet. The fix is in `add_generator` rather than at the top of `tick()`, so it covers the direct call too.

Changes from the second PR #63 review (2026-12-15):
- **The fix above broke batch mode.** Batch playback never fills `_cursors`, so the first `add_generator` on a batch thread set up cursors for the existing tree. That reset the generators already on the thread (`note_count`, `score_dur`, `cur_time`) and offset their children's `start_time` a second time. The setup is now streaming-only.
- **An add could race the note thread's first fill.** Both threads could see `_cursors` empty and both build it, so a voice got two cursors and played every note twice. `_cursor_lock` (an `RLock`) now covers the whole of `add_generator()` and `_fill_buffer()`. Building the cursors in `start()` was the alternative, but `ko()` is usually called with no generator, which leaves the list empty and the race open for the first add. An add waits for at most one fill, and a fill for at most one add. `gen()` and `remove_generator()` don't take the lock yet (#65).

Found along the way, not fixed here (listed under Open Bugs in `tests/todos.md` as #61): a voice added mid-run lands behind notes already in the lookahead buffer, because `_fill_buffer()` appends and `tick` only sends from the head. Its first notes go out late, together. This happens on master whether the add is direct or submitted.

---

## 2026-12-14 — AGENTS.md as the agent instructions; PR review comment convention

**Agent-neutral instructions.** The former `CLAUDE.md` is now `AGENTS.md`, the file Codex and OpenCode read, so models used through OpenCode such as Qwen get it too. `CLAUDE.md` is a one-line `@AGENTS.md` import, so Claude Code reads the same text. This matches thuja-gui, which already used the pattern. Edit `AGENTS.md` only.

**Review convention.** `AGENTS.md` gains a `### PR review comments` subsection under Agent skills: review findings go on a PR as one review comment whose body is a checklist with `file:line` references, never as inline comments. Agents check the PR's existing comments for overlap and confirm line numbers before posting. The built-in `/code-review --comment` posts inline, so it is run without `--comment` and its findings are posted by hand. This came out of the PR #59 review. It was previously only in machine-local Claude memory, so it now lives in the repo to apply on any machine. thuja-gui's `AGENTS.md` got the same text. No code changes.

---

## 2026-12-14 — Itemstream survives a shrinking values list (#52)

Editing a stream's `values` during playback (a REPL `s.values.pop()` or a thuja-gui edit, benmca/thuja-gui#1) could crash the note thread. If the position pointed past the new end, `get_next_value()` raised `IndexError`. Heap streams were worse: history entries past the new end meant `len(heapdict)` could never equal `len(values)`, so the heap never refilled and the draw loop spun forever.

`get_next_value()` now starts with `_fit_position_to_values()`:
- Heap history entries past the new length are dropped.
- If the position is past the end, it's re-picked the way the mode would: sequence wraps to 0, random draws within the new list, heap draws an unvisited item (refilling if the pass is complete). Any chord in progress is abandoned.
- If the position is still valid but a chord shrank under `chording_index`, the chord counts as finished (every remaining note was played) and the position advances. Restarting the chord instead would replay its notes at the same start time.

`Itemstream.current_item()` is new: it returns the raw item at the position without drawing it, after the same fit. `generate_next_note()` used to read `streams[keys.rhythm].values[...index]` directly while another stream was chording. The spec review found that this still crashed after a rhythm list shrank, so it now calls `current_item()`.

Decisions:
- The check runs on every draw instead of hooking writes to `values`. In-place mutation (`pop`, `del`, slice assignment) can't be intercepted without wrapping the list, and the check is a length comparison plus, for heap mode, a scan of a small set.
- The two copies of the "advance the position by streammode" code in `get_next_value()` (both marked `todo refactor`) became `_advance_position()`. The fit reuses it for both the shrunk-chord case and the fell-off-the-end case: with the position past the end, advancing already wraps a sequence to 0 and draws random/heap within the new list. RNG call order is unchanged, so seeded streams produce the same output as before. The spec review confirmed this on chorded pitch streams: 3 modes × 5 seeds × 60 draws, identical to master.

Found along the way and left for separate issues (listed under Open Bugs in `tests/todos.md`):
- `Itemstream('c4 e g')` doesn't split the string: the constructor's `if/else` overwrites the split with `[values]`, so `a.pitches('a3 c e g')` plays one 16.35 Hz pitch on every note. `doc/LiveCoding.md` documents the string form as working. The new generator-level test uses a list to stay clear of it.
- Shrinking to an empty list still raises.

Changes from the PR #59 review:
- **A chord cut short put the next item inside it.** A chord's notes share a start time because the generator only advances time once the chord's last note is drawn. A chord shrunk (or abandoned) before its last note never got that step, so the next item sounded at the chord's start time. The fit is now public, `Itemstream.fit_position()`, and returns True when it ends a chord in progress. `generate_next_note()` fits every stream before it fixes the note's start time; if a chord was cut short, it draws the rhythm stream and advances time, as the chord's last note would have.
- **A shrink between the length check and the read still crashed.** The console thread can edit `values` between any two reads the note thread makes. `get_next_value()` and `current_item()` now go through `_read_current()`, which fits and then reads the item (and the chord note) once. Everything after uses those copies. If a read misses because the list shrank after the fit, it fits again (up to 4 tries, then the `IndexError` goes through, so an all-empty-chords stream can't spin). `_advance_position()` reads the length once. Before, a heap could re-read a shrunk length partway through and spin forever. The tests reproduce the interleaving with a list subclass that pops itself right after its next `len()`.
- **`current_item()` isn't a pure peek.** When the position has fallen off the end, it re-picks it (a random draw, and a heap history entry). The next draw would have made that same re-pick, and it isn't repeated, so polling doesn't shift a seeded sequence. A test pins that against an unpolled twin, and the docstring says so.

Seeded output was re-checked against master after these changes: chorded pitch streams and whole `Line` generators, 3 modes × 10 seeds, identical.

Tests: 12 new (`TestItemstreamShrink` in `test_itemstream.py`, three in `TestGenerateNextNote` in `test_streaming.py`). 220 tests, all passing.

---

## 2026-12-14 — Agent skills setup

Configured the mattpocock engineering skills for this repo, matching thuja-gui. `CLAUDE.md` gains an `## Agent skills` section pointing at `docs/agents/`: `issue-tracker.md` (GitHub Issues at benmca/thuja through `gh`, external PRs not treated as requests), `triage-labels.md` (the default five labels), and `domain.md` (single-context: `GLOSSARY.md` and `docs/adr/` at the root, created when first needed). The missing labels `needs-triage`, `needs-info` and `ready-for-human` were created on benmca/thuja. No code changes.

---

## 2026-12-14 — Optional generator name and Itemstream range (#51)

Two metadata attributes that live tools (thuja-gui, benmca/thuja-gui#1) need:

- **`NoteGenerator.name`**: an optional display name. Set it with `NoteGenerator(name=...)`, `Line(name='a')` (`Line.__init__` now takes `name` and passes it on), or as an attribute. Defaults to None.
- **`Itemstream.range`**: an optional `(min, max, step)` describing the sensible editing range for a number stream, e.g. `Itemstream([1], range=(0, 1, .1))`. Metadata only: it doesn't change values, conversion, or the notetype. Defaults to None.

Decisions:
- The constructor parameter is called `range`, as the issue asked, even though it shadows the builtin inside `Itemstream.__init__`. The three mapping-list loops there now call `builtins.range` explicitly, with a comment, and a test builds a mapping stream with `range=` passed to guard it.
- `deepcopy()` and `deepcopy_tree()` already use `copy.deepcopy`, so both attributes carry over without code changes; tests pin that.
- No validation of `range` (shape, min < max, step > 0). The issue calls it metadata, so validation is left to the tools that read it.

Tests: 13 new (`TestGeneratorName`, `TestStreamRangeOnGenerators` in `test_generator.py`; `TestItemstreamRange` in `test_itemstream.py`). 208 tests, all passing.

---

## 2026-12-14 — NoteGeneratorThread.tick(score_time) (#50)

`NoteGeneratorThread` now has a public `tick(score_time)` that runs exactly one pass of the thread loop: poll Link, fire a due quantized swap, fill the lookahead buffer, send due notes to Csound, and run the periodic sync probe. `run()` is now a thin loop: mark generators started, then `tick(cs.scoreTime())` and sleep until stopped. Behaviour is unchanged. This is prep work for thuja-gui (benmca/thuja-gui#1): tests there and here can step the thread deterministically with a fake Csound instead of reaching into `_fill_buffer()` and `_buffer`.

Details:
- Batch mode's `arbitrary_score_time` local, the time of the previous pass, became `self._last_score_time` (initialised to 0.0) so it survives between `tick` calls.
- `tick` reads `self.g`, `self.cs` and `self.cpt` on each pass. `run()` used to capture them once at start. `add_generator()` (when there was no generator) and `remove_generator()` can reassign `self.g`, so a batch-mode thread now plays the new `self.g` where it used to keep playing the old one. That's the more sensible behaviour, and in practice batch mode is driven through `gen()`, which never reassigns `self.g`.
- `tick` doesn't set `thread_started` on the generators; `run()` still does that once before looping. Nothing in `thuja/` reads the flag today, but a caller that only ticks (e.g. thuja-gui tests) will see it as False.

Tests: 4 new in `TestTick` (relative dispatch offsets, every note sent at its scheduled time, `run()` sends the same messages as an equivalent tick sequence, batch mode). A `_tick_through(t, cs, until)` helper steps a thread every 50 ms and returns `(absolute_start, message)` for each note sent. The core buffer-fill and child-interleaving tests now use it; `test_streaming_matches_batch` compares absolute send times with batch start times. The remaining private-buffer tests are tracked as gap E in `tests/todos.md`. 195 tests, all passing.

---

## 2026-12-11 — Fix: quantize='bar' now follows LinkFollower.quantum

`NoteGeneratorThread.add_generator()` and both branches of `gen()` (streaming and batch) mapped quantize values with `{'beat': 1, 'bar': 4}`. That made `'bar'` always 4 beats and silently ignored `LinkFollower.quantum`, so in a 3/4 or 6/8 session `quantize='bar'` landed off Ableton's downbeats. The docs said `lf.quantum` controlled it.

The three call sites now share `_resolve_quantum()`: `'beat'` → 1, `'bar'` → `self.link_follower.quantum`, read at call time so live `lf.quantum = N` changes apply, and integers pass through unchanged as beat counts. Every caller already checks for a LinkFollower before resolving, so the attribute access is safe.

Decision: integers stay as raw beat counts rather than being reinterpreted as bars, because existing pieces and tests pass `quantize=4` and `quantize=8` meaning beats. `examples/link_follower_ex.py` and the Link guide now use `quantize='bar'` where they mean a bar.

Tests: 5 new (bar under quantum=3, live quantum change, integer unaffected, gen bar streaming, gen bar batch). The existing `test_add_generator_quantize_bar` mock now sets `quantum=4`, as a real LinkFollower does. 191 tests, all passing.

---

## 2026-12-11 — Documentation audit + live-coding guide

The docs still described the pre-Link, pip-based project. This pass brings them up to date with what's on master and documents how the library is actually used: live coding from a PyCharm console, following Ableton Link, as in `csound-pieces/thuja-ep/olallan/`.

### Changes
- **`doc/LiveCoding.md` (new)**: REPL setup (PyCharm ⌥⇧E *Execute Selection in Python Console*, VS Code Shift+Enter, `python -i` / IPython), Csound/`ctcsound`/`PYTHONPATH` prerequisites, the setup-block-plus-snippets file shape, a table of performance moves (`add_generator`/`remove_generator`/`gen`/`update_tempos`/`tempo_ratio`/`deepcopy`+`randomize`/latency/quantum), post_processes with context, gotchas, batch vs streaming mode, and shutdown. No earlier PyCharm setup doc turned up in the repo, git history, or csound-pieces, so this one was written fresh.
- **`CLAUDE.md`**: rewritten for agents. uv install and `ctcsound` via `PYTHONPATH`; the batch vs streaming generation model; the current `NoteGeneratorThread`, `kickoff`/`ko`, `LinkFollower`, and `Line` short-mutator API; the `path` notetype; the `(note, context)` post_process signature; 0 = no limit; a new **Live Coding Workflow** section pointing agents at `olallan/` with known sharp edges. Removed the reference to `REVIEW_PROMPT.md`, which doesn't exist.
- **`README.md`**: replaced `pip install -r requirements.txt` (the file was removed when the project moved to uv) with uv + Csound + `PYTHONPATH` steps; fixed the broken FLOSS Manual link; added a documentation map, the `path` notetype, the post_process context signature, rests, limits, and a short live-coding section.
- **`doc/LinkFollower-GettingStarted.md`**: fixed the install line, stated Carabiner 1.2+ as a requirement (the parser expects the 1.2 status format), and linked to `LiveCoding.md` for the workflow.
- **Plan docs moved to `doc/design/`**: `LinkFollower-Plan.md`, `StreamingGeneration-Plan.md`, `StreamingChildren-Plan.md`. All three are implemented, so they now carry a status banner and are kept as design records. Older HISTORY entries still name them at their old root paths.
- **`tests/todos.md`**: the Link/streaming/multi-generator "covered" lists had been filed under *Outstanding Gaps* and are now under *Already Covered*. Added the live-coding sharp edges found during the audit (A–D).

### Found during the audit (not fixed)
- A child attached with `parent.add_generator(child)` after the streaming thread has built its cursors never plays. `t.gen()` only re-collects cursors when the list is empty. Verified with a fake Csound.
- Suspected from reading the code: `_collect_cursors()` adds the parent's `start_time` to each child on every walk, so `remove_generator()` (which re-walks) may shift children of the remaining voices later. Unverified.
- A rhythm stream replaced on a live voice runs at its constructor tempo until `update_tempos()` runs or Link's BPM changes.
- `examples/midiout_test.py` and `examples/NoteGenerator/midiout_test.py` import `csnd6` (Csound 5/6-era API), and `examples/startMidiScore.sh` references a `tests/test.orc` that doesn't exist. They're left in place pending a decision.

### Test count
186, all passing. No code changes.

---

## 2026-04-12 — Zero limits mean "no limit" (indefinite generation)

`note_limit=0` and `time_limit=0` now both mean "no limit." A generator with both at 0 runs indefinitely — no need for `time_limit=7200` workarounds. Previously, both-zero caused `generate_next_note()` to return `None` immediately.

The entry guard in `generate_next_note()` changed from a combined check (`not ((note_limit > 0 and count < limit) or (time_limit > 0))`) to a simple note_limit exhaustion check (`note_limit > 0 and count >= limit`). The time_limit enforcement later in the method already treated 0 as "no limit" via `cur_time > time_limit > 0`.

---

## 2026-04-12 — Bug fix: rest ('r') zeros amplitude (#40)

`generate_next_note()` now sets `amplitude=0` when `frequency==0` (i.e., when a rest is encountered in a pitch stream). Previously, rests only zeroed frequency — amplitude came through unchanged from the amp stream, producing a note that Csound would attempt to play at zero frequency. The fix is applied after all streams and post_processes have run, so user-set amplitude values for non-rest notes are unaffected.

The existing test `test_rest_does_not_zero_amplitude` (which documented the bug) is updated to `test_rest_zeros_amplitude` and now asserts amplitude=0 on rest, with normal amplitude restored on the following non-rest note.

---

## 2026-04-11 — Per-generator tempo ratio (#46) + multi-generator thread (#47)

### Per-generator tempo ratio (#46)

Added `tempo_ratio` attribute to `NoteGenerator` (default `1.0`). When `_set_generator_tempos` updates rhythm streams, it applies `bpm * effective_ratio` where the ratio composes through the hierarchy: if parent has ratio 1.0 and child has ratio 0.5, child gets `bpm * 0.5`. A grandchild with ratio 2.0 gets `bpm * 0.5 * 2.0 = bpm * 1.0`.

### Multiple top-level generators (#47)

`NoteGeneratorThread` now accepts either a single generator or a list. Internally stores `_generators` (list of roots). Each root is an independent tree with independent lifecycle.

New methods:
- `add_generator(g, quantize=None)` — adds a root generator mid-performance. `quantize` controls when it starts: `None` = current score time (immediate), `'beat'` or `1` = next beat, `'bar'` or `4` = next bar, any integer N = next N-beat boundary. Without a LinkFollower, quantize is ignored. Rebuilds cursor heap.
- `remove_generator(g)` — removes a root, buffered notes still dispatch
- `gen(generator=g)` — selective reset: only resets the specified generator's cursor tree

`_init_cursors`, `_update_tempos`, and `_rebuild_cursors` iterate over all roots. `self.g` preserved as reference to the first generator for backward compatibility.

### Test count: 181 (was 167). All passing.

---

## 2026-04-11 — Streaming child generators + sync accuracy tests

### Streaming child generators (Phase 2 of StreamingGeneration-Plan)

`_fill_buffer()` now pulls from a min-heap of cursors — parent plus all children at any nesting depth — interleaving notes by start time. `_init_cursors()` does a recursive depth-first walk of the generator tree, applying the same limit-inheritance and start_time-offset logic as batch `generate_notes()`. `gen()`, `_check_pending_swap()`, and `_poll_link()` all reset/snap the full cursor tree, not just the root generator.

Supports arbitrary nesting depth. `csound-pieces` uses at most 2 levels; a 3-level nesting test verifies start_time chaining and limit inheritance cascade.

### Bug fix: streaming after generate_notes()

`_init_cursors()` now calls `reset_cursor()` on each generator (resetting both `cur_time` and `note_count`) instead of just setting `cur_time = start_time`. Without this, calling `generate_notes()` before `kickoff(streaming=True)` exhausted `note_count`, causing `generate_next_note()` to return `None` immediately — no sound. Found while testing `csound-pieces/thuja-ep/olallan/jams4.py`.

### Issue #27 resolution (parent/child limit semantics)

Documented the existing behavior: parent `time_limit` and `note_limit` are *defaults*, not hard constraints. If a child sets its own limits, the child's values win — even if they exceed the parent's. This is replicated identically in both the batch path (`generate_notes()`) and the streaming path (`_collect_cursors()`). No code change; comment clarified in both locations.

### Sync accuracy tests

19 tests for `latency_offset_secs` (7), `establish_sync_via_probe` (6), and `probe_sync` (6). Moved from Outstanding Gaps to Already Covered in `tests/todos.md`.

### Test count: 167 (was 136). All passing.

---

## 2026-04-11 — Link sync accuracy: active-probe anchor + latency offset

### Context
With streaming generation and Link following already implemented on `feature/link-follower`, the example sounded consistently late by an audible amount across tempo changes. Instrumented the sync path to find out why, and added a configurable compensation knob.

### Diagnosis
Added probe instrumentation (`LinkFollower.probe_sync()`) that sends a fresh `status\n` to carabiner and compares carabiner's reported beat against the sync model's beat. Ran the example at multiple tempos (60/90/120/240 bpm) and measured:

- `delta_send` — model at pre-send time vs probe
- `delta_mid`  — model at send + rtt/2 vs probe
- `delta_recv` — model at post-recv time vs probe

Key findings:

1. **Carabiner RTT is ~20–25 ms on localhost.** Not the sub-ms we'd expect from a local TCP roundtrip — carabiner apparently services status requests on its own ~50 Hz internal loop.
2. **Carabiner does not push unsolicited updates** (beyond tempo-change notifications). `drained_before` / `drained_after` were always 0.
3. **Initial anchor and each tempo-change re-anchor introduced their own systematic offset**, because `establish_sync()` projected `_last_beat` forward from `_last_beat_wall_time` (the parse timestamp, not the send timestamp). The delay between carabiner sending and us reading the status line varied per call.
4. **Carabiner samples its reported beat at the midpoint of the RTT window.** Measuring `delta_mid` at steady state gave values consistently within ±2 ms of zero across 60/120/240 bpm — confirming the sync model itself is accurate.

The residual audible lateness was *not* a sync-model error. It's audio output latency: Csound software buffer + hardware buffer + driver + DAC. With `-b 1024 -B 4096` at 44100 Hz plus CoreAudio + Mac speaker output, that's ~150 ms.

### Changes

**`LinkFollower.establish_sync_via_probe(csound_time_fn)`**
New anchor method. Sends fresh `status\n`, reads the reply, drains any races (prefers latest), and anchors `(csound_time_at_recv, _last_beat)` with no projection correction. Replaces the passive `establish_sync()` call in `kickoff` and `_poll_link`. The old `establish_sync()` is kept (still used by tests, still correct mathematically) but marked as less accurate in its docstring.

**`LinkFollower.latency_offset_secs` (new field)**
Tunable fixed wall-time offset applied in `current_beat()` and `csound_time_for_beat()`. Positive values shift notes earlier in wall time, compensating for audio output latency. Live-adjustable mid-performance (e.g. `lf.latency_offset_secs = 0.15`). The example now defaults to `0.15`, which is the measured sweet spot for Csound default buffers + macOS built-in speakers.

**`LinkFollower._drain_nonblocking()` (new helper)**
Extracted drain-and-discard logic used by both `probe_sync()` and `establish_sync_via_probe()`.

**`LinkFollower.probe_sync()` (revised)**
Now returns `(model_beat, probe_beat, delta, drained_before, drained_after, rtt_secs)`. Drains queued pushes before sending and prefers the latest post-recv line, so the returned beat is guaranteed to reflect a reply to the current request, not a stale push.

**`NoteGeneratorThread._poll_link` and `kickoff`**
Both now call `establish_sync_via_probe()` at anchor time. The startup drain dance in `kickoff` is gone — subsumed by the new method.

**`doc/LinkFollower-GettingStarted.md` (moved from `examples/`)**
Moved the getting-started guide out of `examples/` into `doc/` where narrative documentation lives. Updated content to describe streaming mode, the active-probe anchor, and the new latency offset field. Added a *Notes on calculating latency* section with the formula `(b + B) / sample_rate + driver_latency`, a worked example for the defaults, and a quick-reference table of buffer/sample-rate combinations. Decision: keep latency tuning fully manual rather than auto-computing from Csound options — the driver term is the dominant unknown anyway, so a documented formula is more useful than partial automation.

### Decision rationale

The original diagnostic hypothesis was "add a midpoint correction in `establish_sync_via_probe` to account for carabiner's sample timing." That was tried and made things *worse* — each anchor's RTT was different, so it introduced its own per-anchor bias that persisted until the next re-anchor. Dropping the correction entirely and anchoring at raw `_last_beat` from the fresh probe gave `delta_mid` within ±2 ms across all tempo regimes (except one 240→120 transition, which showed a ~10 ms outlier with no clear cause — left unfixed pending a reproducible case).

A fixed per-anchor bias is acceptable because probe measurements have the same bias and cancel out. The audible offset that remained was audio output latency, which `latency_offset_secs` solves at the compensation layer rather than by fighting the sync model.

### Test Count
Still 136 tests, all passing. No new tests added this session — the changes are observable behavior fixes, and the sync-model math was already well-covered. A dedicated test for `latency_offset_secs` semantics (round-trip identity when offset=0, expected shift when nonzero) should be added.

---

## 2026-03-14 — Language/Architecture Session (thuja-language)

### Context
Deep dive on separation of concerns between `Line` and `NoteGenerator`, informed by analysis of real composition patterns across ~60 files in sibling repo `csound-pieces`.

### Issues Filed and Fixed

**#12 — NameError in `Line.pitches()`**
`Notetypes()` (capitalized, not imported) was used instead of `notetypes` (module-level instance). Broke the most common pitch-setting path silently. Fixed + regression tests added.

**#13 — Mutable default args in `NoteGenerator.__init__`**
`post_processes=[]` and `gen_lines=[]` caused all instances without explicit args to share the same list. Fixed to `None` with `[]` in body. Regression test added.

**#15 — `NoteGenerator.with_streams()` broken**
Second `if` should have been `elif`; method also didn't return `self`. Fixed both. Tests added.

**#14 — `tempo()` name collision**
`NoteGenerator.tempo()` was a no-arg getter; `Line.tempo(x)` was a fluent setter. Same name, opposite semantics. Renamed base class to `get_tempo()`. Updated two live call sites in csound-pieces (`chapel_october_1.py:157`, `index_study_1_respiration.py:149`).

**#16 — Move `g()` and `randomize()` to `NoteGenerator`**
Both had no `Line`-specific logic. Moved to base class; removed from `Line`. Tests added.

**#17 — Move `set_stream()` to `NoteGenerator`**
Type coercion (str/list/callable → Itemstream) had no `Line`-specific dependency. Moved to base class. Tests covering all coercion paths added.

**#18 — Extract `setup_index_params_with_file()` from `Line`**
Domain-specific boilerplate for index-based sample playback. Extracted to `utils.setup_index_params(generator, filename)`. Updated one call site in csound-pieces (`thuja-ep/1min-cs/153.py`). Test added.

### Issues Filed, Not Yet Fixed

**#27 — Parent/child `time_limit` and `note_limit` semantics**
Parent limits are currently defaults, not constraints. Child notes exceeding parent's `time_limit` are included in output unconditionally. `score_dur` can exceed parent's `time_limit`. Needs a design decision: defaults vs. hard constraints.

### Test Coverage Added (PR #28)

14 new tests covering the highest-priority gaps from `tests/todos.md`:

- **time_limit**: stops at boundary, zero means no limit, all notes within boundary
- **deepcopy**: streams independent, children cleared, original unaffected, context independent
- **deepcopy_tree**: children included
- **chording**: nested pitch lists produce simultaneous notes; time advances once per chord
- **child generator inheritance**: inherits parent time_limit/note_limit when unset, start_time offset, notes sorted

### Proposals Written

- **LinkFollowerProposal.md** — Architecture for syncing `NoteGeneratorThread` to Ableton Link. Thuja follows Link tempo. Phase 1: tempo following. Phase 2: quantized regeneration at beat/bar boundaries. Recommended library: carabiner.

### Tooling

- Installed and configured `gh` CLI for GitHub issue/PR workflow
- Added `REVIEW_PROMPT.md` — structured interactive code review protocol
- Added `CLAUDE.md` "Experimental / Proposals" section

### Test Count

Started: 23 tests. End of session: 53 tests.

---

## 2026-04-07 — Test Coverage and Bug Fix Session

### Context

Continuation of `thuja-language` session. Goal: comprehensive test coverage across all features used in real compositions in `csound-pieces`, using tests as living documentation. Each issue got its own branch and PR. A real bug was discovered in the process.

### Bug Fixed

**Heap/random first-draw always returned `values[0]` (PR #38, issue #31)**
`Itemstream` initialized `self.index = 0` and the random-selection logic ran *after* returning the current value, not before. Result: the first `get_next_value()` call on any fresh `heap` or `random` stream always returned `values[0]` regardless of seed. For heap mode, this also meant one value could appear twice (and another not at all) within a single N-draw cycle.

Fix: at the end of `Itemstream.__init__`, for `heap` and `random` streammodes, initialize `self.index` to a random position. For heap mode, also seed `heapdict` with that index so it is treated as already drawn.

### Bugs Filed

**#40 — `'r'` (rest) does not zero amplitude**
`pc_to_freq('r')` returns frequency 0 but leaves the amplitude stream untouched. A rest note is emitted with full amplitude. Documented in test `test_rest_does_not_zero_amplitude`. Design decision needed (see issue #40).

### Issues Filed and Fixed (PRs #37–#44)

**#29, #30 — PR #37**
- `post_process(note, context)` 2-param signature via `funcsigs` signature detection
- Context dict persists and mutates across all notes in a `generate_notes()` call
- `score_dur` correctness with child generators (extends to cover deepest child)
- Also carries forward uncommitted `notegenerator.py` changes: import cleanup, `kickoff()`/`ko()` live-coding helpers, lambda evaluation order fix

**#31 — PR #38** (includes bug fix above)
- `streammode=random` behavior isolated and tested
- Heap exhaustion/refill cycle verified
- Itemstream `seed` constructor param: reproducibility confirmed
- `set_streams_to_seed()`: two generators with same seed produce identical output

**#32 — PR #39**
- Lambda streams on non-duration fields (pan, amplitude, percent)
- Lambda receives note with rhythm already set

**#33 — PR #41**
- Rests in pitch streams: frequency → 0
- Octave persistence: bare note inherits previous octave; per-stream state
- Chords and rests coexisting in same stream

**#34 — PR #42**
- `with_instr()`, `with_index()` verified in score output
- `notetypes.path` returns quoted string unchanged
- `pfields.append()` and `pfields +=` patterns verified

**#35 — PR #43**
- Tuple stream `get_next_value()` returns correct dict
- Values from both mapping lists advance in sync
- Wrapping and shorter-list-padding behavior

**#36 — PR #44**
- `generator_dur` relative time limit: child stops at `start_time + generator_dur`
- `generator_dur > 0` makes `start_time` absolute (not offset by parent)
- Documented distinction from `time_limit` (absolute vs relative)

### todos.md Refresh

Full pass over `tests/todos.md`: all newly covered items moved to "Already Covered" section; outstanding gaps updated with accurate priority based on `csound-pieces` usage analysis. Five low-priority items remain, plus two open bugs (#27, #40).

### Test Count

53 tests at start of session. End of session: 86 tests (across master after all PRs merged).

---

## 2026-04-08 — LinkFollower Implementation (feature/link-follower)

### Context

First implementation pass on the Ableton Link sync feature described in `LinkFollower-Plan.md`. Goal: tempo following (Phase 1) and quantized note regeneration (Phase 2) wired into `NoteGeneratorThread`, with all existing behavior unaffected.

### Design Decisions

**`target_beat` not `target_csound_time`**
Quantized swaps store the Link beat number as the target, not the equivalent Csound time. Csound time for a given beat changes when tempo changes; the Link beat number does not. `_check_pending_swap()` recomputes `current_beat()` live each tick using the current sync point, so the check stays accurate across tempo changes without updating the target.

**`establish_sync()` called on every tempo change**
The sync point `(csound_time, link_beat, bpm)` must be re-recorded any time BPM changes. `_poll_link()` calls `establish_sync()` immediately after detecting a change, before `_update_tempos()`, so that all subsequent `current_beat()` calls use the new BPM.

**`next_boundary()` uses strictly-next semantics**
`floor(cb / q) + 1` rather than `ceil(cb / q)`. If `gen(quantize=4)` is called exactly on a bar boundary, the swap waits for the following bar, not the current one. This avoids an immediate swap that defeats the purpose of quantization.

**Mock socket via `_socket_factory` injection**
`LinkFollower.__init__` accepts an optional `_socket_factory` callable. Tests pass a factory that returns a `MagicMock` socket. This keeps the class clean (no test-only hooks) while making all 12 tests runnable without a live carabiner process.

**All `NoteGeneratorThread` changes are additive**
`link_follower=None` default; all new logic gated on non-None. `_poll_link()` and `_check_pending_swap()` are no-ops when `link_follower` is None. Zero impact on existing call sites.

### New Files

- **`thuja/link_follower.py`** — `LinkFollower` class; standalone, no thuja dependency
- **`examples/link_follower_ex.py`** — end-to-end example: connects to carabiner, starts a generator thread, demonstrates quantized swap
- **`examples/LinkFollower-GettingStarted.md`** — setup guide: carabiner install on macOS, verifying Link, running the example

### Modified Files

- **`thuja/notegenerator.py`** — `NoteGeneratorThread`: added `link_follower` param, `_pending_swap`, `gen(quantize=...)`, `_poll_link()`, `_check_pending_swap()`, `_update_tempos()`, `_set_generator_tempos()`; `kickoff()` and `ko()` accept `link_follower=None` and call `establish_sync()` before starting the thread
- **`CLAUDE.md`** — updated `LinkFollowerProposal.md` reference to `LinkFollower-Plan.md`; updated file count to 8
- **`tests/todos.md`** — LinkFollower coverage added to "Already Covered"; NoteGeneratorThread note updated
- **`HISTORY.md`** — this entry

### Test Count

86 tests at start of session. End of session: 113 tests.

---

## 2026-04-08 — Streaming Note Generation (feature/link-follower)

### Context

Batch `generate_notes()` pre-bakes all note start times at a fixed tempo. When Ableton Link changes the BPM, every pre-baked start time is wrong — the only remedy is a full regeneration. This defeats the purpose of real-time tempo following. Streaming generation produces one note at a time on demand, so tempo changes take effect within one lookahead window.

### Design Decisions

**`generate_next_note()` extracts the loop body**
The inner loop of `generate_notes()` is already stateful and self-contained: Itemstreams advance their indices, `cur_time` accumulates, octave state persists. Nothing in it requires the full batch to exist first. Extracting it as `generate_next_note()` required minimal refactoring. `generate_notes()` becomes a thin wrapper that calls it in a loop; all existing behavior is preserved.

**`reset_cursor(reset_streams=False)` rewinds timing only**
Resets `cur_time` to `start_time` and `note_count` to 0 without touching stream state. Used by `gen()` and `_check_pending_swap()` in streaming mode to restart note generation from the current score time. `reset_streams=True` also resets Itemstream indices, heap state, and octave state (full restart).

**Lookahead buffer as a `deque` of `(start_time, note_str)` tuples**
`NoteGeneratorThread` maintains a deque covering the next `lookahead_secs` (default 2.0s). `_fill_buffer(target)` calls `generate_next_note()` until the buffer covers `target`. On tempo change, `_flush_stale_buffer()` removes notes with `start_time > current_score_time`; the buffer refills on the next tick at the new tempo.

**`_fast_forward_to(target)` prevents burst dispatch after cursor reset**
After `reset_cursor()`, `cur_time` is at `start_time`. Without fast-forwarding, the first `_fill_buffer()` call would generate notes starting at 0 — all of which would be instantly dispatched as overdue. `_fast_forward_to(score_time)` generates and discards notes up to the current score time before filling the buffer.

**`_pending_swap.notes = None` signals a streaming reset**
The existing `_PendingSwap` namedtuple is reused for quantized gen() in streaming mode. `notes=None` distinguishes the streaming path (pending cursor reset) from the batch path (pending notes-list swap). No new namedtuple needed.

**Phase 1: children fall back to batch**
Child generators are processed in a separate pass in `generate_notes()`. In streaming mode, only generators with no children use the new path. Generators with children fall back to batch automatically. Phase 2 (per-child cursors with buffer merge-sort) is deferred.

### Modified Files

- **`thuja/notegenerator.py`** — `NoteGenerator`: `generate_next_note()` extracted from loop body; `reset_cursor(reset_streams=False)` added; `generate_notes()` refactored as thin wrapper. `NoteGeneratorThread`: `streaming=False`, `lookahead_secs=2.0`, `_buffer=deque()` added to `__init__`; `_fill_buffer()`, `_flush_stale_buffer()`, `_fast_forward_to()` added; `run()` has streaming branch; `gen()`, `_poll_link()`, `_check_pending_swap()` updated for streaming path; `kickoff()` and `ko()` accept `streaming=` and `lookahead_secs=` params
- **`examples/link_follower_ex.py`** — updated to use `streaming=True`, `time_limit=7200` (no pre-bake), comprehensive diagnostic logging
- **`StreamingGeneration-Plan.md`** — full architecture plan saved before implementation
- **`tests/test_streaming.py`** — new test suite (see below)

### Test Coverage Added

21 new tests in `tests/test_streaming.py`:

- **`TestGenerateNextNote`**: equivalence with batch `generate_notes()`; exhaustion returns None; `cur_time` advances correctly; `time_limit` respected; `score_dur` matches batch
- **`TestResetCursor`**: rewinds `cur_time`; resets `note_count`; preserves stream state by default; `reset_streams=True` resets indices; first note after reset matches original
- **`TestBufferHelpers`**: `_fill_buffer` generates notes up to target; `_fill_buffer` stops at target; `_flush_stale_buffer` removes future notes; `_fast_forward_to` advances `cur_time`; `_fast_forward_to` adds nothing to buffer
- **`TestStreamingTempoChange`**: `_poll_link` flushes buffer on tempo change; `_poll_link` updates rhythm stream tempo; next notes after tempo change use new BPM
- **`TestStreamingGen`**: immediate `gen()` resets cursor and fast-forwards; `gen(quantize=4)` sets `_pending_swap` with correct target beat and `notes=None`; `_check_pending_swap` fires and clears at target beat

### Test Count

113 tests at start of session. End of session: 136 tests.

---

## 2026-04-09 — Branch Status Summary (feature/link-follower)

### Streaming Generation — Complete

Everything in `StreamingGeneration-Plan.md` is implemented and committed:

- `generate_next_note()` — single-note on-demand extraction from loop body
- `reset_cursor(reset_streams=False)` — rewinds timing without touching stream state
- `generate_notes()` — refactored as thin wrapper; all existing behavior intact
- `NoteGeneratorThread` — lookahead deque buffer (`_fill_buffer`, `_flush_stale_buffer`, `_fast_forward_to`); streaming `run()` dispatch; streaming paths in `gen()`, `_poll_link()`, `_check_pending_swap()`
- `kickoff()`/`ko()` — accept `streaming=True` and `lookahead_secs=` params
- `link_follower_ex.py` — updated to use `streaming=True`, `time_limit=7200`, no pre-bake
- 21 new tests in `tests/test_streaming.py`; all 136 tests pass

**Phase 2 deferred:** Child generators fall back to batch in streaming mode. Noted in `StreamingGeneration-Plan.md`.

### LinkFollower — Complete

Everything in `LinkFollower-Plan.md` Phase 1 + Phase 2 is implemented and committed:

- `LinkFollower` class — carabiner connection, BPM/beat parsing (both carabiner 1.x and 1.2+ formats), `establish_sync()`, `current_beat()`, `next_boundary()` (strictly-next semantics), `poll()`
- `NoteGeneratorThread` — `_poll_link()` updates tempos on BPM change, `gen(quantize=N)` queues swap at next beat boundary, `_check_pending_swap()` fires at target beat
- 12 tests in `tests/test_link_follower.py` using mock socket injection

### What Remains Before PR

1. Live end-to-end test: run `link_follower_ex.py` with carabiner + Ableton to confirm streaming tempo following works in practice
2. Minor: update `CLAUDE.md` file count (8 → 9 after adding `link_follower.py`)
3. Open PR: `feature/link-follower` → `master`
