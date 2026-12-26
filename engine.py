"""Local AI-first edit workspace. No network, UI, or credentials."""
import argparse
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from cutlab import validate, read, check, exact_int, ffmpeg, media_path, write_new
from cutcore import peek, apply, spans
from avcore import prepare, render
import copy
import subtitle_tracks as subs
import tempfile
from prooftracks import STYLES, TRACKS, validate_tracks, select_captions, sidecars, burn_linked, render_scored

FORMATS="film episode trailer ad motion_comic short spoken"
ID=re.compile(r"[A-Za-z0-9_-]{1,48}")
DISPATCH={
    "verify":"Check local sources for a window or the full edit. Optional base, window, detail, verify_from (prior full proof). A project can pin a receipt in source-integrity.json. No changes, re-baselining or repair.",
    "status":"Optional window:[a,b]. Return edit revision, scene offsets, review state and local origin_map_sha256 if present.",
    "ride":"Propose a local gain change on explicit sound indices. Use base, window [start,end), ramp [attack,release] in frames, indices and delta_db (-48 to 12), scalar or one per index. Blends with existing automation. Check unselected_inverted before applying to a corrected stem. Pass proposed_adjust to listen or audition with name and window, or to adjust to commit.",
    "listen":"Audio-only PCM review, no video or commit. Pass name, base, window up to 1800 frames. Optional saved base_sha256, WAV buses OR solo indices (up to 128 explicit events), sound changes, compare:true for before/after, note and verify_from. Returns local WAV locations, peaks and sample differences. Needs conformed 48k stereo.",
    "sync_check":"Read-only full proof clock check. Pass proof (the local full preview or delivery for this revision), optional base, base_sha256, under_seconds (positive integer, strict playback limit). delivery.endpoints measures actual container, stream and packet ends, and decoded AAC padding separately. Recompute every PCM sample and compare AAC to the programme mix, check picture timestamps. Up to 128 optional anchors [{index,reference,sample}], sound cue index and the expected 48 kHz reference sample at its start. Reference must be another active WAV. Returns local findings unchanged. Rechecks up to 24 ambiguous AAC examples in 5 s and 12 s windows under delivery_context, keeping unresolved spans for review. Does not infer lip motion.",
    "audio_check":"Read-only audit of music, edits and possible carried source mix. Optional base, base_sha256, window:[a,b), limit 1..256, offset. Optional phase_pairs:[[bed_index,inverse_index],...] requires base, explicit window <=1800 frames and verified file baselines. Checks existing subtraction, offers changes only for high-confidence matches. Reports carried same-source jumps, co-terminal crossfades, nearby picture edits within 3 frames, music event spans, exact source samples and gain automation. Optional origin_map_sha256 from status with base and base_sha256 adds separate pinned recovered-bed origin clocks. Cannot infer speech sync from timing alone.",
    "locate":"Read-only time lookup at 30 fps, no implicit clock choice. Pass time as integer frame or label. format auto returns possible readings including ms (minutes:seconds) and sf (seconds:frames), msf, hms and hmsf. Optional exact project-relative asset reverses the lookup to direct picture, retimed layer or 48 kHz sound usage. Reports out-of-range, repeated uses, skipped V1 spans, nearby cuts, music continuity, potential jumps in carried mix and dialogue captions. Optional radius 0..900 frames, base, base_sha256, offset, limit 1..16. Read tracks or listen for detail. Optional origin_map_sha256 from status with base and base_sha256 adds explicit recovered-bed source clocks and reverse hits labelled bed_origin. No inferred file relationships.",
    "tracks":"Read events crossing window [in,out) in programme frames. Returns full events, event spans (including disabled layers with enabled:false), source handles, source_frame_map when retimed and base. Use targets picture, layer, sound, zh, en or caption. A picture row can offer roll:{right_id,seam,range_inclusive,overlays,continuous_source}. Range covers one seam, with other seams fixed. Pass base with next_offset as offset to page. Optionally pin the returned base_sha256 to reject stale pages.",
    "audition":"Render temporary event changes without committing them. Use base, changes, new name, [in,out) window up to 1800 frames. Optional base_sha256, size preview or hd, note, verify_from (prior full proof). For picture roll changes, include the entire displaced span inside the window. Cannot be approved or used for handoff. Use adjust to commit the original changes.",
    "adjust":"Commit selected parameters under a revision guard. Pass base, optional base_sha256 and changes:[{target,index,set:{...}}] from tracks, max 128. sound: gain_db/gain_points/polarity/delay_samples/envelopes/fade_in/fade_out/fade_shape/at/length/source/source_subframe, layer: enabled (boolean)/opacity/crop_bp/rect_bp/cadence24/frame_map/grade_yuv/fades/at/length/source/lane, zh/en/caption: text/start/end. Use gain_points:[[local frame,relative dB],...] with 2..128 increasing points from 0 to length at -96..+18 dB, linearly interpolated in dB. Polarity +1/-1 for phase-aligned stems. Optional delay_samples (-0.5..0.5 sample, positive is later) on inverted WAV corrections only, phase match first via audio_check. Null resets optional fields. Inherited envelopes (1..8) preserve overlapping fade clocks as offset, length, fade_in, fade_out and optional fade_shape. To move V1 cuts without changing any other track, pass only picture changes (1..64), each index is the left clip, set:{roll_to:frame,right_id:adjacent ID} from tracks. Needs an independent score. For ripple, relinks and track changes use edit.",
    "edit":"base revision; optional cut:{base,ops}, markers:{id:[in,out]}, timeline, mix:{base,assets,ops}, audio_plan, layers (MP4/PNG on V2..V8, enabled:false keeps a hidden editable source on its own lane, optional crop_bp source and rect_bp destination each [left,top,right,bottom] edges 0..10000 minimum side 250, fill explicit box or contain centered, optional cadence24 phase -2..4 for normalized 24p or frame_map absolute source frame indices, first = source, forward steps 0..4, one entry per frame up to 1800, grade_yuv [Ygain,Ybias,Ug,Ub,Vg,Vb] gains per mille 500..1600 and shifts in tenths of a code -480..480 on normalized SDR video), captions or caption_tracks/ caption_mode and caption_style, caption_top [[in,out]] for top alignment, caption_y [[in,out,centerY]] at 150..930 on a 1080-height canvas, baked_ranges for already subtitled picture, or restore revision. Commit atomically.",
    "subtitles":"Parse an explicit, local bilingual SRT relative to the project. Returns edit-ready independent caption_tracks and audit. Does not modify the revision.",
    "inspect":"Read-only short-clip and subtitle review with timecodes. Separate source-internal flashes from possible leftovers at edits.",
    "evidence":"List sources or index cut candidates and/or acoustic pauses for one stable clip ID.",
    "preview":"Render a proof, optionally HD/on window. Preview a frame range with the same mix and editable captions as the full cut. Optional burn_captions:false for a clean picture. reuse_picture pins a whole verified local sibling preview, requires unchanged visible picture, subtitles, size and source hashes. Video is packet-checked before publication. Use reuse_stems with an existing full proof name to verify and reuse unchanged PCM. share_identical:true requires both reuse options on the same local proof and an identical audio plan. It shares one immutable MP4 via a hard link. Optional verify_from checks active sources against a prior full proof.",
    "tone":"Read recorded film tone approval; only the human CLI may approve.",
    "guide":"Read a genre quality contract. Optional kind to override project genre.",
    "deliver":"Render the checked head revision and QC report. Film requires explicit recorded approval. Optional verify_from checks media against a prior full proof."
}

