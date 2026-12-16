# AGENTS.md

This file guides coding agents (Claude Code, Codex, OpenCode, and others) working in this repository. It is the single source of agent instructions: `CLAUDE.md` only imports it (`@AGENTS.md`), so edit this file, not that one.

## Agent skills

### Issue tracker

Issues and specs are tracked in GitHub Issues at `benmca/thuja`, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

### PR descriptions

Write PR descriptions in plain words. If a skill's template has a "Merge Danger" section with "Door" and "Blast Radius", as `mattpocock-skills:pr` does, use this in its place:

```markdown
## Risk

**Easy to undo?** <Yes or no, and what undoing it takes.>

**What could break:** <What you'd notice if this change is wrong.>
```

### PR review comments

Post review findings on a PR as **one** review comment (`gh pr review <n> --comment --body-file <file>`), never as inline line comments. The body is a Markdown checklist, one item per finding, each naming the file and line in its text:

```markdown
- [ ] **<finding>**: `path/to/file.py:123`. <What goes wrong and how to reproduce it.> <Suggested fix.>
```

Before posting, read the PR's existing reviews and comments and drop or fold in findings already raised, and check that the line numbers and any quoted doc text match the current files. If your review tool posts inline comments itself (for example Claude Code's `/code-review --comment`), run it without that option and post its findings this way.

## Project Overview

Thuja is a Python module for algorithmic composition that uses Csound for audio generation. It builds Csound score events from two core abstractions:

- **Itemstreams**: sequences of values for any p-field (parameter field) of a Csound score event
- **NoteGenerators**: collections of Itemstreams, plus configuration, that produce notes

It's inspired by Rick Taube's Common Music 1.x. It supports static composition (render a score and play it) and, **its main use today, live coding**: a long-running Csound instance driven from a Python console, optionally synced to Ableton Link. See *Live Coding Workflow* below.

## Development Commands

