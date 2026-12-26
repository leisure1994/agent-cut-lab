"""Headless editing lab: strict FCPXML cuts -> versioned JSON -> local preview."""
import argparse, copy, json, os, re, shutil, subprocess, sys, tempfile
from fractions import Fraction
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

FPS = 30
ID = re.compile(r"[a-zA-Z0-9_-]{1,80}\Z")

def check(ok, why):
    if not ok:
        raise ValueError(why)

def exact_int(value):
    return type(value) is int

def clock(value):
    check(type(value) is str and len(value) <= 48 and value.endswith("s"),"FCPXML time expected")
    n = Fraction(value[:-1])*FPS
    check(n.denominator == 1 and 0 <= n < 1080000, f"time is not on 30fps grid: {value}")
    return int(n)

def media_path(root, value):
    check(type(value) is str and value, "media path required")
    check(":" not in value and "\\" not in value and not value.startswith(("/", "~")), "use a relative local POSIX path")
    p = (root / value).resolve()
    check(p.is_relative_to(root.resolve()) and p.is_file() and p.suffix.lower() == ".mp4", "MP4 must exist under the media root")
    return p

def from_xml(file, root):
    raw = file.read_bytes()
    check(len(raw) <= 2_000_000, "FCPXML too large for this probe")
    check(not re.search(br"<!\s*(ENTITY|DOCTYPE)\b",raw,re.I), "remove the external/DOCTYPE declaration from a test copy")
    x=ET.fromstring(raw)
    check(x.tag=="fcpxml", "not FCPXML")
    check(all(el.tag in {"fcpxml","resources","format","asset","media-rep","library","event","project","sequence","spine","asset-clip"} for el in x.iter()),"unsupported FCPXML node: refuse instead of losing effects")
    rs=x.find("resources")
    ss=x.findall(".//sequence")
    check(rs is not None and len(ss)==1, "exactly one sequence required")
    s=ss[0]
    check(clock(s.get("tcStart","0s"))==0, "nonzero timeline start is not supported")
    fm=[f for f in rs.findall("format") if f.get("id")==s.get("format")]
    check(len(fm)==1 and clock(fm[0].get("frameDuration"))==1,"sequence must be 30fps")
    assets={}
    for a in rs.findall("asset"):
        key=a.get("id")
        check(key and key not in assets and a.get("format")==s.get("format"), "asset id or format is unsupported")
        check(a.get("hasVideo")=="1" and a.get("hasAudio")=="1","only linked video+audio assets are supported")
        check(clock(a.get("start","0s"))==0,"nonzero source start is not supported")
        reps=a.findall("media-rep")
        check(len(reps)==1 and reps[0].get("kind")=="original-media","one original media reference is required")
        u=urlsplit(reps[0].get("src",""))
        check(u.scheme=="file" and not u.netloc and not u.query and not u.fragment and u.path.startswith("/"),"expected local file URI")
        q=unquote(u.path)
        path=Path(q[1:] if os.name=="nt" and re.match(r"^/[A-Za-z]:/",q) else q)
        path=path.resolve()
        rel=path.relative_to(root.resolve()).as_posix()
        media_path(root,rel)
        assets[key]=(rel,clock(a.get("duration")))
    elapsed=0; clips=[]
    sp=s.findall("spine")
    check(len(sp)==1 and len(s)==1,"one primary spine only")
    for c in sp[0]:
        check(c.tag=="asset-clip" and len(c)==0 and set(c.attrib)<= {"name","ref","offset","start","duration","format","tcFormat","audioRole"},"nested clips, connected tracks, or unknown attributes are unsupported")
        check(clock(c.get("offset"))==elapsed and c.get("ref") in assets,"timeline gap or unknown source")
        check(c.get("audioRole","dialogue")=="dialogue","alternate audio roles unsupported")
        asset,limit=assets[c.get("ref")]
        begin=clock(c.get("start","0s")); dur=clock(c.get("duration"))
        clips.append(dict(id=f"c{len(clips)+1}",asset=asset,start=begin,end=begin+dur,limit=limit,locked=False))
        elapsed+=dur
    check(elapsed==clock(s.get("duration")),"sequence duration differs from cuts")
    obj={"schema":"cutlab-1","revision":0,"fps":FPS,"clips":clips}
    validate(obj)
    return obj

def validate(t):
    check(isinstance(t,dict) and set(t)=={"schema","revision","fps","clips"}, "unknown timeline structure")
    check(t["schema"]=="cutlab-1" and t["fps"]==FPS and exact_int(t["revision"]) and t["revision"]>=0,"bad timeline version")
    check(isinstance(t["clips"],list) and 1 <= len(t["clips"]) <= 2048, "1 to 2048 cuts required")
    ids=set()
    for c in t["clips"]:
        check(isinstance(c,dict) and set(c)=={"id","asset","start","end","limit","locked"},"unknown clip structure")
        check(isinstance(c["id"],str) and ID.fullmatch(c["id"]) and c["id"] not in ids,"invalid or duplicate stable clip id")
        ids.add(c["id"])
        check(isinstance(c["asset"],str) and type(c["locked"]) is bool,"bad media or lock")
        check(all(exact_int(c[k]) for k in ("start","end","limit")) and 0<=c["start"]<c["end"]<=c["limit"]<1080000,"invalid source range")
    return t

