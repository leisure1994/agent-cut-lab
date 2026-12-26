"""Deterministic edit primitives for model clients. Python stdlib, no service."""
import argparse
import copy
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from cutlab import check, exact_int, ffmpeg, media_path, read, validate, write_new

OPS = "drop marker_ids pad_frames min_frames | roll left_id right_id target_frame max_shift | lock clip_id"
FPS=30

def spans(t):
    x=0; result=[]
    for c in t["clips"]:
        y=x+c["end"]-c["start"]
        result.append((x,y,c)); x=y
    return result,x

def peek(t,start,end):
    validate(t)
    s,n=spans(t)
    check(0<=start<end and end<=n, "invalid requested window")
    return {"rev":t["revision"],"fps":FPS,"length":n,
            "window":[[c["id"],a,b,int(c["locked"])] for a,b,c in s if a<end and b>start]}

def intervals(segments):
    ans=[]
    for a,b in sorted(segments):
        if ans and a<=ans[-1][1]:
            ans[-1][1]=max(b,ans[-1][1])
        else: ans.append([a,b])
    return ans

def expand_names(names,marks):
    check(type(names) is list and 0<len(names)<=256 and all(type(x) is str for x in names),"invalid marker selection")
    selected=[]
    for word in names:
        if word in marks:
            selected.append(word)
        else:
            m=re.fullmatch(r"([A-Za-z_-]{1,30})([1-9][0-9]{0,3})\.\.\1([1-9][0-9]{0,3})",word)
            check(m is not None, "unknown marker id or invalid span")
            prefix,a,b=m[1],int(m[2]),int(m[3])
            check(0<=b-a<256,"marker selection is too large")
            selected.extend(f"{prefix}{i}" for i in range(a,b+1))
        check(len(selected)<=256,"marker selection is too large")
    check(len(set(selected))==len(selected) and all(x in marks for x in selected),"marker span has missing or duplicate ids")
    return selected

def split_drop(t,marks,names,pad,minimum):
    seq,n=spans(t)
    check(type(names) is list and 0<len(names)<=256 and all(type(k) is str and k in marks for k in names),"unknown or missing marker id")
    check(len(set(names))==len(names),"repeated marker id")
    check(exact_int(pad) and 0<=pad<=120 and exact_int(minimum) and 1<=minimum<=3600,"invalid trim guard")
    rm=[]; kept=0
    for name in names:
        a,b=marks[name][:2]
        check(0<=a<b<=n,"marker is outside project")
        if b-a-2*pad>=minimum: rm.append((a+pad,b-pad))
        else: kept+=1
    rm=intervals(rm)
    if not rm: return [],kept
    # A lock protects source range and absolute timeline position.
    check(not any(c["locked"] and rm[0][0]<b for a,b,c in seq),"ripple would move or cut a locked clip")
    new=[]; ids={c["id"] for c in t["clips"]}
    for a,b,c in seq:
        cur=a; parts=[]
        for l,r in rm:
            if r<=cur: continue
            if l>=b: break
            if l>cur: parts.append((cur,l))
            cur=min(b,max(cur,r))
        if cur<b: parts.append((cur,b))
        for ix,(l,r) in enumerate(parts):
            x=c.copy()
            if ix:
                k=ix
                while True:
                    key=f"{c['id'][:64]}_p{k}"
                    if key not in ids: break
                    k+=1
                ids.add(key); x["id"]=key
            x["start"]=c["start"]+l-a; x["end"]=c["start"]+r-a
            new.append(x)
    t["clips"]=new
    return rm,kept

def roll(t,left,right,target,limit):
    ss,n=spans(t)
    check(exact_int(target) and exact_int(limit) and 0<=limit<=120 and 0<target<n,"invalid roll request")
    pairs=[(x,y) for x,y in zip(ss,ss[1:]) if x[2]["id"]==left and y[2]["id"]==right]
    check(len(pairs)==1,"roll requires two adjacent clips")
    (_,seam,l),(_,_,r)=pairs[0]
    delta=target-seam
    check(not(l["locked"] or r["locked"]),"roll touches locked clip")
    check(abs(delta)<=limit,"roll exceeds max_shift")
    l["end"]+=delta; r["start"]+=delta
    return delta

