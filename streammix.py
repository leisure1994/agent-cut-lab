"""Bounded, sample-aligned mix engine for dense and long local edits.
Reads only event spans intersecting a requested window. Requires ordinary stereo 48k WAVs.
"""
from contextlib import ExitStack
from pathlib import Path
from cutlab import check

RATE=48000
BUS=('dialogue','music','effects')
BLOCK=96000

def compatible(needed):
    if not all(p.suffix.lower()=='.wav' for p in needed):return False
    try:
        import soundfile as sf
        import numpy
        for path,n in needed.items():
            info=sf.info(path)
            if info.format not in ('WAV','WAVEX','RF64') or info.samplerate!=RATE or info.channels!=2:
                return False
            check(info.frames>=n,f'source audio shorter than requested interval: {path.name} ({info.frames} < {n} samples)')
    except (ImportError,RuntimeError):return False
    return True

HALF=48

def read_span(sf,np,path,start,n,settings):
    """Read local source handles for a symmetric windowed sinc. Positive delays play later.
    Use zero outside the source file and the actual neighbouring samples at mix-block
    and edit-window boundaries. Always return exactly n samples at the original PTS.
    """
    delay=next((d for d,_,_,_,mode in settings if mode=='delay_samples'),0.)
    if not delay:
        data,sr=sf.read(path,start=start,frames=n,always_2d=True,dtype='float32')
        check(sr==RATE and data.shape==(n,2) and np.isfinite(data).all(),'truncated or nonfinite audio '+path.name)
        return data
    check(-.5<=delay<=.5 and 0<n<=BLOCK,'invalid fractional delay span')
    with sf.SoundFile(path)as f:
        check(f.samplerate==RATE and f.channels==2 and 0<=start<=f.frames-n,'invalid delayed WAV source')
        lo=max(0,start-HALF);hi=min(f.frames,start+n+HALF)
        f.seek(lo)
        pcm=f.read(hi-lo,always_2d=True,dtype='float64')
        check(pcm.shape==(hi-lo,2) and np.isfinite(pcm).all(),'invalid values in delay kernel input')
    handles=np.pad(pcm,((lo-start+HALF,start+n+HALF-hi),(0,0)))
    taps=np.arange(-HALF,HALF+1,dtype='float64')
    kernel=np.sinc(taps-delay)*np.kaiser(len(taps),10.)
    kernel/=kernel.sum()
    out=np.column_stack([np.convolve(handles[:,j],kernel,mode='valid')for j in (0,1)]).astype('float32')
    check(out.shape==(n,2) and np.isfinite(out).all(),'invalid fractional delay samples')
    return out

def curve(np,start,stop,length,db,fi,fo,at,duck,shape='linear',envelopes=()):
    """Linear fades in local sample coordinates. Duck minima apply in programme time."""
    k=np.arange(start,stop,dtype='float64')
    gain=np.full(len(k),10.**(db/20.),dtype='float64')
    def amp(x):
        ramp=np.minimum(1.,x)
        return np.sin(np.pi*.5*ramp) if shape=='equal_power' else ramp
    if fi and start<fi:gain*=amp(k/fi)
    if fo and stop>length-fo:gain*=amp((length-k)/fo)
    # A recut may reveal just the middle of a fade. Do not restart the
    # source ramp at this cue's new edge. Multiply independent fades in
    # the time coordinates of each original clip.
    for delta,span,left,right,mode in envelopes:
        if mode=='delay_samples':continue  # Applied to PCM, never to the gain ramp.
        if mode=='reverse_polarity':
            gain*=-1.
            continue
        if mode=='gain_db':
            # Work in cue-local samples regardless of seek, render block or picture cut.
            gain*=np.power(10.,np.interp(k,left,right)/20.)
            continue
        def scale(x):
            ramp=np.minimum(1.,x)
            return np.sin(np.pi*.5*ramp) if mode=='equal_power' else ramp
        if left and start+delta<left:gain*=scale((k+delta)/left)
        if right and stop+delta>span-right:gain*=scale((span-k-delta)/right)
    if duck is not None:
        ranges,attack,release,dip=duck
        x=k+at
        amount=np.zeros_like(k)
        for a,b in ranges:
            if a-attack>=at+stop or b+release<=at+start:continue
            np.maximum(amount,np.clip(np.minimum((x-a+attack)/attack,(b+release-x)/release),0.,1.),out=amount)
        gain*=1.-(1.-10.**(dip/20.))*amount
    return gain.astype('float32')

def write_stems(sources,duck,start,stop,folder,*,compare=False):
    """In compare mode, recompute every sample into RAM blocks and verify existing buses read-only."""
    import soundfile as sf
    import numpy as np
    cues=[c for group in sources.values() for c in group]
    buses=BUS+('remainder',) if any(c[0]=='remainder' for c in cues) else BUS
    counts={s:sum(1 for c in cues if c[0]==s) for s in buses}
    events=sorted([c for c in cues if c[2]<stop and c[2]+c[4]>start],key=lambda c:c[2])
    pos=0;active=[]
    with ExitStack() as stack:
        if compare:
            for s in (*buses,'mix-preview'):
                f=folder/(s+'.wav')
                check(f.resolve(strict=True).parent==folder and f.is_file(),"invalid stem path")
            outs={s:stack.enter_context(sf.SoundFile(folder/(s+'.wav'),'r')) for s in (*buses,'mix-preview')}
            check(all(r.samplerate==RATE and r.channels==2 and r.subtype=='FLOAT' and r.frames==stop-start for r in outs.values()),
                  'wrong stem format or duration')
        else:
            outs={s:stack.enter_context(sf.SoundFile(folder/(s+'.wav'),'x',RATE,2,subtype='FLOAT')) for s in (*buses,'mix-preview')}
        def emit(label,z):
            if compare:
                check(np.array_equal(z,outs[label].read(len(z),dtype='float32',always_2d=True)),
                      'stem differs from computed samples: '+label)
            else:
                outs[label].write(z)
        for a in range(start,stop,BLOCK):
            b=min(stop,a+BLOCK)
            while pos<len(events) and events[pos][2]<b:
                active.append(events[pos])
                pos+=1
            active=[c for c in active if c[2]+c[4]>a]
            buf={s:np.zeros((b-a,2),np.float64) for s in buses}
            for stem,path,at,src,k,gain,fi,fo,shape,inherited in active:
                left=max(a,at);right=min(b,at+k)
                x,y=left-at,right-at
                data=read_span(sf,np,path,src+x,y-x,inherited)
                env=curve(np,x,y,k,gain,fi,fo,at,duck if stem=='music' else None,shape,inherited)
                buf[stem][left-a:right-a]+=data*env[:,None]
            mix=np.zeros((b-a,2),np.float64)
            for stem in buses:
                z=buf[stem].astype('float32')
                check(np.isfinite(z).all(),'nonfinite bus')
                emit(stem,z)
                mix+=z
            z=mix.astype('float32')
            check(np.isfinite(z).all(),'nonfinite programme')
            emit('mix-preview',z)
    return counts