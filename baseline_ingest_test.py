"""Windows CLI integration tests for frame-based flattened ingest."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from cutlab import ffmpeg

HERE=Path(__file__).resolve().parent
SOURCE=HERE/"qa-av"/"preview.mp4"

class Baseline(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)

    def cli(self,*args,code=0):
        p=subprocess.run([sys.executable,str(HERE/"baseline_ingest.py"),*map(str,args)],capture_output=True,encoding="utf-8",
                         timeout=40,env=dict(os.environ,PYTHONIOENCODING="utf-8"))
        self.assertEqual(p.returncode,code,p.stderr)
        return json.loads(p.stdout) if code==0 else p.stderr

    def test_native_sample_table(self):
        a=self.cli("inspect", SOURCE)
        self.assertEqual((a["fps"],a["frames"],a["audio_tracks"]),(30,120,1))
        self.assertFalse(a["editable_original"])

    def test_select_and_stage_by_copy(self):
        selections=self.root/"sel.json"
        selections.write_text('{"spans":[[90,120],[30,40]]}',encoding="utf-8")
        out=self.root/"manifest.json"; tl=self.root/"cuts.json"
        info=self.cli("ingest", SOURCE, out, "--stage",self.root,"--selection",selections,"--timeline",tl)
        self.assertTrue(info["staged"])
        projected=json.loads(tl.read_text(encoding="utf-8"))
        self.assertEqual([(c["start"],c["end"]) for c in projected["clips"]],[(90,120),(30,40)])
        self.assertEqual(hashlib.sha256((self.root/SOURCE.name).read_bytes()).digest(),
                         hashlib.sha256(SOURCE.read_bytes()).digest())
        self.cli("ingest",SOURCE,out,code=2)

    def test_outside_range_rejected_before_write(self):
        picks=self.root/"bad.json"; picks.write_text('{"spans":[[0,121]]}',encoding="utf-8")
        out=self.root/"none.json"; tl=self.root/"none2.json"
        self.cli("ingest",SOURCE,out,"--selection",picks,"--timeline",tl,code=2)
        self.assertFalse(out.exists() or tl.exists())

    def test_sheet_captures_boundary(self):
        from PIL import Image
        preview=self.root/"sheet.png"
        result=self.cli("sheet",SOURCE,preview,"--start","29","--end","31","--step","1","--cols","2")
        self.assertEqual(result["thumbnail_frames"],[29,30])
        with Image.open(preview) as im:
            a=im.getpixel((111,75)); b=im.getpixel((327,75))
        self.assertGreater(a[0]-a[2],120)
        self.assertGreater(b[2]-b[0],120)

    def test_other_fps_refused(self):
        p=self.root/"other.mp4"
        subprocess.run([ffmpeg(),"-v","error","-f","lavfi","-i","color=blue:r=24:s=160x120","-t","1","-c:v","libx264",str(p)],check=True,timeout=30)
        self.assertIn("30fps constant",self.cli("inspect",p,code=2))

    def test_malformed_atom_refused(self):
        p=self.root/"bad.mp4";p.write_bytes(b"\x00\x00\x00\x7Fmoov"+b"\x00"*32)
        self.assertIn("invalid MP4 atom",self.cli("inspect",p,code=2))


if __name__=="__main__":
    unittest.main(verbosity=2)

