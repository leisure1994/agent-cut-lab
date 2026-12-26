"""Version-bound programme and direct source time lookup. This module writes no files."""
from bisect import bisect_left, bisect_right
from pathlib import Path
import re
from cutlab import check,exact_int
from cutcore import spans
from score import inspect_score

CLOCKS=('auto','ms','sf','msf','hms','hmsf')
TICK=1600

def tc(n):
    return f'{n//1800:02d}:{n//30%60:02d}:{n%30:02d}'

def readings(label,mode):
    check(type(mode)is str and mode in CLOCKS,'unknown time format')
    if exact_int(label):
        check(0<=label<1080000 and mode=='auto','integer time is an absolute frame at 30 fps')
        return [('frames',label)]
    check(type(label)is str and re.fullmatch(r'[0-9]{1,5}(?::[0-9]{2}){1,3}',label),
          'use a nonnegative frame number or a colon-separated clock')
    values=list(map(int,label.split(':')))
    possible={2:['ms','sf'],3:['msf','hms'],4:['hmsf']}[len(values)]
    out=[]
    for fmt in possible:
        if mode not in ('auto',fmt):continue
        parts=dict(zip(fmt,values))
        if any(k in parts and fmt[0]!=k and parts[k]>=bound for k,bound in [('m',60),('s',60),('f',30)]):continue
        n=sum(parts.get(k,0)*scale for k,scale in [('h',108000),('m',1800),('s',30),('f',1)])
        if n<1080000:out.append((fmt,n))
    check(out,'invalid time or format for the 30 fps clock')
    return out

