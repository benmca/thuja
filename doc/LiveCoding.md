# Live Coding with Thuja

How to set up a REPL (PyCharm, VS Code, or a plain terminal) and perform with Thuja: start Csound once, then add, change and remove voices while it plays. Optionally follow an Ableton Link session for tempo and bar alignment.

Worked examples live in `../csound-pieces/thuja-ep/olallan/`: `simple-sines.py` is the simplest, `260-live-ableton.py` is a full Link-synced set, and `jams4.py` shows the older batch mode.

---

## The idea

A live-coding file is not a script you run top to bottom. It's a **setup block** followed by **snippets** you evaluate one at a time in a Python console that stays open:

1. The setup block starts Csound and a `NoteGeneratorThread` (with `ko()`) and keeps the handle as `t`.
2. Each snippet builds or changes a generator (`a.pitches(...)`, `a.pan(10)`, `t.add_generator(b, quantize='bar')`), and you hear the change within a beat or two.
3. The thread is a **daemon**: if the Python process exits, the sound stops. So the file has to run inside an interactive console, not as `python piece.py`.

---

## Prerequisites

- Csound 6 installed from https://csound.com/download.html. Its Python binding, `ctcsound`, ships inside the Csound framework and isn't on PyPI.
- `ctcsound` imports `numpy`, so the interpreter needs numpy installed (`uv sync` installs it through the dev group).
- `ctcsound` and thuja both need to be importable. On macOS the usual way is to add this to `~/.zshrc`:
  ```bash
  export PYTHONPATH=/path/to/thuja:/Library/Frameworks/CsoundLib64.framework/Resources/Python/Current:$PYTHONPATH
  ```
  Or use the thuja venv (`uv sync` in the thuja repo installs thuja in editable mode) and add only the Csound framework path.
- For Link sync: Carabiner 1.2+ and a Link peer such as Ableton. See [LinkFollower-GettingStarted.md](LinkFollower-GettingStarted.md).

Check from the console you plan to use:

```python
import ctcsound, thuja.notegenerator   # both must import cleanly
```

---

## REPL setup

### PyCharm (the main workflow)

1. **Interpreter**: *Settings → Project → Python Interpreter* → the thuja venv (`thuja/.venv/bin/python`), or any interpreter with numpy and thuja installed.
2. **Environment**: if the Csound path isn't in your shell's `PYTHONPATH`, add it under *Run → Edit Configurations → Environment variables*, or under *Settings → Build, Execution, Deployment → Console → Python Console → Environment variables*. PyCharm doesn't always inherit `~/.zshrc` when it's launched from the Dock.
3. **Working directory**: set it to the piece's folder (e.g. `csound-pieces/thuja-ep/olallan`). `ko(orc_file="simple-sines.orc")` resolves relative paths against it.
4. **Open a console**: *View → Tool Windows → Python Console*.
5. **Evaluate code**: select the setup block and press **⌥⇧E** (*Execute Selection in Python Console*). With nothing selected, ⌥⇧E runs the current line. Then select each snippet and press ⌥⇧E again.

Alternatively, turn on *Modify options → Run with Python Console* in a run configuration. Running the file then leaves you at a prompt with `t`, `a`, `lf` and the rest in scope. This only works if the file's top-level code is setup only (see *File layout* below).

### VS Code

Use the Python extension. Select a block and press **Shift+Enter** (*Python: Run Selection/Line in Python REPL*). The first time, it starts a REPL in the workspace folder, so open the piece's folder (or set `python.terminal.executeInFileDir`) so relative `.orc` paths resolve.

### Terminal

```bash
cd csound-pieces/thuja-ep/olallan
python -i setup_only.py      # run the setup, then stay at the prompt
```

In IPython, use `%run -i setup_only.py` and paste snippets with `%paste`/`%cpaste`.

---

## File layout

Pieces in `olallan/` follow this shape:

