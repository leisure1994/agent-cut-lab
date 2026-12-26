
import json, shutil, subprocess, sys, tempfile
from pathlib import Path
from cutlab import ffmpeg
from assetindex import conform, srt_parse
h=Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as d:
    root=Path(d)
    q=subprocess.run([ffmpeg(),"-v","error","-f","lavfi","-i","color=black:s=320x180:r=30:d=1",
    "-f","lavfi","-i","color=white:s=320x180:r=30:d=1","-filter_complex","concat=n=2:v=1:a=0",
    "-c:v","libx264",str(root/"cut.mp4")],check=True)
    def cli(*args):
        proc=subprocess.run([sys.executable,str(h/"assetindex.py"),*map(str,args)],check=True,capture_output=True)
        return json.loads(proc.stdout)
    a=cli("visual",root,"cut.mp4",60)
    assert a["events"]==[30],a
    t={"schema":"cutlab-1","fps":30,"revision":0,"clips":[
        {"id":"take","asset":"cut.mp4","start":30,"end":60,"limit":60,"locked":False}]}
    (root/"take.srt").write_text("1\n00:00:00,800 --> 00:00:01,500\nLine crosses cut\n\n2\n00:00:01,700 --> 00:00:02,500\nTail\n",encoding="utf8")
    (root/"map.json").write_text(json.dumps({"cut.mp4":"take.srt"}))
    (root/"shot.json").write_text(json.dumps(t))
    assert cli("conform",root/"shot.json",root/"map.json",root/"out.srt")["cues"]==2
    c=srt_parse(root/"out.srt")
    assert [(x["start_ms"],x["end_ms"]) for x in c]==[(0,500),(700,1000)]
    # Compared with exact cut frames and a long-gap seek across several GOPs.
    from assetindex import contact, _indexed_contact
    from io import BytesIO
    from PIL import Image
    subprocess.run([ffmpeg(),"-v","error","-f","lavfi","-i","color=black:s=320x180:r=30:d=3",
    "-f","lavfi","-i","color=white:s=320x180:r=30:d=4","-filter_complex","concat=n=2:v=1:a=0",
    "-c:v","libx264","-g","30",str(root/"long.mp4")],check=True)
    ns=[0,1,89,90,91,209]
    jpg=_indexed_contact(root/"long.mp4",ns)
    assert jpg and contact(root,"long.mp4",ns)==jpg
    img=Image.open(BytesIO(jpg))
    assert img.size==(908,342) and all((img.getpixel((152+302*(i%3),86+170*(i//3)))[0]>230)==(n>=90) for i,n in enumerate(ns))
    for bad in [[210],[-1],[1,1],[2,1],[],list(range(10))]:
        try:contact(root,"long.mp4",bad)
        except ValueError:pass
        else:raise AssertionError(bad)
    subprocess.run([ffmpeg(),"-v","error","-f","lavfi","-i","color=white:s=180x320:r=24:d=1",
      "-c:v","libx264",str(root/"other.mp4")],check=True)
    assert _indexed_contact(root/"other.mp4",[2,7,21]) is None
    fallback=contact(root,"other.mp4",[2,7,21])
    assert Image.open(BytesIO(fallback)).getpixel((152,86))[0]>230
    print(json.dumps({"ok":True,"detected_frame":30,"retimed_cues":[[0,500],[700,1000]]}))

