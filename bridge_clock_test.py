"""A four-frame incoming bed can be entirely inside an outgoing bed's last four frames."""
from score import carried_jumps,inspect_score
from bed_origin import audit
from locate import lookup
from copy import deepcopy
from pathlib import Path
def bed(at,length,source,**kwargs):
    return dict(stem='remainder',at=at,length=length,source=source,media='reference.wav',**kwargs)
def song(at,end):return dict(stem='music',media='theme.wav',at=at,length=end-at,source=2)
def view(cs,cuts=(168,),a=0,b=220):
    return carried_jumps(cs,a,b,list(cuts))
def one(*args,**kwargs):
    r=view(*args,**kwargs)
    assert r['source_jump_count']==len(r['examples'])==1
    return r['examples'][0]
def none(*args,**kwargs):
    r=view(*args,**kwargs)
    assert not r['source_jump_count'] and not r['examples']
# 158/161 projected down to local frames. The second source file ends exactly at the stem split.
l=bed(0,166,30767,fade_out=4,fade_shape='equal_power')
r=bed(162,4,31117,fade_in=4,fade_shape='equal_power')
tail=dict(bed(166,48,31121),media='remainder.wav')
s=song(1,211)
bank=[l,tail,r,s]
orig=deepcopy(bank)
x=one(bank)
assert x['previous']==0 and x['index']==2 and x['source_jump_samples']==188*1600
assert x['transition']==[162,166] and x['overlap_frames']==4 and x['co_terminal_crossfade']
assert x['adjacent_picture_edits']==[{'at':168,'edit_minus_edge_frames':2}] and not x['picture_edits']
assert x['score_through_transition']==x['score_over_transition']==[3] and not x['score_indices_truncated']
assert one([dict(l,source_subframe=1212),dict(r,source_subframe=129)])['source_jump_samples']==188*1600-1083
assert one([l,dict(r,source=30000)])['source_jump_samples']==(30000-30767-162)*1600
assert one([l,r],cuts=[159,160,169,170])['adjacent_picture_edits']==[dict(at=159,edit_minus_edge_frames=-3),dict(at=160,edit_minus_edge_frames=-2),dict(at=169,edit_minus_edge_frames=3)]
for ff in [162,163,166]:
    row=one(bank,cuts=[160,ff,169])
    assert row['picture_edits']==[ff]and not row['adjacent_picture_edits']
none(bank,b=162)
none(bank,a=167)
one(bank,a=163,b=164,cuts=[])
none([l,dict(r,fade_in=3)])
none([dict(l,fade_out=0),r])
none([l,dict(r,polarity=-1)])
none([l,dict(r,source=l['source']+r['at'])])
none([l,dict(r,length=3,fade_in=3)])
none([l,dict(r,at=0)])
none([l,dict(r,media='other.wav')])
none([l,dict(r,at=167)])
# Co-terminal fades plus a source-continuous tail of the same file must count only once.
assert one([l,r,dict(tail,media=r['media'])])['co_terminal_crossfade']
# A normal overlap, a hard boundary and a cue that just touches the seam.
x=one([l,dict(r,length=15),song(162,166),song(0,162),song(166,211)])
assert not x['co_terminal_crossfade'] and x['score_over_transition']==[2]and x['score_through_transition']==[]
y=one([l,dict(r,at=166,length=14),song(1,166),song(166,215),song(3,210)])
assert y['transition']==[166,166]and not y['co_terminal_crossfade']
assert y['score_over_transition']==[3,4]and y['score_through_transition']==[4]
z=one([l,r]+[s]*25)
assert z['score_indices_truncated']and len(z['score_through_transition'])==len(z['score_over_transition'])==24
# Verify the shared reporting path in locate and origin mapping, with a real programme cut two frames later.
def v(name,offset,end):
    return dict(id=name,asset='picture.mp4',start=offset,end=end,limit=600,locked=False)
raw=[dict(l,media='new-left.wav',source=0),tail,dict(r,media='new-right.wav',source=0),s]
rev=dict(rev=4,timeline=dict(schema='cutlab-1',revision=4,fps=30,clips=[v('a',0,168),v('b',200,252)]),audio_plan=dict(cues=raw))
origin=dict(cues=bank,matched={0:dict(parent=l['media'],media=raw[0]['media'],source_start=l['source']),2:dict(parent=r['media'],media=raw[2]['media'],source_start=r['source'])},summary={})
assert not inspect_score(rev,{})['carried_mix']['source_jump_count']
report=audit(origin,rev,[0,220])
a=report['examples'][0]
assert a['left_file']=='new-left.wav' and a['right_file']=='new-right.wav' and a['co_terminal_crossfade']
where=lookup(Path.cwd(),rev,dict(time=168,radius=4),origin=origin)['hits'][0]['context']
assert where['origin_mix']['examples'][0]==a and where['window_mix_jump_count']==0
assert bank==orig
print('PASS co-terminal crossfades, negative controls, nearby edits, independent score spans, locate and mapped source clocks')