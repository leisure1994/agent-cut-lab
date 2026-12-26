"""Read-only tests for two distinct clocks: a delivered mix and explicit source anchors.
A positive AAC shift means decoded programme sound plays late vs the rendered bus.
A positive anchor shift means source sound matches a later sample in the reference.
Neither comparison estimates visual lip motion. Unreliable matches stay unconfirmed.
"""
from collections import Counter
import json, hashlib, re, os
from cutlab import check, exact_int
from cutcore import spans
from media_integrity import read_local, file_id, hash_file, load_baseline, sha_value
from mixdown import compile_plan, local
from streammix import compatible, write_stems
from master import SIZES

RATE=48000
STEP=RATE//2
PAD=RATE//4
TICK=1600
ID=re.compile(r'[A-Za-z0-9_-]{1,48}')
MAX_ANCHORS=128

def match(source,search,zero,*,speech=False):
    """Joint delay fit in two channels, using normalized sliding correlation."""
    import numpy as np
    a=np.asarray(source,dtype=np.float64)
    b=np.asarray(search,dtype=np.float64)
    n=len(a)
    check(a.shape==(n,2) and b.ndim==2 and b.shape[1]==2 and 0<=zero<=len(b)-n,
          'invalid waveform alignment range')
    check(np.isfinite(a).all()and np.isfinite(b).all(),'invalid samples in comparison')
    if not speech and len(b)-n<512:
        # A comparison clipped against both programme ends may offer exactly one lag.
        # Reserve real search margins, otherwise a pure tone falsely looks conclusive.
        trim=min(PAD,n//8)
        if n-2*trim<4000:return dict(state='too_short')
        a=a[trim:-trim];n=len(a);zero+=trim
    if speech:
        # A symmetric windowed-sinc FIR has the same delay on both sides.
        # Keep this path usable on the minimal local renderer installation.
        t=np.arange(-255,256,dtype='float64')
        def low(cut):return (2*cut/RATE)*np.sinc(2*cut*t/RATE)
        kernel=(low(5700.)-low(230.))*np.hamming(len(t))
        def band(buf):
            return np.column_stack([np.convolve(buf[:,j],kernel,'same') for j in (0,1)])
        if n<4000:return dict(state='too_short')
        a=band(a);b=band(b)
        guard=min(n//7,3000)
        if guard:
            zero+=guard;a=a[guard:-guard];n=len(a)
    if n<4000:return dict(state='too_short')
    a=a-a.mean(axis=0)
    energy=float(np.sum(a*a))
    if energy<2*n*1.e-8:
        return dict(state='silent')
    # A mono fold would lose anti-phase material or hide channel-specific errors.
    # For valid lags 0..len(b)-n, no sample wraps. Pad to >= len(b).
    step=1<<int(len(b)-1).bit_length()
    dot=sum(np.fft.rfft(b[:,j],step)*np.fft.rfft(a[:,j],step).conj()for j in (0,1))
    numerator=np.fft.irfft(dot,step)[:len(b)-n+1]
    power=np.r_[0.,np.cumsum((b*b).sum(axis=1))]
    den=power[n:]-power[:-n]
    for i in (0,1):
        s=np.r_[0.,np.cumsum(b[:,i])]
        den-=(s[n:]-s[:-n])**2/n
    corr=np.clip(numerator/np.sqrt(energy*np.maximum(den,2*n*1.e-12)),-1.,1.)
    # Filtering trim cannot enlarge the declared +/- 250 ms search.
    lo,hi=max(0,zero-PAD),min(len(corr),zero+PAD+1)
    x=corr[lo:hi];k=int(x.argmax());peak=float(x[k]);shift=k+lo-zero
    runner=max(float(x[:max(0,k-72)].max(initial=-1)),float(x[k+73:].max(initial=-1)))
    state='match'
    if peak<(.36 if speech else .80):state='weak'
    elif peak-runner<.045:state='ambiguous'
    elif abs(shift)>=PAD-1:state='boundary'
    elif abs(shift)>(48 if speech else 1):state='shift'
    return dict(state=state,samples=shift,ms=round(shift/48.,6),r=round(peak,6),
                at_zero=round(float(corr[zero]),6),alternative=round(runner,6))

class Delivery:
    """Track a sliding AAC buffer. Keep only one block and its two search margins."""
    def __init__(self,wave,frames):
        import numpy as np
        self.src=wave;self.total=frames*TICK
        self.seen=self.pos=self.start=0
        self.block=np.empty((0,2),dtype=np.float32)
        self.notes=[];self.shifts=[];self.counts=Counter();self.hist=Counter()
        self.minimum=None
        self.pending=[]
    def feed(self,data):
        import numpy as np
        check(data.ndim==2 and data.shape[1]==2 and 0<len(data)<=8192 and np.isfinite(data).all(),
              'invalid decoded stereo frame')
        m=min(len(data),max(0,self.total-self.seen))
        self.seen+=len(data)
        check(self.seen<self.total+1024,'excess AAC padding')
        if m:
            self.pending.append(data[:m].copy())
        if self.pos<self.total and self.seen>=min(self.total,self.pos+STEP+PAD):
            self.consume()
    def consume(self):
        import numpy as np
        if self.pending:
            self.block=np.concatenate([self.block,*self.pending],axis=0)
            self.pending=[]
        while self.pos<self.total and self.seen>=min(self.total,self.pos+STEP+PAD):
            stop=min(self.total,self.pos+STEP)
            a=self.src.read(stop-self.pos,dtype='float32',always_2d=True)
            check(len(a)==stop-self.pos,'truncated comparison bus')
            b=self.block[:min(self.total,stop+PAD)-self.start]
            zero=self.pos-self.start
            q=match(a,b,zero)
            q['span_48k']=[self.pos,stop];state=q['state']
            # Missing or unexpected audio at programme level warrants review even in a silent window.
            if state=='silent' and float(np.std(b[zero:zero+len(a)]))>.001:
                q['state']=state='unexpected_audio'
            self.counts[state]+=1
            if state in ('match','shift'):
                self.hist[q['samples']]+=1
                self.minimum=q['r'] if self.minimum is None else min(self.minimum,q['r'])
                if state=='shift' and len(self.shifts)<24:self.shifts.append(q)
            elif state!='silent' and len(self.notes)<24:self.notes.append(q)
            self.pos=stop
            cut=max(0,stop-PAD)-self.start
            self.block=self.block[cut:].copy();self.start+=cut
    def result(self):
        self.consume()
        check(self.pos==self.total and 0<=self.seen-self.total<1024,'incomplete decoded AAC')
        trusted=sum(self.hist.values())
        flag=bool(self.shifts or self.counts['unexpected_audio'] or self.counts['weak'] or
                  self.counts['ambiguous'] or self.counts['boundary'] or self.counts['too_short'])
        assessment='review' if flag else 'matched'
        if not trusted:assessment='insufficient_signal'
        return dict(assessment=assessment,programme_samples=self.total,
            decoder_tail_padding=self.seen-self.total,block_samples=STEP,search_samples=PAD,
            blocks=sum(self.counts.values()),states=dict(self.counts),reliable=trusted,
            exact=self.hist[0],max_abs_samples=max(map(abs,self.hist),default=None),
            top_offsets=[[int(k),v]for k,v in self.hist.most_common(12)],
            min_reliable_correlation=self.minimum,shift_examples=self.shifts,review_examples=self.notes,
            sign='Positive means exported audio later than the project mix. Offsets within one sample count as matches.')

def end_report(container_us,video_duration,audio_duration,video_end,audio_end,decoded,packets,limit):
    """Rational, exclusive endpoints. Do not count codec pad as part of the programme."""
    from fractions import Fraction
    check(exact_int(container_us)and container_us>0 and video_end>0 and audio_end>0 and packets>0,
          'cannot establish actual playback end')
    check(video_duration==video_end and audio_duration==audio_end,'stream duration differs from final packet end')
    check(limit is None or exact_int(limit)and 1<=limit<=86400,'under_seconds must be an integer in 1..86400')
    ends={'container':Fraction(container_us,1000000),'video':video_end,'audio':audio_end}
    raw=Fraction(decoded,RATE)
    check(abs(ends['container']-max(video_end,audio_end))<=Fraction(1,1000000),
          'movie duration differs from playback endpoints')
    report=dict(container_us=container_us,audio_packets=packets,video_end_exact=str(video_end),
                audio_end_exact=str(audio_end),end_seconds={k:float(v) for k,v in ends.items()},
                audio_minus_video_samples=float((audio_end-video_end)*RATE),
                decoded_audio_with_padding_seconds=float(raw),decoded_minus_audio_end_samples=float((raw-audio_end)*RATE),
                semantics='Exclusive playback ends. MP4 duration in microseconds. Audio and picture include all credits present in the file.')
    if limit is not None:
        report.update(under_seconds=limit,strictly_under=all(t<limit for t in ends.values()),
                      margins_seconds={k:float(limit-t) for k,t in ends.items()},
                      decoded_with_padding_under=raw<limit)
    return report

def movie_check(movie,pcm,n,size,*,under_seconds=None):
    import av, soundfile as sf
    with sf.SoundFile(pcm,'r')as audio,av.open(str(movie),format='mov',options={'protocol_whitelist':'file,pipe'})as ct:
        check(len(ct.streams)==2 and len(ct.streams.audio)==len(ct.streams.video)==1,
              'expected one video and one audio stream')
        v=ct.streams.video[0];a=ct.streams.audio[0]
        check(v.start_time==0 and v.frames==n and v.average_rate==30 and v.codec_context.name=='h264'
              and v.format.name=='yuv420p' and (v.width,v.height)==tuple(SIZES[size]),'unexpected video timing or format')
        check(a.start_time==0 and a.rate==RATE and a.channels==2 and a.codec_context.name=='aac'
              and a.duration is not None and abs(a.duration*a.time_base*RATE-n*TICK)<50,'unexpected AAC start, duration or format')
        check(audio.samplerate==RATE and audio.channels==2 and audio.subtype=='FLOAT' and audio.frames==n*TICK,
              'expected a full 48 kHz stereo mix')
        check(ct.start_time==0 and v.duration is not None,'missing movie timing')
        state=Delivery(audio,n);seen=bytearray(n)
        audio_end=None;video_end=0;packets=0
        video=hashlib.sha256(v.codec_context.extradata or b'')
        for p in ct.demux(v,a):
            if p.stream.index==v.index:
                if not p.size:continue
                check(not p.is_corrupt and p.pts is not None and p.dts is not None and p.duration*v.time_base*30==1,
                      'invalid video packet')
                j=p.pts*v.time_base*30
                check(j.denominator==1 and 0<=j<n and not seen[int(j)],'duplicate or displaced video timestamp')
                seen[int(j)]=1
                video_end=max(video_end,(p.pts+p.duration)*v.time_base)
                video.update(str([p.pts,p.dts,p.duration,p.size,str(p.time_base)]).encode());video.update(bytes(p))
            else:
                check(not p.is_corrupt,'corrupt audio packet')
                if p.size:
                    check(p.pts is not None and p.duration is not None and p.duration>0 and p.time_base==a.time_base,
                          'invalid audio packet timestamp')
                    start=p.pts*a.time_base
                    check(start<=0 if audio_end is None else start==audio_end,'discontinuous audio packets')
                    audio_end=(p.pts+p.duration)*a.time_base;packets+=1
                for f in p.decode():
                    check(not f.is_corrupt and f.sample_rate==RATE and f.format.name=='fltp'and f.layout.name=='stereo'
                          and f.pts is not None and f.time_base is not None and f.pts*f.time_base*RATE==state.seen,
                          'missing or discontinuous AAC time stamp')
                    state.feed(f.to_ndarray().T)
        check(all(seen),'missing picture timestamps')
        check(audio_end is not None and (not a.frames or packets==a.frames),'missing audio packets')
        ends=end_report(ct.duration,v.duration*v.time_base,a.duration*a.time_base,video_end,audio_end,state.seen,packets,under_seconds)
        return dict(video_packets=n,video_sha256=video.hexdigest(),audio_pts_consecutive=True,endpoints=ends,**state.result())


def context_checks(movie,pcm,total,initial):
    """Re-test ambiguous half seconds in context. Do not modify primary counts or excuse a local offset.

    Only recheck ambiguous cases. A longer pass must agree with an already strong local peak within
    one sample. A shifted, missing, weak or unresolved block always remains queued for review.
    Use bounded seeks, a PTS-based warm-up for AAC, and keep the original evidence even on success.
    """
    import av,numpy as np,soundfile as sf
    states=initial['states']
    count=states.get('ambiguous',0)
    candidates=[e for e in initial['review_examples']if e['state']=='ambiguous']
    rows=[]
    result=dict(assessment=initial['assessment'],method='Local ambiguity only. Up to 24 examples. Compare 5 s, then 12 s. Positive = AAC late. A wider result is not a guarantee at a particular frame.',
                ambiguous=count,confirmed_in_context=0,unresolved=count,items=rows)
    if not candidates or not count:return result
    with av.open(str(movie),format='mov',options={'protocol_whitelist':'file,pipe'})as ct,sf.SoundFile(pcm)as src:
        stream=ct.streams.audio[0]
        check(src.frames==total and src.channels==2 and src.samplerate==RATE and stream.rate==RATE,
              'different programme while rechecking')
        for e in candidates:
            a,b=e['span_48k']
            check(0<=a<b<=total,'bad review span')
            row=dict(span_48k=[a,b],local_candidate=e['samples'],passes=[],state='review')
            rows.append(row)
            if abs(e['samples'])>1:continue
            previous=b-a
            for seconds in (5,12):
                size=min(total,seconds*RATE)
                if size<=previous:break
                previous=size
                start=max(0,min(total-size,a-seconds//2*RATE));end=start+size
                check(start<=a<b<=end,'missing local window in wider check')
                lo=max(0,start-PAD);hi=min(total,end+PAD)
                pos=max(0,lo-3*RATE)
                ct.seek(int(pos/(RATE*stream.time_base)),stream=stream,backward=True)
                y=np.empty((hi-lo,2),np.float32);cursor=lo
                for frame in ct.decode(stream):
                    check(not frame.is_corrupt and frame.pts is not None and frame.time_base is not None
                          and frame.format.name=='fltp'and frame.layout.name=='stereo'and frame.sample_rate==RATE,
                          'invalid AAC frame in context')
                    at=frame.pts*frame.time_base*RATE
                    check(at.denominator==1,'fractional AAC position in context')
                    t=int(at);left=max(t,lo);right=min(t+frame.samples,hi)
                    if left>=right:continue
                    check(left==cursor,'gap or overlap in context')
                    y[left-lo:right-lo]=frame.to_ndarray().T[left-t:right-t]
                    cursor=right
                    if cursor==hi:break
                check(cursor==hi,'truncated AAC context')
                src.seek(start);x=src.read(size,dtype='float32',always_2d=True)
                check(len(x)==size,'truncated comparison context')
                fit=match(x,y,start-lo)
                row['passes'].append(dict(span_48k=[start,end],**fit))
                if fit['state']=='match'and fit['samples']==e['samples']:
                    row['state']='consistent';result['confirmed_in_context']+=1
                    break
                if fit['state']!='ambiguous':break
                # A pure repeating tone can produce equal peaks separated by whole cycles.
                # Try more context only if the expected position remains tied with that peak.
                if abs(fit['samples'])>1 and fit['r']-fit['at_zero']>.0001:break
    result['unresolved']=count-result['confirmed_in_context']
    if (result['unresolved']==0 and result['confirmed_in_context']==count and
        all(k in ('match','silent','ambiguous') for k in states) and initial['reliable']>0
        and initial['assessment']=='review'):
        result['assessment']='consistent_in_context'
    return result

def anchors(root,plan,items,baseline):
    import soundfile as sf
    check(type(items)is list and len(items)<=MAX_ANCHORS,'up to 128 explicit speech or effect anchors')
    seen=set();result=[];cues=plan['cues']
    for item in items:
        check(type(item)is dict and set(item)=={'index','reference','sample'},'anchor needs index, reference and sample')
        i=item['index'];ref=item['reference'];sample=item['sample']
        check(exact_int(i)and 0<=i<len(cues)and i not in seen,'invalid or duplicate anchor index')
        seen.add(i);cue=cues[i]
        check(cue['stem']in ('dialogue','effects')and cue.get('polarity',1)==1,'anchor needs a positive dialogue or effects event')
        check(exact_int(sample)and sample>=0 and type(ref)is str and ref in baseline
              and ref.lower().endswith('.wav'),'anchor reference must be a WAV from this proof and sample a nonnegative integer')
        src=local(root,cue['media']);dest=local(root,ref)
        check(dest==root/ref and ref in {c['media']for c in cues} and not os.path.samefile(src,dest),
              'select an independent, active reference WAV')
        total=cue['length']*TICK;length=min(total,3*RATE)
        center=(total-length)//2;origin=cue['source']*TICK+cue.get('source_subframe',0)
        q=dict(index=i,stem=cue['stem'],at=cue['at'],length=cue['length'],media=cue['media'],source_sample=origin,
               reference=ref,reference_sample=sample,measured_source_span=[origin+center,origin+center+length])
        with sf.SoundFile(src)as s,sf.SoundFile(dest)as d:
            check(s.samplerate==d.samplerate==RATE and s.channels==d.channels==2 and
                  sample+total<=d.frames and origin+total<=s.frames,'anchor outside conformed source or reference')
            first=sample+center;lo=max(0,first-PAD);hi=min(d.frames,first+length+PAD)
            s.seek(origin+center);d.seek(lo)
            x=s.read(length,dtype='float32',always_2d=True);y=d.read(hi-lo,dtype='float32',always_2d=True)
            check(len(x)==length and len(y)==hi-lo,'short read while checking an anchor')
            q.update(match(x,y,first-lo,speech=True))
        result.append(q)
    return dict(events=result,states=dict(Counter(x['state']for x in result)),
                sign='Positive means the source matches later in the reference. For a fixed picture the chosen take then plays early.',
                method='Source audio vs supplied reference position, stereo, 230-5700 Hz, centre up to 3 s, +/-250 ms. Review offsets above 1 ms. No subtraction or retiming.')

def audit(root,d,args):
    """Verify a current full proof and re-compute every PCM sample before reporting offsets."""
    try:
        import av, soundfile as sf, numpy
    except (ImportError,OSError)as e:
        raise ValueError('sync_check needs PyAV, SoundFile and NumPy locally')from e
    check(type(args)is dict and set(args)<={'proof','base','base_sha256','anchors','under_seconds'}and 'proof'in args,
          'sync_check requires a full proof, optional base, base_sha256 and anchors')
    if 'under_seconds' in args:
        check(exact_int(args['under_seconds'])and 1<=args['under_seconds']<=86400,'under_seconds must be an integer in 1..86400')
    name=args['proof'];check(type(name)is str and ID.fullmatch(name),'invalid proof')
    base=d['rev'];check('base'not in args or exact_int(args['base'])and args['base']==base,'stale sync base')
    rev=root/'revisions'/('%06d.json'%base);saved,pin=read_local(rev)
    check(saved==d and args.get('base_sha256',pin)==pin,'stale revision digest')
    fp=root/'receipts'/(name+'.json');r,stamp=read_local(fp)
    plan=d.get('audio_plan')
    check(type(plan)is dict and plan.get('unit')=='frames'and plan.get('fps')==30,'need a saved 30 fps score')
    _,n=spans(d['timeline'])
    check(0<n<=120*60*30 and plan['length']==n and d['timeline']['fps']==30,'unsupported duration')
    marker=load_baseline(root)
    if marker and marker['proof']==name:check(stamp==marker['receipt_sha256'],'original proof changed')
    else:
        # A later proof on a previously pinned project must retain every shared original fingerprint.
        if marker:
            refs=r.get('input_sha256')
            check(type(refs)is dict and all(key not in refs or refs[key]==v for key,v in marker['expected'].items()),
                  'fingerprint changed since original project proof')
        else:check(load_baseline(root,name)['receipt_sha256']==stamp,'proof changed')
    check(r.get('mode')in ('preview','deliver')and r.get('window')==[0,n]and r.get('rev')==base
          and r.get('revision_sha256')==pin and r.get('audio_plan_source')=='revision'
          and r.get('audio_plan_sha256')==hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(',',':')).encode()).hexdigest()
          and r.get('output')=='outputs/'+name+'.mp4'and type(r.get('size'))is str and r['size']in SIZES,
          'choose the current revision and its complete local review')
    stem=r.get('stems_verified_from',name)
    check(type(stem)is str and ID.fullmatch(stem)and r.get('stems')=='outputs/'+stem+'-stems',
          'invalid stem location')
    if stem!=name:
        first,dep=read_local(root/'receipts'/(stem+'.json'))
        check(first.get('stems')==r['stems']and first.get('audio_plan_sha256')==r['audio_plan_sha256']
              and first.get('mix')==r.get('mix')and first.get('window')==[0,n],
              'unverified reuse of original buses')
    folder=root/'outputs'/(stem+'-stems');movie=root/'outputs'/(name+'.mp4')
    check(folder.resolve(strict=True)==folder and movie.resolve(strict=True)==movie and movie.is_file(),'non-local output')
    check(type(args.get('anchors',[]))is list and len(args.get('anchors',[]))<=MAX_ANCHORS,'invalid anchors')
    mix=r['mix'];check(mix==read_local(folder/'receipt.json')[0] and mix['renderer']=='block-pcm'
          and mix['samples']==n*TICK and mix['source_window_samples']==[0,n*TICK],'incomplete mix')
    total,sources,need,duck=compile_plan(root,plan)
    check(total==n*TICK and compatible(need),'conform the audio to local 48 kHz stereo WAV before testing')
    refs=r['input_sha256'];check(type(refs)is dict,'missing media fingerprints')
    ids={}
    def bind(p,expected=None):
        check(p.resolve(strict=True)==p and p.is_file(),'expected local proof or audio file')
        ids[p]=file_id(p)
        if expected is not None:
            check(sha_value(expected)and hash_file(p)==expected,'fingerprint mismatch: '+p.name)
    speech_files={c['media']for c in plan['cues']}
    for key in sorted(speech_files):
        p=local(root,key)
        check(p==root/key and sha_value(refs.get(key)),'source not bound to proof')
        bind(p,refs[key])
    check(sha_value(r['sha256']),'missing output fingerprint')
    bind(movie,r['sha256'])
    prior=r.get('stems_sha256')
    labels={'dialogue','music','effects','mix-preview'}
    if any(c['stem']=='remainder'for c in plan['cues']):labels.add('remainder')
    if prior is not None:check(type(prior)is dict and set(prior)==labels and all(sha_value(t)for t in prior.values()),'invalid bus hashes')
    for k in sorted(labels):bind(folder/(k+'.wav'),prior[k]if prior is not None else None)
    detail=anchors(root,plan,args.get('anchors',[]),refs)
    try:
        counts=write_stems(sources,duck,0,total,folder,compare=True)
        check(counts==mix['stems'],'different stem counts')
        report=movie_check(movie,folder/'mix-preview.wav',n,r['size'],under_seconds=args.get('under_seconds'))
        context=context_checks(movie,folder/'mix-preview.wav',total,report)
    except (av.error.FFmpegError,sf.LibsndfileError,RuntimeError,OverflowError)as e:
        raise ValueError('cannot verify decoded audio or source: '+str(e)[:180])from e
    check(read_local(fp)[1]==stamp and read_local(rev)[1]==pin and read_local(folder/'receipt.json')[0]==mix
          and load_baseline(root)==marker and all(file_id(p)==t and p.resolve(strict=True)==p for p,t in ids.items()),
          'a source or proof changed during synchronization check')
    if stem!=name:check(read_local(root/'receipts'/(stem+'.json'))[1]==dep,'bus proof changed')
    return dict(proof=name,receipt_sha256=stamp,output_sha256=r['sha256'],base=base,base_sha256=pin,frames=n,
                audio_files=len(need),pcm_recomputed=True,bus_hashes_present=prior is not None,
                delivery=report,delivery_context=context,anchors=detail,committed=False,
                scope='MP4 timestamps, packet counts and decoded AAC vs exact rendered mix. Optional source waveform anchors. No visual lip inference or automatic edits.')