### Installation
```bash
uv sync
```
Csound itself is installed separately (https://csound.com/download.html). Its Python binding, `ctcsound`, isn't on PyPI: it lives in the Csound framework and reaches Python through `PYTHONPATH`, which on the user's machine is set in `~/.zshrc` to `/Library/Frameworks/CsoundLib64.framework/Resources/Python/Current`. `ctcsound` imports `numpy`, which is in the uv dev group.

### Testing
```bash
cd tests
sh runUnitTests.sh          # runs: uv run python -m unittest discover
```
The unit tests don't need Csound or audio: the thread tests use a fake Csound object and step the thread with `tick()` (see `_tick_through` in `tests/test_streaming.py`). 264 tests as of 2026-12-15.

## Core Architecture

### Generation Model

The basic pattern is a **generator loop** over Itemstreams:

1. A generator is asked for its next note (`generate_next_note()`). `generate_notes()` calls it in a loop to pre-bake a batch.
2. For each note, the generator asks each Itemstream for `get_next_value()`.
3. Itemstreams wrap around when they run out, so they cycle.
4. Itemstreams of different lengths drift against each other, which gives polyrhythmic and polymetric effects.

There are two ways to play:
- **Batch**: `generate_notes()` fills `g.notes`, which is then written out as a score (`generate_score_string()`, `csound_utils.play_csound()`) or played by a batch-mode thread.
- **Streaming**: `NoteGeneratorThread(streaming=True)` calls `generate_next_note()` on demand into a lookahead buffer (2 s by default). Stream changes are heard within the lookahead, and tempo changes re-time future notes. All live work uses this mode.

### Key Classes and Their Roles

**thuja/itemstream.py**:
- `Itemstream`: the core sequence container. `streammode` is one of:
  - `sequence`: values in order
  - `random`: random selection
  - `heap`: random without repetition until every value has been used
- `notetype` decides how values are interpreted:
  - `pitch`: scientific pitch notation → frequency (`'c4'`, `'cs3'`, `'bf2'`; the octave persists when left off; `'r'` = rest)
  - `rhythm`: rhythm notation → seconds at the stream's `tempo` (default 120). `w h q e s`, dots, numbers (`32`, `12` for triplets), sums (`'w+q'`)
  - `number`: values returned as-is
  - `path`: values wrapped in double quotes, for Csound string pfields such as sample file paths
- Passing a string splits it on whitespace (`Itemstream('c4 e g')`).
- `values` may be edited in place during playback, from another thread. Each draw fits the position to the current list (`fit_position()`: wraps or re-draws, prunes heap history, ends a shrunk chord), then reads the item once (`_read_current()`) and works from that copy. So shrinking is safe; emptying isn't (#58). `current_item()` peeks with the same fit and read. Read through it, never `values[index]` directly. `generate_next_note()` fits every stream before fixing a note's start time, so a chord cut short still advances time.
- `mapping_keys`/`mapping_lists` produce dict values for tuple streams. Streams are seeded and reproducible; `set_seed()` reseeds.
- `range`: optional `(min, max, step)` editing range for live tools (`Itemstream([1], range=(0, 1, .1))`). Metadata only: generation ignores it. Default None. Because the constructor parameter shadows the builtin, `__init__` uses `builtins.range` for its own loops.

**thuja/notegenerator.py**:
- `NoteGenerator`: the base class. Its key attributes:
  - `pfields`: ordered list of the p-fields each note contains. `set_stream(k, v)` appends new keys in insertion order.
  - `streams`: ordered mapping (`Streams`, an OrderedDict) of pfield name → Itemstream or callable (`lambda note: ...`, evaluated after post_processes). Any other value becomes an Itemstream however it's set (`g.streams[k] = 80`, the constructor, `with_streams`, `g.streams = {...}`), and a string is split on spaces. A mapping you pass in is copied.
  - `post_processes`: callables `(note)` or `(note, context)` run after the pfields are filled. `context` is a dict that persists across notes.
  - `start_time`, `note_limit`, `time_limit` (**0 = no limit**: with both at 0 the generator runs indefinitely), `generator_dur` (relative duration for children)
  - `name`: optional display name for live tools, set as `NoteGenerator(name=...)`, `Line(name='a')`, or an attribute. Default None.
  - `tempo_ratio`: multiplier on the Link BPM. It composes through the hierarchy, so a child at 0.5 under a parent at 1.0 gets half the BPM.
  - `muted`: default False, settable at any time. A streaming thread keeps generating a muted generator's notes and reporting their draws, but doesn't send them to Csound. Muting a generator silences its children too, without changing their own flags. It's checked when each note is due, so it skips the lookahead. Batch output ignores it.
  - `generators`: child generators. A parent's limits are *defaults* for its children, not hard constraints (#27).
  - Methods: `generate_next_note()`, `generate_notes()` / `g()`, `reset_cursor(reset_streams=False)`, `deepcopy()` (children are NOT copied), `deepcopy_tree()` (children copied), `randomize()`, `set_streams_to_seed(seed)`
- `Line`: subclass with the default pfields `instr start dur amp freq pan dist pct` and a fluent API. Every setter has a `with_*` form and a short form, and all return `self`: `with_rhythm`/`rhythms`, `with_pitches`/`pitches`, `with_freqs`/`freqs`, `with_amps`/`amps`, `with_duration`/`durs`, `with_pan`/`pan`, `with_dist`/`dist`, `with_percent`/`pct`, `with_index`/`index`, `with_instr`/`instr`, `with_tempo`/`tempo`. `pitches()` and `rhythms()` accept a str or list and set the notetype.
- `NoteGeneratorThread(g, cs, cpt, link_follower=None, streaming=False, lookahead_secs=2.0)`: plays generators against a running Csound. `g` is a single generator, a list of generators, or None. Each root is an independent voice tree.
  - `add_generator(g, quantize=None)`: start a voice mid-performance. `quantize` is `'beat'` (1 beat), `'bar'` (`link_follower.quantum` beats, read at call time), or an integer N beats; `_resolve_quantum()` does the mapping. It needs a LinkFollower. Duplicate adds are ignored, and the new voice is synced to the current Link BPM.
  - `remove_generator(g)`: remove a voice and flush the future buffer so it stops at once.
  - `gen(quantize=None, generator=None, reset_streams=False)`: flush the buffer and reset cursors (all of them, or one voice tree), snapped to the next Link beat. With `quantize`, the reset is deferred to a boundary.
  - `update_tempos()`: re-apply the Link BPM × `tempo_ratio` to every rhythm stream.
  - `submit(fn, *args, **kwargs)`: queue a call for the note thread to make at the start of its next `tick`, before the buffer fills, so an edit never lands mid-note. Safe from any thread and FIFO. An edit submitted during a drain waits for the next tick. An exception is printed and skipped, and the thread keeps running. thuja-gui is meant to send all its edits this way, while the REPL calls methods directly.
  - `add_draw_listener(fn)` / `remove_draw_listener(fn)`: `fn(generator, start_time, draws)` is called on the note thread right after each note is sent to Csound (about 100 ms before it plays). `draws` maps each Itemstream's stream key to `Draw(item_index, chord_position, element)`, with `chord_position` None outside chords. `element` is the raw item (or chord note) that was drawn. An edit made after the draw can leave the index stale or past the end for up to `lookahead_secs`, so a listener must check that `values` still holds `element` there. Discarded buffered notes are never reported, a muted generator's notes are reported though they aren't sent, and a child's notes are reported with the child. An exception is printed and skipped. Streaming mode only.
  - `tick(score_time)`: one pass of the loop (run submitted edits, poll Link, fire a due swap, fill the lookahead buffer, send due notes). `run()` just calls it with `cs.scoreTime()` and sleeps; tests call it directly to step the thread deterministically.
- `kickoff()` / `ko()`: start Csound from an `.orc` and a keep-alive score (the default starts `i99` reverb for 3600 s), start `CsoundPerformanceThread`, anchor Link sync, then start and return a daemon `NoteGeneratorThread`.

**thuja/link_follower.py**:
- `LinkFollower(host, port=17000, quantum=4, latency_offset_secs=0.0)`: talks to Carabiner (1.2+) over TCP. It tracks BPM and maps Csound score time ↔ Link beat time.
- `connect()`, `poll()` (called from the thread loop, returns a new BPM or None), `establish_sync_via_probe()` (the accurate anchor; the thread re-anchors on every tempo change), `current_beat(t)`, `csound_time_for_beat(b)`, `next_boundary(t, quantum)`.
- `quantum` must be set by hand to match Ableton's time signature, because Link doesn't transmit it. `latency_offset_secs` compensates for audio output latency (~0.15 with the default buffers on macOS). Both can be changed live.

**thuja/event.py**: `Event` is one note. It holds the pfield dict, `rhythm`, and `start_time`, and `__str__()` gives a tab-delimited Csound i-statement.

**thuja/streamkeys.py**: `StreamKey` holds the pfield key constants (`instrument`, `start_time`, `duration`, `rhythm`, `amplitude`, `frequency`, `pan`, `distance`, `percent`, `index`). Import with `from thuja.streamkeys import keys`. Older pieces use `StreamKey as key` or `import thuja.streamkeys as keys`.

**thuja/csound_utils.py**: ctcsound helpers. `play_csound(orc_file, generator, ...)` renders and plays a batch generator; `init_csound_with_orc()` and `init_csound_with_csd()` set up a Csound instance.

**thuja/utils.py**: conversions: `pc_to_freq`, `freq_to_pc(freq, include_octave)`, `rhythm_to_duration`, `quarter_duration_to_tempo`, and more.

### Special Patterns

- **Chords**: nested lists in a pitch stream, e.g. `Itemstream(['a2', 'b', ['e', 'b'], 'c3'], notetype=notetypes.pitch)`
- **Rests**: `'r'` in a pitch stream sets frequency and amplitude to 0.
- **Tuple streams**: an Itemstream of dicts sets several pfields at once, e.g. `('rhy|indx', tuplestream)`.
- **Callables**: `(keys.duration, lambda note: note.rhythm * 2)`
- **Nested generators**: `parent.add_generator(child)`. A child's start_time is offset by the parent's, and it inherits the parent's limits as defaults.
- **gen_lines / end_lines**: f-statements prepended to the score, and lines appended after the notes (usually `i99` reverb). `score_dur` is set by `generate_notes()`.

## Live Coding Workflow

This is how the user actually uses thuja. Their pieces live in `../csound-pieces/thuja-ep/`: **`olallan/`** holds the current Link-era work, and `live_coding/` and `1min-cs/` hold older batch-mode pieces. Read `olallan/simple-sines.py` (simplest) and `olallan/260-live-ableton.py` (full Link set) before changing anything thread- or Link-related. `jams4.py` is the batch-mode reference.

The full human-facing guide is **[doc/LiveCoding.md](doc/LiveCoding.md)**. Summary:

- **Environment**: PyCharm's Python Console. The user selects a block and runs *Execute Selection in Python Console* (⌥⇧E). Csound and the thread live in the console process, and the thread is a daemon, so nothing runs as a standalone script.
- **File shape**: a setup block at the top creates `lf = LinkFollower(...)`, calls `lf.connect()`, then `t = ko(orc_file=..., device_string='dacN', streaming=True, link_follower=lf)` with no generator. Below it are independent snippets evaluated in any order during a set: build a `Line`, `t.add_generator(a, quantize='bar')`, mutate (`a.pitches(...)`, `a.pan(10)`, `a.tempo_ratio = .5; t.update_tempos()`), `t.gen()`, `t.remove_generator(a)`. Sections are separated by `#-----` comment rules. Code is often left half-edited, because it's a performance scratchpad.
- **Common voice patterns**: `deepcopy()` + `randomize()` + a different `pan()` to layer variations; `post_processes` with `context` to map pitch → sample file (`notetypes.path` pfield `'inst_file'`) or step envelope values; extra pfields via `set_stream('atck', ...)`, `set_stream('rel', ...)` to match the `.orc`.
- **What matters when changing code**: anything a snippet calls on a running thread must be safe to call from the console thread while `run()` loops (no bursts of past notes, no lost voices, no stalls). Changes must be heard within a beat or two. Debug prints in the dispatch and probe paths are noisy in the console, so keep them off by default.

Known sharp edges (also listed in `tests/todos.md`):
- Calling `a.reset_cursor()` directly on a live voice causes a burst of notes. Use `t.gen(generator=a, reset_streams=True)`.
- A child added with `parent.add_generator(child)` after the parent is already playing isn't picked up by a streaming thread (`t.gen()` doesn't re-collect cursors). Use `t.add_generator(child)`.
- Replacing a rhythm stream leaves it at its constructor tempo until `t.update_tempos()` runs or Link's BPM changes.
- `a.g()` / `generate_notes()` have no effect on a streaming thread. They're left over from batch mode.

