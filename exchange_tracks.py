"""Portable or project-linked OTIO handoff for one full Cut Lab picture edit with revisioned 48 kHz sound.
Does not read or write proprietary project data. Optional OTIO SDK, NumPy and SoundFile.
"""
import argparse
import json
import hashlib
import math
import os
import contextlib
import shutil
import sys
import tempfile
from pathlib import Path
from cutlab import read, check, media_path, write_new
from cutcore import spans
from engine import head, digest, name, require_config, saved, proof_inputs
from exchange import sdk
from mixdown import local, compiled_envelopes
from prooftracks import validate_tracks
from layers import validate_layers, layer_path
import subtitle_tracks as subs
from baseline_ingest import parse_mp4

RATE = 48000
S = 1600
NS = "cutlab_handoff"


def envelope(np, cue, n, duck, start=0, stop=None):
    """Apply the same programme-time gain to any subrange of a cue."""
    from streammix import curve
    param=None
    if duck and cue['stem']=='music':
        param=([(a*S,b*S) for a,b in duck['ranges']],duck['attack']*S,duck['release']*S,duck['gain_db'])
    return curve(np,start,n if stop is None else stop,n,cue.get('gain_db',0),
                 cue.get('fade_in',0)*S,cue.get('fade_out',0)*S,cue['at']*S,param,cue.get('fade_shape','linear'),compiled_envelopes(cue,S))


def pcm_event(sf, np, root, cue, duck, path,*,compare=False):
    from streammix import BLOCK,read_span
    src = local(root, cue["media"])
    check(src.suffix.lower()==".wav", "per-cue OTIO export needs 48 kHz stereo WAV inputs")
    first, n = cue["source"]*S+cue.get("source_subframe",0), cue["length"]*S
    with contextlib.ExitStack() as stack:
        reader=stack.enter_context(sf.SoundFile(src))
        writer=stack.enter_context(sf.SoundFile(path) if compare else sf.SoundFile(path,'x',RATE,2,subtype='FLOAT'))
        if compare:
            check(writer.samplerate==RATE and writer.channels==2 and writer.frames==n and
                  writer.format=='WAV' and writer.subtype=='FLOAT','invalid linked WAV')
        check(reader.samplerate==RATE and reader.channels==2 and reader.frames>=first+n,"wrong input format or short cue")
        reader.seek(first)
        settings=compiled_envelopes(cue,S)
        for a in range(0,n,BLOCK):
            b=min(a+BLOCK,n)
            data=(read_span(sf,np,src,first+a,b-a,settings) if cue.get('delay_samples') else
                  reader.read(b-a,dtype='float32',always_2d=True))
            check(data.shape==(b-a,2) and np.isfinite(data).all(),"invalid PCM in cue")
            data *= envelope(np,cue,n,duck,a,b)[:,None]
            if compare:
                samples=writer.read(b-a,dtype='float32',always_2d=True)
                check(samples.shape==data.shape and np.array_equal(samples,data),'cue PCM mismatch: '+path.name)
            else:writer.write(data)


def event_runs(event):
    """Express arbitrary local frame maps with ordinary 1x OTIO source trims.
    A held input frame can be repeated as multiple one-frame clips. Attach
    the original single-event parameters so they remain recoverable.
    """
    z=event.get('frame_map')
    if z is None:return [(0,event['source'],event['length'])]
    cuts=[0]+[i for i in range(1,len(z)) if z[i]!=z[i-1]+1]+[len(z)]
    return [(a,z[a],b-a) for a,b in zip(cuts,cuts[1:])]

def link_cue(sf,np,root,cue,duck,wav,dest):
    check(wav.resolve(strict=True)==wav and wav.is_file() and not wav.is_symlink(),'linked cue must be a local file')
    check(wav.stat().st_dev==dest.parent.stat().st_dev,'event links require a single local volume')
    pcm_event(sf,np,root,cue,duck,wav,compare=True)
    value=digest(wav)
    os.link(wav,dest)
    check(dest.samefile(wav) and digest(dest)==value,'cue changed while linking')
    return value

