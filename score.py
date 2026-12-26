"""Read-only music continuity diagnostic on the saved Cut Lab timeline.

Compare times in 48 kHz samples. A continuous source span may cover many picture edits.
A reported seam is an editing decision to review, not proof of an audible defect.
This module never infers speech sync or isolated stems from a file name.
"""
from pathlib import PurePosixPath
from collections import Counter,defaultdict
from bisect import bisect_left,bisect_right
from cutlab import check,exact_int
from cutcore import spans

SAMPLES=1600

def inspect_score(d,args):
    check(type(args) is dict and set(args)<={'base','window','offset','limit'},'invalid audio_check request')
    seq,n=spans(d['timeline'])
    win=args.get('window',[0,n])
    check(type(win) is list and len(win)==2 and all(exact_int(i) for i in win)
          and 0<=win[0]<win[1]<=n,'invalid sound window')
    a,b=win
    offset=args.get('offset',0);limit=args.get('limit',60)
    check(exact_int(offset) and offset>=0 and exact_int(limit) and 1<=limit<=256,'invalid sound page')
    check(not offset or 'base' in args,'subsequent pages need base')
    if 'base' in args:check(exact_int(args['base']) and args['base']==d['rev'],'stale base')
    plan=d.get('audio_plan')
    cuts=[x for x,y,c in seq if a<x<b]
    result=dict(base=d['rev'],window=win,frames=n,sample_rate=48000,fps=30,picture_cuts=len(cuts),
                mode='explicit' if plan else 'legacy_mix' if d.get('mix',{}).get('ops') else 'picture_linked')
    if not plan:
        check(not offset,'page offset beyond results')
        return dict(result,events=[],total=0,next_offset=None,warning='No independent audio plan. Check sound at picture cuts.')
    music=[];counts=Counter();candidates=[];known=defaultdict(list)
    def source(c):return c['source']*SAMPLES+c.get('source_subframe',0)
    def sample(c,t):return source(c)+(t-c['at'])*SAMPLES
    for i,c in enumerate(plan['cues']):
        u=c['at'];v=u+c['length']
        if u>=b or v<=a:continue
        counts[c['stem']]+=1
        if c['stem']=='music':
            music.append((u,v,i,c))
        elif c['stem']=='remainder' or PurePosixPath(c['media']).stem.casefold() in ('reference','mix','mix-preview','programme','master'):
            candidates.append(i)
    music.sort()
    rows=[];restarts=[];intervals=[];jumps=[];overlaps=[];seams=[]
    diffs=[0]*(len(cuts)+1)
    for u,v,i,c in music:
        x,y=max(a,u),min(b,v)
        left,right=bisect_right(cuts,x),bisect_left(cuts,y)
        diffs[left]+=1;diffs[right]-=1
        z=dict(index=i,span=[u,v],visible=[x,y],media=c['media'],source_samples_48k=[sample(c,x),sample(c,y)],
               gain_db=c.get('gain_db',0),gain_points=len(c.get('gain_points',[])),
               polarity=c.get('polarity',1),cuts_inside=right-left,
               fades=[c.get('fade_in',0),c.get('fade_out',0)])
        previous=known[c['media']]
        if previous:
            t,h,j,prior=previous[-1]
            delta=source(c)-sample(prior,u)
            z.update(previous_same_asset=j,clock_delta_samples=delta,join_gap_frames=u-h)
            if delta:
                jumps.append(i)
                z['join']='overlap_shift' if u<h else 'source_jump' if u==h else 'new_entry'
                if u==h:restarts.append(i)
            else:
                z['join']='overlap_same_clock' if u<h else 'continuous_clock' if u==h else 'resume_same_clock'
                if u==h and (prior.get('fade_out',0) or c.get('fade_in',0) or
                        prior.get('gain_db',0)!=c.get('gain_db',0) or prior.get('gain_points') or c.get('gain_points') or
                        prior.get('polarity',1)!=c.get('polarity',1) or prior.get('envelopes') or c.get('envelopes')):
                    z['review_gain_at_join']=True;seams.append(i)
        previous.append((u,v,i,c))
        if intervals and x<=intervals[-1][1]:
            if x<intervals[-1][1]:overlaps.append(i)
            intervals[-1][1]=max(intervals[-1][1],y)
        else:intervals.append([x,y])
        rows.append(z)
    gaps=[];cursor=a
    for l,r in intervals:
        if cursor<l:gaps.append([cursor,l])
        cursor=r
    if cursor<b:gaps.append([cursor,b])
    bridged=0;active=0
    for change in diffs[:-1]:
        active+=change;bridged+=int(active>0)
    check(offset<=len(rows),'page offset beyond results')
    result['carried_mix']=carried_jumps(plan['cues'],a,b,cuts)
    return dict(result,counts=dict(counts),music_frames=b-a-sum(t-s for s,t in gaps),music_gap_count=len(gaps),
                music_gap_examples=gaps[:24],single_event_cuts_bridged=bridged,
                source_clock_changes=len(jumps),adjacent_same_asset_jumps=len(restarts),gain_joins_to_review=len(seams),
                music_overlaps=len(overlaps),possible_composite_audio_count=len(candidates),
                possible_composite_examples=candidates[:24],total=len(rows),offset=offset,
                events=rows[offset:offset+limit],next_offset=offset+limit if offset+limit<len(rows) else None,
                note='Counts refer to visible events in this window. Coverage includes fades and silent regions. '
                     'Composite flags use bus and filename only. Clock changes may be intentional. Check lip sync and mix by ear.')