## File Organization

- `thuja/`: core module (`itemstream`, `notegenerator`, `link_follower`, `event`, `streamkeys`, `csound_utils`, `utils`, `sounds`)
- `examples/`: runnable static-composition examples, plus `link_follower_ex.py`
- `examples/NoteGenerator/`: the same ideas using the raw `NoteGenerator` API instead of `Line`
- `tests/`: unit tests (itemstreams, generators, streaming, Link follower, utils)
- `doc/`: `Overview.md` (illustrated mental model), `LiveCoding.md` (REPL setup + performance workflow), `LinkFollower-GettingStarted.md` (Carabiner/Link setup, latency tuning)
- `doc/design/`: implemented design records (`StreamingGeneration-Plan.md`, `StreamingChildren-Plan.md`, `LinkFollower-Plan.md`). Read them for the rationale behind the streaming and Link internals.

## Change History

- **[HISTORY.md](HISTORY.md)**: significant changes, decisions, and the context behind work on this codebase. Updated each session.

## Maintenance Requirements

**Every PR must include updates to these files before the commit is made:**

- **`tests/todos.md`**: Move newly tested items from "Outstanding Gaps" to "Already Covered". Add any new gaps discovered during the work. Update the "Last updated" date.
- **`HISTORY.md`**: Add a dated entry describing what changed, why, and any decisions made. Include bug fixes, design choices, and anything a future reader would want to know that isn't obvious from the diff.

These files are the project's institutional memory. Keeping them current is not optional.

If a change affects behavior a live-coding snippet relies on, also update `doc/LiveCoding.md`.

## Important Notes

- Csound score format uses tab-delimited p-fields starting with the `i` prefix.
- The library uses OrderedDict to keep pfield order in generated scores.
- Random operations in Itemstreams use seeded generators, so output is reproducible.