def patch(t, change):
    t=copy.deepcopy(validate(t))
    check(isinstance(change,dict) and set(change)=={"base","ops"} and exact_int(change["base"]) and change["base"]==t["revision"],"stale or invalid base revision")
    check(isinstance(change["ops"],list) and 1<=len(change["ops"])<=64,"empty or oversized patch")
    by={c["id"]:c for c in t["clips"]}
    for op in change["ops"]:
        check(isinstance(op,dict) and isinstance(op.get("id"),str) and op["id"] in by,"unknown clip id")
        c=by[op["id"]]
        if op.get("op")=="lock" and set(op)=={"op","id"}:
            c["locked"]=True
        elif op.get("op")=="trim" and set(op)=={"op","id","start","end","reason"}:
            check(not c["locked"], "clip is locked")
            check(isinstance(op["reason"],str) and 0<len(op["reason"])<=160,"trim requires a reason")
            c["start"],c["end"]=op["start"],op["end"]
        else:
            raise ValueError("unsupported operation")
        validate(t)
    t["revision"]+=1
    return t

def read(file):
    check(file.stat().st_size<=2_000_000,"input JSON too large")
    return json.loads(file.read_text(encoding="utf-8-sig"))

def write_new(path,obj):
    body=json.dumps(obj,ensure_ascii=False,indent=2)+"\n"
    with path.open("x",encoding="utf-8",newline="\n") as fd: fd.write(body)

def ffmpeg():
    exe=shutil.which("ffmpeg")
    if not exe:
        try:
            import imageio_ffmpeg
            exe=imageio_ffmpeg.get_ffmpeg_exe()
        except (ImportError, RuntimeError):
            raise ValueError("FFmpeg is needed for preview, not for timeline edits")
    return exe

def render(t,root,out):
    validate(t)
    check(out.suffix.lower()==".mp4" and not out.exists(),"output must be a new .mp4 file")
    frames=sum(c["end"]-c["start"] for c in t["clips"])
    check(frames<=5400 and len(t["clips"])<=64,"probe preview supports 3 min and 64 cuts; use engine preview for larger edits")
    cmd=[ffmpeg(),"-nostdin","-hide_banner","-loglevel","error","-xerror","-filter_complex_threads","1"]
    leaves=[]; tags=[]
    for i,c in enumerate(t["clips"]):
        cmd+=["-i",str(media_path(root,c["asset"]))]
        a,b=c["start"],c["end"]
        leaves.append(f"[{i}:v]fps=30,trim=start_frame={a}:end_frame={b},setpts=PTS-STARTPTS,scale=640:360:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=640:360:(ow-iw)/2:(oh-ih)/2,setsar=1[v{i}]")
        leaves.append(f"[{i}:a]aresample=48000,atrim=start_sample={a*1600}:end_sample={b*1600},asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo[a{i}]")
        tags.append(f"[v{i}][a{i}]")
    leaves.append("".join(tags)+f"concat=n={len(tags)}:v=1:a=1[v][a]")
    with tempfile.TemporaryDirectory(dir=out.parent) as d:
        tmp=Path(d)/"preview.mp4"
        args=["-filter_complex",";".join(leaves),"-map","[v]","-map","[a]","-c:v","libx264","-preset","fast","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart"]
        subprocess.run(cmd+args+[str(tmp)],check=True,timeout=180)
        with out.open("xb") as fd, tmp.open("rb") as src:
            shutil.copyfileobj(src,fd)

def main():
    a=argparse.ArgumentParser()
    sub=a.add_subparsers(dest="cmd",required=True)
    for command,names in {"import-fcpxml":["xml","root","out"],"inspect":["timeline"],"patch":["timeline","changes","out"],"preview":["timeline","root","out"]}.items():
        q=sub.add_parser(command)
        for n in names: q.add_argument(n,type=Path)
    x=a.parse_args()
    try:
        if x.cmd=="import-fcpxml": write_new(x.out,from_xml(x.xml,x.root))
        else:
            t=validate(read(x.timeline))
            if x.cmd=="inspect":
                print(json.dumps(dict(revision=t["revision"],fps=t["fps"],frames=sum(c["end"]-c["start"] for c in t["clips"]),clips=t["clips"]),ensure_ascii=False,indent=2))
            elif x.cmd=="patch": write_new(x.out,patch(t,read(x.changes)))
            else: render(t,x.root,x.out)
    except (ValueError,KeyError,OSError,ET.ParseError,subprocess.SubprocessError) as err:
        print(f"Refused: {err}",file=sys.stderr)
        return 2
    return 0

if __name__=="__main__": sys.exit(main())