def carried_jumps(cues,a,b,cuts):
    """Inspect the source clock of likely mixed beds as well as the music bus.
    A crossfade softens a jump but cannot restore elapsed bars of the old score.
    A paired inverted event is evidence of an attempt, not proof of cancellation.
    """
    from collections import defaultdict
    from bisect import bisect_left
    beds=defaultdict(list);inverse=[];delayed=[];music=[]
    for i,c in enumerate(cues):
        u=c['at'];v=u+c['length']
        if c['stem']=='music':music.append((i,u,v))
        if c.get('polarity',1)==-1:
            if u<b and v>a:
                inverse.append((i,u,v,c['media']))
                if c.get('delay_samples'):delayed.append(i)
        elif c['stem']!='music' and (c['stem']=='remainder' or
             PurePosixPath(c['media']).stem.casefold() in ('reference','mix','mix-preview','programme','master')):
            beds[c['media']].append((u,v,i,c))
    rows=[];count=0
    for name,items in beds.items():
        items.sort()
        for (l,r,i,p),(t,h,j,c) in zip(items,items[1:]):
            if t>r or t<=l or h<r or t>=b or r<a:continue
            # The incoming piece may be just the crossfade handle, followed
            # immediately by a separately recovered stem on a different file.
            # A coincident end alone is ambiguous: require reciprocal top-level
            # fades over exactly the shared tail. Ignore stacked one-shots.
            tied=h==r
            if tied and not (t<r and p.get('fade_out')==r-t and c.get('fade_in')==r-t):
                continue
            shift=(c['source']-p['source']-(t-l))*SAMPLES+c.get('source_subframe',0)-p.get('source_subframe',0)
            if not shift:continue
            count+=1
            if len(rows)>=64:continue
            pos=bisect_left(cuts,t)
            edges=cuts[pos:pos+25]
            in_cut=[z for z in edges if t<=z<=r][:24]
            # Keep coincident edits distinct from early/late sound bridges.
            adjacent=[]
            if not in_cut:
                for z in cuts[bisect_left(cuts,t-3):bisect_right(cuts,r+3)]:
                    adjacent.append(dict(at=z,edit_minus_edge_frames=z-(t if z<t else r)))
            # Strict containment is deliberate. A cue starting on the edge
            # can fade in under a splice, but did not bridge the entire splice.
            carry=[i2 for i2,s,e in music if s<t and e>r]
            present=[i2 for i2,s,e in music if (s<r and e>t if r>t else s<=t<e)]
            linked=[k for k,u,v,media in inverse if u<min(b,r+1) and v>max(a,t-1) and media!=name]
            rows.append(dict(media=name,previous=i,index=j,source_jump_samples=shift,
                     source_jump_seconds=round(shift/48000.,6),overlap_frames=r-t,
                     transition=[t,r],picture_edits=in_cut,adjacent_picture_edits=adjacent,
                     co_terminal_crossfade=tied,score_through_transition=carry[:24],
                     score_over_transition=present[:24],score_indices_truncated=max(len(carry),len(present))>24,
                     near_inverted_events=linked[:16],requires_listen=True))
    return dict(source_jump_count=count,examples=rows,examples_truncated=count>len(rows),
                inverted_events=len(inverse),fractional_delay_events=len(delayed),delay_examples=delayed[:24],
                note='A forward jump skips source samples. A fade does not preserve a music phrase. Nearby inverted events may be unrelated. Picture edits within the join window are distinct from adjacent edits up to 3 frames outside it. Score spans include fades and silence. Listen to the remaining bed and full mix.')

