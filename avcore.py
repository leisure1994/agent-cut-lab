"""Local, single-primary-track A/V experiment. B-roll is video-only."""
import argparse, json, shutil, subprocess, sys, tempfile
from pathlib import Path
from cutlab import check, exact_int, ffmpeg, media_path, read, validate
from cutcore import spans

def count_frame(v):
    return exact_int(v) and 0<=v<=18000

def prepare(t,p):
    main,n=spans(validate(t))
    check(n<=5400, "preview cap is 180 seconds")
    check(type(p) is dict and set(p)=={"base","assets","ops"} and exact_int(p["base"]) and p["base"]==t["revision"],"stale or malformed edit plan")
    assets=p["assets"]
    check(type(assets) is dict and len(assets)<=32,"invalid asset map")
    for key,r in assets.items():
        check(type(key) is str and 0<len(key)<=32 and type(r) is list and len(r)==2 and type(r[0]) is str and count_frame(r[1]) and r[1]>0,"invalid asset record")
    edits=p["ops"]
    check(type(edits) is list and 1<=len(edits)<=64,"invalid operation list")
    overlay=[]; music=None; duck=None
    def media(id,src,length):
        check(type(id) is str and id in assets and count_frame(src) and src+length<=assets[id][1],"asset source range is unavailable")
        return assets[id][0]
    def touches_lock(a,b):
        return any(l<b and r>a and c["locked"] for l,r,c in main)
    def level(x):return type(x) in (int,float) and 0<=x<=0.25
    for row in edits:
        check(type(row) is list and row and type(row[0]) is str,"invalid operation")
        cmd,*v=row
        if cmd=="cover" and len(v)==4:
            a,b,id,start=v
            check(count_frame(a) and count_frame(b) and a<b<=n,"bad overlay interval")
            check(not touches_lock(a,b),"picture edit touches locked clip")
            overlay.append((a,b,media(id,start,b-a),start))
        elif cmd=="music" and len(v)==3:
            id,start,gain=v
            check(music is None and level(gain),"one music bed, gain 0..0.25")
            check(not touches_lock(0,n),"global bed would change a locked clip")
            music=(media(id,start,n),start,gain)
        elif cmd=="duck" and len(v)==4:
            ranges,attack,release,floor=v
            check(duck is None and type(ranges) is list and 0<len(ranges)<=32 and all(count_frame(x) and 0<x<=90 for x in (attack,release)) and type(floor) in (int,float) and 0<=floor<=1,"invalid duck parameters")
            for pair in ranges:
                check(type(pair) is list and len(pair)==2 and all(count_frame(x) for x in pair) and pair[0]<pair[1]<=n,"invalid dialogue interval")
            duck=(ranges,attack,release,floor)
        else: raise ValueError("unknown operation")
    check(duck is None or music is not None,"duck requires a music bed")
    overlay.sort()
    check(all(x[1]<=y[0] for x,y in zip(overlay,overlay[1:])),"overlaps in cover operations")
    timeline=[]
    cuts=sorted({x for a,b,_ in main for x in (a,b)} | {x for a,b,_,_ in overlay for x in (a,b)})
    for a,b in zip(cuts,cuts[1:]):
        hit=next(((l,p0,s) for l,r,p0,s in overlay if l<=a<r),None)
        if hit:
            l,p0,s=hit; first=s+a-l
        else:
            l,_,c=next(v for v in main if v[0]<=a<v[1]); p0=c["asset"]; first=c["start"]+a-l
        timeline.append((p0,first,first+b-a))
    audio=[(c["asset"],c["start"],c["end"]) for _,_,c in main]
    return n,timeline,audio,music,duck

def make_expr(duck,gain):
    if not duck: return str(gain)
    ranges,attack,release,floor=duck
    windows=[f"clip(min((t*30-{a}+{attack})/{attack},({b}+{release}-t*30)/{release}),0,1)" for a,b in ranges]
    w=windows[0]
    for other in windows[1:]: w=f"max({w},{other})"
    return f"{gain}*(1-{1-floor}*({w}))"

def render(t,p,root,out):
    n,video,audio,music,duck=prepare(t,p)
    check(len(t["clips"])<=64, "use audio_plan for more than 64 clips")
    check(not out.exists() and out.suffix.lower()==".mp4","output must be new .mp4")
    cmd=[ffmpeg(),"-nostdin","-v","error","-xerror","-filter_complex_threads","1"]
    f=[]; vs=[]; aa=[]; i=0
    def source(path):
        nonlocal i
        name=i; i+=1; cmd.extend(["-i",str(media_path(root,path))]); return name
    for path,s,e in video:
        j=source(path); label=f"[v{len(vs)}]"; vs.append(label)
        f.append(f"[{j}:v]fps=30,trim=start_frame={s}:end_frame={e},setpts=PTS-STARTPTS,scale=640:360:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=640:360:(ow-iw)/2:(oh-ih)/2,setsar=1{label}")
    for path,s,e in audio:
        j=source(path); label=f"[a{len(aa)}]"; aa.append(label)
        f.append(f"[{j}:a]aresample=48000,atrim=start_sample={s*1600}:end_sample={e*1600},asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo{label}")
    f.append("".join(vs)+f"concat=n={len(vs)}:v=1:a=0[V]")
    f.append("".join(aa)+f"concat=n={len(aa)}:v=0:a=1,volume=0.72[D]")
    if music:
        path,s,gain=music
        j=source(path); env=make_expr(duck,gain)
        f.append(f"[{j}:a]aresample=48000,atrim=start_sample={s*1600}:end_sample={(s+n)*1600},asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo,aeval=exprs='val(0)*({env})|val(1)*({env})':c=stereo[M]")
        f.append("[D][M]amix=inputs=2:duration=first:normalize=0[A]")
    with tempfile.TemporaryDirectory(dir=out.parent) as d:
        tmp=Path(d)/"preview.mp4"
        args=["-filter_complex",";".join(f),"-map","[V]","-map","[A]" if music else "[D]",
              "-c:v","libx264","-preset","fast","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart",
              "-progress","pipe:1","-nostats"]
        p0=subprocess.run(cmd+args+[str(tmp)],check=True,timeout=180,text=True,capture_output=True)
        lines=[int(x.split("=",1)[1]) for x in p0.stdout.splitlines() if x.startswith("frame=")]
        check(lines and lines[-1]==n,"decoded source duration did not match the visual timeline")
        with out.open("xb") as target, tmp.open("rb") as src: shutil.copyfileobj(src,target)
    return {"frames":n,"picture_segments":len(video),"primary_audio_segments":len(audio),"separate_bgm":bool(music),"duck":bool(duck)}

def main():
    a=argparse.ArgumentParser()
    for x in ("timeline","plan","root","out"):a.add_argument(x,type=Path)
    x=a.parse_args()
    try: print(json.dumps(render(read(x.timeline),read(x.plan),x.root,x.out),separators=(",",":")))
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError) as e:
        print("Refused:",e,file=sys.stderr); return 2
    return 0
if __name__=="__main__":sys.exit(main())
