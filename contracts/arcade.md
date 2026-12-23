# Arcade contract

The guest entry point is `src/tl_arcade/arcade.thirsty`. It receives one JSON line,
validates the request, computes the scene from initial state plus inputs, and
returns one JSON line. Physics, scene state, collisions, scoring, match logic,
sprite entity records and audio cue selection execute in native Thirsty-Lang.
Python validates the response before presenting it and provides the host
adapters for displaying glyphs, consuming input, and playing/WAV-encoding cues.

## Wire commands

Send a request to `tl-arcade frame` on standard input:

```json
{"scene":"platformer","actions":[{"key":"right"},{"key":"jump-right"}]}
```

Platformer accepts left/right/wait/jump/jump-left/jump-right. Shooter accepts
left/right/wait/fire. Puzzle accepts only a swap:
`{"key":"swap","x":1,"y":0,"u":1,"v":1}`. Coordinates are zero-based.
The guest rejects malformed action shapes, unknown scenes, off-board or
non-adjacent swaps, and more than 64 actions. Requests larger than 8192 bytes,
duplicate keys, invalid UTF-8/JSON and non-finite numbers are refused by the host.
The geometry self-check accepts only `{"scene":"geometry"}`.

A frame contains a scene, tick, status, score, cue, camera offset, viewport and
entity list; a scene-specific state object exposes useful data for local testing.
Each entity has an ID, position component and layered sprite component, emitted
for renderer queries. This compact ECS projection front-ends fixed scene systems;
it is not a public API for registering arbitrary entities or components. Input and
timing are deterministic from the same scene plus accepted actions; the wall
clock does not influence movement or collisions. AABB edge contact does not
overlap; circles touching at their radius sum do count. Mixed box/circle tests
measure the squared distance to the nearest point on the box. Grid-cell displacements,
gravity and velocity use integers, not a broadphase or general rigid-body solver.

Exit status is 0 for a rendered/replayed frame, 1 for a valid response refusing a
move or request, or 2 for a bad wire value, missing runtime, or failed/denied
guest execution. A lost scene is valid data, not a program error. Terminal users
can restart or quit at the end. Appending commands after a terminal game frame
does not advance the simulation.

## Host boundaries

`arcade.tarl` denies by default. Python calls only the pinned guest CLI found on
the local PATH, accepts only fixed presentation shapes, constrains rendered
glyphs and known audio cues, and never interprets user input as code. ffplay
receives only generated WAV bytes through a local pipe when user-enabled.
The reference exercises terminal input/output and optional SDL dummy playback.
It does not represent general process sandboxing or control someone else's
device. Pixel sprite atlases, full audio mixing/track management, externally
pluggable systems, and other hosts are outside this verified build.

## Audio adapter

`tl-arcade host-registration` gives the HAP-1 registration. A fixed cue is
bounded to 24576 bytes and five seconds to submit to the local audio player.
The internal call binds the grant, cue, policy, payload and adapter hashes.
`--audio` is required before a player can start. The adapter returns a scoped
receipt and does not write a durable audit log for local play. COMMITTED means
WAV bytes were submitted to the local player; this does not attest audible
playback. The SDL dummy test verifies that the player can decode and finish.