def lookup(root,rev,args,*,origin=None):
    check(type(args)is dict and 'time' in args and set(args)<={'time','format','asset','radius','base','offset','limit'},
          'locate requires time, optional format, asset, radius, base, offset and limit')
    base=rev['rev']
    if 'base'in args:check(exact_int(args['base'])and args['base']==base,'stale base')
    pos=args.get('offset',0);limit=args.get('limit',8);radius=args.get('radius',15)
    check(exact_int(pos)and pos>=0 and exact_int(limit)and 1<=limit<=16,'invalid locate page')
    check(not pos or 'base'in args,'subsequent pages need base')
    check(exact_int(radius)and 0<=radius<=900,'radius 0..900 frames required')
    parsed=readings(args['time'],args.get('format','auto'))
    seq,n=spans(rev['timeline'])
    check(rev['timeline']['fps']==30 and n>0,'requires 30 fps picture')
    starts=[x for x,_,_ in seq]
    cues=(rev.get('audio_plan') or {}).get('cues',[])
    layers=rev.get('layers')or []
    asset=args.get('asset')
    used=None;still=False
    if 'asset' in args:
        check(type(asset)is str and 0<len(asset)<=1024 and not any(x in asset for x in [':','\\','\x00'])and
              all(x not in ('','.','..') for x in asset.split('/')),'pass exact project-relative asset name')
        used=any(c['asset']==asset for a,b,c in seq)or any(c['asset']==asset for c in layers)or any(c['media']==asset for c in cues)
        if origin:used=used or any(z['parent']==asset for z in origin['matched'].values())
        still=used and Path(asset).suffix.lower()=='.png'
    checks=[];found=[];cadence_size=None
    for fmt,f in parsed:
        start=len(found);gaps=[]
        def hit(t,i,where,end,**extra):
            found.append(dict(format=fmt,requested_frame=f,target=t,index=i,programme_span=[where,end],at=where,**extra))
        if asset is None:
            if f<n:hit('programme',None,f,f+1)
        elif used and not still:
            for i,(a,b,c) in enumerate(seq):
                if c['asset']!=asset:continue
                if c['start']<=f<c['end']:
                    t=a+f-c['start'];hit('picture',i,t,t+1,clip=c['id'])
                if i and seq[i-1][2]['asset']==asset:
                    prev=seq[i-1][2]
                    if prev['end']<=f<c['start']:
                        gaps.append(dict(at=a,previous=prev['id'],right=c['id'],skipped=[prev['end'],c['start']],jump_frames=c['start']-prev['end']))
            for i,c in enumerate(layers):
                if c['asset']!=asset:continue
                k=c['source'];ln=c['length']
                if 'frame_map'in c:
                    z=c['frame_map'];l=bisect_left(z,f);h=bisect_right(z,f)
                elif 'cadence24'in c:
                    if f<k-1 or f>k+ln:continue
                    from layers import CADENCE,layer_path
                    from baseline_ingest import parse_mp4
                    if cadence_size is None:cadence_size=parse_mp4(layer_path(root,asset))['frames']
                    deltas=CADENCE[c['cadence24']]
                    # Reproduce the held boundary frames in cadence_window.
                    idx=[j-k for j in range(max(k,f-1),min(k+ln,f+2))
                         if max(0,min(cadence_size-1,j+deltas[j%5]))==f]
                    if not idx:continue
                    l=min(idx);h=max(idx)+1
                else:
                    if not k<=f<k+ln:continue
                    l=f-k;h=l+1
                if l<h:hit('layer',i,c['at']+l,c['at']+h,clip=c['id'],lane=c['lane'],enabled=c.get('enabled',True))
            for i,c in enumerate(cues):
                if c['media']!=asset:continue
                first=c['source']*TICK+c.get('source_subframe',0)
                # Intersect the entire requested 1/30 s source bin. Preserve partial bins at both boundaries.
                x=max(f*TICK,first);y=min((f+1)*TICK,first+c['length']*TICK)
                if x>=y:continue
                u=c['at']*TICK+x-first;v=u+y-x
                hit('sound',i,u//TICK,(v+TICK-1)//TICK,stem=c['stem'],programme_samples_48k=[u,v],
                    requested_samples_used=[x,y],polarity=c.get('polarity',1),delay_samples=c.get('delay_samples',0))
            if origin:
                for i,z in origin['matched'].items():
                    if z['parent']!=asset:continue
                    c=origin['cues'][i]
                    first=c['source']*TICK+c.get('source_subframe',0)
                    x=max(f*TICK,first);y=min((f+1)*TICK,first+c['length']*TICK)
                    if x>=y:continue
                    u=c['at']*TICK+x-first;v=u+y-x
                    hit('bed_origin',i,u//TICK,(v+TICK-1)//TICK,stem=c['stem'],derived_media=z['media'],
                        programme_samples_48k=[u,v],requested_samples_used=[x,y],
                        derived_samples_48k=[x-z['source_start']*TICK,y-z['source_start']*TICK])
        count=len(found)-start
        state='matched'if count else 'outside_programme' if asset is None else 'unknown_asset'if not used else 'untimed_still'if still else 'not_used_at_time'
        checks.append(dict(format=fmt,frame=f,msf=tc(f),in_programme=f<n if asset is None else None,state=state,hits=count,
                           v1_gap_count=len(gaps),v1_gaps=gaps[:16]))
    check(pos<=len(found),'locate offset beyond results')
    def context(t):
        k=bisect_right(starts,t)-1;a,b,c=seq[k]
        lo=max(0,t-radius);hi=min(n,t+radius+1)
        # Add one frame on each side so the inclusive boundary cuts are observable.
        edge=[]
        for i in range(max(1,bisect_left(starts,lo)),bisect_left(starts,hi)):
            v=seq[i][2];p=seq[i-1][2];at=starts[i]
            z=dict(at=at,msf=tc(at),relative=at-t,left=p['id'],right=v['id'])
            if p['asset']==v['asset']:
                z.update(asset=v['asset'],left_out=p['end'],right_in=v['start'],source_jump_frames=v['start']-p['end'])
            edge.append(z)
        edge.sort(key=lambda x:(abs(x['relative']),x['at']))
        review=[max(0,lo-1),min(n,hi+1)]
        report=inspect_score(rev,dict(window=review,limit=1))
        texts=[]
        for lang,lane in (rev.get('caption_tracks')or {'caption':rev.get('captions')or []}).items():
            for j,z in enumerate(lane):
                if z['start']<=t<z['end']:texts.append(dict(track=lang,index=j,text=z['text'][:240]))
        active=[]
        for i,z in enumerate(cues):
            if z['at']<=t<z['at']+z['length']:
                first=(z['source']+t-z['at'])*TICK+z.get('source_subframe',0)
                active.append(dict(index=i,stem=z['stem'],media=z['media'],polarity=z.get('polarity',1),source_sample_48k=first,
                                    delay_samples=z.get('delay_samples',0)))
        if origin:
            for row in active:
                z=origin['matched'].get(row['index'])
                if z:
                    row['origin_media']=z['parent']
                    row['origin_sample_48k']=z['source_start']*TICK+row['source_sample_48k']
        mix=report.get('carried_mix',{})
        return dict(msf=tc(t),programme_window=review,picture=dict(index=k,clip=c['id'],asset=c['asset'],source_frame=c['start']+t-a,span=[a,b]),
                    nearby_picture_cut_count=len(edge),nearest_cuts=edge[:12],captions=texts[:8],audio_mode=report['mode'],
                    sound_count=len(active),sound=active[:32],music_indices=[x['index']for x in active if x['stem']=='music'][:32],
                    window_music_bridged=report.get('single_event_cuts_bridged'),window_picture_cuts=report['picture_cuts'],
                    window_mix_jump_count=mix.get('source_jump_count'),window_mix_jumps=mix.get('examples',[])[:12])
    items=found[pos:pos+limit]
    for item in items:item['context']=context(item['at'])
    extra={}
    if origin:
        from bed_origin import audit
        extra['origin_map']=origin['summary']
        for item in items:
            context=item['context']
            context['origin_mix']=audit(origin,rev,context['programme_window'],limit=12)
    return dict(**extra,base=base,fps=30,frames=n,time=args['time'],asset=asset,asset_in_edit=used,clock='source'if asset else 'programme',
                ambiguous_format=len(parsed)>1,readings=checks,total=len(found),offset=pos,
                next_offset=pos+limit if pos+limit<len(found)else None,hits=items,committed=False,
                scope='Direct file references, optional explicit bed origins and nominal samples at 30 fps. Inverse corrections and hidden alternatives are labelled. '
                      'No relation inferred between different files, no visual occlusion, dry-stem or audible-jump claim. '
                      'Use tracks for full events and listen to verify. msf = minutes:seconds:frames, hms = hours:minutes:seconds.')
