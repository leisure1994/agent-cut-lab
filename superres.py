"""Opt-in local CPU FSRCNN x2 preview, not a replacement for original media."""
import argparse, json, os, re, subprocess, sys, tempfile, time
from fractions import Fraction
from pathlib import Path
from cutlab import ffmpeg
from formats import POLICY, check, destination, first, local, probe, run

RATES=tuple(map(Fraction,("24","25","30","50","60","24000/1001","30000/1001","60000/1001")))
CAP=450

def inspect(src,cap=CAP):
    report=probe(src)
    v=first(report,"video")
    check(v and sum(s["codec_type"]=="video" for s in report["streams"])==1,"requires exactly one picture stream")
    check(sum(s["codec_type"]=="audio" for s in report["streams"])<=1,"select the desired audio track first")
    w,h=v["width"],v["height"]
    check(32<=w<=1920 and 32<=h<=1080 and w%2==0 and h%2==0,"requires even dimensions from 32x32 through 1920x1080")
    check(v.get("pix_fmt") in ("yuv420p","yuv422p","yuv444p","yuvj420p","yuvj422p","yuvj444p"),"requires 8-bit SDR YUV, no alpha")
    cmd=[ffmpeg(),"-nostdin","-hide_banner","-loglevel","info","-xerror","-threads","2",*POLICY,
         "-noautorotate","-i",src,"-map","0:v:0","-an","-frames:v",cap+1,"-fps_mode","passthrough",
         "-enc_time_base","demux","-threads","1","-f","framecrc","-"]
    result=run(cmd)
    info=result.stderr.split("Stream mapping:")[0].lower()
    check(not any(token in info for token in ("bt2020","smpte2084","arib-std-b67","displaymatrix","rotation of","rotate","top first","bottom first")),"requires unrotated progressive SDR source")
    sar=re.search(r"#sar 0: (\d+)/(\d+)",result.stdout)
    check(sar and sar[1]==sar[2],"requires square pixel source")
    m=re.search(r"#tb 0: (\d+/\d+)",result.stdout)
    check(m,"missing media clocks")
    tb=Fraction(m[1])
    rows=[list(map(lambda z:int(z.strip()),x.split(",")[1:4])) for x in result.stdout.splitlines() if x and x[0].isdigit()]
    n=len(rows)
    check(2<=n<=cap and rows[0][1]==0 and all(a[1]<b[1] for a,b in zip(rows,rows[1:])),"requires 2..450 consecutive frames starting at time zero")
    rate=next((f for f in RATES if abs(float((rows[-1][1]+rows[-1][2])*tb*f-n))<=float(tb*f) and
               all(abs(pts*tb-Fraction(i,f))<=tb for i,(_,pts,_) in enumerate(rows))),None)
    check(rate,"only verified constant frame rate 23.976/24/25/29.97/30/50/59.94/60 is supported")
    return report,n,rate

def libraries():
    deps=Path(__file__).resolve().parent/".srdeps"
    if deps.is_dir(): sys.path.insert(0,str(deps))
    try:
        import cv2, numpy as np
        check(hasattr(cv2,"dnn_superres"),"OpenCV contrib is required; see superres-guide.md")
    except ImportError as ex:
        raise ValueError("Optional OpenCV contrib dependency unavailable; see superres-guide.md") from ex
    return cv2,np

def model(path):
    cv,np=libraries()
    path=local(path)
    check(path.suffix.lower()==".pb" and path.is_file() and 0<path.stat().st_size<100000,"provide trusted upstream FSRCNN_x2.pb")
    cv.setNumThreads(2)
    sr=cv.dnn_superres.DnnSuperResImpl_create()
    try:
        sr.readModel(str(path))
        sr.setModel("fsrcnn",2)
        sr.setPreferableBackend(cv.dnn.DNN_BACKEND_OPENCV)
        sr.setPreferableTarget(cv.dnn.DNN_TARGET_CPU)
    except cv.error as ex:
        raise ValueError("could not load pre-trained FSRCNN x2 graph") from ex
    return cv,np,sr

