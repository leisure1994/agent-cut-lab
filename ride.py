"""Build an auditionable group of level moves on the programme clock.

Never alter source positions, phase correction, fades or other parts of a cue.
The caller must select events explicitly, including any linked corrections.
"""
from bisect import bisect_left
from cutlab import check,exact_int
from cutcore import spans
from mixdown import compiled_envelopes
from track_window import request

def interpolate(points,t):
    if not points:return 0.
    if t<=points[0][0]:return points[0][1]
    if t>=points[-1][0]:return points[-1][1]
    k=bisect_left(points,t,key=lambda row:row[0])
    a,x=points[k-1];b,y=points[k]
    return y if t==b else x+(y-x)*(t-a)/(b-a)

def knots(c,win,ramp,delta):
    a,b=win;up,down=ramp
    at,n=c['at'],c['length']
    check(a<at+n and b>at,'every selected event must overlap the ride')
    old=c.get('gain_points',[])
    # Hold the old outer endpoints, as in numpy.interp. A cue crossing the
    # edge of the move starts or ends at the actual level of that ramp.
    move=[[a,0],[a+up,delta],[b-down,delta],[b,0]]
    if move[1][0]==move[2][0]:del move[2]
    times={0,n}|{k for k,_ in old}|{k-at for k,_ in move if at<=k<=at+n}
    check(len(times)<=128,'ride would exceed the 128 point limit')
    news=[];changed=False
    for t in sorted(times):
        original=interpolate(old,t)
        amount=interpolate(move,at+t)
        value=original+amount if amount else original
        check(-96<=value<=18,'ride would exceed -96..18 dB automation limits')
        news.append([t,value])
        if abs(value-original)>1e-12:changed=True
    check(changed,'ride has no effect')
    compiled_envelopes(dict(c,gain_points=news),1600)
    return news

def propose(rev,args,identity):
    required={'base','window','ramp','indices','delta_db'}
    check(type(args) is dict and required<=args.keys()<=required|{'base_sha256','note'},
          'ride requires base, window, ramp, indices and delta_db')
    check(exact_int(args['base']) and args['base']==rev['rev'],'stale base')
    check(args.get('base_sha256',identity)==identity,'base fingerprint mismatch')
    plan=rev.get('audio_plan')or {}
    check(plan.get('unit')=='frames' and plan.get('fps')==30,'ride requires a 30 fps audio plan')
    cues=plan['cues']
    win=args['window'];ramp=args['ramp'];indices=args['indices']
    check(type(win) is list and len(win)==2 and all(exact_int(k) for k in win) and
          0<=win[0]<win[1]<=spans(rev['timeline'])[1],'invalid ride window')
    a,b=win
    check(type(ramp) is list and len(ramp)==2 and all(exact_int(k) and k>0 for k in ramp) and
          sum(ramp)<=b-a,'use positive attack and release frames that fit the ride')
    check(type(indices) is list and 1<=len(indices)<=128 and
          all(exact_int(i) and 0<=i<len(cues) for i in indices) and len(set(indices))==len(indices),
          'choose 1..128 different sound indices from tracks')
    delta=args['delta_db']
    gains=delta if type(delta)is list else [delta]*len(indices)
    check(len(gains)==len(indices) and all(type(v) in (float,int) and -48<=v<=12 and v!=0 for v in gains),
          'delta_db needs one non-zero finite value (-48..12) or one per selected cue')
    note=args.get('note','Local gain ride on saved programme clock')
    check(type(note) is str and len(note)<=400,'invalid note')
    changes=[];affected=[]
    for i,amount in zip(indices,gains):
        c=cues[i]
        points=knots(c,win,ramp,amount)
        changes.append(dict(target='sound',index=i,set=dict(gain_points=points)))
        affected.append(dict(index=i,stem=c['stem'],polarity=c.get('polarity',1),delta_db=amount,
                             visible=[max(c['at'],a),min(c['at']+c['length'],b)],
                             old_points=len(c.get('gain_points',[])),new_points=len(points)))
    intent=dict(base=rev['rev'],changes=changes,note=note)
    request(rev,intent)
    # Other negative cues in the window may be unrelated. Report them but
    # never guess that a specific take should be applied to them.
    inverted=[k for k,c in enumerate(cues) if c.get('polarity',1)==-1 and
              c['at']<b and c['at']+c['length']>a and k not in indices]
    return dict(mode='ride',base=rev['rev'],base_sha256=identity,window=win,ramp=ramp,
                committed=False,affected=affected,unselected_inverted=inverted,
                proposed_adjust=dict(intent,base_sha256=identity))
