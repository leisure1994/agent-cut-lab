import json, subprocess, sys, tempfile
from pathlib import Path

from cutlab import ffmpeg
from superres import model

def ff(*args):
    return subprocess.check_output([ffmpeg(),"-nostdin","-v","error",*map(str,args)],timeout=120)

def cli(*args,bad=False):
    p=subprocess.run([sys.executable,str(Path(__file__).with_name("superres.py")),*map(str,args)],capture_output=True,text=True,timeout=180)
    if bad:
        assert p.returncode==2,(p.stdout,p.stderr)
        return p.stderr
    assert p.returncode==0,(p.stdout,p.stderr)
    return json.loads(p.stdout)

def main(weights):
    cv,np,sr=model(weights)
    with tempfile.TemporaryDirectory() as d:
        d=Path(d); src=d/"source.mp4"; out=d/"neural.mp4"; vfr=d/"vfr.mp4"
        ff("-f","lavfi","-i","testsrc2=s=320x180:r=24,drawbox=x=144:y=74:w=32:h=32:color=white:t=fill:enable='between(n,6,8)'",
           "-f","lavfi","-i","aevalsrc=if(between(t\\,0.25\\,0.375)\\,0.45*sin(2*PI*700*t)\\,0):s=48000",
           "-t","0.75","-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac",src)
        report=cli(src,out,"--model",weights)
        assert report["audio"] and report["frames"]==18 and (report["width"],report["height"])==(640,360)
        raw=ff("-i",src,"-map","0:v:0","-frames:v","1","-pix_fmt","bgr24","-threads","1","-f","rawvideo","-")
        img=np.frombuffer(raw,dtype=np.uint8).reshape(180,320,3)
        learned=sr.upsample(img)
        baseline=cv.resize(img,(640,360),interpolation=cv.INTER_LANCZOS4)
        delta=np.abs(learned.astype(np.int16)-baseline.astype(np.int16))
        assert float(delta.mean())>0.25
        raw=ff("-i",out,"-map","0:v:0","-pix_fmt","gray","-threads","1","-f","rawvideo","-")
        assert len(raw)==640*360*18
        video=np.frombuffer(raw,dtype=np.uint8).reshape(18,360,640)
        flash=np.flatnonzero(video[:,172:188,312:328].mean(axis=(1,2))>238)
        assert flash.tolist()==[6,7,8],flash
        raw=ff("-i",out,"-map","0:a:0","-ac","1","-ar","48000","-f","f32le","-")
        audio=np.frombuffer(raw,dtype=np.float32)
        onset=np.flatnonzero(np.abs(audio)>0.15)[0]/48000
        assert abs(onset-flash[0]/24)<0.01,onset
        assert abs(len(audio)/48000-0.75)<0.022,len(audio)
        ff("-i",src,"-an","-vf","select='not(eq(n,2))'","-fps_mode","vfr","-c:v","libx264",vfr)
        assert "constant frame rate" in cli(vfr,d/"unsafe.mp4","--model",weights,bad=True)
        assert not (d/"unsafe.mp4").exists()
        assert "new .mp4" in cli(src,out,"--model",weights,bad=True)
        report.update(test="pass",mean_pixel_delta_vs_lanczos=round(float(delta.mean()),3),
                      flash_frames=flash.tolist(),audio_onset_seconds=round(onset,5))
        report.pop("output"); print(json.dumps(report))
if __name__=="__main__": main(Path(sys.argv[1]))

