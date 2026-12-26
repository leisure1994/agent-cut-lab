"""Local transcode delivery. No neural upscaler bundled."""
import argparse, json, os, re, shutil, subprocess, tempfile
from pathlib import Path
from cutlab import ffmpeg

VIDEO = {
 "mp4":(".mp4","h264","-c:v libx264 -preset fast -crf 18 -pix_fmt yuv420p -c:a aac -b:a 256k -movflags +faststart"),
 "prores":(".mov","prores","-c:v prores_ks -profile:v 3 -pix_fmt yuv422p10le -c:a pcm_s24le"),
 "dnxhr":(".mov","dnxhd","-c:v dnxhd -profile:v dnxhr_hq -pix_fmt yuv422p -c:a pcm_s24le"),
 "alpha":(".mov","prores","-c:v prores_ks -profile:v 4 -pix_fmt yuva444p10le -c:a pcm_s24le -alpha_bits 16"),
}
SIZES={"1080p":(1920,1080), "vertical":(1080,1920), "4k":(3840,2160), "4k-vertical":(2160,3840)}
MEDIA=set(".mov .mp4 .m4v .m4a .mxf .avi .mkv .webm .wav .flac .ogg .mp3 .aac .aiff".split())
POLICY=["-protocol_whitelist","file","-format_whitelist","mov,matroska,avi,mxf,wav,flac,ogg,mp3,aac,aiff"]

def check(test,why):
    if not test: raise ValueError(why)

def run(cmd, codes=(0,)):
    p=subprocess.run([str(x) for x in cmd], stdin=subprocess.DEVNULL, capture_output=True,
                     encoding="utf8",errors="replace",timeout=21600)
    check(p.returncode in codes,p.stderr[-2200:].strip() or "media command failed")
    return p

def local(p):
    p=Path(p).expanduser()
    check(not str(p).startswith(("\\\\","//")),"network paths not supported")
    check(not p.is_symlink(),"use a direct path, not a symlink")
    p=p.resolve()
    check(not str(p).startswith(("\\\\","//")),"network paths not supported")
    return p

def probe(src):
    src=local(src)
    check(src.is_file() and src.suffix.lower() in MEDIA,"expected a supported local media file")
    side=Path(ffmpeg()).with_name("ffprobe.exe" if os.name=="nt" else "ffprobe")
    exe=shutil.which("ffprobe") or (side if side.is_file() else None)
    if exe:
        val=json.loads(run([exe,"-v","error",*POLICY,"-show_streams","-show_format","-of","json",src]).stdout)
        keys="codec_type codec_name sample_rate channels width height pix_fmt".split()
        streams=[{k:s[k] for k in keys if k in s} for s in val["streams"]]
        d=val.get("format",{}).get("duration")
        return {"streams":streams,"duration":float(d) if d and d!="N/A" else None,"backend":"ffprobe"}
    raw=run([ffmpeg(),"-nostdin","-hide_banner",*POLICY,"-i",src],(0,1)).stderr
    streams=[]
    for kind,codec,line in re.findall(r"Stream #.*?: (Video|Audio): ([\w]+)([^\r\n]*)",raw):
        s={"codec_type":kind.lower(),"codec_name":codec}
        if kind=="Video":
            m=re.search(r",\s+(\d+)x(\d+)(?:[\s,\[]|$)",line)
            check(m,"video dimensions not available")
            q=re.search(r",\s*((?:yuv|rgb|argb|abgr|bgra|gbr|gray|nv|p0|pal)[\w]*)(?:[,( ])",line)
            s.update(width=int(m[1]),height=int(m[2]),pix_fmt=q[1] if q else "")
        else:
            m=re.search(r"(\d+) Hz",line)
            if m: s["sample_rate"]=m[1]
        streams.append(s)
    check(streams,"no recognized media streams")
    t=re.search(r"Duration: (\d+):(\d+):([\d.]+)",raw)
    return {"streams":streams,"duration":int(t[1])*3600+int(t[2])*60+float(t[3]) if t else None,"backend":"ffmpeg"}

def first(p,kind):
    return next((s for s in p["streams"] if s["codec_type"]==kind),None)

def has_alpha(pix):
    return pix.startswith(("yuva","gbrap","ya","rgba","argb","bgra","abgr"))

def destination(p,suffix):
    p=local(p)
    check(p.suffix.lower()==suffix and p.parent.is_dir() and not p.exists(),f"need new {suffix} file in existing output directory")
    return p

