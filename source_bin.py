"""Prepare a local source bin for frame-accurate editing.
Reads an explicit list of ordinary files and hashes only. Never infers a cut order.
"""
import json, os, re, shutil, sys, subprocess, tempfile, argparse, math
from pathlib import Path
from fractions import Fraction
from cutlab import check, ffmpeg, read, write_new
from engine import digest
from baseline_ingest import parse_mp4

def ceil_nearest(x):
    return math.floor(x+Fraction(1,2))

def probe(src):
    import av
    with av.open(str(src), options={'protocol_whitelist':'file,pipe',
                  'format_whitelist':'mov,mp4,m4a,3gp,3g2,mj2,wav,mp3'}) as ct:
        check(len(ct.streams.audio)<=1 and len(ct.streams.video)<=1, 'use separate source files per stream')
        aud=ct.streams.audio[0] if ct.streams.audio else None
        v=ct.streams.video[0] if ct.streams.video else None
        check(v is not None or aud is not None,'no decodable stream')
        info={'audio':bool(aud)}
        if aud:
            off=(aud.start_time or 0)*aud.time_base
            check(aud.channels in (1,2) and 0<=off<=2, 'unsupported audio layout/offset')
            info.update(rate=aud.sample_rate,audio_start=str(off))
        if not v:return info
        check(src.suffix.lower() in ('.mp4','.mov') and 'mov' in ct.format.name and v.duration and v.frames and v.average_rate and
              0<v.width*v.height<=33554432 and 0<v.average_rate<=120, 'need timed local SDR MP4 or MOV')
        check(v.sample_aspect_ratio in (None,Fraction(1)), 'normalize anamorphic sources first')
        v.codec_context.thread_count=1
        frame=next(ct.decode(video=0))
        check(not getattr(frame,'rotation',0),'normalize orientation first')
        check(frame.colorspace in (1,2,5,6) and frame.color_trc in (1,2,6,13) and
              frame.color_primaries in (1,2,5,6) and frame.color_range in (0,1,2), 'HDR/ambiguous colour needs explicit conversion')
        start=frame.pts*v.time_base
        check(0<=start<=2 and abs(start-(v.start_time or 0)*v.time_base)<Fraction(1,240), 'unusual video timestamps')
        length=v.duration*v.time_base
        n=ceil_nearest((length+start)*30)
        # Some MP4 edit lists round a CFR end to milliseconds. At half a
        # timeline frame this can change round-to-nearest by one full tick.
        # Count only packet spans that exactly tile a single verified grid.
        # A gap, variable rate, or larger discrepancy stays on declared time.
        exact=Fraction(v.frames,1)/v.average_rate
        if (abs(exact-length)<=Fraction(1,1000) and
                ceil_nearest((exact+start)*30)!=n and v.frames<=864000):
            with av.open(str(src),options={'protocol_whitelist':'file,pipe',
                       'format_whitelist':'mov,mp4,m4a,3gp,3g2,mj2'}) as scan:
                ticks=1/(v.average_rate*v.time_base)
                if ticks.denominator==1:
                    step=int(ticks)
                    seen=set()
                    for pkt in scan.demux(video=0):
                        if not pkt.size:continue
                        if (pkt.pts is None or pkt.duration!=step or pkt.pts in seen
                            or not 0<=pkt.pts-frame.pts<step*v.frames or (pkt.pts-frame.pts)%step):break
                        seen.add(pkt.pts)
                    else:
                        if len(seen)==v.frames:
                            info.update(end_rule='verified-cfr-packet-grid',
                                        packet_duration=str(exact),declared_ticks=n)
                            n=ceil_nearest((exact+start)*30)
        check(0<n<=216000, 'empty or oversized source')
        info.update(source_size=[v.width,v.height],source_rate=str(v.average_rate),source_frames=v.frames,
             source_start=str(start),source_duration=str(length),first_picture_tick=ceil_nearest(start*30),
             frames=n,source_matrix={1:'bt709',2:'assume-bt709',5:'bt601',6:'bt601'}[frame.colorspace],
             source_range='pc' if frame.color_range==2 else 'tv',source_trc=int(frame.color_trc),source_primaries=int(frame.color_primaries))
        return info

def run(args,work):
    p=subprocess.run([ffmpeg(),'-nostdin','-hide_banner','-loglevel','error','-xerror','-filter_threads','1',
         '-n',*map(str,args)],cwd=work,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=7200)
    check(not p.returncode,p.stderr.decode('utf8','replace')[-850:] or 'transcode failed')

