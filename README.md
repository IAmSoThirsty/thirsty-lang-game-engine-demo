# Thirsty-Lang Arcade

A from-scratch 2D terminal arcade using the published **Thirsty-Lang 0.9.25**
runtime. All three demos have a playable ending and an included winning replay.
TARL permits only the bundled guest's JSON/collections imports and standard
input/output. The guest does not open a file, network connection, or subprocess.
The Python host owns the terminal and optionally plays locally generated tones.

## Install and run

On Linux with an ANSI-compatible terminal:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
tl-arcade play platformer
tl-arcade replay platformer
tl-arcade replay shooter --json
tl-arcade replay puzzle
```

| Scene | Goal | Keys |
| --- | --- | --- |
| Platformer | Jump the two gaps and avoid the thorn, then reach the flag. The gem is optional. | h/l or arrow keys move; space jumps; H/L jump while moving; . waits |
| Shooter | Clear three alien ships before they reach your firing line. | h/l or arrow keys move; space fires; . waits |
| Puzzle | Match enough tiles to clear six. A swap that matches nothing leaves the board unchanged. | h/j/k/l moves a cursor; space selects a tile; click two adjacent tiles on an SGR-capable terminal |

In interactive mode, **r** restarts and **q** quits. Each accepted input advances
one fixed integer simulation tick (a matching swap in the puzzle). The demos
are turn-stepped, not realtime. Replays are limited to 64 inputs.

Layered glyph sprites animate with the guest tick. Platformer uses a side-scrolling
camera, shooter uses discrete projectiles, and puzzle has adjacency, match scanning,
gravity and deterministic refill. Cases include AABB overlap/separation,
circle overlap/separation, mixed box/circle contact, falling, losing, scoring, and all three wins.

Add `--audio` to `play` to play a synthesized scene theme and gameplay cues with
locally installed `ffplay`. Without that flag the host starts no audio process.
Real speaker playback depends on the local audio device. The Linux receipt
uses FFmpeg's dummy audio driver to exercise decoding and the playback entry
point without relying on a speaker. `tl-arcade audio-wav win > win.wav` exports
one cue via standard output.

## Engine and tests

See [architecture and wire contract](contracts/arcade.md). Run the same integration
suite against a clean install: `python -m pip install ".[test]"`, then run
`ARCADE_INSTALLED=1 python tests/verify.py`.
Evidence is in [evidence/](evidence/), with implemented features and remaining
scope recorded in [the feature ledger](feature-ledger.json).

This is a Linux terminal reference, not a claim of graphical or cross-platform
engine parity. Pixel sprites/sprite sheets, an external music manager, and
unverified platforms are tracked in the ledger rather than presented as shipped.

MIT. Thirsty-Lang is a separate pinned dependency.
