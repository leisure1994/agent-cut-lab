"""Bounded multitrack inspection and guarded parameter changes for a versioned edit.
Indices refer to their own arrays in the requested base revision, never to the page.
All windows and offsets are global 30 fps frames unless explicitly marked samples.
"""
from copy import deepcopy
from pathlib import Path
from cutlab import check,exact_int
from cutcore import spans

TARGETS=('picture','layer','sound','zh','en','caption')
SOUND_FIELDS={'gain_db','gain_points','polarity','delay_samples','envelopes','fade_in','fade_out','fade_shape','at','length','source','source_subframe'}
LAYER_FIELDS={'enabled','opacity','crop_bp','rect_bp','cadence24','frame_map','grade_yuv','fade_in','fade_out','at','length','source','lane'}
TEXT_FIELDS={'text','start','end'}
EDITABLE={'picture':{'roll_to','right_id'},'layer':LAYER_FIELDS,'sound':SOUND_FIELDS,'zh':TEXT_FIELDS,'en':TEXT_FIELDS,'caption':TEXT_FIELDS}
OPTIONAL={'enabled','gain_db','gain_points','polarity','delay_samples','envelopes','opacity','crop_bp','rect_bp','cadence24','frame_map','grade_yuv','fade_in','fade_out','source_subframe','fade_shape'}

def table(rev):
    entries={'layer':rev.get('layers') or [],'sound':(rev.get('audio_plan') or {}).get('cues',[]),
             'caption':rev.get('captions') or []}
    for lang in ['zh','en']:entries[lang]=(rev.get('caption_tracks') or {}).get(lang,[])
    return entries

def bounds(kind,c):
    if kind in ('layer','sound'):return c['at'],c['at']+c['length']
    return c['start'],c['end']

def intersect(v,a,b):
    return [row for row in v or [] if row[0]<b and row[1]>a]

def view(rev,args):
    check(type(args) is dict and 'window' in args and set(args)<={'window','base','offset','limit','targets'},
          'tracks requires window [in,out) and optional base, offset, limit, targets')
    seq,n=spans(rev['timeline'])
    win=args['window']
    check(type(win) is list and len(win)==2 and all(exact_int(k) for k in win)
          and 0<=win[0]<win[1]<=n,'invalid tracks window')
    a,b=win
    pos=args.get('offset',0);limit=args.get('limit',80)
    check(exact_int(pos) and pos>=0 and exact_int(limit) and 1<=limit<=256,'invalid tracks page')
    check(not pos or 'base' in args,'pass the same base revision on subsequent pages')
    if 'base' in args:check(exact_int(args['base']) and args['base']==rev['rev'],'stale base')
    kinds=args.get('targets',list(TARGETS))
    check(type(kinds) is list and 1<=len(kinds)<=len(TARGETS) and all(k in TARGETS for k in kinds)
          and len(kinds)==len(set(kinds)),'unknown or duplicate track target')
    rows=[];counts={}
    def emit(kind,i,c,x,y):
        if x>=b or y<=a:return
        rows.append((x,TARGETS.index(kind),i,y,c))
        counts[kind]=counts.get(kind,0)+1
    if 'picture' in kinds:
        for i,(x,y,c) in enumerate(seq):emit('picture',i,c,x,y)
    for kind,v in table(rev).items():
        if kind in kinds:
            for i,c in enumerate(v):emit(kind,i,c,*bounds(kind,c))
    rows.sort(key=lambda k:k[:3])
    check(pos<=len(rows),'page offset beyond result')
    plan=rev.get('audio_plan') or {}
    ret=dict(base=rev['rev'],fps=30,frames=n,window=win,targets=kinds,counts=counts,total=len(rows),
             offset=pos,next_offset=pos+limit if pos+limit<len(rows) else None,events=[],
             audio_mode='explicit' if plan else 'legacy_mix' if rev.get('mix',{}).get('ops') else 'picture_linked',
             caption_mode=rev.get('caption_mode','both' if rev.get('caption_tracks') else 'single'),
             caption_style=rev.get('caption_style','classic'))
    for field in ['caption_top','caption_y','baked_ranges']:
        hit=intersect(rev.get(field),a,b)
        if hit:ret[field]=hit
    duck=plan.get('duck')
    if duck and 'sound' in kinds:
        selected=intersect(duck['ranges'],a-duck['release'],b+duck['attack'])
        if selected:ret['duck']=dict(duck,ranges=selected)
    for x,k,i,y,c in rows[pos:pos+limit]:
        kind=TARGETS[k];u=max(a,x);v=min(b,y)
        item=dict(target=kind,index=i,span=[x,y],visible=[u,v],event=c)
        # Source ranges are nominal handles. A phase-corrected layer can
        # display an adjacent frame. The separate phase table is programme-independent.
        if kind=='picture':
            item['source_frames']=[c['start']+u-x,c['start']+v-x]
            from picture_roll import describe
            info=describe(rev,seq,i)
            if info:item['roll']=info
        if kind=='sound':
            sample=(c['source']+u-x)*1600+c.get('source_subframe',0)
            item['source_samples_48k']=[sample,sample+(v-u)*1600]
        if kind=='layer':item['enabled']=c.get('enabled',True)
        if kind=='layer' and Path(c['asset']).suffix.lower()=='.mp4':
            item['source_frames']=[c['source']+u-x,c['source']+v-x]
            if 'frame_map' in c:
                part=c['frame_map'][u-x:v-x]
                item['source_frames']=[part[0],part[-1]+1]
                item['source_frame_map']=part
            if 'cadence24' in c:
                from layers import CADENCE
                item['source_delta_by_mod5']=list(CADENCE[c['cadence24']])
        ret['events'].append(item)
    return ret

