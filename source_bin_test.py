"""Regression of user-facing 24p QuickTime inputs and 30p colour/time/sample conversion."""
import json,tempfile,subprocess,hashlib,sys
from pathlib import Path
import av,soundfile as sf
from cutlab import ffmpeg
from source_bin import prepare,probe
from engine import digest
with tempfile.TemporaryDirectory(prefix='source-mov-') as base:
    p=Path(base);out=p/'bin';out.mkdir()
    src=p/'带 空格(2).mov'
    subprocess.run([ffmpeg(),'-nostdin','-hide_banner','-v','error','-f','lavfi','-i','testsrc2=size=320x180:rate=24:duration=2',
         '-f','lavfi','-i','sine=frequency=400:sample_rate=32000:duration=2','-map','0:v','-map','1:a','-c:v','libx264','-pix_fmt','yuv420p',
         '-threads','1','-colorspace','bt709','-color_trc','bt709','-color_primaries','bt709','-c:a','pcm_s16le','-n',str(src)],check=True)
    x=probe(src)
    assert x['frames']==60 and x['source_frames']==48 and x['audio'] and x['rate']==32000
    data={'media':[dict(id='X001',asset=src.name,sha256=digest(src))]}
    m=p/'inputs.json';m.write_text(json.dumps(data),encoding='utf8')
    assert prepare(m,out)==1 and prepare(m,out)==1
    folder=out/'media'/'X001'
    s=sf.info(folder/'X001.wav')
    assert s.samplerate==48000 and s.channels==2 and s.frames==96000
    with av.open(str(folder/'X001.mp4')) as ct:
        for n,frame in enumerate(ct.decode(video=0)):assert frame.pts*frame.time_base*30==n and frame.color_trc==1,(n,frame.pts,frame.time_base,frame.color_trc,frame.colorspace,frame.color_range)
        assert n==59
    data['media'][0]['sha256']='0'*64
    m.write_text(json.dumps(data),encoding='utf8')
    try:prepare(m,out)
    except ValueError as exc:assert 'hash' in str(exc)
    else:raise RuntimeError('failed to reject changed media')
    print('MOV, 24-to-30 fps, mono 32-to-stereo 48 kHz, unicode, timing, source proof OK')
    # Non-16:9 source at 1376x768. Preserve both outer markers. A repeated
    # manifest must never quietly return a previous centre-crop under this ID.
    matte=p/'outer.mov'
    subprocess.run([ffmpeg(),'-nostdin','-v','error','-f','lavfi','-i',
        'color=c=white:s=1376x768:r=24:d=0.5,drawbox=x=0:y=0:w=5:h=768:c=red:t=fill,drawbox=x=1371:y=0:w=5:h=768:c=blue:t=fill',
        '-c:v','libx264','-threads','1','-pix_fmt','yuv420p','-colorspace','bt709','-n',str(matte)],check=True)
    request=dict(id='X002',asset=matte.name,sha256=digest(matte),framing='contain')
    m.write_text(json.dumps({'media':[request]}),'utf8')
    assert prepare(m,out,{'X002'})==1 and prepare(m,out,{'X002'})==1
    folder=out/'media'/'X002'
    props=json.loads((folder/'source.json').read_text(encoding='utf8'))
    assert props['framing']=='contain' and props['fit']=='center-contain'
    assert props['raster']==[1280,720] and props['active_rect']==[0,3,1280,717]
    with av.open(str(folder/'X002.mp4')) as ct:
        frame=next(ct.decode(video=0))
        assert frame.color_trc==1 and frame.colorspace==1
        rgb=frame.to_ndarray(format='rgb24')
        assert rgb.shape==(720,1280,3)
        assert rgb[[0,-1],100:1180].mean()<12 and rgb[6:-6,12:-12].mean()>241
        assert rgb[350,0,0]>140 and rgb[350,-1,2]>140
        assert rgb[350,0,0]>rgb[350,0,2]+90 and rgb[350,-1,2]>rgb[350,-1,0]+90
    for fr in ['fill','crop',True,None]:
        request.update(framing=fr)
        m.write_text(json.dumps({'media':[request]}),'utf8')
        try:prepare(m,out,{'X002'})
        except ValueError as exc:assert 'framing' in str(exc)
        else:raise AssertionError('mismatched source framing accepted')
    print('native frame containment, outer-edge markers, repeat and mismatch checks passed')