def transcode(src,work,k,info,*,framing='fill'):
    check(framing in ('fill','contain'),'unknown source framing')
    import soundfile as sf
    args=['-threads','2','-protocol_whitelist','file,pipe','-copyts','-i',src]
    outs=[]
    if 'frames' in info:
        n=info['frames']
        w,h=info['source_size']
        # Preserve embedded lead-in on the common zero clock. Slight raster differences
        # get a centred 16:9 fit with at most 2% trim. Other aspect ratios retain all pixels.
        fit=abs(w/h*9/16-1)<.02 and w>1200
        ww,hh=((1920,1080) if w>1500 else (1280,720)) if fit else (w+w%2,h+h%2)
        matrix='bt601' if info['source_matrix']=='bt601' else 'bt709'
        scale=f"scale={ww}:{hh}:flags=lanczos:force_original_aspect_ratio=increase:force_divisible_by=2:in_color_matrix={matrix}:out_color_matrix=bt709:in_range={info['source_range']}:out_range=tv,crop={ww}:{hh}"
        # A 1376x768 source is close to 16:9, but centre-cropping discards
        # moving edges and shifts hands, eyes and titles in a relinked cut.
        # Centre exactly, including an odd top/left pad, before chroma subsampling.
        if fit and framing=='contain':
            iw,ih=(ww,ceil_nearest(Fraction(h*ww,w))) if w*hh>=h*ww else (ceil_nearest(Fraction(w*hh,h)),hh)
            dx,dy=(ww-iw)//2,(hh-ih)//2
            info['active_rect']=[dx,dy,dx+iw,dy+ih]
            scale=(f"scale={iw}:{ih}:flags=lanczos:in_color_matrix={matrix}:out_color_matrix=bt709:"
                   f"in_range={info['source_range']}:out_range=tv,format=yuv444p,"
                   f"pad={ww}:{hh}:{dx}:{dy}:color=black,scale={ww}:{hh}:flags=lanczos:in_color_matrix=bt709:out_color_matrix=bt709:in_range=tv:out_range=tv")
        # FFmpeg can drop explicit output flags on H.264 if the last filter has
        # unspecified colour tags. Preserve known input transfer and primaries.
        # Missing SDR tags are traditional 709 assumptions, recorded on the receipt.
        prim=info.get('source_primaries',2);trc=info.get('source_trc',2)
        info['assumptions']=[k for k,v in [('primaries=bt709',prim),('trc=bt709',trc)] if v==2]
        if prim==2:prim=1
        if trc==2:trc=1
        vf=(f'fps=30:start_time=0:round=near,{scale},setsar=1,format=yuv420p,'
            f'setparams=range=limited:colorspace=bt709:color_primaries={prim}:color_trc={trc}')
        info.update(raster=[ww,hh],fit=('center-fill' if framing=='fill' else 'center-contain') if fit else 'native',clock='30/1',audio_samples=n*1600)
        wav=work/(k+'.wav')
        if info['audio']:
            run(args+['-map','0:a:0','-vn','-af','aresample=48000:first_pts=0','-ac','2',
                    '-c:a','pcm_f32le',wav],work)
            raw=sf.info(wav)
            excess=raw.frames-n*1600
            check(raw.channels==2 and raw.samplerate==48000 and abs(excess)<=12000,
                  'audio/video end difference exceeds 250ms, inspect manually')
            info['pcm_end_adjust_samples']=-excess
            if excess:
                import numpy as np
                original=work.parent/'pre-align.wav'
                wav.rename(original)
                with sf.SoundFile(original) as handle, sf.SoundFile(wav,'x',samplerate=48000,channels=2,subtype='FLOAT') as aligned:
                    remaining=min(raw.frames,n*1600)
                    while remaining:
                        block=handle.read(min(remaining,96000),dtype='float32',always_2d=True)
                        check(len(block)>0 and np.isfinite(block).all(),'invalid decoded PCM')
                        aligned.write(block)
                        remaining-=len(block)
                    if excess<0:aligned.write(np.zeros((-excess,2),dtype='float32'))
            check(sf.info(wav).frames==n*1600,'PCM conform failed')
            outs.append(wav)
            sound=['-i',wav]
        else:sound=['-f','lavfi','-i','anullsrc=r=48000:cl=stereo:d=%.8f'%(n/30)]
        video=work/(k+'.mp4')
        run(args+sound+['-map','0:v:0','-map','1:a:0','-map_metadata','-1','-map_chapters','-1',
            '-vf',vf,'-fps_mode','passthrough','-c:v','libx264','-threads','3','-preset','veryfast',
            '-crf','13','-g','30','-pix_fmt','yuv420p','-color_range','tv','-colorspace','bt709',
            '-color_primaries',str(prim),'-color_trc',str(trc),'-video_track_timescale','30000',
            '-c:a','aac','-ar','48000','-ac','2','-b:a','256k','-movflags','+faststart',video],work)
        result=parse_mp4(video)
        check(result['frames']==n and result['audio_tracks']==1,
             f"unexpected conform length for {k} ({result['frames']} vs {n})")
        outs.append(video)
    else:
        wav=work/(k+'.wav')
        run(args+['-map','0:a:0','-vn','-af','aresample=48000:first_pts=0','-ac','2','-c:a','pcm_f32le',wav],work)
        z=sf.info(wav);check(z.frames>0 and z.channels==2 and z.samplerate==48000,'PCM extraction failed')
        info['audio_samples']=z.frames
        outs.append(wav)
    return outs