def name(s):
    check(type(s) is str and ID.fullmatch(s) is not None,"invalid name")
    return s

def digest(path):
    h=hashlib.sha256()
    with path.open("rb") as stream:
        while (buf:=stream.read(1048576)):
            h.update(buf)
    return h.hexdigest()

def proof_inputs(root, timeline, plan, expected=None, layers=None):
    """Bind all referenced picture and sound bytes to a full proof."""
    from mixdown import local
    sources={c["asset"]:media_path(root,c["asset"]) for c in timeline["clips"]}
    for cue in plan["cues"]:
        sources.setdefault(cue["media"],local(root.resolve(),cue["media"]))
    from layers import layer_path
    for layer in layers or []:
        sources[layer['asset']]=layer_path(root,layer['asset'])
    if expected is not None:
        check(type(expected) is dict and sources.keys()==expected.keys(),"proof media list changed")
    result={}
    for key,src in sorted(sources.items()):
        result[key]=digest(src)
        if expected is not None:
            check(result[key]==expected[key],"source media changed since proof: "+key)
    return result

def no_mix(t):
    return {"base":t["revision"],"assets":{},"ops":[]}

def require_config(root):
    cfg=read(root/"project.json")
    check(type(cfg) is dict and cfg.get("schema")==1,"unknown project")
    return cfg

def saved(root,rev):
    return root/"revisions"/f"{rev:06}.json"

def head(root):
    paths=sorted(p for p in (root/"revisions").glob("*.json") if re.fullmatch(r"\d{6}",p.stem))
    check(paths,"no edit revisions found")
    return read(paths[-1])

@contextlib.contextmanager
def exclusive(root):
    lock=root/".write.lock"
    with lock.open("x",encoding="ascii") as f:
        f.write(str(os.getpid())+"\n")
    try: yield
    finally: lock.unlink()

def atomic_new(path,obj):
    with tempfile.TemporaryDirectory(dir=path.parent) as td:
        q=Path(td)/"new.json"
        write_new(q,obj)
        # Windows rename refuses overwrite; writer lock protects project and names.
        check(not path.exists(),"target already exists")
        q.rename(path)

def validate_files(root,t,mix):
    for c in t["clips"]: media_path(root,c["asset"])
    for record in mix["assets"].values(): media_path(root,record[0])
    if mix["ops"]: prepare(t,mix)

def initialize(root,t,kind):
    check(kind in FORMATS.split(),"unsupported project type")
    t=copy.deepcopy(validate(t)); t["revision"]=0
    m=no_mix(t)
    check(root.is_dir(),"create a project folder and place local MP4 media in it first")
    validate_files(root,t,m)
    with exclusive(root):
        check(not (root/"project.json").exists(),"target project already exists")
        for sub in ("revisions","outputs","receipts"): (root/sub).mkdir(exist_ok=True)
        atomic_new(saved(root,0),{"rev":0,"timeline":t,"mix":m,"note":"initial"})
        atomic_new(root/"project.json",{"schema":1,"kind":kind})
    return {"rev":0,"kind":kind}

def trim_preview(root,t,m,a,b):
    seq,n=spans(t)
    check(exact_int(a) and exact_int(b) and 0<=a<b<=n,"invalid preview range")
    q=copy.deepcopy(t); q["clips"]=[]
    for l,r,c in seq:
        s,e=max(a,l),min(b,r)
        if s<e:
            k=c.copy();k["start"]+=s-l;k["end"]=c["start"]+e-l
            q["clips"].append(k)
    # Render geometry uses sliced mix operations. Duck envelope is shifted from original coords below.
    m2=copy.deepcopy(m); m2["ops"]=[]
    for v in m["ops"]:
        if v[0]=="cover":
            _,l,r,k,src=v
            s,e=max(a,l),min(b,r)
            if s<e:m2["ops"].append(["cover",s-a,e-a,k,src+s-l])
        elif v[0]=="music":
            _,k,src,gain=v
            m2["ops"].append(["music",k,src+a,gain])
        elif v[0]=="duck":
            _,ranges,attack,release,floor=v
            # Use render-time original time offset to preserve envelopes across proof boundaries.
            if any(x-attack<b and y+release>a for x,y in ranges):
                clipped=[[max(x,a)-a,min(y,b)-a] for x,y in ranges if x<b and y>a]
                if clipped:m2["ops"].append(["duck",clipped,attack,release,floor])
    return q,m2

def locked_spans(t):
    seq,_=spans(t)
    return {c["id"]:(l,r,c) for l,r,c in seq if c["locked"]}