def upscale(src,dst,weights):
    start=time.monotonic()
    src=local(src); dst=destination(dst,".mp4")
    before,n,rate=inspect(src)
    video=first(before,"video")
    w,h=video["width"],video["height"]; duration=float(Fraction(n,rate))
    cv,np,sr=model(weights)
    ff=ffmpeg()
    with tempfile.TemporaryDirectory(prefix="fsrcnn-",dir=dst.parent) as workspace:
        d=Path(workspace); out=d/"render.mp4"
        with (d/"decode.log").open("w+b") as logs_d, (d/"encode.log").open("w+b") as logs_e:
            common=[ff,"-nostdin","-hide_banner","-loglevel","error","-xerror","-filter_threads","2","-threads","2"]
            decode=common+[*POLICY,"-noautorotate","-i",str(src),"-map","0:v:0","-an",
                           "-frames:v",str(n),"-fps_mode","passthrough","-pix_fmt","bgr24","-threads","1","-f","rawvideo","-"]
            encode=common+["-f","rawvideo","-pixel_format","bgr24","-video_size",f"{2*w}x{2*h}","-framerate",str(rate),"-i","-",
                           *POLICY,"-i",str(src),"-map","0:v:0","-map","1:a:0?","-map_metadata","-1","-map_chapters","-1",
                           "-c:v","libx264","-threads","2","-preset","fast","-crf","14","-pix_fmt","yuv420p",
                           "-c:a","aac","-b:a","256k","-af","aresample=async=1:first_pts=0,apad","-t",f"{duration:.8f}","-movflags","+faststart",str(out)]
            dec=subprocess.Popen(decode,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=logs_d)
            enc=None
            try:
                enc=subprocess.Popen(encode,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=logs_e)
                for i in range(n):
                    frame=dec.stdout.read(w*h*3)
                    check(len(frame)==w*h*3,f"decode ended early at frame {i}")
                    try: sr_frame=sr.upsample(np.frombuffer(frame,dtype=np.uint8).reshape(h,w,3))
                    except cv.error as ex: raise ValueError("FSRCNN inference failed") from ex
                    check(sr_frame.shape==(2*h,2*w,3) and sr_frame.dtype==np.uint8,"model returned an invalid picture")
                    enc.stdin.write(sr_frame.tobytes())
                enc.stdin.close(); dec.stdout.close()
                check(dec.wait(timeout=30)==0,"source decode failed")
                if enc.wait(timeout=60)!=0:
                    logs_e.seek(0)
                    raise ValueError("delivery encode failed: "+logs_e.read(1800).decode("utf8","replace"))
            finally:
                for proc in (dec,enc):
                    if proc and proc.poll() is None: proc.kill(); proc.wait()
                    if proc and proc.stdin: proc.stdin.close()
                    if proc and proc.stdout: proc.stdout.close()
        # Reuse CFR preflight when result fits input-size observations; it runs on decoded frames.
        after=probe(out); vs=first(after,"video")
        check(vs and (vs["width"],vs["height"])==(2*w,2*h),"incorrect output resolution")
        check(not first(before,"audio") or first(after,"audio"),"upscale lost input audio")
        check(after["duration"] and abs(after["duration"]-duration)<0.06,"upscale result does not match approved duration")
        os.link(out,dst)
    return {"algorithm":"fsrcnn-neural-2x","device":"cpu", "frames":n,"fps":str(rate),"width":2*w,"height":2*h,
            "duration":round(duration,6),"seconds":round(time.monotonic()-start,3),"output":str(dst),"audio":bool(first(after,"audio"))}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path); p.add_argument("output",type=Path); p.add_argument("--model",required=True,type=Path)
    a=p.parse_args()
    try:
        print(json.dumps(upscale(a.source,a.output,a.model),ensure_ascii=True,separators=(",",":")))
    except (OSError,ValueError,subprocess.SubprocessError) as e:
        p.exit(2,f"Refused: {e}\n")

if __name__=="__main__": main()

