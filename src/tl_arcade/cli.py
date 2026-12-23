"""Bounded host for the Thirsty-Lang Arcade guest."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import select
import shutil
import struct
import subprocess
import sys
import termios
import time
import tty
import uuid
import wave

ROOT = Path(__file__).resolve().parent
SCENES = ("platformer", "shooter", "puzzle")
LIMIT = 64
CAP = 8192
AUDIO_CAP = 24_576
AUDIO_DEADLINE = 5
CUES = {"jump": (523, 659), "fire": (330, 440), "clear": (440, 550, 660),
        "win": (523, 659, 784), "loss": (220, 165, 110),
        "theme": (262, 330, 392, 330, 294, 349, 440, 392)}
COLORS = {"R": 31, "G": 32, "B": 34, "W": 35, "w": 35, "@": 36, "&": 36, "*": 33, "+": 33}
CONTROLS = {
    "platformer": "h/l left/right, space jump, H/L jump while moving, . wait",
    "shooter": "h/l left/right, space fire, . wait",
    "puzzle": "mouse picks two nearby tiles; h/j/k/l + space also works",
}


class Refused(Exception):
    """The candidate engine did not provide a verified response."""


def unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate object key")
        out[key] = value
    return out


def nonfinite(_):
    raise ValueError("nonfinite value")


def decode(data):
    return json.loads(data, object_pairs_hook=unique, parse_constant=nonfinite)


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


class Runtime:
    def __init__(self):
        self.exe = shutil.which("thirsty")
        if not self.exe:
            raise Refused("thirsty_not_on_path")
        v = self.call(["--version"])
        if v.returncode or v.stderr or v.stdout != b"Thirsty-Lang 0.9.25\n":
            raise Refused("thirsty_version_required")

    def call(self, args, data=b""):
        try:
            return subprocess.run([self.exe, *args], input=data, capture_output=True, check=False, timeout=25)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Refused("guest_unavailable") from exc

    def frame(self, request):
        try:
            body = encoded(request) + b"\n"
            if len(body) > CAP:
                raise Refused("request_too_large")
            run = self.call(["run", "--policy", str(ROOT / "arcade.tarl"), "--authority", "local-arcade",
                             "--max-stdin-bytes", str(CAP), "--max-stdout-bytes", "16384",
                             "--max-steps", "180000", str(ROOT / "arcade.thirsty")], body)
            if run.returncode or run.stderr or len(run.stdout) > 16384:
                raise Refused("guest_denied_or_failed")
            value = decode(run.stdout)
            validate(value, request.get("scene") if type(request) is dict else None)
            return value
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise Refused("invalid_wire_data") from exc


def check(cond):
    if not cond:
        raise Refused("invalid_guest_response")


def validate(f, scene):
    # Consume only known presentation shapes. Never render raw guest strings.
    check(type(f) is dict and "outcome" in f)
    if f["outcome"] == "deny":
        check(set(f) == {"outcome", "reason"} and type(f["reason"]) is str
              and re.fullmatch(r"[a-z_]{1,40}", f["reason"]) is not None)
        return
    check(f["outcome"] == "ok")
    if scene == "geometry":
        keys = {"aabb_overlap", "aabb_edge", "circle_touch", "circle_apart", "mixed_touch", "mixed_apart"}
        check(set(f) == keys | {"outcome"} and all(type(f[k]) is bool for k in keys))
        return
    check(scene in SCENES and f.keys() == {"outcome", "scene", "tick", "status", "score", "cue", "camera", "size", "entities", "state"})
    check(f["scene"] == scene and f["status"] in ("playing", "won", "lost") and f["cue"] in (*CUES, "quiet"))
    check(type(f["tick"]) is int and 0 <= f["tick"] <= LIMIT and type(f["score"]) is int and 0 <= f["score"] <= 64)
    check(f["size"] == ([4, 4] if scene == "puzzle" else [18, 10]))
    check(type(f["camera"]) is int and 0 <= f["camera"] <= 10 and type(f["state"]) is dict)
    check(type(f["entities"]) is list and len(f["entities"]) <= 128)
    ids = set()
    for ent in f["entities"]:
        check(type(ent) is dict and set(ent) == {"id", "position", "sprite"})
        key = ent["id"]
        check(type(key) is str and re.fullmatch(r"[a-z0-9-]{1,32}", key) is not None and key not in ids)
        ids.add(key)
        pos, spr = ent["position"], ent["sprite"]
        check(type(pos) is dict and set(pos) == {"x", "y"}
              and all(type(n) is int and -64 <= n <= 64 for n in pos.values()))
        check(type(spr) is dict and set(spr) == {"z", "frames"} and type(spr["z"]) is int and 0 <= spr["z"] <= 8)
        check(type(spr["frames"]) is list and len(spr["frames"]) == 2
              and all(type(c) is str and len(c) == 1 and c in "@&#*+^FfWw|:ARGB" for c in spr["frames"]))


def draw(frame, *, color=False, note=""):
    w, h = frame["size"]
    grid = [[" "] * w for _ in range(h)]
    for ent in sorted(frame["entities"], key=lambda e: (e["sprite"]["z"], e["id"])):
        x, y = ent["position"]["x"] - frame["camera"], ent["position"]["y"]
        if 0 <= x < w and 0 <= y < h:
            char = ent["sprite"]["frames"][frame["tick"] % 2]
            grid[y][x] = f"\x1b[{COLORS[char]}m{char}\x1b[0m" if color and char in COLORS else char
    border = "+" + "-" * w + "+"
    body = "\n".join("|" + "".join(row) + "|" for row in grid)
    return (f"Thirsty Arcade / {frame['scene']} | {frame['status'].upper()} | score {frame['score']} | tick {frame['tick']}\n"
            + CONTROLS[frame["scene"]] + " | r restart, q quit\n"
            + border + "\n" + body + "\n" + border + "\n"
            + (note + "\n" if note else ""))


def wav_for(cue):
    # Short generated tone assets; no bundled third-party samples.
    rate, samples = 16000, bytearray()
    for freq in CUES[cue]:
        n = rate * 8 // 100
        for i in range(n):
            amp = 5200 * min(i, n - 1 - i, 128) // 128
            samples.extend(struct.pack("<h", amp if (i * freq * 2 // rate) % 2 else -amp))
    out = BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        w.writeframes(samples)
    return out.getvalue()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def registration():
    return {"schema": "HAP-1", "adapter_id": "tl-arcade-audio", "adapter_version": "0.1.0",
            "host_profile": "linux-local-terminal", "owner": "Thirsty's Projects LLC",
            "adapter_sha256": sha(Path(__file__).read_bytes()),
            "declared_capabilities": [{"capability_id": "submit-local-cue", "action": "play",
                                      "resource_selector": "arcade:audio/local/[bundled cue]",
                                      "input_schema_ref": "contracts/arcade.md#audio-adapter",
                                      "output_schema_ref": "contracts/host-adapter.schema.json#/$defs/receipt",
                                      "max_bytes": AUDIO_CAP, "timeout_ms": AUDIO_DEADLINE * 1000,
                                      "effect_class": "execute"}]}


class Audio:
    def __init__(self, enabled):
        self.exe = shutil.which("ffplay") if enabled else None
        self.granted = enabled
        self.process = None
        if enabled and not self.exe:
            raise Refused("ffplay_required_for_audio")

    def close(self):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait()
            if self.process.stdin is not None and not self.process.stdin.closed:
                self.process.stdin.close()
            self.process = None

    def emit(self, cue):
        if cue == "quiet":
            return None
        known = cue in CUES
        payload = wav_for(cue) if known else b""
        start = datetime.now(timezone.utc)
        call = {"request_id": str(uuid.uuid4()), "adapter_id": "tl-arcade-audio",
                "capability_id": "submit-local-cue", "action": "play",
                "canonical_resource": f"arcade:audio/local/{cue if known else 'unknown'}",
                "authority_ref": "cli-play-audio" if self.granted else "not-granted",
                "adapter_sha256": registration()["adapter_sha256"], "input_sha256": sha(payload),
                "policy_sha256": sha((ROOT / "arcade.tarl").read_bytes()),
                "corpus_id": "TL0925-C1",
                "deadline_utc": (start + timedelta(seconds=AUDIO_DEADLINE)).isoformat()}
        def receipt(verdict, reason, effect):
            return {**{k: v for k, v in call.items() if k not in ("corpus_id", "deadline_utc")},
                    "schema": "HAP-1", "verdict": verdict, "reason_code": reason,
                    "decided_at_utc": start.isoformat(), "effect_state": effect, "audit_ref": None}
        if not self.granted:
            return receipt("DENY", "audio_not_granted", "NOT_EXECUTED")
        if not known or len(payload) > AUDIO_CAP:
            return receipt("DENY", "audio_out_of_scope", "NOT_EXECUTED")
        stop = time.monotonic() + AUDIO_DEADLINE
        try:
            self.close()
            if time.monotonic() >= stop:
                return receipt("DENY", "audio_deadline", "NOT_EXECUTED")
            self.process = subprocess.Popen([self.exe, "-autoexit", "-nodisp", "-loglevel", "error",
                                             "-f", "wav", "-i", "pipe:0"], stdin=subprocess.PIPE,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            assert self.process.stdin is not None
            pipe = self.process.stdin.fileno()
            os.set_blocking(pipe, False)
            view = memoryview(payload)
            while view:
                remaining = stop - time.monotonic()
                if remaining <= 0 or not select.select([], [pipe], [], remaining)[1]:
                    self.close()
                    return receipt("ALLOW", "audio_submit_timeout", "FAILED")
                view = view[os.write(pipe, view):]
            self.process.stdin.close()
        except OSError:
            self.close()
            return receipt("ALLOW", "audio_unavailable", "FAILED")
        # The effect is submission to the local player, not audible playback.
        return receipt("ALLOW", "cue_submitted", "COMMITTED")


def read_event(fd):
    first = os.read(fd, 1)
    if not first:
        return "q"
    if first != b"\x1b":
        return first.decode("ascii", errors="ignore")
    # Bounded SGR mouse or arrow sequence. A standalone Escape quits.
    seq = bytearray(first)
    while len(seq) < 24 and select.select([fd], [], [], 0.06)[0]:
        seq.extend(os.read(fd, 1))
        if bytes(seq) in (b"\x1b[A", b"\x1b[B", b"\x1b[C", b"\x1b[D"):
            return {65: "k", 66: "j", 67: "l", 68: "h"}[seq[-1]]
        if re.fullmatch(rb"\x1b\[<\d+;\d+;\d+[mM]", seq):
            if seq[3:4] == b"0" and seq.endswith(b"M"):
                _, mx, my = (int(x) for x in bytes(seq[3:-1]).split(b";"))
                return (mx - 2, my - 4)
            return None
    return "q" if len(seq) == 1 else None


def play(runtime, scene, with_audio, stdin, stdout):
    if not stdin.isatty() or not stdout.isatty():
        raise Refused("play_requires_terminal")
    audio = Audio(with_audio)
    fd = stdin.fileno()
    orig = termios.tcgetattr(fd)
    actions = []
    cursor = (0, 0)
    selected = None
    note = ""
    try:
        tty.setcbreak(fd)
        stdout.write("\x1b[?1049h\x1b[?25l\x1b[?1000h\x1b[?1006h")
        frame = runtime.frame({"scene": scene, "actions": actions})
        audio_status = audio.emit("theme")
        if with_audio and audio_status and audio_status["effect_state"] == "FAILED":
            note = "Audio cue could not be submitted."
        while True:
            display = note
            if scene == "puzzle":
                display += f" Cursor {cursor[0]},{cursor[1]}"
                if selected is not None:
                    display += f" | selected {selected[0]},{selected[1]}"
            stdout.write("\x1b[H\x1b[2J" + draw(frame, color=True, note=display))
            stdout.flush()
            event = read_event(fd)
            if event == "q":
                return 0
            if event == "r":
                actions, cursor, selected, note = [], (0, 0), None, ""
                frame = runtime.frame({"scene": scene, "actions": actions})
                continue
            if frame["status"] != "playing":
                note = "Restart or quit."
                continue
            from_event = None
            if scene == "puzzle":
                if isinstance(event, tuple):
                    if not all(0 <= i < 4 for i in event):
                        continue
                    cursor, event = event, " "
                directions = {"h": (-1, 0), "j": (0, 1), "k": (0, -1), "l": (1, 0)}
                if event in directions:
                    dx, dy = directions[event]
                    cursor = (min(3, max(0, cursor[0] + dx)), min(3, max(0, cursor[1] + dy)))
                elif event == " ":
                    if selected is None:
                        selected = cursor
                    else:
                        from_event = {"key": "swap", "x": selected[0], "y": selected[1], "u": cursor[0], "v": cursor[1]}
                        selected = None
            else:
                keys = {"h": "left", "l": "right", ".": "wait",
                        " ": "fire" if scene == "shooter" else "jump"}
                if scene == "platformer":
                    keys.update(H="jump-left", L="jump-right")
                if event in keys:
                    from_event = {"key": keys[event]}
            if from_event is None:
                continue
            if len(actions) >= LIMIT:
                note = "Replay limit reached. Restart or quit."
                continue
            result = runtime.frame({"scene": scene, "actions": [*actions, from_event]})
            if result["outcome"] == "deny":
                note = "Move refused: " + result["reason"]
                continue
            if scene == "puzzle" and result["state"].get("notice") == "no_match":
                note = "No match. Nothing moved."
                continue
            actions.append(from_event)
            frame, note = result, ""
            audio_status = audio.emit(frame["cue"])
            if with_audio and audio_status and audio_status["effect_state"] == "FAILED":
                note = "Audio cue could not be submitted."
    finally:
        audio.close()
        termios.tcsetattr(fd, termios.TCSADRAIN, orig)
        stdout.write("\x1b[?1006l\x1b[?1000l\x1b[?25h\x1b[?1049l")
        stdout.flush()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Thirsty-Lang Arcade (local play or deterministic replay)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for cmd in ("play", "replay"):
        p = sub.add_parser(cmd)
        p.add_argument("scene", choices=SCENES)
        if cmd == "play":
            p.add_argument("--audio", action="store_true")
        else:
            p.add_argument("--json", action="store_true")
    sub.add_parser("host-registration", help="Describe the local audio adapter.")
    sub.add_parser("frame", help="Evaluate an engine JSON request from stdin.")
    audio = sub.add_parser("audio-wav", help="Write a generated WAV cue to stdout.")
    audio.add_argument("cue", choices=tuple(CUES))
    args = parser.parse_args(argv)
    try:
        if args.cmd == "host-registration":
            sys.stdout.buffer.write(encoded(registration()) + b"\n")
            return 0
        if args.cmd == "audio-wav":
            sys.stdout.buffer.write(wav_for(args.cue))
            return 0
        runtime = Runtime()
        if args.cmd == "play":
            return play(runtime, args.scene, args.audio, sys.stdin, sys.stdout)
        if args.cmd == "replay":
            values = decode((ROOT / "replays.json").read_bytes())[args.scene]
            actions = [{"key": value} if type(value) is str else value for value in values]
            result = runtime.frame({"scene": args.scene, "actions": actions})
            if result["outcome"] != "ok" or result["status"] != "won":
                raise Refused("shipped_replay_not_won")
            if args.json:
                sys.stdout.buffer.write(encoded(result) + b"\n")
            else:
                print(draw(result), end="")
            return 0
        data = sys.stdin.buffer.read(CAP + 1)
        if len(data) > CAP:
            raise Refused("request_too_large")
        result = runtime.frame(decode(data))
        sys.stdout.buffer.write(encoded(result) + b"\n")
        return 0 if result["outcome"] == "ok" else 1
    except (Refused, ValueError, UnicodeError, RecursionError) as exc:
        reason = str(exc) if isinstance(exc, Refused) else "invalid_wire_data"
        print(f"arcade: {reason}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