```python
# ---- setup: evaluate once ----
from thuja.itemstream import Itemstream, streammodes, notetypes
from thuja.notegenerator import Line, ko
from thuja.link_follower import LinkFollower

lf = LinkFollower(host='localhost', port=17000, quantum=4, latency_offset_secs=0.15)
lf.connect()
t = ko(orc_file="simple-sines.orc", device_string="dac7", streaming=True, link_follower=lf)

# ---- voice a ----
a = (Line().with_rhythm(Itemstream(['q'], notetype=notetypes.rhythm))
        .with_duration(lambda note: note.rhythm)
        .with_amps(1)
        .with_pitches(Itemstream('g4 bf4 f'.split(), notetype=notetypes.pitch))
        .with_pan(45).with_dist(10).with_percent(.01))
a.set_stream('atck', .01)      # extra pfields your .orc expects
a.set_stream('rel', .01)
t.add_generator(a, quantize='bar')

# ---- snippets: evaluate in any order during the set ----
a.pitches(Itemstream('c3 g a b'.split(), notetype=notetypes.pitch, streammode=streammodes.random))
a.pan(10)
t.remove_generator(a)
```

The snippets below the setup block are a scratchpad of moves rather than an ordered program. Comments such as `# run to here in daemon mode, then` mark where the setup ends.

- `device_string` picks the audio output (`dac`, `dac0`, `dac7`, …). Run `csound --devices` to list them.
- `ko()` (short for `kickoff()`) loads the `.orc`, starts Csound and its performance thread, and starts a `NoteGeneratorThread`. The default score keeps Csound alive for an hour and starts the reverb, `i99`.
- To run without Link, leave out `link_follower`. `quantize=` is then ignored and changes take effect immediately.

---

## Moves during a performance

All of these assume streaming mode (`streaming=True`), which every Link-era piece uses.