def envelope(t,m):
    validate(t)
    check(isinstance(m,dict) and set(m)=={"rev","markers"} and exact_int(m["rev"]) and m["rev"]==t["revision"],"marker index has stale revision")
    marks=m["markers"]
    check(isinstance(marks,dict) and len(marks)<=4096,"invalid marker table")
    for name,w in marks.items():
        check(isinstance(name,str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}",name) and isinstance(w,list) and len(w)==2 and all(exact_int(i) for i in w),"invalid marker")
    return marks

def apply(t,p,m):
    marks=envelope(t,m)
    t=copy.deepcopy(t)
    check(isinstance(p,dict) and set(p)=={"base","ops"} and exact_int(p["base"]) and p["base"]==t["revision"],"stale base revision")
    check(isinstance(p["ops"],list) and 0<len(p["ops"])<=64,"invalid batch")
    delta=[]; dropped=False; shifted=[]
    for row in p["ops"]:
        check(isinstance(row,list) and row and isinstance(row[0],str),"invalid compact operation")
        k,*args=row
        if k=="drop" and len(args)==3:
            check(not dropped,"only one drop per transaction; later windows must be recomputed")
            names=expand_names(args[0],marks)
            check(not any(a<marks[n][1] and b>marks[n][0] for a,b in shifted for n in names),"roll changed selected evidence; refresh marker index")
            cut,kept=split_drop(t,marks,names,args[1],args[2])
            delta.append(["drop",len(cut),sum(b-a for a,b in cut),kept])
            dropped=True
        elif k=="roll" and len(args)==4:
            check(not dropped,"roll uses pre-drop positions; execute it before drop")
            d=roll(t,*args)
            if d:
                shifted.append(tuple(sorted((args[2]-d,args[2]))))
            delta.append(["roll",args[0],args[1],d])
        elif k=="lock" and len(args)==1:
            ids=[c for c in t["clips"] if c["id"]==args[0]]
            check(len(ids)==1,"unknown clip lock")
            ids[0]["locked"]=True
            delta.append(["lock",args[0]])
        else:
            raise ValueError("unknown operation or arity")
        validate(t)
    t["revision"]+=1
    return t,{"rev":t["revision"],"changes":delta,"frames":spans(t)[1]}

def audio_index(root,asset,max_frames):
    p=media_path(root,asset)
    check(exact_int(max_frames) and 1<=max_frames<=54000,"index cap is 30 minutes")
    cmd=[ffmpeg(),"-nostdin","-hide_banner","-loglevel","info","-i",str(p),
         "-map","0:a:0","-t",f"{max_frames/FPS:.6f}","-af","silencedetect=noise=-36dB:d=0.28","-vn","-f","null","-"]
    r=subprocess.run(cmd,encoding="utf8",errors="replace",capture_output=True,timeout=180)
    check(r.returncode==0,"FFmpeg could not read the audio track")
    source=[]; a=None
    for line in r.stderr.splitlines():
        if "silencedetect" not in line: continue
        start=re.search(r"silence_start:\s*(-?\d+(?:\.\d+)?)",line)
        end=re.search(r"silence_end:\s*(-?\d+(?:\.\d+)?)",line)
        if start: a=max(0,math.ceil(float(start[1])*FPS-1e-6))
        if end and a is not None:
            b=min(max_frames,math.floor(float(end[1])*FPS+1e-6))
            if a<b: source.append([a,b])
            a=None
    return {"kind":"audio-silence-candidates","fps":FPS,"scope":"source_frames","asset":asset,
            "markers":{f"s{i+1}":ab for i,ab in enumerate(source)}}

def project_marks(t,index):
    check(isinstance(index,dict) and set(index)=={"kind","fps","scope","asset","markers"}
          and index["kind"]=="audio-silence-candidates" and index["fps"]==FPS and index["scope"]=="source_frames"
          and isinstance(index["asset"],str),"invalid source marker index")
    marks=index["markers"]
    check(isinstance(marks,dict) and len(marks)<=4096,"invalid source marker list")
    for key,v in marks.items():
        check(isinstance(key,str) and re.fullmatch(r"[A-Za-z0-9_-]{1,32}",key)
              and isinstance(v,list) and len(v)==2 and all(exact_int(a) for a in v)
              and 0<=v[0]<v[1], "invalid source marker")
    s,_=spans(validate(t)); out={}
    for base,_,c in s:
        if c["asset"]!=index["asset"]: continue
        for key,(a,b) in marks.items():
            l=max(a,c["start"]); r=min(b,c["end"])
            if l<r: out[f"m{len(out)+1}"]=[base+l-c["start"],base+r-c["start"]]
    check(len(out)<=4096,"project marker cap exceeded")
    return {"rev":t["revision"],"markers":out}

def main():
    p=argparse.ArgumentParser(description=OPS)
    p.add_argument("op",choices=("peek","apply","scan","project"))
    p.add_argument("args",nargs="+")
    x=p.parse_args()
    try:
        v=x.args
        if x.op=="peek":
            check(len(v)==3,"peek timeline start end")
            ans=peek(read(Path(v[0])),int(v[1]),int(v[2]))
        elif x.op=="apply":
            check(len(v)==4,"apply timeline markers plan out")
            changed,ans=apply(read(Path(v[0])),read(Path(v[2])),read(Path(v[1])))
            write_new(Path(v[3]),changed)
        elif x.op=="project":
            check(len(v)==3,"project timeline source-index out")
            ans=project_marks(read(Path(v[0])),read(Path(v[1])))
            write_new(Path(v[2]),ans)
        else:
            check(len(v)==4,"scan media-root asset max_frames out")
            ans=audio_index(Path(v[0]),v[1],int(v[2]))
            write_new(Path(v[3]),ans)
        print(json.dumps(ans,ensure_ascii=False,separators=(",",":")))
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
        print(f"Refused: {exc}",file=sys.stderr)
        return 2
    return 0

if __name__=="__main__": sys.exit(main())
