"""Roll V1 cut points against an explicit, unchanged soundtrack. Never time-stretch or ripple."""
from cutcore import spans,apply
from cutlab import exact_int,check
from copy import deepcopy

def handles(left,right):
    """Available shift range in frames, based on declared handles and the 120-frame roll bound."""
    if left['locked'] or right['locked']:return 0,0
    return (-min(120,left['end']-left['start']-1,right['start']),
            min(120,right['end']-right['start']-1,left['limit']-left['end']))

def describe(rev,seq,i):
    if i+1>=len(seq) or not rev.get('audio_plan') or rev['mix']['ops']:return None
    left=seq[i][2];point=seq[i][1];right=seq[i+1][2]
    lo,hi=handles(left,right)
    # Keep optional image versions on the same absolute clock. Never shift a printed caption.
    for a,b in rev.get('baked_ranges')or []:
        if a<point:lo=max(lo,min(0,b-point))
        if b>point:hi=min(hi,max(0,a-point))
    if lo==hi==0:return None
    active=[j for j,e in enumerate(rev.get('layers')or[]) if e.get('enabled',True)
            and e['at']<point+hi and e['at']+e['length']>point+lo]
    return dict(right_id=right['id'],seam=point,range_inclusive=[point+lo,point+hi],
                overlays=active,continuous_source=left['asset']==right['asset'] and left['end']==right['start'])

def report(rev,changes):
    check(rev.get('audio_plan')and not rev['mix']['ops'],'picture rolls need a saved independent audio plan')
    check(type(changes)is list and 1<=len(changes)<=64,'roll one to 64 seams per change list')
    seq,n=spans(rev['timeline'])
    used={};rows=[]
    for c in changes:
        check(type(c)is dict and set(c)=={'target','index','set'}and c['target']=='picture',
              'combine only picture rolls here; use a separate change for other tracks')
        i=c['index'];values=c['set']
        check(exact_int(i) and 0<=i<len(seq)-1 and i not in used,'select different left-hand clips')
        check(type(values)is dict and set(values)=={'roll_to','right_id'} and exact_int(values['roll_to']) and
              type(values['right_id'])is str,'use roll_to as a frame and right_id as the adjacent clip ID')
        x=describe(rev,seq,i)
        check(x and values['right_id']==x['right_id'],'stale neighbour, clip locked, baked region or no handles')
        old=x['seam'];new=values['roll_to'];lo,hi=x['range_inclusive']
        check(lo<=new<=hi and new!=old,'roll needs a new seam inside the declared source handles and outside baked ranges')
        a,b=sorted((old,new));left,right=seq[i][2],seq[i+1][2]
        active=[j for j,e in enumerate(rev.get('layers')or[]) if e.get('enabled',True)
                and e['at']<b and e['at']+e['length']>a]
        used[i]=new
        rows.append(dict(index=i,left_id=left['id'],right_id=right['id'],seam=old,roll_to=new,
                         delta_frames=new-old,changed=[a,b],active_overlays=active,continuous_source=x['continuous_source']))
    new_seams=[0]+[used.get(i,r) for i,(_,r,c) in enumerate(seq)]
    check(all(a<b for a,b in zip(new_seams,new_seams[1:])),'roll would remove or invert a shot')
    return rows

def update(rev,args):
    rows=report(rev,args['changes'])
    req=dict(base=rev['rev'],ops=[['roll',r['left_id'],r['right_id'],r['roll_to'],abs(r['delta_frames'])]for r in rows])
    timeline,_=apply(rev['timeline'],req,dict(rev=rev['rev'],markers={}))
    seq,n=spans(timeline)
    check(n==spans(rev['timeline'])[1] and all(seq[r['index']][1]==r['roll_to']for r in rows),
          'roll unexpectedly changed duration or a requested seam')
    # Pass the existing tracks explicitly to the normal transaction. No implicit bypass for edit().
    return dict(base=rev['rev'],cut=req,note=args.get('note','Roll V1 cut points, keep programme-clock sound, titles and subtitles'),
                **{k:deepcopy(rev[k])for k in ('audio_plan','layers','caption_tracks','captions','baked_ranges','caption_top','caption_y') if k in rev})