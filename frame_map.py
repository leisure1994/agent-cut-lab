"""Non-destructive frame-map plates. Recipe retains exact normalized source frame for each output frame.
Designed for short holds, reverse or step-printed beats, no frame interpolation, no cloned sound.
"""
import argparse,json,subprocess,sys,tempfile,math
from pathlib import Path
from cutlab import read,check,write_new,media_path,ffmpeg
from engine import digest,name
from baseline_ingest import parse_mp4

def build(root,label,spec):
    root=root.resolve(strict=True);name(label)
    check(type(spec)is dict and set(spec)=={'asset','map'},'require asset/map')
    src=media_path(root,spec['asset']);n=parse_mp4(src)['frames']
    m=spec['map']
    check(type(m) is list and 1<=len(m)<=1800 and all(type(x) is int and 0<=x<n for x in m),'need 1..1800 valid integer frame indices')
    check(max(m)-min(m)<1800,'limit source range to 60 seconds')
    out=root/'plates';out.mkdir(exist_ok=True)
    check(out.resolve()==out,'unsafe plates folder')
    video=out/(label+'.mp4');plan=out/(label+'.json')
    fingerprint=digest(src)
    if video.exists() or plan.exists():
        old=read(plan)
        check(spec==old['recipe'] and old['input_sha256']==fingerprint and old['sha256']==digest(video),'choose a new plate name')
        return old
    import av
    with tempfile.TemporaryDirectory(dir=out) as stage:
        stage=Path(stage);target=stage/'picture.mp4'
        with av.open(str(src),options={'protocol_whitelist':'file,pipe'}) as container:
            v=container.streams.video[0];v.codec_context.thread_count=2
            w,h=v.width,v.height
            check(w%2==0 and h%2==0 and 0<w*h<=33554432 and v.start_time==0,'require aligned 30p picture')
            check((max(m)-min(m)+1)*w*h*1.5<2*1024**3,'cache budget exceeded')
            start,stop=min(m),max(m)+1
            if start>60:container.seek(max(0,int((start-1)/(30*v.time_base))),stream=v)
            with (stage/'cache.yuv').open('xb') as writer:
                cursor=start
                for f in container.decode(video=0):
                    idx=round(30*f.pts*v.time_base)
                    if idx<start:continue
                    check(idx==cursor and f.pts*v.time_base*30==idx and f.format.name=='yuv420p' and f.colorspace==1 and f.color_range==1,
                          'use normalized SDR source from source_bin')
                    writer.write(f.to_ndarray().tobytes())
                    cursor+=1
                    if cursor==stop:break
                check(cursor==stop,'source ended early')
        size=w*h*3//2
        cmd=[ffmpeg(),'-v','error','-nostdin','-xerror','-f','rawvideo','-pix_fmt','yuv420p','-s',f'{w}x{h}',
             '-framerate','30','-i','pipe:0','-f','lavfi','-i',f'anullsrc=r=48000:cl=stereo:d={len(m)/30:.9f}',
             '-map','0:v:0','-map','1:a:0','-c:v','libx264','-threads','3','-preset','veryfast','-crf','12','-g','30',
             '-pix_fmt','yuv420p','-color_range','tv','-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709',
             '-c:a','aac','-b:a','96k','-movflags','+faststart','-n',str(target)]
        with (stage/'cache.yuv').open('rb') as f,subprocess.Popen(cmd,stdin=subprocess.PIPE) as enc:
            try:
                for k in m:
                    f.seek((k-start)*size);pixels=f.read(size)
                    check(len(pixels)==size,'short cached picture')
                    enc.stdin.write(pixels)
                enc.stdin.close()
                check(enc.wait(timeout=360)==0,'frame map encoding failed')
            finally:
                if enc.poll() is None:enc.kill()
        check(parse_mp4(target)['frames']==len(m) and digest(src)==fingerprint,'media changed or frame count mismatch')
        record={'frames':len(m),'fps':30,'input_sha256':fingerprint,'sha256':digest(target),'recipe':spec,
                'audio':'synthetic silence, edit real sound separately'}
        write_new(stage/'recipe.json',record)
        target.rename(video);(stage/'recipe.json').rename(plan)
        return record
if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('project',type=Path);a.add_argument('label');a.add_argument('spec',type=Path)
    v=a.parse_args();print(build(v.project,v.label,read(v.spec))['frames'])