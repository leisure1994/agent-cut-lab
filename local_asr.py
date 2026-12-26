"""Optional offline Faster Whisper CPU adapter. No model downloads during transcription."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import wave

REQUIRED = ("config.json", "model.bin", "tokenizer.json")
ENV_OFFLINE = ("HF_HUB_OFFLINE","HF_HUB_DISABLE_TELEMETRY","TRANSFORMERS_OFFLINE","DO_NOT_TRACK")

def finite(n,minimum,maximum):
    return type(n) in (int,float) and math.isfinite(n) and minimum <= n <= maximum

def timestamp(ms):
    s,msec=divmod(ms,1000); m,s=divmod(s,60); h,m=divmod(m,60)
    return f"{h:02d}:{m:02d}:{s:02d},{msec:03d}"

def to_srt(doc):
    return "\n".join(f'{i}\n{timestamp(c["start_ms"])} --> {timestamp(c["end_ms"])}\n{c["text"]}\n'
        for i,c in enumerate(doc["cues"],1))

def run(media,model_dir,*,start=0,seconds=90,language=None,threads=2,scratch=None,words=False,ffmpeg_exe=None):
    media=Path(media).resolve(strict=True)
    model_dir=Path(model_dir).resolve(strict=True)
    if not media.is_file() or media.suffix.lower() not in {".mp4",".mov",".mkv",".wav",".mp3",".m4a",".flac",".webm",".ogg",".avi",".aac"}:
        raise ValueError("choose a local supported audio or video file")
    if not model_dir.is_dir() or any(not (model_dir/f).is_file() or (model_dir/f).stat().st_size==0 for f in REQUIRED):
        raise ValueError("offline local model directory needs config.json, model.bin and tokenizer.json")
    if not finite(start,0,86400) or not finite(seconds,.1,600):
        raise ValueError("start must be within 0..86400 seconds; window length within 0.1..600 seconds")
    if type(threads) is not int or not 1<=threads<=4:
        raise ValueError("CPU threads must be within 1..4")
    if language is not None and not (isinstance(language,str) and re.fullmatch(r"[a-z]{2,3}",language)):
        raise ValueError("use an ISO language code such as zh or omit for automatic detection")
    for key in ENV_OFFLINE:
        os.environ[key]="1"
    from faster_whisper import WhisperModel
    import numpy as np
    if ffmpeg_exe is None:
        from cutlab import ffmpeg
        ffmpeg_exe=ffmpeg()
    else:
        ffmpeg_exe=str(Path(ffmpeg_exe).resolve(strict=True))
    t=time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="asr-",dir=scratch) as tmp:
        wav=Path(tmp)/"window.wav"
        # A local pathname is not sufficient to rule out an indirect network reference
        # in a media container. FFmpeg is permitted only file/pipe protocols here.
        args=[ffmpeg_exe,"-nostdin","-v","error","-protocol_whitelist","file,pipe",
              "-threads","1","-ss",str(start),"-i",str(media),"-t",str(seconds),
              "-map","0:a:0","-c:a","pcm_s16le","-ac","1","-ar","16000",str(wav)]
        p=subprocess.run(args,capture_output=True,timeout=180)
        if p.returncode:
            raise ValueError("local audio extraction failed (no readable audio track or unsupported format)")
        if wav.stat().st_size<=100:
            raise ValueError("window contains no audio samples")
        model=WhisperModel(str(model_dir),device="cpu",compute_type="int8",
                           cpu_threads=threads,num_workers=1,local_files_only=True)
        # Decode the known PCM format ourselves; avoids coupling to PyAV demux API changes.
        with wave.open(str(wav),"rb") as pcm:
            audio=np.frombuffer(pcm.readframes(pcm.getnframes()),dtype="<i2").astype("float32")/32768
        spans,info=model.transcribe(audio,task="transcribe",language=language,
                                    beam_size=1,temperature=0,vad_filter=True,
                                    condition_on_previous_text=False,word_timestamps=words)
        offset=round(start*1000); duration=round(info.duration*1000)
        def absolute(v): return offset+min(duration,max(0,round(v*1000)))
        cues=[]
        for seg in spans:
            text=" ".join(seg.text.split()); a,b=absolute(seg.start),absolute(seg.end)
            if not text or a>=b: continue
            cue={"start_ms":a,"end_ms":b,"text":text,"model_avg_log_prob":round(seg.avg_logprob,4),
                 "model_no_speech_prob":round(seg.no_speech_prob,4)}
            if words:
                cue["words"]=[{"start_ms":absolute(w.start),"end_ms":absolute(w.end),"text":w.word.strip(),
                               "model_prob":round(w.probability,4)}
                              for w in (seg.words or []) if absolute(w.start)<absolute(w.end)]
            cues.append(cue)
    return {"schema":"local-asr-1","language":info.language,
            "language_mode":"forced" if language else "detected",
            "language_probability":None if language else round(info.language_probability,4),
            "window_start_ms":offset,"window_duration_ms":duration,
            "runtime_seconds":round(time.perf_counter()-t,3),
            "cues":cues,"requires_review":True}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("media"); p.add_argument("--model-dir",required=True)
    p.add_argument("--start",type=float,default=0); p.add_argument("--seconds",type=float,default=90)
    p.add_argument("--language"); p.add_argument("--threads",type=int,default=2)
    p.add_argument("--scratch"); p.add_argument("--ffmpeg"); p.add_argument("--words",action="store_true")
    p.add_argument("--json-out",type=Path,required=True); p.add_argument("--srt-out",type=Path)
    a=p.parse_args()
    try:
        outs=[a.json_out]+([a.srt_out] if a.srt_out else [])
        resolved=[f.resolve() for f in outs]
        if len(set(resolved))!=len(outs) or any(f.exists() or not f.parent.is_dir() for f in outs):
            raise ValueError("outputs must be distinct new files in existing local directories")
        doc=run(a.media,a.model_dir,start=a.start,seconds=a.seconds,language=a.language,
                threads=a.threads,scratch=a.scratch,words=a.words,ffmpeg_exe=a.ffmpeg)
        for f in outs:
            with f.open("x",encoding="utf8",newline="\n") as target:
                target.write(json.dumps(doc,ensure_ascii=False,indent=2,allow_nan=False)+"\n"
                             if f==a.json_out else to_srt(doc))
        receipt={k:v for k,v in doc.items() if k!="cues"}
        print(json.dumps(dict(receipt,cue_count=len(doc["cues"])),separators=(",",":")))
        return 0
    except ImportError:
        print("Missing optional faster-whisper or FFmpeg dependency; see local_asr_README.md",file=sys.stderr)
    except (OSError,RuntimeError,ValueError,TypeError,subprocess.SubprocessError) as e:
        print(f"ASR refused: {e}",file=sys.stderr)
    return 2

if __name__=="__main__":
    sys.exit(main())