def raw_cue_table(path):
    """Check actual JSON separately. OTIO 0.18.1 may round a double by 1 ULP on read."""
    rows={}
    for track in json.loads(path.read_text('utf8'))['tracks']['children']:
        if track['kind']!='Audio':continue
        for c in track['children']:
            tags=c.get('metadata',{}).get(NS,{})
            if 'cue' not in tags:continue
            i=tags['cue']
            check(type(i) is int and i not in rows,'duplicate raw cue')
            rows[i]=tags['source']
    return rows

def sdk_matches(source,expected):
    if set(source)!=set(expected):return False
    for k,v in expected.items():
        if k=='envelopes':
            if [dict(e) for e in source[k]]!=v:return False
        elif k=='gain_points':
            if len(source[k])!=len(v):return False
            for row,(t,db) in zip(source[k],v):
                if len(row)!=2 or type(row[0]) is not int or row[0]!=t or type(row[1]) is not type(db):return False
                if type(db) is float:
                    if not math.isfinite(row[1]) or abs(row[1]-db)>math.ulp(db):return False
                elif row[1]!=db:return False
        elif k in ('gain_db','delay_samples') and type(v) is float and type(source[k]) is float:
            if not math.isfinite(source[k]) or abs(source[k]-v)>math.ulp(v):return False
        elif source[k]!=v or type(source[k]) is not type(v):return False
    return True

