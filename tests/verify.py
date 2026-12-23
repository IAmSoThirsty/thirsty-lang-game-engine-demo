"""Exercise a real installed or source CLI, including a Linux pseudo terminal."""
from __future__ import annotations

import errno
import io
import json
import os
from pathlib import Path
import pty
import select
import shutil
import subprocess
import sys
import time
import unittest
import wave

ROOT = Path(__file__).resolve().parents[1]
APP = ([str(Path(sys.executable).parent / "tl-arcade")] if os.environ.get("ARCADE_INSTALLED")
       else [sys.executable, "-m", "tl_arcade.cli"])
CASES = json.loads((ROOT / "fixtures/cases.json").read_text())


class Terminal:
    def __init__(self, scene):
        self.master, slave = pty.openpty()
        try:
            self.proc = subprocess.Popen([*APP, "play", scene], stdin=slave, stdout=slave, stderr=slave)
        finally:
            os.close(slave)
        self.pending = b""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        try:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(timeout=5)
        finally:
            os.close(self.master)

    def send(self, data):
        os.write(self.master, data)

    def read_to(self, marker):
        limit = time.monotonic() + 35
        while marker not in self.pending:
            remaining = limit - time.monotonic()
            if remaining <= 0 or not select.select([self.master], [], [], remaining)[0]:
                raise AssertionError(f"missing {marker!r} from {self.pending[-1600:]!r}")
            try:
                chunk = os.read(self.master, 4096)
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                chunk = b""
            if not chunk:
                raise AssertionError(f"terminal closed before {marker!r}: {self.pending[-1600:]!r}")
            self.pending += chunk
        end = self.pending.index(marker) + len(marker)
        value, self.pending = self.pending[:end], self.pending[end:]
        return value