def transcode(src,dst,kind,size=None):
    check(kind in VIDEO or kind=="wav","unsupported delivery type")
    check(size is None or size in SIZES,"unknown dimension preset")
    src=local(src)
    before=probe(src); audio=first(before,"audio"); video=first(before,"video")
    check(before["duration"] is None or 0<before["duration"]<=14400,"duration limit is four hours")
    opts=["-map_metadata","-1","-map_chapters","-1"]
    if kind=="wav":
        check(audio and size is None,"WAV requires source audio and no picture size")
        ext,codec=".wav","pcm_s24le"
        opts += ["-map","0:a:0","-vn","-c:a",codec,"-ar","48000"]
    else:
        check(video,"expected video stream")
        w0,h0=video["width"],video["height"]
        check(0<w0<=8192 and 0<h0<=8192 and w0*h0<=33554432,"source picture exceeds processing limits")
        alpha=kind=="alpha"
        check(not alpha or has_alpha(video.get("pix_fmt","")),"alpha export requires an input alpha channel")
        w,h=SIZES[size] if size else (w0+w0%2,h0+h0%2)
        check(kind!="dnxhr" or w>=256 and h>=120,"DNxHR needs at least 256x120")
        ext,codec,args=VIDEO[kind]
        vf=("format=yuva444p10le," if alpha else "")+(f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1:flags=lanczos," if size else "")
        color="black@0" if alpha else "black"
        vf+=f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color={color},setsar=1" if size else f"pad={w}:{h}:0:0:color={color}"
        opts += ["-map","0:v:0","-map","0:a:0?","-dn","-sn","-vf",vf,"-threads","2",*args.split()]
    dst=destination(dst,ext)
    with tempfile.TemporaryDirectory(prefix="delivery-",dir=dst.parent) as d:
        tmp=Path(d)/("render"+ext)
        run([ffmpeg(),"-nostdin","-v","error","-xerror","-filter_threads","2","-threads","2",*POLICY,"-i",src,*opts,tmp])
        after=probe(tmp); a1=first(after,"audio"); v1=first(after,"video")
        if kind=="wav":
            check(a1 and a1["codec_name"]==codec and int(a1.get("sample_rate",0))==48000,"incorrect WAV export")
        else:
            check(v1 and v1["codec_name"]==codec and (v1["width"],v1["height"])==(w,h),"picture export differs from request")
            check(not audio or a1,"export lost audio")
            check(kind!="alpha" or has_alpha(v1.get("pix_fmt","")),"export lost alpha")
        if before["duration"] and after["duration"]:
            check(abs(before["duration"]-after["duration"])<=0.125,"output duration differs from source")
        check(tmp.stat().st_size>0,"empty output")
        os.link(tmp,dst)
    return dict(output=str(dst),format=kind,bytes=dst.stat().st_size,scaling="lanczos-interpolation-not-neural" if size else "none",**after)

def srt(cues,dst):
    check(type(cues) is list and 0<len(cues)<=10000,"expected 1..10000 cues")
    def stamp(ms):
        h,ms=divmod(ms,3600000); m,ms=divmod(ms,60000); s,ms=divmod(ms,1000)
        return f"{h:02}:{m:02}:{s:02},{ms:03}"
    out=[]; end=0
    for i,cue in enumerate(cues,1):
        check(type(cue) is list and len(cue)==3,"expected [start_ms,end_ms,text]")
        a,b,t=cue
        check(type(a) is int and type(b) is int and end<=a<b<=14400000,"overlapping, unsorted or invalid cue time")
        check(type(t) is str and 0<len(t)<=512 and not any(x in t for x in ("\x00","\r","-->")) and all(x.strip() for x in t.split("\n")),"invalid cue text")
        out.append(f"{i}\n{stamp(a)} --> {stamp(b)}\n{t}"); end=b
    dst=destination(dst,".srt")
    with tempfile.TemporaryDirectory(prefix="delivery-",dir=dst.parent) as d:
        tmp=Path(d)/"captions.srt"
        tmp.write_text("\n\n".join(out)+"\n",encoding="utf8",newline="\n")
        os.link(tmp,dst)
    return dict(output=str(dst),format="srt",cues=len(cues),bytes=dst.stat().st_size)

def main():
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest="action",required=True)
    x=sub.add_parser("probe"); x.add_argument("source",type=Path)
    x=sub.add_parser("export"); x.add_argument("format",choices=[*VIDEO,"wav"])
    x.add_argument("source",type=Path); x.add_argument("output",type=Path); x.add_argument("--size",choices=SIZES)
    x=sub.add_parser("srt"); x.add_argument("cues",type=Path); x.add_argument("output",type=Path)
    a=p.parse_args()
    try:
        if a.action=="probe": result=probe(a.source)
        elif a.action=="export": result=transcode(a.source,a.output,a.format,a.size)
        else:
            check(a.cues.stat().st_size<=8_000_000,"subtitle input too large")
            result=srt(json.loads(a.cues.read_text(encoding="utf-8-sig")),a.output)
        print(json.dumps(result,ensure_ascii=True,separators=(",",":")))
    except (OSError,ValueError,subprocess.SubprocessError) as e:
        p.exit(2,f"Refused: {e}\n")

if __name__=="__main__": main()