def audit(o, sf, np, path, t, plan, captions, ref_dir, layers=None, lang=None, picture_root=None):
    """Read back the actual OTIO, including all gaps, then reconstruct its bus samples."""
    tl = o.adapters.read_from_file(str(path))
    sequence, n = spans(t)
    check(tl.duration().value==n and tl.duration().rate==30, "OTIO duration changed")
    def check_picture(item,asset):
        url=item.media_reference.target_url
        if picture_root is None:
            loc=(path.parent/url).resolve(strict=True)
            check(loc.is_file() and loc.is_relative_to(path.parent/"media"),"missing picture in handoff")
        else:
            check(path.parent.parent==picture_root, "linked OTIO must sit one folder below its project")
            src=layer_path(picture_root,asset)
            expected="../"+src.relative_to(picture_root).as_posix()
            check(url==expected and (path.parent/url).resolve(strict=True)==src,
                  "linked picture path changed")
    vid = list(tl.video_tracks())
    expected=sorted(set(c['lane'] for c in layers or []))
    check(all(tr.enabled for tr in tl.tracks) and tl.tracks.enabled and len(vid)==1+len(expected) and len(vid[0])==len(sequence), "OTIO picture edit changed")
    for clip, (lo, hi, src) in zip(vid[0],sequence):
        check(clip.enabled and clip.name==src["id"] and clip.range_in_parent().start_time.value==lo and
              clip.duration().value==hi-lo and clip.source_range.start_time.value==src["start"],
              "picture cut or source trim changed")
        check_picture(clip,src["asset"])
    check(len(vid[0].markers)==len(captions), "caption markers changed")
    for marker, cap in zip(vid[0].markers,captions):
        check(marker.name==cap["text"] and marker.marked_range.start_time.value==cap["start"] and
              marker.marked_range.duration.value==cap["end"]-cap["start"], "caption time or text changed")
    # Reread non-contiguous lanes, trim, opacity, fades, paths and original language tracks.
    check([tr.name for tr in vid[1:]]==[f"V{k} Overlay" for k in expected], "overlay lane names changed")
    fragments=0
    for k,tr in zip(expected,vid[1:]):
        row=sorted([e for e in layers if e['lane']==k],key=lambda c:c['at'])
        clips=[c for c in tr if not isinstance(c,o.schema.Gap)]
        pieces=[(e,off,start,length) for e in row for off,start,length in event_runs(e)]
        check(tr.duration().value==n and len(clips)==len(pieces),"changed overlay length or count")
        fragments+=len(clips)
        for c,(e,off,start,length) in zip(clips,pieces):
            normalized={key:list(v) if key in ("crop_bp","rect_bp","frame_map","grade_yuv") else v for key,v in c.metadata[NS].items()}
            intended=e if not off else {key:v for key,v in e.items() if key!='frame_map'}
            check(c.enabled is e.get('enabled',True) and c.name==e['id'] and c.range_in_parent().start_time.value==e['at']+off and
                  c.duration().value==length and c.source_range.start_time.value==start and
                  c.media_reference.available_range.duration.value>=start+length and
                  normalized==intended and c.metadata.get('cutlab_run_offset',0)==off,"layer timing/metadata changed")
            check_picture(c,e["asset"])
    if lang:
        check(json.loads(tl.metadata[NS]['caption_tracks_json'])==lang,'time-coded language tracks changed')
    raw=raw_cue_table(path)
    check(raw==dict(enumerate(plan['cues'])), 'source cue JSON changed')
    rounded=0
    refs = []
    found = set()
    for track in tl.audio_tracks():
        check(track.duration().value==n, "short audio lane")
        for clip in track:
            if isinstance(clip, o.schema.Gap):
                continue
            j = int(clip.metadata[NS]["cue"])
            check(j not in found and 0<=j<len(plan["cues"]), "unknown or duplicated cue")
            found.add(j)
            q=plan["cues"][j]
            source=clip.metadata[NS]["source"]
            check(sdk_matches(source,q), "source cue metadata changed: %d" % j)
            rounded+=int(source.get('gain_db')!=q.get('gain_db'))
            at = int(clip.range_in_parent().start_time.value)
            check(clip.enabled and clip.source_range.start_time.value==0 and at==q["at"] and
                  clip.duration().value==q["length"], "event time changed")
            wave=(path.parent/clip.media_reference.target_url).resolve(strict=True)
            check(wave.is_relative_to(path.parent) and sf.info(wave).frames==q["length"]*S, "event WAV changed")
            refs.append((wave,at*S,(at+q["length"])*S,q["stem"]))
    check(len(found)==len(plan["cues"]), "missing sound events")
    errors={}
    groups=['dialogue','music','effects','mix-preview']
    if any(c['stem']=='remainder' for c in plan['cues']):groups.append('remainder')
    for stem in groups:
        ref = ref_dir/(stem+".wav")
        md = sf.info(ref)
        check(md.frames==n*S and md.samplerate==RATE and md.channels==2, "wrong reference stem")
        peak=0.
        for x in range(0,n*S,480000):
            y=min(n*S,x+480000)
            mix=np.zeros((y-x,2),dtype=np.float64)
            for wav,a,b,role in refs:
                if stem!="mix-preview" and role!=stem:
                    continue
                p,q=max(x,a),min(y,b)
                if p<q:
                    chunk,sr=sf.read(wav,start=p-a,frames=q-p,dtype="float32",always_2d=True)
                    check(sr==RATE and chunk.shape==(q-p,2),"bad roundtrip event")
                    mix[p-x:q-x] += chunk
            truth,_=sf.read(ref,start=x,frames=y-x,dtype="float32",always_2d=True)
            check(np.isfinite(truth).all(), "invalid reference")
            check(np.isfinite(mix).all(),'invalid event sample')
            peak=max(peak,float(np.max(np.abs(mix-truth))))
        check(peak<2e-6, f"{stem} sample mismatch {peak:.9f}")
        errors[stem]=peak
    return dict(disabled_layers=sum(not e.get('enabled',True) for e in layers or []),otio_overlay_clips=fragments,mapped_layers=sum("frame_map" in e for e in layers or []),raw_cues_exact=len(raw),sdk_gain_rounded_one_ulp=rounded,video_clips=len(sequence),video_lanes=len(vid),overlays=len(layers or []),
                languages={k:len(v) for k,v in (lang or {}).items()}, audio_events=len(found),audio_lanes=len(tl.audio_tracks()),
                frame_count=n,samples_per_channel=n*S,fps=30,captions=len(captions), max_pcm_error=errors,
                verified="Official OTIO SDK re-read, all edit points, markers and summed 48 kHz PCM against local reference")


