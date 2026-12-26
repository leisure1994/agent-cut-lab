"""Revisioned 30 fps review tracks. Fixed local subtitle style, no executable templates."""
import subprocess
import tempfile

from cutcore import spans
from cutlab import check, exact_int, ffmpeg, media_path

TRACKS = ("audio_plan", "captions", "caption_style", "layers", "caption_tracks", "caption_mode", "baked_ranges", "caption_top", "caption_y")
STYLES = ('classic', 'cinema-zh', 'cinema-bi')


def validate_tracks(root, timeline, mix, plan, caps):
    frames = spans(timeline)[1]
    if plan is not None:
        from mixdown import compile_plan
        check(isinstance(plan, dict) and plan.get("unit") == "frames" and
              plan.get("fps") == 30 and plan.get("length") == frames and not mix["ops"],
              "audio plan must cover the timeline at 30 fps and cannot replace an active mix")
        compile_plan(root, plan)
    if caps is not None:
        validate_cues(caps,frames)


def validate_cues(caps,frames):
    check(type(caps) is list and len(caps) <= 800, "expected at most 800 captions")
    prev = 0
    for cue in caps:
        check(type(cue) is dict and set(cue) == {"start", "end", "text"},
              "expected start, end, text for each caption")
        a, b, text = cue["start"], cue["end"], cue["text"]
        check(exact_int(a) and exact_int(b) and prev <= a < b <= frames,
              "overlapping or out-of-bounds caption")
        check(type(text) is str and text.strip() and len(text) <= 160 and
              all(ch.isprintable() or ch in "\n\u3000" for ch in text) and
              not any(ch in text for ch in "{}\\<>") and
              len(text.split("\n")) <= 2 and all(row.strip() for row in text.split("\n")),
              "captions require 1-2 plain text lines without formatting codes")
        prev = b


def select_captions(cues, a, b):
    return [dict(start=max(a, s["start"])-a, end=min(b, s["end"])-a, text=s["text"])
            for s in cues or [] if s["start"] < b and s["end"] > a]


def timecode(f, ass=False):
    # ASS renderer has a centisecond clock. Floor to avoid missing the first
    # frame. At 30 fps a previous frame is always more than 3 ticks earlier.
    ticks = f * 100 // 30 if ass else (f * 1000 + 15) // 30
    seconds, frac = divmod(ticks, 100 if ass else 1000)
    mins, secs = divmod(seconds, 60)
    hours, mins = divmod(mins, 60)
    if ass:
        return f"{hours}:{mins:02}:{secs:02}.{frac:02}"
    return f"{hours:02}:{mins:02}:{secs:02},{frac:03}"


def ass_line(txt,style):
    """Only wrapper-generated style codes. Raw text must pass validate_cues, with no tags."""
    if style not in ('cinema-bi','cinema-zh'):return txt.replace('\n',r'\N')
    import unicodedata
    rows=[]
    for line in txt.split('\n'):
        # Fit wider Latin lines without squeezing the Chinese line.
        cjk=any('\u3400'<=c<='\u9fff' for c in line)
        width=sum(1. if unicodedata.east_asian_width(ch) in ('W','F') else
                  .96 if ch in 'MWmw@%' else .35 if ch in ' !ijlI,.:\'’' else .61 for ch in line)
        size=min((57 if style=='cinema-zh' else 53) if cjk else 48,int(1680/max(1.,width)))
        font='Microsoft YaHei' if cjk else 'Arial'
        rows.append(r'{\fn'+font+r'\fs'+str(size)+r'\fsp0.4}'+line)
    return r'\N'.join(rows)


def sidecars(folder, cues, style=None, top=None, height=None):
    from subtitle_tracks import positioned
    check(style is None or style in STYLES, "unknown caption style")
    if not cues:
        return
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
ScaledBorderAndShadow: yes
WrapStyle: 2

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Dialogue,SimSun,51,&H00DEF0F8,&H00DEF0F8,&H85040609,&H9F020304,0,0,0,0,100,100,2,0,1,1.65,1.2,2,95,95,152,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    if style=='cinema-zh':
        import re
        header=re.sub(r'^Style: Dialogue,.*$', "Style: Dialogue,Microsoft YaHei,57,&H00F1F5F7,&H00F1F5F7,&H20030507,&H92000000,0,0,0,0,100,100,1,0,1,2.8,1.15,2,104,104,103,1",header,flags=re.M)
    if style=='cinema-bi':
        import re
        styledef="Style: Dialogue,Microsoft YaHei,51,&H00F1F5F7,&H00F1F5F7,&H20030507,&H92000000,0,0,0,0,100,100,0.65,0,1,2.7,1.2,2,100,100,69,1"
        header=re.sub(r'^Style: Dialogue,.*$',styledef,header,flags=re.M)
    srt, ass = [], [header]
    for j, cue in enumerate(cues, 1):
        a, b, txt = cue["start"], cue["end"], cue["text"]
        srt.append(f"{j}\n{timecode(a)} --> {timecode(b)}\n{txt}\n\n")
        escaped = ass_line(txt,style)
        for lo,hi,upper in positioned(a,b,top,height):
            pos=r'{\an8}' if upper is True else r'{\an5\pos(960,'+str(upper)+')}' if type(upper) is int else ''
            ass.append(f"Dialogue: 0,{timecode(lo,True)},{timecode(hi,True)},Dialogue,,0,0,0,,{pos}{escaped}\n")
    (folder/"captions.ass").write_text("".join(ass), encoding="utf8")
    (folder/"captions.srt").write_text("".join(srt), encoding="utf-8-sig")