| Goal | Code | When you hear it |
|---|---|---|
| Start a voice | `t.add_generator(a, quantize='bar')` (`'beat'`, `'bar'` = `lf.quantum` beats, or an integer N beats) | next boundary |
| Stop a voice | `t.remove_generator(a)` | immediately (buffered notes are flushed) |
| Mute a voice and its children, keeping its place in the pattern | `a.muted = True`, then `a.muted = False` to bring it back | next note sent (notes go out 100 ms early, and notes already sounding ring out) |
| Change a stream | `a.pitches(...)`, `a.rhythms(...)` (then `t.update_tempos()` under Link), `a.amps(.5)`, `a.pan(80)`, `a.durs(...)`, `a.pct(...)`, `a.set_stream('atck', .001)` | within `lookahead_secs` (2 s by default) |
| Edit a stream's list in place | `a.streams[keys.frequency].values.pop()`, `...values[2] = 'g4'`, `...values[:] = [...]`. Shrinking is safe: a position past the new end wraps (sequence) or is re-drawn (random, heap), and a shrunk chord moves on (the next note starts after the chord). Don't empty the list (#58). | within `lookahead_secs` |
| Make the change land now | `t.gen()`, or `t.gen(generator=a)` for one voice | next beat |
| Make the change land on a bar | `t.gen(quantize='bar')` | next bar |
| Restart the pattern from the top | `t.gen(generator=a, reset_streams=True)` | next beat |
| Half or double time against Link | `a.tempo_ratio = .5`, then `t.update_tempos()` | next note |
| Layer a variation | `a2 = a.deepcopy(); a2.pan(80); a2.randomize(); t.add_generator(a2)` | immediately |
| Reseed random/heap streams | `a.randomize()` or `a.set_streams_to_seed(n)` | next note |
| Fix lateness against Link | `lf.latency_offset_secs = 0.12` | immediately |
| Change the bar length (e.g. Ableton switched to 3/4) | `lf.quantum = 3` | next `quantize='bar'` call |

The short mutators (`pitches`, `rhythms`, `amps`, `pan`, `durs`, `pct`, `dist`, `index`, `instr`, `tempo`) and the `with_*` builders do the same thing. The short forms read better in a live set, and all of them return `self`, so they chain: `b.pan(10).amps(.2)`.

`pitches()` and `rhythms()` also take a plain string or list and set the notetype for you, which is the fastest form to type in a set:

```python
a.pitches('a3 c e g a4 r d')      # same as Itemstream('a3 c e g a4 r d'.split(), notetype=notetypes.pitch)
a.rhythms('q s s e')
```

If a tuple stream supplies rhythm and amplitude together, each note of a chord draws its own pair. A duration function such as `lambda note: note.rhythm * 2` sees that note's rhythm. The chord starts at one time, and only the last note's rhythm moves the clock forward. A separate rhythm stream stays in place while the tuple supplies rhythm.

**After replacing a rhythm stream while following Link, call `t.update_tempos()`.** A new rhythm Itemstream starts at its constructor tempo (120 by default). It only picks up the Link BPM and `tempo_ratio` on the next Link tempo change or the next `t.update_tempos()`.

### Per-note logic: post_processes and context

Most `olallan` voices use `post_processes`: functions `(note, context)` that run after the streams have filled a note's pfields. They map a pitch to a sample file, zero the amplitude on rests, or step an envelope through a cycle:

```python
def freq_to_file(note, context):
    if note.pfields[key.frequency] == 0:
        note.pfields[key.amplitude] = 0
    else:
        note.pfields['inst_file'] = '"' + samples_dir + utils.freq_to_pc(note.pfields[key.frequency], True) + '.wav"'
        note.pfields[key.frequency] = 1

a.post_processes = [freq_to_file, durations]
a.context["duration_step"] = 1     # state shared across notes
a.set_stream('inst_file', Itemstream([""], notetype=notetypes.path))   # declare the pfield
```

Replacing `a.post_processes` or changing `a.context` while the voice plays takes effect on the next generated note.

---

## Gotchas

- **Don't call `a.reset_cursor()` on a voice that's playing.** It skips the buffer flush and the beat snap, so past notes play in a burst. Use `t.gen(generator=a, reset_streams=True)`. (`260-live-ableton.py` still calls `a.reset_cursor(...)` directly.)
- **`a.g()` / `a.generate_notes()` don't affect a streaming thread.** They pre-bake a batch notes list that the streaming thread never reads. They're left over from batch mode (see below), and harmless.
- **Add new voices with `t.add_generator(child)`, not `parent.add_generator(child)`.** The streaming thread builds its cursor list when it starts and on `add_generator`/`remove_generator`. A child attached to a parent that's already playing isn't picked up by `t.gen()`. Children attached before the parent goes to `t.add_generator(...)` work fine.
- **Don't add the same generator twice.** `t.add_generator` ignores duplicates. To layer a copy, use `deepcopy()`. It doesn't copy children; `deepcopy_tree()` does.
- **A copy of a muted voice is muted.** `deepcopy()` and `deepcopy_tree()` carry `muted`, so set `a2.muted = False` if you want to hear the copy.
- **Unmuting a parent doesn't unmute a child that's muted itself.** Each generator keeps its own flag.
- **Muting a parent only reaches children attached before it started.** A voice started with `t.add_generator(child)` is independent, so mute it itself with `child.muted = True`. Don't attach it to the playing parent as well: `t.remove_generator()` doesn't handle a voice added both ways.
- **The `.orc` decides which pfields matter.** `Line` gives you `instr start dur amp freq pan dist pct`. Each `set_stream('name', ...)` appends a pfield in insertion order, and the `.orc`'s p-numbers must match that order.
- **Rests** (`'r'` in a pitch stream) set frequency and amplitude to 0.

---

## Batch (non-streaming) mode

Older pieces (`jams4.py`, everything in `live_coding/`) call `ko(g, "x.orc")` without `streaming=True`. The thread then plays a pre-baked `g.notes` list:

- Changes to streams aren't heard until `t.gen()`, which regenerates the whole tree and swaps the notes list.
- `g.note_limit` or `g.time_limit` must be set, or the batch never ends.
- Link tempo changes don't re-time notes that are already baked.
- `muted` is ignored: it only applies in streaming mode.

Streaming mode is the better choice for new work.

---

## Shutting down

Restart the console (in PyCharm, the *Rerun* button on the console). Because the thread is a daemon, it dies with the interpreter, and so does Csound. To stop without restarting:

```python
t.stop_event.set(); t.join()
t.cpt.stop(); t.cpt.join(); t.cs.reset()
```
