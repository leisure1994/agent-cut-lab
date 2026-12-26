"""Bounded-memory scene assembly for a cutlab 30fps linked-picture/audio timeline."""
import subprocess
import tempfile
from pathlib import Path
from cutlab import ffmpeg, validate, media_path, check
from cutcore import spans

SIZES={"preview":(640,360),"hd":(1920,1080),"vertical":(1080,1920),"4k":(3840,2160)}

def call(cmd,timeout):
    # Output is never shown as success until FFmpeg exits normally.
    q=subprocess.run(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,encoding="utf8",errors="replace",timeout=timeout)
    check(q.returncode==0, f"FFmpeg render refused: {q.stderr[-600:]}")

def direct(t,root,out,size):
    """Short sequences: one pass, no per-scene FFV1 disk intermediate."""
    clips,n=spans(t)
    w,h=SIZES[size]
    command=[ffmpeg(),"-nostdin","-hide_banner","-v","error","-xerror","-filter_complex_threads","1"]
    video=[]; audio=[]; parts=[]
    scale=f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p"
    for j,(_,_,c) in enumerate(clips):
        command.extend(["-threads","1","-i",str(media_path(root,c["asset"]))])
        a,b=c["start"],c["end"]
        v=f"[V{j}]"; q=f"[A{j}]"
        video.append(v);audio.append(q)
        parts.append(f"[{j}:v]fps=30,trim=start_frame={a}:end_frame={b},setpts=PTS-STARTPTS,{scale}{v}")
        parts.append(f"[{j}:a]aresample=48000,atrim=start_sample={a*1600}:end_sample={b*1600},asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo{q}")
    parts.extend(["".join(video)+f"concat=n={len(video)}:v=1:a=0[V]",
                  "".join(audio)+f"concat=n={len(audio)}:v=0:a=1[A]"])
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        tmp=Path(folder)/"direct.mp4"
        call(command+["-filter_complex",";".join(parts),"-map","[V]","-map","[A]","-c:v","libx264","-threads","3",
                      "-preset","veryfast","-crf","17","-pix_fmt","yuv420p","-colorspace","bt709","-color_primaries","bt709",
                      "-color_trc","bt709","-c:a","aac","-b:a","256k","-movflags","+faststart",str(tmp)],900)
        check(not out.exists(),"output already exists")
        tmp.rename(out)
    return {"frames":n,"size":size,"method":"single-pass short master"}

def render(t,root,out,size="hd"):
    validate(t); check(size in SIZES,"unknown master size")
    clips,n=spans(t)
    check(n<=216000,"assembly capped at 2 hours; split longer projects")
    check(not out.exists() and out.suffix.lower()==".mp4","output must be new .mp4")
    if size!="4k" and len(clips)<=8 and n<=2400:
        return direct(t,root,out,size)
    w,h=SIZES[size]; f=ffmpeg()
    base=[f,"-nostdin","-hide_banner","-v","error","-xerror"]
    # Limit concurrent decoding queues: one actual source and one intermediate at a time.
    # Normalise audio sample accounting against the exact project clock.
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        stage=Path(folder); lines=[]
        for i,(_,_,c) in enumerate(clips):
            source=media_path(root,c["asset"])
            a,b=c["start"],c["end"]
            leaf=f"s{i:04}.nut"
            scale=f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
            v=f"fps=30,trim=start_frame={a}:end_frame={b},setpts=N/(30*TB),{scale},format=yuv420p"
            au=f"aresample=48000,atrim=start_sample={a*1600}:end_sample={b*1600},asetpts=N/SR/TB,aformat=sample_rates=48000:channel_layouts=stereo"
            # Input may be shorter than declared metadata. Overall frame count is verified by caller.
            call(base+["-threads","2","-i",str(source),"-map","0:v:0","-map","0:a:0","-filter_threads","2","-vf",v,"-af",au,
                       "-threads","2","-c:v","ffv1","-c:a","pcm_s24le",str(stage/leaf)],900)
            lines.extend((f"file '{leaf}'",f"duration {(b-a)/30:.9f}"))
        listing=stage/"scenes.ffconcat"
        listing.write_text("\n".join(lines)+"\n",encoding="ascii")
        tmp=stage/"master.mp4"
        call(base+["-f","concat","-safe","1","-i",str(listing),"-vf","setpts=N/(30*TB)",
                   "-af","asetpts=N/SR/TB","-r","30","-c:v","libx264","-threads","4","-preset","fast","-crf","17",
                   "-c:a","aac","-b:a","256k","-movflags","+faststart",str(tmp)],7200)
        check(not out.exists(),"output already exists")
        tmp.rename(out)
    return {"frames":n,"size":size,"method":"scene-segmented linked picture/audio; deliberate fit+pad"}