def cut_state(root,d,args,*,stage=False):
    check(type(args.get("base")) is int and args["base"]==d["rev"],"stale base")
    modes=[key for key in ("restore","timeline","cut") if key in args]
    check(len(modes)<=1 and (modes or "mix" in args or any(k in args for k in TRACKS)),"choose one edit source or a mix update")
    check(type(args.get("note","")) is str and len(args.get("note",""))<=400,"invalid edit note")
    t=copy.deepcopy(d["timeline"])
    tracks={k:copy.deepcopy(args.get(k,d.get(k))) for k in TRACKS}
    if "restore" in args:
        check(not any(k in args for k in TRACKS), "restore takes its tracks from the saved revision")
        source=args["restore"]
        check(type(source) is int and 0<=source<d["rev"] and "mix" not in args,"invalid restore")
        saved_rev=read(saved(root,source))
        tracks={k:copy.deepcopy(saved_rev.get(k)) for k in TRACKS}
        t,m=copy.deepcopy(saved_rev["timeline"]),copy.deepcopy(saved_rev["mix"])
        check(all(locked_spans(t).get(k)==v for k,v in locked_spans(d["timeline"]).items()),"restore would change a locked clip")
    else:
        if modes:
            check(not d["mix"]["ops"] or "mix" in args,
                  "timeline edits need replacement mix positions to avoid silent desync")
        if "timeline" in args:
            q=copy.deepcopy(validate(args["timeline"]))
            check(q["revision"]==d["rev"],"stale timeline")
            locks=locked_spans(t)
            check(all(locked_spans(q).get(k)==v for k,v in locks.items()),"full edit would change a locked clip")
            t=q
        if "cut" in args:
            req=copy.deepcopy(args["cut"])
            check(req.get("base")==d["rev"],"stale cut base")
            t,_=apply(t,req,{"rev":d["rev"],"markers":args.get("markers",{})})
        def geometry(tl):
            return [(c["id"],c["asset"],c["start"],c["end"]) for c in tl["clips"]]
        if geometry(t)!=geometry(d["timeline"]):
            for k in ("audio_plan","captions","caption_tracks","layers","baked_ranges","caption_top","caption_y"):
                check(not d.get(k) or k in args, f"changed cuts require replacement {k} or explicit null")
        m=copy.deepcopy(args.get("mix",d["mix"]))
        check(type(m) is dict and set(m)=={"base","assets","ops"} and
              m["base"]==d["rev"] and type(m["assets"]) is dict and type(m["ops"]) is list,"invalid or stale mix")
    rev=d["rev"]+1
    check(rev<1000000,"revision limit reached")
    m["base"]=t["revision"]=rev
    validate(t);validate_files(root,t,m)
    s={"rev":rev,"timeline":t,"mix":m,"note":args.get("note","")}
    validate_tracks(root,t,m,tracks["audio_plan"],tracks["captions"])
    lanes=tracks["caption_tracks"]
    check(lanes is None or tracks['captions'] is None, "use captions or caption_tracks, not both")
    if lanes is not None:
        subs.validate(lanes,spans(t)[1])
        check(tracks["caption_mode"] is None or tracks["caption_mode"] in subs.MODES, "unknown caption mode")
    else:
        if "caption_tracks" in args and "caption_mode" not in args:tracks["caption_mode"]=None
        check(tracks['caption_mode'] is None, "caption_mode requires independent language tracks")
    check(tracks["caption_style"] is None or tracks["caption_style"] in STYLES,"unknown caption style")
    from layers import validate_layers
    validate_layers(root,t,tracks["layers"],tracks["audio_plan"])
    subs.validate_baked(tracks['baked_ranges'],spans(t)[1])
    subs.validate_positions(tracks['caption_top'],spans(t)[1])
    subs.validate_height(tracks['caption_y'],spans(t)[1],tracks['caption_top'])
    s.update({k:v for k,v in tracks.items() if v is not None})
    check(len(json.dumps(s,ensure_ascii=False,indent=2).encode("utf8"))<1999000, "revision too large")
    if stage:return s
    atomic_new(saved(root,rev),s)
    return {"rev":rev,"frames":spans(t)[1],"cuts":len(t["clips"]),"mix_ops":len(m["ops"])}

def review(root):
    path=root/"tone.json"
    return read(path) if path.exists() else None

