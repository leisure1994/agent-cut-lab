"""Frame-exact evidence indexing and imported transcript cue conform."""
import argparse
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path
from cutlab import check, ffmpeg, media_path, read, validate, write_new
from cutcore import spans

TS=re.compile(r"(\d{2}):([0-5]\d):([0-5]\d),(\d{3})")

def parse_time(s):
    m=TS.fullmatch(s.strip())
    check(m is not None,"invalid SRT timestamp")
    h,m0,ss,ms=map(int,m.groups())
    return (((h*60)+m0)*60+ss)*1000+ms

def srt_parse(path):
    check(path.stat().st_size<=2_000_000,"SRT exceeds cue index size limit")
    txt=path.read_text(encoding="utf-8-sig").strip()
    out=[]
    for ix,rec in enumerate(re.split(r"\r?\n\s*\r?\n",txt),1):
        if not rec:continue
        h,clock,*body=rec.splitlines()
        check(h.strip().isdigit() and bool(body),"invalid SRT cue")
        a,b=map(parse_time,clock.split("-->"))
        value="\n".join(body).strip()
        check(a<b and (not out or out[-1]["end_ms"]<=a) and 0<len(value)<=300,"overlap or malformed SRT cue")
        out.append({"id":ix,"start_ms":a,"end_ms":b,"text":value})
    return out

def conform(t,sidecars,a=0,b=None):
    s,n=spans(validate(t)); b=n if b is None else b
    check(type(a)is int and type(b)is int and 0<=a<b<=n,"bad timeline range")
    check(all(isinstance(v,list) for v in sidecars.values()),"expected conformed cue list")
    result=[]
    for l,r,c in s:
        if r<=a or l>=b:continue
        for note in sidecars.get(c["asset"],[]):
            i0,i1=note["start_ms"]*30//1000,(note["end_ms"]*30+999)//1000
            p,q=max(i0,c["start"]),min(i1,c["end"])
            if p>=q:continue
            u,v=max(l+p-c["start"],a),min(l+q-c["start"],b)
            if result and result[-1]["end_frame"]>u: u=result[-1]["end_frame"]
            if u<v: result.append({"clip":c["id"],"cue":note["id"],"start_frame":u,"end_frame":v,"text":note["text"]})
    return result