def request(rev,args):
    """Express an atomic group as a regular engine edit. No alternate writer or permissions.
    Fixed fields only. V1 rolls preserve all other clocks. No re-linking, path changes, locks or approvals.
    """
    check(type(args) is dict and {'base','changes'}<=set(args)<={'base','changes','note'},'invalid adjustment request')
    check(exact_int(args['base']) and args['base']==rev['rev'],'stale base')
    changes=args['changes']
    check(type(changes) is list and 1<=len(changes)<=128,'expected 1..128 changes')
    if any(type(c)is dict and c.get('target')=='picture'for c in changes):
        from picture_roll import update
        return update(rev,args)
    tab=table(rev);changed=set()
    out=dict(base=rev['rev'],note=args.get('note','adjust selected events'))
    for change in changes:
        check(type(change) is dict and set(change)=={'target','index','set'},'use target, index and set')
        k=change['target'];i=change['index'];fields=change['set']
        check(type(k) is str and k in EDITABLE,'use edit for V1 or media changes')
        check(exact_int(i) and 0<=i<len(tab[k]),'event index not found in base')
        check((k,i) not in changed,'combine changes to the same event')
        check(type(fields) is dict and fields and set(fields)<=EDITABLE[k],'unknown or empty parameter adjustment')
        changed.add((k,i))
        prop={'sound':'audio_plan','caption':'captions','layer':'layers'}.get(k,'caption_tracks')
        if prop not in out:out[prop]=deepcopy(rev[prop])
        dst=out[prop]
        if k=='sound':dst=dst['cues']
        if k in ('zh','en'):dst=dst[k]
        for key,v in fields.items():
            if v is None:
                check(key in OPTIONAL,'cannot unset required field')
                dst[i].pop(key,None)
            else:dst[i][key]=v
        # Do not let a bool masquerade as an integer in equality checks.
        from json import dumps
        check(dumps(dst[i],sort_keys=True)!=dumps(tab[k][i],sort_keys=True),'unchanged adjustment')
    return out
