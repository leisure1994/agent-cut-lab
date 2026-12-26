"""Run with the optional OTIO SDK on PYTHONPATH: python exchange_test.py."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import opentimelineio as o

HERE = Path(__file__).resolve().parent


class Exchange(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.d = Path(self.temp.name)
        self.root = self.d / "media assets"
        self.root.mkdir()
        for file in ("A take.mp4", "\u6837\u7247 B.mp4"):
            (self.root / file).write_bytes(b"dummy path fixture")
        self.src = self.d / "original.json"
        self.doc = dict(schema="cutlab-1", fps=30, revision=12, clips=[
            dict(id="shot_a", asset="A take.mp4", start=3, end=29, limit=100, locked=True),
            dict(id="shot_b", asset="\u6837\u7247 B.mp4", start=40, end=63, limit=113, locked=False)])
        self.src.write_text(json.dumps(self.doc), encoding="utf-8")
        self.out = self.d / "test.otio"
        self.dest = self.d / "returned.json"

    def cli(self, *args, success=True):
        result = subprocess.run([sys.executable, str(HERE / "exchange.py"), *map(str,args)],
                                capture_output=True, text=True, encoding="utf-8", timeout=20,
                                env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual(result.returncode, 0 if success else 2, result.stderr)
        return result.stdout if success else result.stderr

    def external(self):
        self.cli("export", self.src, self.root, self.out)
        return o.adapters.read_from_file(str(self.out))

    def altered(self, tl, expected):
        p = self.d / "altered.otio"
        o.adapters.write_to_file(tl, str(p))
        err = self.cli("import", p, self.root, self.dest, success=False)
        self.assertIn(expected, err)
        self.assertFalse(self.dest.exists())

    def test_round_trip(self):
        tl = self.external()
        self.assertEqual([x.kind for x in tl.tracks], ["Video", "Audio"])
        self.assertEqual(tl.duration().value, 49)
        self.assertEqual(tl.tracks[0][0].source_range.start_time.value, 3)
        self.assertTrue(tl.tracks[1][1].media_reference.target_url.startswith("file:///"))
        self.assertEqual(json.loads(self.cli("inspect", self.out, self.root))["frames"], 49)
        self.cli("import", self.out, self.root, self.dest)
        self.assertEqual(json.loads(self.dest.read_text(encoding="utf-8")), self.doc)
        self.cli("import", self.out, self.root, self.dest, success=False)
        self.cli("export", self.src, self.root, self.out, success=False)

    def test_external_no_custom_metadata(self):
        self.external()
        # Emulate a basic external author: relative local reference and no edit-engine metadata.
        tl = o.adapters.read_from_file(str(self.out))
        tl.metadata.clear()
        for tr in tl.tracks:
            for i, c in enumerate(tr):
                c.metadata.clear()
                c.media_reference.target_url = self.doc["clips"][i]["asset"]
        other = self.d / "external.otio"
        o.adapters.write_to_file(tl, str(other))
        self.cli("import", other, self.root, self.dest)
        t = json.loads(self.dest.read_text(encoding="utf-8"))
        self.assertEqual(t["revision"], 0)
        self.assertEqual(t["clips"][1]["asset"], self.doc["clips"][1]["asset"])
        self.assertFalse(t["clips"][0]["locked"])

    def test_three_tracks(self):
        tl = self.external()
        tl.tracks.append(o.schema.Track(kind=o.schema.TrackKind.Audio))
        self.altered(tl, "identically cut sync audio track")

    def test_effect_is_refused(self):
        tl = self.external()
        tl.tracks[0][0].effects.append(o.schema.LinearTimeWarp(time_scalar=2))
        self.altered(tl, "retimes")

    def test_transition_is_refused(self):
        tl = self.external()
        rt = o.opentime.RationalTime(4, 30)
        tl.tracks[0].insert(1, o.schema.Transition(in_offset=rt, out_offset=rt))
        self.altered(tl, "transitions")

    def test_mismatch_is_refused(self):
        tl = self.external()
        tl.tracks[1][0].source_range = o.opentime.TimeRange(o.opentime.RationalTime(6,30),o.opentime.RationalTime(26,30))
        self.altered(tl, "same sources, cuts")

    def test_remote_is_refused(self):
        tl = self.external()
        tl.tracks[0][0].media_reference.target_url = "https://example.invalid/remote.mp4"
        self.altered(tl, "only local media")

    def test_path_escape_is_refused(self):
        tl = self.external()
        tl.tracks[0][0].media_reference.target_url = "../escape.mp4"
        self.altered(tl, "inside root")

    def test_timing_is_refused(self):
        tl = self.external()
        tl.tracks[0][0].source_range = o.opentime.TimeRange(o.opentime.RationalTime(3,24),o.opentime.RationalTime(26,24))
        self.altered(tl, "only explicit 30fps")



    def test_real_mp4_timeline_decode(self):
        # Use two existing project-generated A/V MP4s and compare decoded video+audio.
        from cutlab import ffmpeg
        try:
            ff = ffmpeg()
        except ValueError as exc:
            self.skipTest(str(exc))
        media = HERE / "qa-av"
        if not all((media / k).is_file() for k in ("red.mp4", "blue.mp4")):
            self.skipTest("project audio/video fixtures not included")
        import shutil
        for original, renamed in zip(("red.mp4", "blue.mp4"), (c["asset"] for c in self.doc["clips"])):
            shutil.copyfile(media / original, self.root / renamed)
        self.external()
        self.cli("import", self.out, self.root, self.dest)
        hashes = []
        for i, path in enumerate((self.src, self.dest)):
            p = self.d / f"render{i}.mp4"
            subprocess.run([sys.executable, str(HERE / "cutlab.py"), "preview", str(path), str(self.root), str(p)],
                           check=True, capture_output=True, timeout=40)
            hashes.append(subprocess.check_output([ff, "-nostdin", "-v", "error", "-i", str(p),
                                                    "-map", "0:v:0", "-map", "0:a:0",
                                                    "-f", "framemd5", "-"], timeout=40))
        self.assertEqual(*hashes)


if __name__ == "__main__":
    unittest.main(verbosity=2)