def burn_linked(video, output):
    # Caption filename is fixed and the private render directory is cwd.
    cmd = [ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror", "-threads", "2",
           "-i", str(video), "-map", "0:v", "-map", "0:a", "-filter_threads", "1",
           "-vf", "ass=captions.ass", "-c:v", "libx264", "-threads", "3", "-preset", "veryfast",
           "-crf", "16", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", "-n", str(output)]
    q = subprocess.run(cmd, cwd=output.parent, capture_output=True, timeout=3600)
    check(q.returncode == 0, "subtitle render failed: "+q.stderr[-500:].decode(errors="replace"))


def render_scored(t, root, out, size, sound, burn, *, layers=None, offset=0):
    """Send one source at a time to a single encoder, with an exact audio stem.
    No FFV1 files, audio from MP4 is deliberately replaced only by an explicit plan.
    Each range is independently counted so errors cannot cancel across a cut.
    """
    from master import SIZES
    check(size in SIZES, "unknown render size")
    w, h = SIZES[size]
    clips, n = spans(t)
    check(n <= 216000 and not out.exists(), "invalid length or existing target")
    binary = ffmpeg()
    common = [binary, "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror"]
    cmd = common + ["-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{w}x{h}", "-framerate", "30",
                    "-i", "pipe:0", "-i", str(sound), "-map", "0:v:0", "-map", "1:a:0",
                    "-filter_threads", "1"]
    # A raw pipe loses SAR and colour tags. Without restoring them before
    # ASS/encoding, FFmpeg can apply an extra matrix conversion and shift
    # midtones even when source and target are both Rec.709 SDR.
    vf = "setsar=1,setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
    cmd += ["-vf", vf + (",ass=captions.ass" if burn else "")]
    cmd += ["-c:v", "libx264", "-threads", "3", "-preset", "veryfast", "-crf", "16",
            "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-c:a", "aac", "-ar", "48000", "-b:a", "256k", "-movflags", "+faststart", "-n", str(out)]
    scale = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:"
             "out_color_matrix=bt709:out_range=tv,pad={}:{}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p").format(w, h)
    with tempfile.TemporaryFile(dir=out.parent) as log:
        def detail():
            log.seek(max(0, log.tell()-900))
            return log.read().decode("utf8", "replace")
        enc = subprocess.Popen(cmd, cwd=out.parent, stdin=subprocess.PIPE, stderr=log)
        try:
            from layers import parts,layer_graph
            from fast30 import seek,runs
            cache={}
            for lo,hi,clip,events in parts(runs(clips),layers,offset):
                src = media_path(root, clip["asset"])
                a, b = clip["start"], clip["end"]
                seeking,left,cfr=seek(src,a,b,cache)
                vf = ("" if cfr else "fps=30,")+f"trim=start_frame={left}:end_frame={left+b-a},setpts=N/(30*TB),{scale}"
                extra = (layer_graph(root,w,h,vf,lo,hi,events,cache) if events else
                         ["-map","0:v:0","-filter_threads","1","-vf",vf])
                dec = subprocess.Popen(common + ["-threads", "2", "-protocol_whitelist", "file,pipe", *seeking, "-i", str(src), *extra,
                    "-an", "-fps_mode", "passthrough",
                    "-threads", "1", "-f", "rawvideo", "-pix_fmt", "yuv420p", "pipe:1"],
                    stdout=subprocess.PIPE, stderr=log)
                written = 0
                try:
                    while chunk := dec.stdout.read(1024*1024):
                        enc.stdin.write(chunk)
                        written += len(chunk)
                    if dec.wait(timeout=120):
                        assets=", ".join(dict.fromkeys([clip["asset"]]+[e["asset"] for e in events]))
                        raise ValueError(f"source decode failed at [{lo},{hi}), clip {clip['id']} "
                                         f"V1 [{a},{b}) inputs {assets[:150]}. Run verify. " + detail())
                    check(written == (b-a)*w*h*3//2, "short video range: " + clip["id"])
                finally:
                    dec.stdout.close()
                    if dec.poll() is None:
                        dec.kill()
                        dec.wait()
            enc.stdin.close()
            if enc.wait(timeout=600):
                raise ValueError("scored encode failed: " + detail())
        except BrokenPipeError as exc:
            raise ValueError("scored encoder stopped: " + detail()) from exc
        finally:
            if enc.poll() is None:
                enc.kill()
                enc.wait()
            if not enc.stdin.closed:
                try:
                    enc.stdin.close()
                except BrokenPipeError:
                    pass
    return {"frames": n, "method": "streamed cuts and PCM, single video encode"}