def prepare(manifest,root,only=None):
    manifest=manifest.resolve(strict=True);base=manifest.parent
    root=root.resolve(strict=True)
    check(root.is_dir() and not str(root).startswith('//') and not str(root).startswith('\\\\'),'local project folder required')
    m=read(manifest)
    check(isinstance(m,dict) and 0<len(m['media'])<=4096,'invalid media list')
    seen=set();rows=[];fail=[]
    media=root/'media';media.mkdir(exist_ok=True)
    check(media.resolve()==media,'media path must not be a link')
    for item in m['media']:
        k=item['id'];rel=item['asset']
        framing=item.get('framing','fill')
        check(framing in ('fill','contain'),'unknown source framing')
        check(framing=='fill' or (type(rel) is str and Path(rel).suffix.lower() in ('.mov','.mp4')),'framing requires video')
        check(re.fullmatch('[A-Za-z][A-Za-z0-9_-]{0,47}',k) and k.lower() not in seen,'bad or duplicate ID')
        seen.add(k.lower())
        if only and k not in only:continue
        check(type(rel)is str and ':' not in rel and '\\' not in rel and all(z not in ('','.','..') for z in rel.split('/')),'use local relative paths')
        src=(base/rel).resolve(strict=True)
        check(src.is_relative_to(base) and src.is_file(),'asset outside source bin')
        h=digest(src);check(h==item['sha256'], 'input hash mismatch '+k)
        folder=media/k
        if folder.exists():
            check(folder.resolve()==folder and (folder/'source.json').is_file(),'unverified existing media folder')
            rec=read(folder/'source.json')
            check(rec.get('framing','fill')==framing, 'source framing differs, choose another ID')
            check(rec['id']==k and rec['asset']==rel and rec['sha256']==h and rec['files'] and all(
                Path(f).name==f and ':' not in f and (folder/f).resolve().is_relative_to(folder) and digest(folder/f)==sha
                for f,sha in rec['files'].items()), 'source or output changed '+k)
            rows.append(rec)
            continue
        check(shutil.disk_usage(media).free>src.stat().st_size*4+2*1024**3,'insufficient disk space')
        try:
            with tempfile.TemporaryDirectory(dir=media,prefix='.prep-') as td:
                work=Path(td)/'unit';work.mkdir()
                if src.suffix.lower() in ('.jpg','.jpeg','.png','.webp'):
                    from PIL import Image
                    with Image.open(src) as im:
                        info={'source_size':list(im.size),'still':True}
                        im.verify()
                    still=work/(k+src.suffix.lower());shutil.copyfile(src,still)
                    outs=[still]
                else:
                    check(src.suffix.lower() in ('.wav','.mp3','.mp4','.mov'),'unsupported media type')
                    info=probe(src)
                    outs=transcode(src,work,k,info,framing=framing)
                    if framing!='fill':info['framing']=framing
                rec={'id':k,'asset':rel,'sha256':h,'files':{o.name:digest(o) for o in outs},**info}
                check(digest(src)==h,'source changed while conforming')
                write_new(work/'source.json',rec)
                check(not folder.exists(),'source slot already taken')
                work.rename(folder);rows.append(rec)
            if len(rows)%10==0:print('ready',len(rows),k,flush=True)
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as e:
            print('FAILED',k,str(e),flush=True)
            fail.append(k)
    check(not fail,'failed sources: '+','.join(fail))
    check(not only or only==set(x['id'] for x in rows),'missing requested ID')
    if not only:
        idx=root/'source-bin.json'
        record={'schema':'local-bin-1','timeline_order':None,'media':rows,'manifest_sha256':digest(manifest)}
        if idx.exists():check(record==read(idx),'source bin changed')
        else:write_new(idx,record)
    return len(rows)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('manifest',type=Path);p.add_argument('root',type=Path);p.add_argument('--only',nargs='+')
    a=p.parse_args()
    print('total',prepare(a.manifest,a.root,set(a.only or [])))