class Verify(unittest.TestCase):
    def cli(self, *args, data=b"", expected=0, env=None):
        result = subprocess.run([*APP, *args], input=data, capture_output=True, check=False, timeout=55, env=env)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def frame(self, scene, actions, expected=0):
        return json.loads(self.cli("frame", data=json.dumps({"scene":scene,"actions":actions}).encode(), expected=expected).stdout)

    def test_01_geometry(self):
        result = json.loads(self.cli("frame", data=b'{"scene":"geometry"}').stdout)
        self.assertEqual(result.pop("outcome"), "ok")
        self.assertEqual(result, CASES["geometry"])

    def test_02_platform(self):
        result = json.loads(self.cli("replay", "platformer", "--json").stdout)
        self.assertEqual(result["status"], "won")
        self.assertEqual({k:result[k] for k in ("tick","score")}, CASES["winning"]["platformer"])
        self.assertTrue(result["state"]["gem"])
        self.assertGreater(result["camera"], 0)
        loss = self.frame("platformer", [{"key":"right"}] * 8)
        self.assertEqual(loss["status"], "lost")
        self.assertGreater(loss["state"]["y"], 9)

    def test_03_shooter(self):
        result = json.loads(self.cli("replay", "shooter", "--json").stdout)
        self.assertEqual(result["status"], "won")
        self.assertEqual({k:result[k] for k in ("tick","score")}, CASES["winning"]["shooter"])
        self.assertEqual(result["state"]["active"], [False, False, False])
        self.assertEqual(self.frame("shooter", [{"key":"wait"}] * 56)["status"], "lost")

    def test_04_puzzle(self):
        result = json.loads(self.cli("replay", "puzzle", "--json").stdout)
        self.assertEqual(result["status"], "won")
        self.assertEqual({k:result[k] for k in ("tick","score")}, CASES["winning"]["puzzle"])
        before = self.frame("puzzle", [])
        refused = self.frame("puzzle", [{"key":"swap", "x":0, "y":0, "u":0, "v":3}], 1)
        self.assertEqual(refused["reason"], "nonadjacent_swap")
        after = self.frame("puzzle", [{"key":"swap", "x":0, "y":0, "u":1, "v":0}])
        self.assertEqual((after["state"]["tiles"], after["tick"], after["score"]), (before["state"]["tiles"], 0, 0))

    def test_05_replay_exact(self):
        one = self.cli("replay", "shooter", "--json").stdout
        two = self.cli("replay", "shooter", "--json").stdout
        self.assertEqual(one, two)
        result = json.loads(one)
        self.assertTrue(all(set(e) == {"id", "position", "sprite"} for e in result["entities"]))

    def test_06_bounds(self):
        self.assertEqual(self.frame("shooter", [{"key":"wait"}] * 65, 1)["reason"], "invalid_actions")
        self.assertEqual(self.frame("platformer", [{"key":"unknown"}], 1)["reason"], "invalid_platform_action")
        self.cli("frame", data=b" " * 8193, expected=2)
        self.cli("frame", data=b'{"scene":"puzzle","scene":"shooter"}', expected=2)
        self.cli("play", "platformer", expected=2)

    def test_07_governance_refusal(self):
        from tl_arcade import cli
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        runtime = cli.Runtime()
        with TemporaryDirectory() as temp:
            temp = Path(temp)
            shutil.copyfile(cli.ROOT / "arcade.thirsty", temp / "arcade.thirsty")
            (temp / "arcade.tarl").write_text('when action == "import" and target == "thirst::json" => ALLOW\n'
                                            'when action == "import" and target == "thirst::collections" => ALLOW\n'
                                            'when action == "read" and target == "stdin" => ALLOW\n'
                                            'when true => DENY\n')
            with patch.object(cli, "ROOT", temp):
                with self.assertRaisesRegex(cli.Refused, "guest_denied_or_failed"):
                    runtime.frame({"scene":"geometry"})
            deny = subprocess.run([runtime.exe, "run", "--policy", str(temp / "arcade.tarl"), str(temp / "arcade.thirsty")],
                                  input=b'{"scene":"geometry"}\n', capture_output=True, check=False, timeout=30)
            self.assertEqual(deny.returncode, 2, deny.stderr)
            self.assertEqual(deny.stdout, b"")
            self.assertIn(b"proof: verdict=DENY", deny.stderr)

    def test_08_terminal_keyboard_and_render(self):
        with Terminal("platformer") as terminal:
            self.assertIn(b"platformer", terminal.read_to(b"tick 0"))
            terminal.send(b"l")
            self.assertIn(b"score 0", terminal.read_to(b"tick 1"))
            terminal.read_to(b"&")
            terminal.send(b"r")
            self.assertIn(b"PLAYING", terminal.read_to(b"tick 0"))
            terminal.send(b"q")
            self.assertEqual(terminal.proc.wait(timeout=6), 0)

    def test_09_terminal_mouse(self):
        with Terminal("puzzle") as terminal:
            terminal.read_to(b"tick 0")
            terminal.send(b"\x1b[<0;3;4M")
            terminal.read_to(b"selected 1,0")
            terminal.send(b"\x1b[<0;3;5M")
            self.assertIn(b"score 3", terminal.read_to(b"tick 1"))
            terminal.send(b"q")
            self.assertEqual(terminal.proc.wait(timeout=6), 0)

    def test_10_audio(self):
        from tl_arcade.cli import Audio
        import jsonschema
        schema = json.loads((ROOT / "contracts/host-adapter.schema.json").read_text())
        def verify(which, instance):
            jsonschema.Draft202012Validator({**schema, "$ref": "#/$defs/" + which}).validate(instance)
        verify("register", json.loads(self.cli("host-registration").stdout))
        off = Audio(False)
        refusal = off.emit("win")
        verify("receipt", refusal)
        self.assertEqual((refusal["verdict"], refusal["effect_state"]), ("DENY", "NOT_EXECUTED"))
        self.assertIsNone(off.process)
        raw = self.cli("audio-wav", "win").stdout
        with wave.open(io.BytesIO(raw), "rb") as rec:
            self.assertEqual((rec.getnchannels(),rec.getframerate(),rec.getsampwidth(),rec.getnframes()),
                             (1,16000,2,3840))
            self.assertNotEqual(rec.readframes(3840), b"\0" * 7680)
        self.assertIsNotNone(shutil.which("ffplay"), "ffplay required for SDL dummy audio smoke")
        old = os.environ.get("SDL_AUDIODRIVER")
        os.environ["SDL_AUDIODRIVER"] = "dummy"
        audio = Audio(True)
        try:
            receipt = audio.emit("win")
            verify("receipt", receipt)
            self.assertEqual((receipt["verdict"], receipt["effect_state"]), ("ALLOW", "COMMITTED"))
            self.assertIsNotNone(audio.process)
            self.assertEqual(audio.process.wait(timeout=7), 0)
        finally:
            audio.close()
            if old is None:
                os.environ.pop("SDL_AUDIODRIVER", None)
            else:
                os.environ["SDL_AUDIODRIVER"] = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