def _estimate(np,bed,raw):
    """Robust local delay in samples from independent coherent stereo frequency bins.
    Equal-length, synchronous windows only. Refuse sparse, narrowband, shifted or
    phase-incoherent evidence. Speech may dominate mid, so consider side as well.
    """
    n=1024
    check(bed.shape==raw.shape and bed.ndim==2 and bed.shape[1]==2,'expected two stereo signals')
    if len(bed)<12000:return dict(state='too_short')
    count=min(300,1+(len(bed)-n)//512)
    idx=np.linspace(0,len(bed)-n,count,dtype='int64')[:,None]+np.arange(n)
    def fft(q):
        z=q[idx].astype('float64')
        mid=(z[:,:,0]+z[:,:,1])*.5
        side=(z[:,:,0]-z[:,:,1])*.5
        return np.fft.rfft(np.stack([mid,side],axis=2)*np.hanning(n)[None,:,None],axis=1)
    x=fft(raw);y=fft(bed)
    f=np.fft.rfftfreq(n,1./48000)[:,None]
    xx=(abs(x)**2).sum(0);yy=(abs(y)**2).sum(0)
    xy=(np.conj(x)*y).sum(0)
    co=abs(xy)**2/np.maximum(xx*yy,1e-32)
    good=(f>=4200)&(f<13700)&(co>=.82)&(xx>np.maximum(1e-7,xx.max(0)*1.e-5))&(yy>1e-7)
    points=np.nonzero(good)[0]
    bands=len(np.unique((points*48000//n)//1000))
    row=dict(bins=len(points),bands_khz=bands,windows=count)
    if len(points)<32 or bands<4:return dict(row,state='sparse_or_unrelated')
    delay=(-np.angle(xy)/np.maximum(2*np.pi*f/48000,1e-12))[good]
    med=np.median(delay);mad=np.median(abs(delay-med))
    gain=np.median((abs(xy)/np.maximum(xx,1e-30))[good])
    row.update(delay_samples=round(float(med),5),median_deviation_samples=round(float(mad),5),
               coherent_gain=round(float(gain),6),median_coherence=round(float(np.median(co[good])),6))
    if abs(med)>.5 or mad>.022 or row['median_coherence']<.9:
        return dict(row,state='review_alignment')
    return dict(row,state='measured')

def phase_report(root,d,args,pairs,identity):
    """Read only. Measure 1 to 16 explicit positive bed / matching inverted WAV pairs."""
    import numpy as np, soundfile as sf
    from media_integrity import file_id,hash_file,load_baseline
    from mixdown import local,compiled_envelopes
    from streammix import read_span,curve,BLOCK
    check(type(pairs)is list and 1<=len(pairs)<=16 and 'base'in args and 'window' in args and d.get('audio_plan'),
          'phase_pairs needs 1..16 pairs, a saved audio plan, base and window')
    left,right=args['window']
    check(right-left<=1800,'phase window exceeds 60 seconds')
    baseline=load_baseline(root)
    check(baseline is not None,'phase_pairs needs a pinned full-proof baseline')
    cues=d['audio_plan']['cues'];paths={};seen=set();jobs=[];total=0
    for row in pairs:
        check(type(row)is list and len(row)==2 and all(exact_int(i)and 0<=i<len(cues)for i in row),'invalid phase pair')
        i,j=row;p=cues[i];c=cues[j]
        check(i!=j and j not in seen and p.get('polarity',1)==1 and c.get('polarity',1)==-1
              and p['stem']==c['stem'] and c['stem']!='music','choose a positive bed and a unique inverted correction on the same non-music bus')
        seen.add(j)
        a=max(left,c['at'],p['at']);b=min(right,c['at']+c['length'],p['at']+p['length'])
        check(a<b,'phase pair must overlap within window')
        total+=b-a
        check(total<=3600,'phase pairs exceed 120 seconds of analysis')
        for q in (p,c):
            m=q['media'];path=local(root,m)
            check(path==root/m and path.suffix.lower()=='.wav' and m in baseline['expected'],'expected conformed proof audio')
            if m not in paths:paths[m]=(path,file_id(path))
        import os
        check(not os.path.samefile(paths[p['media']][0],paths[c['media']][0]),'need two independent files')
        jobs.append((i,j,p,c,a,b))
    for k,(path,stamp) in paths.items():
        check(hash_file(path)==baseline['expected'][k] and file_id(path)==stamp,'phase input mismatch: '+k)
    results=[];actions=[]
    def span(c,a,b):
        pos=(c['source']+a-c['at'])*SAMPLES+c.get('source_subframe',0)
        return pos,pos+(b-a)*SAMPLES
    def raw(c,a,b):
        x,y=span(c,a,b)
        return read_span(sf,np,paths[c['media']][0],x,y-x,())
    def high(x):
        # 4.2..13.7 kHz energy of the actual weighted pair, including ramps.
        n=2048;h=np.hanning(n);z=0.;count=0
        for i in range(0,len(x)-n+1,n//2):
            w=np.fft.rfft(x[i:i+n]*h[:,None],axis=0)
            z+=float((abs(w[180:585])**2).sum());count+=1
        return z/max(1,count)
    def render_pair(p,c,a,b):
        z=np.zeros(((b-a)*SAMPLES,2),'float64')
        for q in (p,c):
            opts=compiled_envelopes(q,SAMPLES);start,end=span(q,a,b)
            total=q['length']*SAMPLES
            for step in range(0,len(z),BLOCK):
                stop=min(step+BLOCK,len(z));u=(a-q['at'])*SAMPLES+step
                data=read_span(sf,np,paths[q['media']][0],start+step,stop-step,opts)
                scale=curve(np,u,u+len(data),total,q.get('gain_db',0),q.get('fade_in',0)*SAMPLES,
                         q.get('fade_out',0)*SAMPLES,q['at']*SAMPLES,None,q.get('fade_shape','linear'),opts)
                z[step:stop]+=data*scale[:,None]
        return z
    for i,j,p,c,a,b in jobs:
        est=_estimate(np,raw(p,a,b),raw(c,a,b))
        current=c.get('delay_samples',0)
        stat=dict(bed=i,inverse=j,window=[a,b],media=c['media'],bed_samples=list(span(p,a,b)),
                  correction_samples=list(span(c,a,b)),current_delay_samples=current,fit=est)
        if est['state']=='measured':
            delay=est['delay_samples']
            if abs(delay-current)<.025:stat['decision']='aligned_within_tolerance'
            else:
                before=render_pair(p,c,a,b)
                after=render_pair(p,dict(c,delay_samples=delay),a,b)
                def ratio(x,y):return round(float(10*np.log10((y+1e-28)/(x+1e-28))),4)
                stat['high_band_change_db']=ratio(high(before),high(after))
                stat['total_change_db']=ratio(float((before**2).sum()),float((after**2).sum()))
                if stat['high_band_change_db']<-.25 and stat['total_change_db']<=.01:
                    stat['decision']='audition'
                    actions.append(dict(target='sound',index=j,set=dict(delay_samples=delay)))
                else:stat['decision']='insufficient_improvement'
        else:stat['decision']='unresolved'
        results.append(stat)
    check(all(file_id(path)==stamp for path,stamp in paths.values())and load_baseline(root)==baseline,'phase inputs changed')
    return dict(committed=False,measurements=results,verified_against=baseline['proof'],
          proposed_adjust=dict(base=d['rev'],base_sha256=identity,changes=actions) if actions else None,
          note='Fits raw WAVs from explicit source positions. Positive delay moves the inverse later. Energy changes compare only this pair, including dialogue. Check the entire event in listen before committing. No estimate guarantees isolation.')