def qc_video(path,frames):
    q=subprocess.run([ffmpeg(),"-hide_banner","-nostdin","-v","info","-xerror","-i",str(path),"-map","0:v:0","-map","0:a:0",
                      "-vf","blackdetect=d=0.15:pix_th=0.10","-af","astats=metadata=0:reset=0,loudnorm=print_format=json",
                      "-f","null","-","-progress","pipe:1","-nostats"],
                     capture_output=True,text=True,errors="replace",check=True,timeout=max(230,min(3600,frames//6)))
    ns=[int(s[6:]) for s in q.stdout.splitlines() if s.startswith("frame=")]
    check(ns and ns[-1]==frames,"QA frame count mismatch")
    peaks=re.findall(r"Peak level dB:\s*(-?[\d.]+|-inf)",q.stderr)
    check(bool(peaks),"QA found no audio statistics")
    peak=float(peaks[-1])
    samples=re.findall(r"Number of samples:\s*([\d.]+)",q.stderr)
    count=int(float(samples[-1])) if samples else None
    check(count is not None and abs(count-frames*1600)<=2048,"decoded audio has missing/excess samples beyond AAC padding")
    m=re.search(r'\{\s*"input_i".*?\}',q.stderr,re.S)
    metrics=json.loads(m[0]) if m else {}
    def number(k):
        val=float(metrics.get(k,"-inf"))
        return val if abs(val)!=float("inf") else None
    return {"decoded_frames":ns[-1],"decoded_audio":True,"audio_samples_48k":count,"sample_peak_dbfs":peak if peak!=float("-inf") else None,
            "integrated_lufs":number("input_i"),"true_peak_dbtp":number("input_tp"),
            "black_candidates":[[float(x),float(y)] for x,y in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)",q.stderr)],
            "checks_not_included":["subjective edit quality","subtitle safe area"]}

def checked_stems(root,proof,plan,n):
    """Read only local full-length, non-aliased, verified outputs. Never trust a previous mix by name alone."""
    from streammix import compatible, write_stems
    from mixdown import compile_plan
    proof=name(proof)
    prior=read(root/'receipts'/(proof+'.json'))
    label='outputs/'+proof+'-stems'
    folder=(root/label).resolve(strict=True)
    check(folder==root/label and prior.get('stems')==label and prior['window']==[0,n],
          'reuse needs the original full proof name with local stems')
    old=prior['mix']
    check(prior.get('audio_plan_source')=='revision' and old.get('renderer')=='block-pcm' and
          old.get('source_window_samples')==[0,n*1600] and old['samples']==n*1600,'requires full block PCM')
    key=hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    check(prior.get('audio_plan_sha256')==key,'mix plan differs from earlier proof')
    check((folder/'receipt.json').resolve(strict=True).parent==folder and read(folder/'receipt.json')==old,'stem receipt changed')
    count,src,need,duck=compile_plan(root,plan)
    check(count==n*1600 and compatible(need),'expected checked 48 kHz WAV media')
    counts=write_stems(src,duck,0,count,folder,compare=True)
    check(old['stems']==counts,'stem counts differ')
    files={s:digest(folder/(s+'.wav')) for s in (*counts,'mix-preview')}
    if 'stems_sha256' in prior:
        check(files==prior['stems_sha256'],'stem bytes changed since proof')
    return folder,old,files

def work(root,action,args):
    cfg=require_config(root)
    if action=="sync_check":
        from sync_check import audit
        d=head(root)
        try:result=audit(root,d,args)
        except (RuntimeError,ImportError,OverflowError,IndexError) as e:
            raise ValueError('sync measurement failed: '+str(e)[:160])from e
        check(head(root)==d,"head changed during sync check")
        return result
    if action=="audio_check":
        from score import inspect_score
        d=head(root);raw=saved(root,d['rev']).read_bytes()
        check(json.loads(raw)==d,"revision changed during lookup")
        check(type(args)is dict,"expected audio_check request")
        query=args.copy();identity=hashlib.sha256(raw).hexdigest()
        check(query.pop("base_sha256",identity)==identity,"stale audio_check revision digest")
        phase=query.pop("phase_pairs",None)
        query.pop("origin_map_sha256",None)
        result=dict(inspect_score(d,query),base_sha256=identity)
        if "origin_map_sha256" in args:
            from bed_origin import resolve,audit as origin_audit
            origin=resolve(root,d,args,identity)
            result["origin_map"]=origin["summary"]
            result["origin_mix"]=origin_audit(origin,d,result["window"])
        if "phase_pairs" in args:
            from score import phase_report
            try:result["phase"]=phase_report(root,d,query,phase,identity)
            except (ImportError,RuntimeError,OverflowError,IndexError) as ex:
                raise ValueError("phase measurement failed: "+str(ex)[:180])from ex
        check(head(root)==d and digest(saved(root,d["rev"]))==identity,"revision changed during sound lookup")
        return result
    if action=="verify":
        from media_integrity import audit
        d=head(root);result=audit(root,d,args)
        check(head(root)==d,"head changed during verification")
        return result
    if action=="ride":
        from ride import propose
        from media_integrity import read_local
        d=head(root);doc,identity=read_local(saved(root,d["rev"]))
        check(doc==d,"revision changed during lookup")
        result=propose(d,args,identity)
        check(head(root)==d and digest(saved(root,d["rev"]))==identity,"revision changed during ride")
        return result
    if action in ("tracks","locate"):
        from track_window import view
        from locate import lookup
        d=head(root);p=saved(root,d["rev"])
        raw=p.read_bytes()
        check(json.loads(raw)==d,"revision changed during lookup")
        check(type(args)is dict,"expected "+action+" request")
        query=args.copy();identity=hashlib.sha256(raw).hexdigest()
        check(query.pop("base_sha256",identity)==identity,"stale "+action+" revision digest")
        origin=None
        if action=="locate" and "origin_map_sha256" in args:
            from bed_origin import resolve
            query.pop("origin_map_sha256")
            origin=resolve(root,d,args,identity)
        page=lookup(root,d,query,origin=origin)if action=="locate"else view(d,query)
        check(head(root)==d and digest(p)==identity,"revision changed during track lookup")
        return dict(page,base_sha256=identity)
    if action=="inspect":
        from inspect_edit import report
        return report(head(root),args)
    if action=="status":
        d=head(root); t=d["timeline"]; n=spans(t)[1]
        p={"kind":cfg["kind"],"rev":d["rev"],"frames":n,"fps":t["fps"],"mix_ops":len(d["mix"]["ops"]),"tone":review(root)}
        if "window" in args: p["window"]=peek(t,*args["window"])["window"]
        p["audio_cues"]=len((d.get("audio_plan") or {}).get("cues",[]))
        p["caption_count"]=len(subs.visible(d))
        if d.get("caption_tracks"):
            p["languages"]={k:len(v) for k,v in d["caption_tracks"].items()}
            p["caption_mode"]=d.get("caption_mode","both")
        if d.get("baked_ranges"):p["baked_ranges"]=d["baked_ranges"]
        p["layer_count"]=len(d.get("layers",[]))
        p["disabled_layers"]=sum(e.get('enabled',True) is False for e in d.get('layers',[]))
        if d.get("caption_y"):p["caption_y"]=d["caption_y"]
        if d.get("caption_top"):p["caption_top"]=d["caption_top"]
        p["caption_style"]=d.get("caption_style","classic")
        from bed_origin import advertise
        p.update(advertise(root))
        if args.get("full"):
            p["timeline"],p["mix"]=t,d["mix"]
            p.update({k:d[k] for k in TRACKS if k in d})
        return p
    if action=="subtitles":
        d=head(root)
        lanes,audit=subs.local(root,args.get("asset"),spans(d["timeline"])[1],args.get("layout","auto"))
        return {"base":d["rev"],"caption_tracks":lanes,"audit":audit}
    if action=="guide":
        from profiles import contract
        name_map={"ad":"advertisement","motion_comic":"animated_serial","spoken":"voice"}
        k=args.get("kind",cfg["kind"])
        return contract(name_map.get(k,k))
    if action=="evidence":
        from cutcore import audio_index, project_marks
        d=head(root); q=d["timeline"]["clips"]
        if "clip" not in args:
            return {"rev":d["rev"],"clips":[[c["id"],c["asset"],c["start"],c["end"]] for c in q]}
        c=next((c for c in q if c["id"]==args["clip"]),None)
        check(c is not None,"clip not found")
        if "contact" in args:
            import base64
            from assetindex import contact
            frames=args["contact"]
            check(type(frames)is list and all(type(f)is int and c["start"]<=f<c["end"] for f in frames),"frame outside selected clip")
            data=contact(root,c["asset"],frames)
            return {"rev":d["rev"],"clip":c["id"],"source_frames":frames,"columns":3,
                    "_jpeg":base64.b64encode(data).decode("ascii")}
        mode=args.get("type","audio")
        check(mode in {"audio","picture"},"invalid evidence type")
        source=media_path(root,c["asset"])
        st=source.stat()
        cache_id=hashlib.sha256(json.dumps([mode,c["asset"],c["limit"],st.st_size,st.st_mtime_ns]).encode()).hexdigest()
        cache=root/"receipts"/("index-"+cache_id+".json")
        hit=cache.is_file()
        if hit: ri=read(cache)
        else:
            if mode=="audio":ri=audio_index(root,c["asset"],c["limit"])
            else:
                from assetindex import visual
                ri=visual(root,c["asset"],c["limit"])
            with exclusive(root):
                if not cache.exists(): atomic_new(cache,ri)
        result={"rev":d["rev"],"clip":c["id"],"cache":hit,"source_index":ri}
        if mode=="audio":result["timeline_markers"]=project_marks(d["timeline"],ri)
        return result
    if action=="tone" and not args: return review(root)
    with exclusive(root):
        d=head(root)
        staged=None;rolls=None
        if action=="listen":
            from listen_audio import listen
            return listen(root,d,args)
        if action in {"adjust","audition"}:
            from track_window import request,table,bounds
            fields={"base","changes","base_sha256","note"}
            if action=="audition":fields|={"name","size","window","verify_from"}
            check(set(args)<=fields,"unknown change field")
            raw=saved(root,d["rev"]).read_bytes()
            check(json.loads(raw)==d,"revision changed during lookup")
            identity=hashlib.sha256(raw).hexdigest()
            if "base_sha256" in args:check(args["base_sha256"]==identity,"base fingerprint mismatch")
            intent={k:args[k] for k in ("base","changes","note") if k in args}
            req=request(d,intent)
            if 'cut' in req:
                from picture_roll import report
                rolls=report(d,intent['changes'])
            if action=="adjust":
                result=cut_state(root,d,req)
                if rolls:result['picture_rolls']=rolls
                return result
            label=name(args.get("name"))
            win=args.get("window")
            check(type(win) is list and len(win)==2 and all(exact_int(i) for i in win) and
                  0<=win[0]<win[1]<=spans(d['timeline'])[1] and win[1]-win[0]<=1800,"audition needs 1..1800 frames")
            check(args.get("size","preview") in ("preview","hd"),"choose preview or hd for audition")
            candidate=cut_state(root,d,req,stage=True)
            old,new=table(d),table(candidate)
            def touches(c):
                k=c["target"];i=c["index"]
                return any(x<win[1] and y>win[0] for x,y in (bounds(k,tab[k][i]) for tab in (old,new)))
            if rolls:
                check(all(win[0]<=row['changed'][0] and row['changed'][1]<=win[1] for row in rolls),
                      'include the entire moved V1 span in the audition window')
                check(all(candidate.get(k)==d.get(k)for k in TRACKS),'picture roll moved a non-V1 track')
            else:
                check(all(touches(c) for c in intent["changes"]),"each change must touch the audition window")
            staged=dict(**intent,base_sha256=identity)
            d=candidate
            d["timeline"]["revision"]=d["mix"]["base"]=d["rev"]=staged["base"]
        if action=="edit": return cut_state(root,d,args)
        if action=="tone":
            check(cfg["kind"]=="film","tone gate applies to film projects")
            proof=name(args.get("preview"))
            r=read(root/"receipts"/(proof+".json"))
            clip=root/"outputs"/(proof+".mp4")
            check(r["mode"]=="preview" and r["rev"]==d["rev"] and digest(clip)==r["sha256"],"proof is stale or has changed")
            check(args.get("decision")=="approve" and type(args.get("comment")) is str and args["comment"].strip(),
                  "human approval note required")
            check(not (root/"tone.json").exists(),"approval already recorded")
            receipt={"rev":d["rev"],"preview":proof,"decision":"approve","comment":args["comment"][:600]}
            atomic_new(root/"tone.json",receipt)
            return receipt
        check(action in {"preview","deliver","audition"},"unknown tool")
        if action=="deliver" and cfg["kind"]=="film":
            gate=review(root)
            check(gate and gate["decision"]=="approve","film first needs human approval of a preview")
        n=spans(d["timeline"])[1]; a,b=args.get("window",[0,n])
        check(action!="deliver" or (a==0 and b==n),"deliver always covers the whole timeline")
        size=args.get("size","preview")
        t,m=trim_preview(root,d["timeline"],d["mix"],a,b)
        stem=name(args.get("name"))
        out=root/"outputs"/(stem+".mp4")
        receipt=root/"receipts"/(stem+".json")
        stem_output=root/"outputs"/(stem+"-stems")
        audio_plan=args.get("audio_plan",d.get("audio_plan"))
        check("audio_plan" not in args or audio_plan is not None,"null clears sound only through edit")
        validate_tracks(root,d["timeline"],d["mix"],audio_plan,d.get("captions"))
        from layers import validate_layers
        overlays=d.get("layers")
        validate_layers(root,d["timeline"],overlays,audio_plan)
        if d.get("caption_tracks"):subs.validate(d["caption_tracks"],n)
        all_caps=subs.visible(d,args.get('caption_mode'))
        masks=d.get('baked_ranges')
        subs.validate_baked(masks,n)
        subs.validate_positions(d.get('caption_top'),n)
        top=subs.window_positions(d.get('caption_top'),a,b)
        subs.validate_height(d.get('caption_y'),n,d.get('caption_top'))
        height=subs.window_height(d.get('caption_y'),a,b)
        captions=select_captions(all_caps,a,b)
        burn_lines=select_captions(subs.for_burn(all_caps,masks),a,b)
        language_cues={k:select_captions(v,a,b) for k,v in d.get('caption_tracks',{}).items()}
        language_paths={k:out.with_suffix('.'+k+'.srt') for k,v in language_cues.items() if v}
        check(all(not p.exists() for p in language_paths.values()),'language sidecar already exists')
        check(type(args.get("burn_captions",True)) is bool, "burn_captions must be boolean")
        burn=bool(burn_lines) and args.get("burn_captions",True)
        srt=out.with_suffix(".srt")
        check(not captions or not srt.exists(), "subtitle output already exists")
        check(not (out.exists() or receipt.exists() or stem_output.exists()),"output already exists")
        # Bind only the complete revision-driven proofs eligible for OTIO
        # handoff. A short selection must not hash all of a long source reel.
        bound=(staged is None and audio_plan is not None and "audio_plan" not in args and a==0 and b==n and n<=216000)
        if "reuse_picture" in args:
            check(action=="preview" and bound,"reuse_picture needs a full preview and saved audio plan")
        reuse=args.get("reuse_stems")
        if "reuse_stems" in args:
            check(action=="preview" and bound and type(reuse) is str,"reuse requires full preview and revision audio plan")
            name(reuse)
        share=args.get("share_identical",False)
        if "share_identical" in args:
            check(type(share) is bool and action=="preview" and bound,"share_identical requires a full preview and boolean")
        if share:
            pinning=args.get("reuse_picture")
            check(type(pinning) is dict and reuse and pinning.get("project")==root.name and pinning.get("proof")==reuse,
                  "share_identical needs matching picture and audio from this project")
        from media_integrity import load_baseline,compare,hash_file
        check("verify_from" not in args or type(args["verify_from"]) is str,"invalid verification proof")
        baseline=load_baseline(root,args.get("verify_from"))
        checked=None
        if baseline:
            checked_rev=hash_file(saved(root,d["rev"]))
            guarded=dict(d,audio_plan=audio_plan)
            checked=compare(root,guarded,[a,b],baseline,strict=True)
        if bound:
            rev_hash=digest(saved(root,d["rev"]))
            source_hashes=(checked["observed_sha256"] if checked else proof_inputs(root,d["timeline"],audio_plan,layers=overlays))
        locked_picture=None
        if "reuse_picture" in args:
            from reuse_picture import pin
            locked_picture=pin(root,d,args["reuse_picture"],source_hashes,size,burn,args.get('caption_mode',d.get('caption_mode','both')),n)
        with tempfile.TemporaryDirectory(dir=out.parent) as scratch:
            scratch=Path(scratch)
            temp=scratch/"output.mp4"
            sidecars(scratch,captions,d.get("caption_style"),top,height)
            if burn and burn_lines!=captions:
                subset=scratch/"for-picture";subset.mkdir()
                sidecars(subset,burn_lines,d.get("caption_style"),top,height)
                (subset/"captions.ass").replace(scratch/"captions.ass")
            result={}
            stem_info=None
            if audio_plan is not None:
                from mixdown import mixdown
                if reuse is not None:
                    audio_path,stem_info,pcm_hash=checked_stems(root,reuse,audio_plan,n)
                else:
                    audio_path=scratch/"stems"
                    stem_info=mixdown(root,audio_plan,audio_path,window_samples=(a*1600,b*1600))
                    pcm_hash={k:digest(audio_path/(k+'.wav')) for k in (*stem_info['stems'],'mix-preview')}
                if share:
                    from reuse_picture import share_proof
                    result=share_proof(root,locked_picture,temp,d,stem_info,pcm_hash)
                elif locked_picture is not None:
                    from reuse_picture import render as remux_picture
                    result=remux_picture(locked_picture,audio_path/"mix-preview.wav",temp,n,size)
                else:
                    result=render_scored(t,root,temp,size,audio_path/"mix-preview.wav",burn,layers=overlays,offset=a)
                for k,v in pcm_hash.items():
                    check(digest(audio_path/(k+'.wav'))==v,'stems changed during render: '+k)
            elif m["ops"]:
                check(size=="preview","larger direct master currently works only for linked source audio; use the formats layer to transcode a mixed master")
                result=render(t,m,root,temp)
            elif size!="preview" or b-a>5400 or len(t["clips"])>24:
                from master import render as render_master
                result=render_master(t,root,temp,size)
            else:
                from cutlab import render as render_main
                result=render_main(t,root,temp)
            if burn and audio_plan is None:
                burn_linked(temp,scratch/"subtitled.mp4")
                temp=scratch/"subtitled.mp4"
            # Synchronize the muxer's writes before checking the finished file. Count frames
            # independently, and never publish an output after inconsistent reads.
            if not share:
                with temp.open("r+b") as finalized:
                    finalized.flush()
                    os.fsync(finalized.fileno())
            first=hash_file(temp)
            qa=qc_video(temp,b-a)
            reused=(result or {}).get("picture_reuse")
            result={"mode":action,"rev":d["rev"],"window":[a,b],"output":"outputs/"+stem+".mp4",
                    "sha256":digest(temp),"qa":qa,"size":size,"renderer":(result or {}).get("method","proxy-AV"),"sliced_envelopes":action in ("preview","audition") and (a>0 or b<n)}
            check(first==result["sha256"],"inconsistent output fingerprint across QA")
            if locked_picture is not None:
                check(reused==locked_picture[1] and head(root)==d,'picture binding or head changed')
                result['picture_reuse']=reused
                if share:
                    check(temp.samefile(locked_picture[0]) and first==reused['source']['video_sha256'],
                          'shared preview changed during QC')
                    result['shared_identical']=True
                    result['inherited_sync']=True
            if staged is not None:
                check(digest(saved(root,d["rev"]))==staged["base_sha256"] and head(root)["rev"]==d["rev"],"base changed during audition")
                if rolls:result['picture_rolls']=rolls
                result["proposed_adjust"]=staged
                result["proposal_sha256"]=hashlib.sha256(json.dumps(staged,sort_keys=True,separators=(",",":")).encode()).hexdigest()
                result["committed"]=False
            check(not out.exists(),"output already exists")
            if bound:
                check(digest(saved(root,d["rev"]))==rev_hash,"revision file changed during render")
                result["revision_sha256"]=rev_hash
                result["input_sha256"]=proof_inputs(root,d["timeline"],audio_plan,source_hashes,layers=overlays)
            if checked:
                check(checked_rev==hash_file(saved(root,d["rev"])) and head(root)["rev"]==d["rev"],"revision changed during verified render")
                check(baseline==load_baseline(root,args.get("verify_from")),"media baseline changed during render")
                if not bound:
                    end_check=compare(root,guarded,[a,b],baseline,strict=True)
                    check(checked==end_check,"media changed during verified render")
                result["media_verification"]=checked if not bound else {k:v for k,v in checked.items() if k!="observed_sha256"}
            # Reopen after source verification. Do this before moving any sidecars.
            with temp.open("rb") as stream:
                verify_output=hashlib.file_digest(stream,"sha256").hexdigest()
            check(first==verify_output,"output changed before publication")
            if share:
                locked_picture[2]()
                check(temp.samefile(locked_picture[0]),'shared preview no longer points to the checked proof')
                check(all(digest(audio_path/(k+'.wav'))==v for k,v in pcm_hash.items()),'stem changed before publication')
            result["output_check"]={"sha256":first,"reads":3,"synced":True,"size":temp.stat().st_size}
            result["caption_count"]=len(captions)
            result["burn_captions"]=burn
            result["burn_count"]=len(burn_lines) if burn else 0
            if masks:result["baked_ranges"]=[[max(i,a)-a,min(j,b)-a] for i,j in masks if i<b and j>a]
            if top:result["caption_top"]=top
            if height:result["caption_y"]=height
            result["caption_style"]=d.get("caption_style","classic")
            if captions:
                result["srt"]="outputs/"+srt.name
                result["srt_sha256"]=digest(scratch/"captions.srt")
                (scratch/"captions.srt").rename(srt)
            if d.get("caption_tracks"):
                result["caption_mode"]=args.get('caption_mode',d.get('caption_mode','both'))
                result["languages"]={}
                for lang,path in language_paths.items():
                    st=scratch/path.name
                    subs.write_srt(st,language_cues[lang])
                    result["languages"][lang]={"srt":"outputs/"+path.name,"sha256":digest(st),"count":len(language_cues[lang])}
                    st.rename(path)
            if stem_info is not None:
                result["audio_plan_source"]="audition" if staged is not None else "payload" if "audio_plan" in args else "revision"
                result["audio_plan_sha256"]=hashlib.sha256(json.dumps(audio_plan,sort_keys=True,separators=(",",":")).encode()).hexdigest()
                result["mix"]=stem_info
                result["stems_sha256"]=pcm_hash
                if reuse is not None:
                    result["stems"]=audio_path.relative_to(root).as_posix()
                    result["stems_verified_from"]=reuse
                else:
                    result["stems"]="outputs/"+stem+"-stems"
                    (Path(scratch)/"stems").rename(stem_output)
            temp.rename(out)
            atomic_new(receipt,result)
        return result

def mcp(root):
    """Small stdio gateway. Human film approval deliberately not writable via MCP."""
    I={"type":"integer","minimum":0}; S={"type":"string"}; O={"type":"object"}
    W={"type":"array","items":I,"minItems":2,"maxItems":2}
    from track_window import TARGETS, EDITABLE
    change={"type":"object","properties":{"target":{"enum":list(EDITABLE)},"index":I,"set":O},
            "required":["target","index","set"],"additionalProperties":False}
    G={"type":"number","minimum":-48,"maximum":12,"not":{"const":0}}
    schemas={
        "ride":({"base":I,"base_sha256":S,"note":S,"window":W,
                 "ramp":dict(W,items={"type":"integer","minimum":1}),
                 "indices":{"type":"array","items":I,"minItems":1,"maxItems":128,"uniqueItems":True},
                 "delta_db":{"oneOf":[G,{"type":"array","items":G,"minItems":1,"maxItems":128}]}},
                ["base","window","ramp","indices","delta_db"]),
        "locate":({"time":{"oneOf":[dict(I,maximum=1079999),dict(S,maxLength=14,pattern=r"^[0-9]{1,5}(:[0-9]{2}){1,3}$")]},
                   "format":{"enum":["auto","ms","sf","msf","hms","hmsf"]},"asset":dict(S,minLength=1,maxLength=1024),
                   "base":I,"base_sha256":S,"origin_map_sha256":dict(S,pattern="^[a-f0-9]{64}$"),"offset":I,"limit":dict(I,minimum=1,maximum=16),"radius":dict(I,maximum=900)},["time"]),
        "tracks":({"window":W,"base":I,"base_sha256":S,"targets":{"type":"array","items":{"enum":list(TARGETS)},"minItems":1,"maxItems":len(TARGETS),"uniqueItems":True},
                   "offset":I,"limit":{"type":"integer","minimum":1,"maximum":256}},["window"]),
        "audition":({"verify_from":S,"base":I,"base_sha256":S,"name":S,"window":W,"size":{"enum":["preview","hd"]},"changes":{"type":"array","items":change,"minItems":1,"maxItems":128},"note":S},["base","changes","window","name"]),
        "adjust":({"base":I,"base_sha256":S,"changes":{"type":"array","items":change,"minItems":1,"maxItems":128},"note":S},["base","changes"]),
        "inspect":({"window":W,"short_frames":I,"minimum_caption":I},[]),
        "verify":({"verify_from":S,"base":I,"window":W,"detail":{"type":"boolean"}},[]),
        "listen":({"base":I,"name":S,"base_sha256":S,"verify_from":S,"note":S,"window":W,"compare":{"type":"boolean"},
                   "indices":{"type":"array","items":I,"minItems":1,"maxItems":128,"uniqueItems":True},
                   "buses":{"type":"array","items":{"enum":["dialogue","music","effects","remainder"]},"minItems":1,"maxItems":4,"uniqueItems":True},
                   "changes":{"type":"array","items":dict(change,properties=dict(change["properties"],target={"enum":["sound"]})),"minItems":1,"maxItems":128}},["base","name","window"]),
        "sync_check":({"proof":S,"base":I,"base_sha256":S,"under_seconds":dict(I,minimum=1,maximum=86400),
                       "anchors":{"type":"array","maxItems":128,"items":{"type":"object",
                           "properties":{"index":I,"reference":S,"sample":I},"required":["index","reference","sample"],
                           "additionalProperties":False}}},["proof"]),
        "audio_check":({"base":I,"base_sha256":S,"origin_map_sha256":dict(S,pattern="^[a-f0-9]{64}$"),"phase_pairs":{"type":"array","minItems":1,"maxItems":16,"items":W},"window":W,"offset":I,"limit":{"type":"integer","minimum":1,"maximum":256}},[]),
        "status":({"window":W,"full":{"type":"boolean"}},[]),
        "edit":({"base":I,"cut":O,"mix":O,"markers":O,"timeline":O,"restore":I,"note":S,"audio_plan":{"type":["object","null"]},
                 "captions":{"type":["array","null"],"items":O,"maxItems":800},
                 "caption_tracks":{"type":["object","null"]},"caption_y":{"type":["array","null"],"items":{"type":"array","items":I,"minItems":3,"maxItems":3},"maxItems":512},"caption_top":{"type":["array","null"],"items":W,"maxItems":512},"baked_ranges":{"type":["array","null"],"items":W,"maxItems":512},"caption_mode":{"enum":[*subs.MODES,None]},
                 "caption_style":{"enum":[*STYLES,None]},"layers":{"type":["array","null"],"items":O,"maxItems":512}},["base"]),
        "subtitles":({"asset":S,"layout":{"enum":["auto","zh-first","en-first"]}},["asset"]),
        "evidence":({"clip":S,"type":{"enum":["audio","picture"]},"contact":{"type":"array","items":I,"maxItems":9}},[]),
        "guide":({"kind":S},[]),
        "preview":({"verify_from":S,"name":S,"reuse_stems":S,"share_identical":{"type":"boolean"},
                   "reuse_picture":{"type":"object","properties":{"project":S,"proof":S,"receipt_sha256":S,"video_sha256":S},
                     "required":["project","proof","receipt_sha256","video_sha256"],"additionalProperties":False},"window":W,"size":{"enum":["preview","hd","vertical","4k"]},"audio_plan":O,"burn_captions":{"type":"boolean"},"caption_mode":{"enum":list(subs.MODES)}},["name"]),
        "tone":({},[]),
        "deliver":({"verify_from":S,"name":S,"size":{"enum":["preview","hd","vertical","4k"]},"audio_plan":O,"burn_captions":{"type":"boolean"},"caption_mode":{"enum":list(subs.MODES)}},["name"]),
    }
    names=[{"name":x,"description":s,"inputSchema":{"type":"object","properties":schemas[x][0],
           "required":schemas[x][1],"additionalProperties":False}} for x,s in DISPATCH.items()]
    ready=False
    for line in sys.stdin:
        req={}; ident=None
        try:
            req=json.loads(line); method=req.get("method"); ident=req.get("id")
            if method=="initialize":
                result={"protocolVersion":"2024-11-05","capabilities":{"tools":{}},"serverInfo":{"name":"ai-edit","version":"0.18.2"}}
                ready=True
            elif ident is None: continue
            elif method=="ping":result={}
            elif method=="tools/list" and ready:result={"tools":names}
            elif method=="tools/call" and ready:
                p=req["params"]; action=p["name"]; a=p.get("arguments",{})
                check(action in DISPATCH and type(a) is dict,"unknown tool or args")
                check(action!="tone" or not a,"approval is reserved for human CLI")
                keys,required=schemas[action]
                check(set(required)<=set(a)<=set(keys),"missing or unknown tool argument")
                body=work(root,action,a)
                sheet=body.pop("_jpeg",None) if isinstance(body,dict) else None
                result={"content":[{"type":"text","text":json.dumps(body,ensure_ascii=False,separators=(",",":"))}]}
                if sheet:result["content"].append({"type":"image","mimeType":"image/jpeg","data":sheet})
            else:
                print(json.dumps({"jsonrpc":"2.0","id":ident,"error":{"code":-32601,"message":"Unknown method or uninitialized"} }),flush=True)
                continue
            print(json.dumps({"jsonrpc":"2.0","id":ident,"result":result},ensure_ascii=True),flush=True)
        except (ValueError,KeyError,OSError,TypeError,subprocess.SubprocessError,AttributeError) as e:
            print(json.dumps({"jsonrpc":"2.0","id":ident,"result":{"isError":True,"content":[{"type":"text","text":str(e)[:350]}]}}),flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    p.add_argument("action",choices=["init","mcp",*DISPATCH])
    p.add_argument("payload",nargs="?",type=Path)
    p.add_argument("--kind",choices=FORMATS.split(),default="short")
    a=p.parse_args()
    try:
        a.root=a.root.resolve()
        if a.action=="mcp": return mcp(a.root)
        args=read(a.payload) if a.payload else {}
        result=initialize(a.root,args,a.kind) if a.action=="init" else work(a.root,a.action,args)
        print(json.dumps(result,ensure_ascii=True,separators=(",",":")))
    except (ValueError,KeyError,OSError,TypeError,subprocess.SubprocessError,AttributeError) as e:
        print("Refused:",e,file=sys.stderr);return 2
    return 0

if __name__=="__main__":sys.exit(main())