def publish(root, proof, folder, *, linked_picture=False, link_events=None):
    import numpy as np
    import soundfile as sf
    o=sdk()
    root=root.resolve(strict=True)
    check(not str(folder).startswith(("//", "\\\\")), "local handoff folder required")
    folder=folder.resolve()
    check(folder.parent.is_dir() and not folder.exists(), "choose an unused local output folder")
    if linked_picture:
        check(folder.parent==root, "linked picture handoff needs a new direct subfolder inside the project")
    if link_events is not None:
        check(linked_picture and not str(link_events).startswith(("//","\\\\")),'link-events needs linked-picture and a local directory')
        link_events=Path(link_events).absolute()
        check(link_events.is_dir() and link_events.resolve(strict=True)==link_events,'use a local event directory')
    event_digests={}
    require_config(root)
    d=head(root)
    stem=name(proof)
    r=read(root/"receipts"/(stem+".json"))
    sequence,n=spans(d["timeline"])
    check(n<=216000,"handoff is capped at 2 hours")
    check(r["rev"]==d["rev"] and r["window"]==[0,n] and r.get("audio_plan_source")=="revision" and
          digest(root/"outputs"/(stem+".mp4"))==r["sha256"],"use a full proof of the current revision")
    plan=d["audio_plan"]
    check(hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(",",":")).encode()).hexdigest()==r.get("audio_plan_sha256"),
          "the proof used a different audio plan")
    layers=d.get('layers') or []
    lang=d.get('caption_tracks')
    validate_layers(root,d['timeline'],layers,plan)
    if lang:subs.validate(lang,n)
    captions=subs.visible(d,r.get('caption_mode'))
    validate_tracks(root,d["timeline"],d["mix"],plan,d.get("captions"))
    hashes=r.get("input_sha256")
    if linked_picture:check(hashes and r.get("revision_sha256"),"a verified proof with media hashes is required for links")
    if "input_sha256" in r or "revision_sha256" in r:
        check(type(hashes) is dict and digest(saved(root,d["rev"]))==r.get("revision_sha256"),
              "revision data changed since proof")
        proof_inputs(root,d["timeline"],plan,hashes,layers=layers)
    proof_stems=name(r.get("stems_verified_from",stem))
    sound_ref=root/"outputs"/(proof_stems+"-stems")
    check(r.get("stems")==sound_ref.relative_to(root).as_posix() and sound_ref.resolve(strict=True)==sound_ref,
          "proof reference paths changed")
    if "stems_verified_from" in r or "stems_sha256" in r:
        hashes_pcm=r.get('stems_sha256') or {}
        check(set(hashes_pcm)==set(r["mix"]["stems"])|{"mix-preview"} and
              set(hashes_pcm)<={"mix-preview","dialogue","music","effects","remainder"} and
              all((sound_ref/(k+'.wav')).resolve(strict=True).parent==sound_ref and digest(sound_ref/(k+'.wav'))==v for k,v in hashes_pcm.items()),
              "reference stems changed after proof")
    def rng(a,k):
        return o.opentime.TimeRange(o.opentime.RationalTime(a,30),o.opentime.RationalTime(k,30))
    def clip(label, url, length, start, duration, tags):
        media=o.schema.ExternalReference(target_url=url,available_range=rng(0,length))
        return o.schema.Clip(name=label,media_reference=media,source_range=rng(start,duration),metadata={NS:tags})
    with tempfile.TemporaryDirectory(prefix=".handoff-",dir=folder.parent) as st:
        # Keep exactly the same depth as the destination so all relative links are checked before publishing.
        tmp=Path(st) if linked_picture else Path(st)/"review"
        def put_picture(src,target):
            if linked_picture:
                path=src.resolve(strict=True).relative_to(root).as_posix()
                check(not any(x in path for x in ('#','?','%','\\',':')),"use portable mode for URI-reserved characters")
                return "../"+path
            shutil.copyfile(src,tmp/target)
            check(digest(src)==digest(tmp/target), "picture copy mismatch")
            return target
        media=tmp/"media"
        media.mkdir(parents=True)
        tl=o.schema.Timeline(name=stem, global_start_time=o.opentime.RationalTime(0,30),
             metadata={NS:{"revision":d["rev"],"full_proof_sha256":r["sha256"],"sound":"printed cue gains, gain points, polarity, fades and ducking"}})
        tl.metadata[NS]['picture_storage']='project-relative' if linked_picture else 'self-contained'
        video=o.schema.Track(name="V1 Picture",kind=o.schema.TrackKind.Video)
        files={}
        for _,_,c in sequence:
            asset=c["asset"]
            src=media_path(root,asset)
            if asset not in files:
                target=f"media/v{len(files)+1:03}.mp4"
                check(parse_mp4(src)["frames"]==c["limit"], "clip limit disagrees with source")
                files[asset]=put_picture(src,target)
            video.append(clip(c["id"],files[asset],c["limit"],c["start"],c["end"]-c["start"],
                              {"asset":asset,"locked":c["locked"]}))
        for cue in captions:
            video.markers.append(o.schema.Marker(name=cue["text"],marked_range=rng(cue["start"],cue["end"]-cue["start"]),
                                  color=o.schema.MarkerColor.GREEN,metadata={NS:{"kind":"caption"}}))
        tl.tracks.append(video)
        if lang:
            tl.metadata[NS]['caption_tracks_json']=json.dumps(lang,ensure_ascii=False,separators=(',',':'))
            tl.metadata[NS]['caption_mode']=r.get('caption_mode','both')
        tl.metadata[NS]['baked_ranges_json']=json.dumps(d.get('baked_ranges',[]))
        tl.metadata[NS]['caption_y_json']=json.dumps(d.get('caption_y',[]))
        tl.metadata[NS]['caption_top_json']=json.dumps(d.get('caption_top',[]))
        tl.metadata[NS]['caption_style']=d.get('caption_style','classic')
        for k in sorted(set(x['lane'] for x in layers)):
            tr=o.schema.Track(name=f"V{k} Overlay",kind=o.schema.TrackKind.Video)
            end=0
            for e in sorted([row for row in layers if row['lane']==k],key=lambda v:v['at']):
                a,s,dur=e['at'],e['source'],e['length']
                asset=e['asset']
                src=layer_path(root,asset)
                if asset not in files:
                    target=f"media/v{len(files)+1:03}"+src.suffix.lower()
                    files[asset]=put_picture(src,target)
                if a>end:tr.append(o.schema.Gap(source_range=rng(0,a-end)))
                length=dur if src.suffix.lower()=='.png' else parse_mp4(src)['frames']
                for off,first,count in event_runs(e):
                    tags=e if not off else {k:v for k,v in e.items() if k!='frame_map'}
                    obj=clip(e['id'],files[asset],length,first,count,tags)
                    obj.enabled=e.get('enabled',True)
                    if off:obj.metadata['cutlab_run_offset']=off
                    tr.append(obj)
                end=a+dur
            if end<n:tr.append(o.schema.Gap(source_range=rng(0,n-end)))
            tl.tracks.append(tr)
        lanes={}
        for i,c in sorted(enumerate(plan["cues"]), key=lambda kv:(kv[1]["stem"],kv[1]["at"],kv[0])):
            role=c["stem"]
            bank=lanes.setdefault(role,[])
            start,k=c["at"],c["length"]
            index=next((j for j,(end,_) in enumerate(bank) if end<=start),len(bank))
            if index==len(bank):
                bank.append((0,o.schema.Track(name=f"{role.title()} {index+1}",kind=o.schema.TrackKind.Audio)))
            end,tr=bank[index]
            if end<start:
                tr.append(o.schema.Gap(source_range=rng(0,start-end)))
            url=f"media/a{i+1:03}.wav"
            if link_events is None:
                pcm_event(sf,np,root,c,plan.get("duck"),tmp/url)
            else:
                event_digests[url]=link_cue(sf,np,root,c,plan.get("duck"),link_events/Path(url).name,tmp/url)
            tr.append(clip(f"{i+1:03} {Path(c['media']).stem}",url,k,0,k,{"cue":i,"source":c}))
            bank[index]=(start+k,tr)
        for bank in lanes.values():
            for end,tr in bank:
                if end<n:tr.append(o.schema.Gap(source_range=rng(0,n-end)))
                tl.tracks.append(tr)
        path=tmp/(stem+".otio")
        o.adapters.write_to_file(tl,str(path))
        if captions:
            srt=root/"outputs"/(stem+".srt")
            check(digest(srt)==r["srt_sha256"],"subtitle source has changed")
            shutil.copyfile(srt,tmp/srt.name)
        for language,cues in (lang or {}).items():
            if not cues:continue
            srt=root/"outputs"/(stem+"."+language+".srt")
            check(digest(srt)==r['languages'][language]['sha256'],'language sidecar has changed')
            shutil.copyfile(srt,tmp/srt.name)
        report=audit(o,sf,np,path,d["timeline"],plan,captions,sound_ref,layers,lang,root if linked_picture else None)
        report["limits"]=["Created from this local cut. No reconstruction of proprietary source tracks.",
                          "Overlay trims and sources are live. Source crop, destination rectangle, 24p cadence, grade_yuv, opacity/fades and picture-baked caption exclusions are metadata only in OTIO. Use the Cut Lab revision to render.",
                          "Each event is independently trimmable. Gain, fades and ducking printed into each WAV.",
                          "Text included as OTIO markers and external SRT. NLE rendering and GUI import unverified."]
        report["picture_storage"]="project-relative" if linked_picture else "self-contained"
        report["picture_assets"]=len(files)
        if linked_picture:
            report["limits"].append("Keep this folder directly inside the project. Picture files remain in the project and are referenced with relative paths.")
        if report['disabled_layers']:
            report['limits'].append("Hidden alternates use Clip.enabled=false. Confirm the receiving editor respects disabled clips before playing or exporting.")
        if report['mapped_layers']:
            report['limits'].append("Mapped video layers use adjacent 1x source trims, including single-frame holds. The first run preserves the complete Cut Lab frame_map.")
        if link_events is not None:
            check(len(event_digests)==len(plan['cues']) and all((tmp/url).samefile(link_events/Path(url).name) and digest(tmp/url)==v for url,v in event_digests.items()),'event media changed during handoff')
            report['event_storage']='immutable-hardlinks'
            report['event_sha256']=event_digests
            report['limits'].append('Event WAVs share storage via explicit hard links. Never overwrite them in place.')
        if hashes is not None:
            proof_inputs(root,d["timeline"],plan,hashes,layers=layers)
            check(digest(saved(root,d["rev"]))==r["revision_sha256"] and head(root)["rev"]==d["rev"],
                  "revision changed during handoff")
            report["inputs_verified"]=len(hashes)
            report["revision_sha256"]=r["revision_sha256"]
        else:
            report["inputs_verified"]=0
            report["limits"].append("Legacy proof lacks media hashes. Source identity at review time was not verified.")
        report["revision"]=d["rev"]
        report["otio_sdk"]=o.__version__
        report["otio_sha256"]=digest(path)
        write_new(tmp/"verification.json",report)
        check(not folder.exists(),"output folder already exists")
        tmp.rename(folder)
    return report

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project",type=Path)
    parser.add_argument("preview")
    parser.add_argument("out",type=Path)
    parser.add_argument("--linked-picture",action="store_true",
                        help="Reference the verified project picture files in place. Output must be a new direct child of the project.")
    parser.add_argument('--link-events',type=Path,help='Hardlink existing, identical printed float WAV events from a local folder. Validated sample by sample. Requires linked-picture.')
    a=parser.parse_args()
    try:print(json.dumps(publish(a.project,a.preview,a.out,linked_picture=a.linked_picture,link_events=a.link_events),ensure_ascii=True))
    except (ValueError,OSError,ImportError,KeyError,TypeError,RuntimeError,AttributeError) as err:
        print("Refused:",err,file=sys.stderr)
        sys.exit(2)
