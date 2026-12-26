"""Sample-accurate local dialogue/music/effects mix, from a JSON cue sheet."""
import argparse,json,math,re,shutil,struct,subprocess,sys,tempfile
from pathlib import Path
from cutlab import ffmpeg

RATE=48000
STEMS=('dialogue','music','effects')
OPTIONAL_STEMS=('remainder',)

def block_only(plan):
    return any(c.get("source_subframe",0) or c.get("fade_shape","linear")!="linear" or c.get("envelopes") or "gain_points" in c or "polarity" in c or c["stem"] in OPTIONAL_STEMS for c in plan["cues"])

MAX_SAMPLES=120*60*RATE
LEGACY_SAMPLES=20*60*RATE
MAX_DECODE=256*1024*1024

def check(ok,msg):
    if not ok: raise ValueError(msg)

def time_int(v,maximum):
    check(type(v) is int and 0<=v<=maximum,'invalid time value')
    return v

def num(v,lo,hi):
    check(type(v) in (int,float) and lo<=v<=hi,'invalid gain')
    return v

def local(root,value):
    check(type(value) is str and value and '\x00' not in value and
          not any(x in value for x in (':','\\')) and not value.startswith(('/','~')) and
          all(p not in ('','.','..') for p in value.split('/')),'asset must be a local relative path')
    path=(root/value).resolve(strict=True)
    check(path.is_relative_to(root) and path.is_file() and path.suffix.lower() in ('.mp4','.wav'),'asset must be WAV or MP4 inside the media root')
    return path

