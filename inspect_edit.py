"""Read-only timeline notes. A short shot at a cutaway and a source-internal flash are different review queues.
All locators are frame-accurate. Findings do not remove frames or change timing.
"""
from cutlab import check,validate,exact_int
from cutcore import spans
from subtitle_tracks import HAN

def tc(n):return f'{n//108000:02}:{n//1800%60:02}:{n//30%60:02}:{n%30:02}'

def report(revision,args):
    check(type(args) is dict and set(args)<={'short_frames','minimum_caption','window'},'invalid inspection options')
    short=args.get('short_frames',12)
    minimum=args.get('minimum_caption',21)
    check(exact_int(short) and 1<=short<=90 and exact_int(minimum) and 1<=minimum<=120,'invalid inspection thresholds')
    seq,n=spans(validate(revision['timeline']))
    w=args.get('window',[0,n])
    check(type(w) is list and len(w)==2 and all(exact_int(x) for x in w) and 0<=w[0]<w[1]<=n,'invalid inspection window')
    def edge(x,y):
        if x['asset']!=y['asset']:return 'new_asset'
        if x['end']==y['start']:return 'continuous'
        return 'source_skip' if x['end']<y['start'] else 'reuse_or_overlap'
    def affected(a,b):return a<w[1] and b>w[0]
    def event(a,b):return dict(start=a,end=b,timecode=tc(a),length=b-a,review_window=[max(0,a-45),min(n,b+45)])
    edges=[edge(x[2],y[2]) for x,y in zip(seq,seq[1:])]
    left=['start']+edges;right=edges+['end']
    border=[];internal=[];words=[]
    for i,(a,b,c) in enumerate(seq):
        if b-a>short or not affected(a,b):continue
        v=dict(**event(a,b),id=c['id'],asset=c['asset'],source=[c['start'],c['end']],left=left[i],right=right[i],locked=c['locked'])
        (internal if left[i]==right[i]=='continuous' else border).append(v)
    lanes=revision.get('caption_tracks') or {'display':revision.get('captions') or []}
    for lang,lane in lanes.items():
        for i,q in enumerate(lane):
            a=q['start'];b=q['end']
            if not affected(a,b):continue
            cjk=bool(HAN.search(q['text']))
            size=sum(1 for ch in q['text'] if not ch.isspace()) if cjk else len(q['text'])
            cps=round(30*size/(b-a),2)
            why=[]
            if b-a<minimum:why.append('short')
            if cps>(12 if cjk else 28):why.append('dense')
            if why:words.append(dict(**event(a,b),lane=lang,index=i,reason=why,characters_per_second=cps,text=q['text']))
    return dict(rev=revision['rev'],window=w,frames=n,fps=30,short_frames=short,minimum_caption=minimum,
         counts={'shots':len(seq),'source_discontinuities':sum(e!='continuous' and w[0]<=seq[i][1]<w[1] for i,e in enumerate(edges)),
                 'short_at_edge':len(border),'short_in_source':len(internal),'caption_flags':len(words)},
         short_at_edge=border,short_in_source=internal,caption_flags=words,
         scope='Review locators only. Inspect continuity and readability by eye. Original flashes can be intentional. No edits applied.')