def export_srt(p,cues):
    def stamp(f):
        hrs,rest=divmod((1000*f+15)//30,3_600_000)
        mins,rest=divmod(rest,60_000); sec,ms=divmod(rest,1000)
        return f"{hrs:02}:{mins:02}:{sec:02},{ms:03}"
    check(p.suffix.lower()==".srt","output needs .srt")
    txt="".join(f"{i}\n{stamp(c['start_frame'])} --> {stamp(c['end_frame'])}\n{c['text']}\n\n" for i,c in enumerate(cues,1))
    with p.open("x",encoding="utf8",newline="\n") as fd:fd.write(txt)
    return len(cues)

def visual(root,asset,limit,score=0.28):
    f=media_path(root,asset)
    check(type(limit)is int and 0<limit<=54000,"visual index capped at 30 minutes per asset")
    check(type(score)in (int,float) and .05<=score<=.9,"scene sensitivity out of bounds")
    q=subprocess.run([ffmpeg(),"-nostdin","-hide_banner","-loglevel","info","-xerror","-threads","2","-i",str(f),
             "-filter_threads","2","-vf",f"fps=30,trim=end_frame={limit},scale=320:-2,select='gt(scene,{score})',showinfo",
             "-an","-f","null","-"],capture_output=True,encoding="utf8",errors="replace",check=True,timeout=480)
    ss=re.findall(r"\bn:\s*\d+\s+pts:\s*(\d+)\s+pts_time:",q.stderr)
    return {"kind":"visual cut candidates; not semantic scene grouping","fps":30,"events":[int(s) for s in ss][:4096]}

def _indexed_contact(src,frame_ids):
    """Seek only on a verified zero-based 30p source. Check each decoded PTS.
    Files with ambiguous cadence or image geometry keep the resampling path.
    """
    from fast30 import cfr30
    count=cfr30(src,{})
    if count is None:return None
    check(frame_ids[-1]<count,"contact frame beyond verified source")
    try:
        import av
        from PIL import Image
        from io import BytesIO
    except ImportError:
        return None
    groups=[]
    for n in frame_ids:
        if not groups or n-groups[-1][-1]>75:groups.append([])
        groups[-1].append(n)
    board=Image.new("RGB",(908,2+170*((len(frame_ids)+2)//3)),(0,0,0))
    with av.open(str(src),options={"protocol_whitelist":"file,pipe"}) as ct:
        v=ct.streams.video[0]
        if v.sample_aspect_ratio not in (None,1) or v.width*v.height>33_554_432:return None
        v.codec_context.thread_count=2
        filled=0
        for ids in groups:
            if ids[0]>60:
                ct.seek(int((ids[0]-1)/(30*v.time_base)),stream=v,backward=True,any_frame=False)
            next_tick=ids[0]
            wanted=iter(ids)
            k=next(wanted)
            for f in ct.decode(video=0):
                if f.pts is None or getattr(f,"rotation",0):return None
                idx=f.pts*v.time_base*30
                if idx<ids[0]:continue
                if idx!=next_tick:return None
                next_tick+=1
                if idx!=k:continue
                scale=min(300/f.width,168/f.height)
                w=max(2,min(300,int(f.width*scale)//2*2))
                h=max(2,min(168,int(f.height*scale)//2*2))
                tile=f.reformat(width=w,height=h,format="rgb24").to_image()
                x=2+302*(filled%3)+(300-w)//2;y=2+170*(filled//3)+(168-h)//2
                board.paste(tile,(x,y));filled+=1
                k=next(wanted,None)
                if k is None:break
            if k is not None:return None
    check(filled==len(frame_ids),"requested frames missing")
    out=BytesIO()
    board.save(out,"JPEG",quality=91,optimize=True)
    if out.tell()>=500000:
        out=BytesIO()
        board.save(out,"JPEG",quality=78,optimize=True)
    check(0<out.tell()<500000,"contact image too large")
    return out.getvalue()

def contact(root,asset,frame_ids):
    check(type(frame_ids)is list and 1<=len(frame_ids)<=9 and
          all(type(n)is int and 0<=n<216000 for n in frame_ids) and frame_ids==sorted(set(frame_ids)),
          "contact sheet needs 1-9 unique ascending source frames")
    src=media_path(root,asset)
    try:result=_indexed_contact(src,frame_ids)
    except (OSError,ZeroDivisionError,OverflowError):result=None
    if result is not None:return result
    check(frame_ids[-1]<=54000,"normalize long sources to zero-based 30p before sampling")
    sel="+".join(f"eq(n,{n})" for n in frame_ids)
    # resample preview in the exact source/project frame clock, no whole-video transcript in the context.
    filt=f"fps=30,trim=end_frame={frame_ids[-1]+1},select='{sel}',scale=300:168:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=300:168:(ow-iw)/2:(oh-ih)/2,tile=3x{(len(frame_ids)+2)//3}:padding=2:margin=2"
    q=subprocess.run([ffmpeg(),"-nostdin","-v","error","-xerror","-threads","2","-i",str(src),"-an","-filter_threads","2",
                      "-vf",filt,"-frames:v","1","-q:v","5","-f","image2pipe","-vcodec","mjpeg","pipe:1"],
                     check=True,capture_output=True,timeout=120)
    check(q.stdout.startswith(bytes.fromhex("ffd8")) and len(q.stdout)<500000,"no valid contact sheet output")
    return q.stdout

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="action",required=True)
    x=sub.add_parser("visual");x.add_argument("root",type=Path);x.add_argument("asset");x.add_argument("frames",type=int)
    x=sub.add_parser("conform");x.add_argument("timeline",type=Path);x.add_argument("sources",type=Path);x.add_argument("out",type=Path)
    a=p.parse_args()
    try:
        if a.action=="visual": r=visual(a.root,a.asset,a.frames)
        else:
            t=read(a.timeline)
            # Explicit CLI file mapping. No recursive searches or remote locations.
            mp={asset:srt_parse(a.sources.parent / filename) for asset,filename in read(a.sources).items()}
            r={"cues":export_srt(a.out,conform(t,mp))}
        print(json.dumps(r,ensure_ascii=True))
    except (ValueError,KeyError,OSError,TypeError,subprocess.SubprocessError) as e:
        print("Refused:",e);return 2
    return 0
if __name__=="__main__":raise SystemExit(main())

