"""Read a local 30 fps flattened MP4 as source, with optional selects and contact sheet."""
import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from cutlab import ffmpeg, validate

MAX_TABLE = 4_000_000


def require(ok, message):
    if not ok:
        raise ValueError(message)


def boxes(f, start, stop):
    while start+8<=stop:
        f.seek(start)
        head=f.read(8)
        require(len(head)==8,"truncated MP4 atom")
        n,kind=struct.unpack(">I4s",head)
        h=8
        if n==1:
            large=f.read(8)
            require(len(large)==8,"truncated extended MP4 atom")
            n=struct.unpack(">Q",large)[0]
            h=16
        elif n==0:
            n=stop-start
        require(n>=h and start+n<=stop, "invalid MP4 atom bounds")
        yield (kind,start+h,start+n)
        start+=n


def children(f, box, kind):
    return [x for x in boxes(f,box[1],box[2]) if x[0]==kind]


def child(f, box, kind):
    found=children(f,box,kind)
    require(len(found)==1, f"expected one {kind.decode('ascii')} MP4 atom")
    return found[0]


def prefix(f, box, size):
    require(box[2]-box[1]>=size,"truncated MP4 table")
    f.seek(box[1])
    return f.read(size)


def parse_mp4(path):
    n=path.stat().st_size
    with path.open("rb") as f:
        moov=child(f,(b"",0,n),b"moov")
        video=[]
        audio=0
        for track in children(f,moov,b"trak"):
            mdia=child(f,track,b"mdia")
            t=prefix(f,child(f,mdia,b"hdlr"),12)[8:12]
            if t==b"soun":
                audio+=1
            elif t==b"vide":
                video.append((track,mdia))
        require(len(video)==1,"expected exactly one MP4 video track")
        track,mdia=video[0]
        mdhd=child(f,mdia,b"mdhd")
        mv=prefix(f,mdhd,1)[0]
        require(mv in (0,1),"unknown media timebase version")
        offset=20 if mv==1 else 12
        scale=struct.unpack_from(">I",prefix(f,mdhd,offset+4),offset)[0]
        table=child(f,child(f,child(f,mdia,b"minf"),b"stbl"),b"stts")
        runs=struct.unpack_from(">I",prefix(f,table,8),4)[0]
        require(0<runs<=MAX_TABLE//8,"oversized or empty MP4 sample timing table")
        data=prefix(f,table,8+8*runs)[8:]
        pairs=list(struct.iter_unpack(">II",data))
        require(all(count>0 and delta>0 for count,delta in pairs),"invalid MP4 sample timings")
        frames=sum(c for c,_ in pairs); ticks=sum(c*dt for c,dt in pairs)
        require(0<frames<1080000 and scale>0, "cannot use source length/timebase")
        require(all(dt*30==scale for _,dt in pairs),"expect 30fps constant video source, not VFR or a different frame rate")
        # Ordinary MP4 may contain an edit corresponding to encoder reordering.
        # Nonzero first edits, empty edits or partial lengths require an explicit
        # clean intermediate; never pretend they are a frame-zero source.
        if children(f,track,b"edts"):
            ed=child(f,track,b"edts")
            el=child(f,ed,b"elst")
            version=prefix(f,el,1)[0]
            require(version in (0,1),"unsupported MP4 edit list version")
            count=struct.unpack_from(">I",prefix(f,el,8),4)[0]
            require(count==1,"multiple or empty video edits require a clean native export")
            b=prefix(f,el,28 if version==1 else 20)
            duration, off, rate1, rate2=struct.unpack_from(">Qqhh" if version==1 else ">Iihh",b,8)
            require(0<=off<=2*(scale//30) and (rate1,rate2)==(1,0), "nontrivial video edit offset/rate")
            mvhd=child(f,moov,b"mvhd")
            mx=prefix(f,mvhd,1)[0]
            require(mx in (0,1),"unsupported movie header version")
            sx=20 if mx==1 else 12
            moviescale=struct.unpack_from(">I",prefix(f,mvhd,sx+4),sx)[0]
            require(moviescale>0 and abs(duration*30-frames*moviescale)<30+moviescale,
                    "video edit list trims source samples")
        return {"fps":30,"frames":frames,"native_timebase":scale,
                "duration_seconds":ticks/scale,"audio_tracks":audio}


def source_path(p):
    require(not str(p).startswith(("//","\\\\")),"network sources unsupported")
    p=p.resolve(strict=True)
    require(p.is_file() and p.suffix.lower()==".mp4","source must be a completed local .mp4")
    return p


def write_json(out, value):
    require(out.suffix.lower()==".json","expected new .json output")
    body=json.dumps(value,ensure_ascii=False,indent=2)+"\n"
    with out.open("x",encoding="utf-8") as f:
        f.write(body)


def selections(p,asset,info):
    raw=json.loads(p.read_text(encoding="utf-8-sig"))
    require(isinstance(raw,dict) and set(raw)=={"spans"} and isinstance(raw["spans"],list) and 1<=len(raw["spans"])<=64, "selection must contain 1..64 spans")
    require(info["audio_tracks"]>0,"linked cutlab timeline requires audio in MP4")
    clips=[]
    for i,span in enumerate(raw["spans"],1):
        require(isinstance(span,list) and len(span)==2 and all(type(x) is int for x in span),"span must be integer [first,last_exclusive]")
        a,b=span
        require(0<=a<b<=info["frames"],"span outside source frames")
        clips.append(dict(id=f"flat{i}",asset=asset,start=a,end=b,limit=info["frames"],locked=False))
    return validate(dict(schema="cutlab-1",revision=0,fps=30,clips=clips))


def stage_copy(src, folder):
    folder=folder.resolve(strict=True)
    require(folder.is_dir(),"stage folder must already exist")
    target=folder/src.name
    # Only a new, independent byte copy; never hardlink a source the user may edit later.
    if target==src:
        return src
    fd=target.open("xb")
    try:
        with fd,src.open("rb") as data:
            shutil.copyfileobj(data,fd,4*1024*1024)
        require(target.stat().st_size==src.stat().st_size,"staged file length mismatch")
    except BaseException:
        fd.close()
        target.unlink(missing_ok=True)
        raise
    return target


def tc(fr):
    return f"{fr//108000:02}:{(fr//1800)%60:02}:{(fr//30)%60:02}:{fr%30:02}"


def sheet(src, out, info, step, start, end, cols):
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        raise ValueError("contact sheet requires Pillow (optional)") from None
    frames=info["frames"]
    end=min(end if end is not None else frames,frames)
    require(0<=start<end and step>0 and 1<=cols<=8,"invalid contact sheet frame range")
    picked=list(range(start,end,step))
    require(1<=len(picked)<=80,"choose a larger step or narrower range (max 80 thumbnails)")
    require(out.suffix.lower() in (".jpg",".jpeg",".png") and not out.exists(),"expected a new image file")
    w,h,pad,lab=208,142,8,21
    rows=(len(picked)+cols-1)//cols
    image=Image.new("RGB",(cols*(w+pad)+pad,rows*(h+lab+pad)+pad),"#11151b")
    draw=ImageDraw.Draw(image)
    exe=ffmpeg()
    for i,frame in enumerate(picked):
        p=subprocess.run([exe,"-nostdin","-v","error","-ss",f"{max(0,(frame-0.45)/30):.8f}","-i",str(src),
                          "-map","0:v:0","-an","-frames:v","1","-vf",f"scale={w}:{h}:force_original_aspect_ratio=decrease","-c:v","png","-f","image2pipe","pipe:1"],
                         capture_output=True,timeout=35)
        x=pad+(i%cols)*(w+pad);y=pad+(i//cols)*(h+lab+pad)
        if p.returncode==0 and p.stdout:
            thumb=Image.open(BytesIO(p.stdout)).convert("RGB")
            image.paste(thumb,(x+(w-thumb.width)//2,y+(h-thumb.height)//2))
        else:
            raise ValueError(f"could not decode thumbnail at source frame {frame}")
        draw.text((x+4,y+h+2),f"{tc(frame)}  |  f{frame}",fill="#e0e7f4")
    buf=BytesIO()
    image.save(buf,format="PNG" if out.suffix.lower()==".png" else "JPEG",quality=91)
    with out.open("xb") as f:
        f.write(buf.getvalue())
    return {"thumbnail_frames":picked,"count":len(picked),"output":str(out)}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="mode",required=True)
    v=sub.add_parser("inspect");v.add_argument("source",type=Path)
    v=sub.add_parser("ingest");v.add_argument("source",type=Path);v.add_argument("manifest",type=Path)
    v.add_argument("--stage",type=Path);v.add_argument("--selection",type=Path);v.add_argument("--timeline",type=Path)
    v=sub.add_parser("sheet");v.add_argument("source",type=Path);v.add_argument("out",type=Path)
    v.add_argument("--step",type=int,default=1800,help="thumbnail spacing in frames (default 1 minute)")
    v.add_argument("--start",type=int,default=0);v.add_argument("--end",type=int)
    v.add_argument("--cols",type=int,default=5)
    a=p.parse_args()
    try:
        src=source_path(a.source)
        info=parse_mp4(src)
        if a.mode=="sheet":
            result=sheet(src,a.out,info,a.step,a.start,a.end,a.cols)
        else:
            result={"schema":"flattened-source-1","source":str(src),
                    "media_root":str(src.parent),"asset":src.name,**info,
                    "editable_original":False,"source_timing":"integer frames at 30 fps; selection end exclusive",
                    "limitations":["Original cuts, layers, graphics, color, transitions and mix may already be baked in.",
                                   "Picture/sync audio can be recut but embedded effects cannot be recovered as separate edit operations."]}
            if a.mode=="ingest":
                require(bool(a.selection)==bool(a.timeline),"--selection and --timeline go together")
                require(not a.manifest.exists(),"manifest already exists")
                t=selections(a.selection,src.name,info) if a.selection else None
                if t:
                    require(not a.timeline.exists() and a.timeline.resolve()!=a.manifest.resolve(),"timeline output must be distinct and new")
                if a.stage:
                    target=stage_copy(src,a.stage)
                    result.update(source=str(target),media_root=str(target.parent),asset=target.name,staged=(target!=src))
                if t:
                    write_json(a.timeline,t)
                write_json(a.manifest,result)
        print(json.dumps(result,ensure_ascii=True,separators=(",",":")))
    except (ValueError,OSError,subprocess.SubprocessError) as ex:
        print(f"Refused: {ex}",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    sys.exit(main())