def compiled_envelopes(cue,tick):
    """Inherited overlap ramps, in the local sample clocks of their parent cues."""
    result=[]
    if 'polarity' in cue:
        check(type(cue['polarity']) is int and cue['polarity'] in (-1,1),'polarity must be +1 or -1')
        if cue['polarity']==-1:result.append((0,0,None,None,'reverse_polarity'))
    if 'delay_samples' in cue:
        delay=cue['delay_samples']
        check(cue.get('polarity')==-1 and type(delay)in(int,float)and -.5<=delay<=.5,
              'delay_samples needs an inverted correction and a finite value from -0.5 to +0.5 samples')
        if delay:result.append((delay,0,None,None,'delay_samples'))
    if 'gain_points' in cue:
        points=cue['gain_points']
        check(type(points) is list and 2<=len(points)<=128,'expected 2..128 local gain points')
        times=[];db=[]
        for row in points:
            check(type(row) is list and len(row)==2,'use [local position, relative dB]')
            t=time_int(row[0],cue['length'])*tick
            check(not times or t>times[-1],'gain point times must strictly increase')
            times.append(t);db.append(num(row[1],-96,18))
        result.append((0,0,tuple(times),tuple(db),'gain_db'))
    if 'envelopes' not in cue:return tuple(result)
    rows=cue['envelopes']
    check(type(rows) is list and 1<=len(rows)<=8,'expected 1..8 inherited envelopes')
    for e in rows:
        check(type(e) is dict and {'offset','length'}<=set(e)<=
            {'offset','length','fade_in','fade_out','fade_shape'},'invalid inherited envelope')
        ofs,n,fi,fo=(tick*time_int(e.get(k,0),MAX_SAMPLES//tick) for k in ('offset','length','fade_in','fade_out'))
        mode=e.get('fade_shape','linear')
        check(mode in ('linear','equal_power') and ofs+cue['length']*tick<=n and 0<fi+fo<=n,
              'inherited ramp must cover the cue and have valid fades')
        result.append((ofs,n,fi,fo,mode))
    return tuple(result)

def compile_plan(root,p):
    check(type(p) is dict and set(p)<=set('length unit fps cues duck'.split()) and {'length','cues'}<=set(p),'invalid plan fields')
    tick=1
    if p.get('unit','samples')=='frames':
        fps=p.get('fps')
        check(type(fps) is int and fps in (24,25,30,48,50,60),'unsupported integer fps')
        tick=RATE//fps
    else: check(p.get('unit','samples')=='samples' and 'fps' not in p,'unknown timebase')
    def units(v): return tick*time_int(v,MAX_SAMPLES//tick)
    n=units(p['length']); check(n>0,'empty mix')
    cues=p['cues']; check(type(cues) is list and 0<len(cues)<=4096,'expected 1..4096 cues')
    resolved={}
    for c in cues:
        check(type(c) is dict and set(c)<=set('stem media at source length gain_db fade_in fade_out source_subframe fade_shape envelopes gain_points polarity delay_samples'.split()) and {'stem','media','at','source','length'}<=set(c),'invalid cue fields')
        stem=c['stem']; check(stem in STEMS+OPTIONAL_STEMS,'invalid stem')
        a,src,k,fi,fo=map(units,(c['at'],c['source'],c['length'],c.get('fade_in',0),c.get('fade_out',0)))
        # Fractions of a frame refer to exact 48 kHz source samples. Timeline stays on frame grid.
        src+=time_int(c.get('source_subframe',0),tick-1)
        shape=c.get('fade_shape','linear')
        check(shape in ('linear','equal_power'),'fade shape must be linear or equal_power')
        path=local(root,c['media'])
        check(k>0 and a+k<=n and src+k<=MAX_SAMPLES and fi+fo<=k,'cue exceeds timeline/source budget or fades overlap')
        item=(stem,path,a,src,k,num(c.get('gain_db',0),-96,18),fi,fo,shape,compiled_envelopes(c,tick))
        resolved.setdefault(path,[]).append(item)
    requested={path:max(c[3]+c[4] for c in v) for path,v in resolved.items()}
    if block_only(p) or n>LEGACY_SAMPLES or len(cues)>96 or sum(requested.values())*8>MAX_DECODE:
        from streammix import compatible
        check(compatible(requested),'large mixes require 48 kHz stereo WAVs and NumPy/SoundFile; conform the bin first')
    duck=None
    if 'duck' in p:
        du=p['duck']
        check(type(du) is dict and set(du)=={'ranges','attack','release','gain_db'},'invalid duck fields')
        ar,rr,gain=units(du['attack']),units(du['release']),num(du['gain_db'],-48,0)
        check(ar>0 and rr>0 and type(du['ranges']) is list and 0<len(du['ranges'])<=256,'invalid duck ramp or range count')
        ranges=[]
        for pair in du['ranges']:
            check(type(pair) is list and len(pair)==2,'invalid duck interval')
            a,b=map(units,pair)
            check(0<=a<b<=n,'duck interval outside timeline')
            ranges.append((a,b))
        check(any(c[0]=='music' for v in resolved.values() for c in v),'duck requires music cues')
        if len(ranges)>20:
            from streammix import compatible
            check(compatible(requested),'more than 20 duck intervals requires conformed PCM audio')
        duck=(ranges,ar,rr,gain)
    return n,resolved,requested,duck

def run(*args):
    command=[ffmpeg(),'-nostdin','-hide_banner','-loglevel','error','-xerror',*map(str,args)]
    try:
        return subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,text=True,encoding='utf8',errors='replace',timeout=600)
    except subprocess.CalledProcessError as e:raise ValueError(e.stderr[-1800:].strip() or 'FFmpeg failed') from e

def rawin(path):return ['-f','f32le','-ar',str(RATE),'-ac','2','-i',str(path)]
def fmt(p):return 'wav' if p.suffix.lower()=='.wav' else 'mov'

def render_wav(w,out,inputs,graph):
    script=w/'graph.txt'; script.write_text(graph,encoding='ascii')
    run(*inputs,'-filter_complex_threads','1','-/filter_complex',script,'-map','[out]','-ar',RATE,'-ac','2','-c:a','pcm_f32le','-n',out)

def measure(p):
    q=run('-loglevel','info','-i',p,'-af','ebur128=peak=true','-f','null','-')
    part=q.stderr.rsplit('Summary:',1)[-1]
    def get(pat):
        m=re.search(pat,part)
        return float(m[1]) if m and m[1] not in ('-inf','inf') else None
    lu=get(r'I:\s*((?:-?\d+(?:\.\d+)?|-inf))\s*LUFS')
    tp=get(r'Peak:\s*((?:-?\d+(?:\.\d+)?|-inf))\s*dBFS')
    return {'integrated_lufs':lu if lu is not None and lu>-70 else None,'true_peak_dbtp':tp,'over_unity':tp is not None and tp>=0}

def duck_filter(param):
    if param is None:return ''
    intervals,ar,rr,gain=param
    strength=1-10**(gain/20)
    ramps=[f'clip(min((n-({a-ar}))/{ar},(({b+rr})-n)/{rr}),0,1)' for a,b in intervals]
    while len(ramps)>1:
        ramps=[f'max({ramps[i]},{ramps[i+1]})' if i+1<len(ramps) else ramps[i] for i in range(0,len(ramps),2)]
    e=f'(1-{strength:.10f}*{ramps[0]})'
    return f",aeval=exprs='val(0)*{e}|val(1)*{e}':c=stereo"

def mixdown(root,plan,target,*,window_samples=None):
    root=root.resolve(strict=True)
    check(root.is_dir(),'media root must be a directory')
    target=target.resolve()
    check(target.parent.is_dir() and not target.exists(),'choose a new output directory under an existing parent')
    n,sources,needed,duck=compile_plan(root,plan)
    begin,stop=(0,n) if window_samples is None else window_samples
    check(type(begin) is int and type(stop) is int and 0 <= begin < stop <= n, "invalid sample window")
    out_n=stop-begin
    from streammix import compatible, write_stems
    large=(block_only(plan) or n>LEGACY_SAMPLES or len(plan['cues'])>96 or sum(needed.values())*8>MAX_DECODE or (duck is not None and len(duck[0])>20))
    streamed=(large or len(plan['cues'])>24 or n>=60*RATE) and compatible(needed)
    check(not large or streamed,'long/dense mix requires conformed stereo PCM')
    extra=0 if streamed else sum(needed.values())*8
    check(shutil.disk_usage(target.parent).free>extra+out_n*8*(4+int(any(c['stem']=='remainder' for c in plan['cues'])))+32*1024*1024,'insufficient working disk space')
    with tempfile.TemporaryDirectory(prefix='.mixdown-',dir=target.parent) as tmp:
        tmp=Path(tmp); raws={}; counts={}; rounding=[]; deliver=tmp/'delivery'; deliver.mkdir()
        if streamed:
            counts=write_stems(sources,duck,begin,stop,deliver)
            master=deliver/'mix-preview.wav'
        else:
            for i,(path,need) in enumerate(needed.items()):
                dst=tmp/f'a{i}.raw'
                run('-protocol_whitelist','file,pipe','-f',fmt(path),'-i',path,'-map','0:a:0',
                    '-af',f'aresample={RATE},atrim=end_sample={need}','-ac','2','-c:a','pcm_f32le','-f','f32le',dst)
                size=dst.stat().st_size
                # MP4 AAC 44.1k -> 48k can end exactly one sample short after resampling.
                # Never pad more than one sample, nor a WAV shortfall, and make it auditable.
                if path.suffix.lower()=='.mp4' and need>=1600 and size==need*8-8:
                    with dst.open('ab') as fd: fd.write(bytes(8))
                    rounding.append({'asset':path.relative_to(root).as_posix(),'padded_samples':1})
                    size+=8
                check(size==need*8,f'source audio shorter than requested interval: {path.name} ({size//8} < {need} samples)')
                raws[path]=dst
            for stem in STEMS:
                inputs=[]; graph=[]; leaves=[]
                for path,cues in sources.items():
                    rows=[c for c in cues if c[0]==stem]
                    if not rows:continue
                    i=len(inputs)//8
                    inputs.extend(rawin(raws[path]))
                    outs=[f's{i}_{j}' for j in range(len(rows))]
                    if len(rows)>1:graph.append(f'[{i}:a]asplit={len(rows)}'+''.join(f'[{x}]' for x in outs))
                    else:outs=[f'{i}:a']
                    for lab,(_,_,at,src,length,gain,fi,fo,_,_) in zip(outs,rows):
                        x=f'[{lab}]atrim=start_sample={src}:end_sample={src+length},asetpts=N/SR/TB,volume={gain}dB'
                        if fi:x+=f',afade=t=in:ss=0:ns={fi}'
                        if fo:x+=f',afade=t=out:ss={length-fo}:ns={fo}'
                        x+=f',adelay={at}S:all=1,apad=whole_len={n}'
                        dest=f'[cue{len(leaves)}]'; graph.append(x+dest); leaves.append(dest)
                if leaves:
                    x=''.join(leaves)+f'amix=inputs={len(leaves)}:normalize=0:dropout_transition=0,atrim=end_sample={n}'
                else:x=f'anullsrc=r={RATE}:cl=stereo,atrim=end_sample={n}'
                if stem=='music':x+=duck_filter(duck)
                # Slice after all timeline-relative fades, delays and ducking, before the final stem sum.
                if begin or stop!=n:
                    x+=f',atrim=start_sample={begin}:end_sample={stop},asetpts=N/SR/TB'
                graph.append(x+'[out]')
                p=deliver/f'{stem}.wav'; render_wav(tmp,p,inputs,';'.join(graph))
                counts[stem]=len(leaves)
            ins=[s for x in STEMS for s in ('-i',str(deliver/(x+'.wav')))]
            master=deliver/'mix-preview.wav'
            render_wav(tmp,master,ins,f'[0:a][1:a][2:a]amix=inputs=3:normalize=0,atrim=end_sample={out_n}[out]')
        for p in deliver.glob('*.wav'):
            with p.open('rb') as f:
                check(f.read(4)==b'RIFF','unexpected WAV header')
                f.seek(12)
                while h:=f.read(8):
                    check(len(h)==8,'truncated RIFF')
                    kind,size=struct.unpack('<4sI',h)
                    if kind==b'data':
                        check(size==out_n*8 and f.tell()+size<=p.stat().st_size,'wrong output sample count')
                        break
                    f.seek(size+size%2,1)
                else:raise ValueError('missing WAV data')
        metrics=measure(master)
        receipt={'samples':out_n,'source_window_samples':[begin,stop],'samplerate':RATE,'channels':2,'stems':counts,
                 'renderer':'block-pcm' if streamed else 'ffmpeg','duck':bool(duck),'mix':str(master.name),'metrics':metrics,'aac_rounding':rounding,
                 'warnings':['preview is over unity; adjust gains before final delivery'] if metrics['over_unity'] else []}
        (deliver/'receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
        check(not target.exists(),'output directory already exists')
        deliver.rename(target)
    return receipt

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('root',type=Path);p.add_argument('plan',type=Path);p.add_argument('out',type=Path)
    a=p.parse_args()
    try:
        check(a.plan.stat().st_size<=2000000,'mix plan too large')
        with a.plan.open(encoding='utf-8-sig') as f:p0=json.load(f)
        print(json.dumps(mixdown(a.root,p0,a.out),ensure_ascii=True))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,subprocess.SubprocessError) as e:
        print('Refused:',e,file=sys.stderr); return 2
    return 0
if __name__=='__main__':sys.exit(main())

