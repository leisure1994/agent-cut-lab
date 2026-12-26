import json, subprocess, sys, tempfile
from pathlib import Path
from cutlab import ffmpeg

def cli(*args, fail=False):
    p=subprocess.run([sys.executable,str(Path(__file__).with_name("formats.py")),*map(str,args)],capture_output=True,text=True,timeout=180)
    if fail:
        assert p.returncode==2, (args,p.stdout,p.stderr)
    else:
        assert p.returncode==0,(args,p.stdout,p.stderr)
        return json.loads(p.stdout)

def ff(*args):
    return subprocess.check_output([ffmpeg(),"-nostdin","-v","error",*map(str,args)],timeout=100)

def main():
    with tempfile.TemporaryDirectory() as d:
        d=Path(d); src=d/"master.mp4"; stem=d/"stem-in.wav"; alpha=d/"alpha-in.mov"
        ff("-f","lavfi","-i","testsrc2=s=640x360:r=24","-f","lavfi","-i","sine=frequency=220:sample_rate=44100","-t","0.5","-c:v","libx264","-c:a","aac",src)
        ff("-f","lavfi","-i","sine=frequency=700:sample_rate=44100","-t","0.5",stem)
        ff("-f","lavfi","-i","color=red@0.25:s=320x240:r=24,format=rgba","-t","0.125","-c:v","qtrle",alpha)
        receipts={}
        for f,ext in [("mp4","mp4"),("prores","mov"),("dnxhr","mov")]:
            out=d/f"{f}.{ext}"
            receipts[f]=cli("export",f,src,out)
            ff("-i",out,"-f","null","-")
        out=d/"4k.mp4"
        receipts["4k"]=cli("export","mp4",src,out,"--size","4k")
        assert receipts["4k"]["streams"][0]["width"]==3840
        assert receipts["4k"]["streams"][0]["height"]==2160
        assert "not-neural" in receipts["4k"]["scaling"]
        ff("-i",out,"-f","null","-")
        out=d/"vertical.mp4"
        receipts["vertical"]=cli("export","mp4",src,out,"--size","vertical")
        assert (receipts["vertical"]["streams"][0]["width"],receipts["vertical"]["streams"][0]["height"])==(1080,1920)
        ff("-i",out,"-f","null","-")
        out=d/"alpha.mov"
        receipts["alpha"]=cli("export","alpha",alpha,out)
        raw=ff("-i",out,"-frames:v","1","-pix_fmt","rgba","-f","rawvideo","-")[3::4]
        assert len(raw)==320*240 and 59<=min(raw)<=max(raw)<=68,(len(raw),min(raw),max(raw))
        out=d/"stem.wav"
        receipts["wav"]=cli("export","wav",stem,out)
        ff("-i",out,"-f","null","-")
        cues=d/"cues.json"; out=d/"captions.srt"
        cues.write_text(json.dumps([[0,250,"\u8bd5\u7247"],[250,498,"Cut"]]),encoding="utf8")
        receipts["srt"]=cli("srt",cues,out)
        assert "00:00:00,250 --> 00:00:00,498" in out.read_text(encoding="utf8")
        old=out.read_bytes(); cli("srt",cues,out,fail=True); assert out.read_bytes()==old
        out=d/"bad.mov"; cli("export","alpha",src,out,fail=True); assert not out.exists()
        cues.write_text(json.dumps([[0,251,"A"],[250,498,"B"]]),encoding="utf8")
        cli("srt",cues,d/"bad.srt",fail=True); assert not (d/"bad.srt").exists()
        for v in receipts.values(): v.pop("output")
        print(json.dumps({"pass":True,"negative_checks":3,"alpha_pixel_255":raw[0],"formats":receipts}))

if __name__=="__main__": main()



