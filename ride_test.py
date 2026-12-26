"""Relative level moves over existing automation, cues, sample offsets, fades and ducking."""
from pathlib import Path
import json,os,shutil,hashlib,subprocess,sys,tempfile
import numpy as np,soundfile as sf
from engine import initialize,work,head,saved,digest
from mixdown import compile_plan
from streammix import write_stems
P=Path(__file__).resolve().parent
def bad(f):
    try:f()
    except (ValueError,FileNotFoundError):return
    raise AssertionError('invalid audio-only pass accepted')
def get(filename):
    x,sr=sf.read(filename,dtype='float32')
    assert sr==48000 and x.shape==(70*1600,2)
    return x
with tempfile.TemporaryDirectory() as folder:
    root=Path(folder).resolve()
    for k in ['red.mp4','blue.mp4']:shutil.copyfile(P/'qa-av'/k,root/k)
    n=np.arange(140*1600)
    z=np.stack((np.sin(n*.014)*.12,np.cos(n*.0201)*.24),axis=-1).astype('float32')
    sf.write(root/'take.wav',z,48000,subtype='FLOAT')
    clips=[dict(id='v'+str(i),asset='red.mp4' if i%2 else 'blue.mp4',start=3,end=33,limit=120,locked=False) for i in range(4)]
    initialize(root,dict(schema='cutlab-1',revision=0,fps=30,clips=clips),'film')
    bad(lambda:work(root,'listen',dict(base=0,window=[11,70],name='a')))
    bad(lambda:work(root,"ride",dict(base=0,indices=[0],window=[1,4],ramp=[1,1],delta_db=-1)))
    song=dict(stem='music',at=0,source=2,source_subframe=1554,length=120,gain_db=-2.25,media='take.wav',
              fade_in=8,fade_out=6,fade_shape='equal_power',gain_points=[[14,-6],[29,-3],[68,2],[106,-6]])
    voice=dict(stem='dialogue',at=24,source=1,length=52,gain_db=-1.5,media='take.wav',fade_in=2,fade_out=1)
    eq=dict(voice,stem='remainder',polarity=-1)
    fx=dict(stem='effects',at=91,source=5,length=13,media='take.wav',gain_db=-34)
    plan=dict(length=120,fps=30,unit='frames',cues=[song,voice,eq,fx],duck=dict(ranges=[[29,58],[57,72]],gain_db=-5,attack=9,release=8))
    assert work(root,'edit',dict(base=0,audio_plan=plan))['rev']==1
    ref=head(root);m=hashlib.sha256(saved(root,1).read_bytes()).hexdigest()
    from ride import propose
    from copy import deepcopy
    anchor=dict(base=1,base_sha256=m,indices=[0],window=[20,82],ramp=[15,10],delta_db=-3.4)
    for diff in [dict(base=True),dict(base=0),dict(base_sha256=None),dict(extra='yes'),dict(indices=[]),
                 dict(indices=[0,0]),dict(indices=[0,False]),dict(indices=[-1]),dict(indices=[0,4]),
                 dict(indices=[3]),dict(indices=[0,1],delta_db=[1]),dict(ramp=[0,10]),dict(ramp=[1,62]),
                 dict(ramp=[True,1]),dict(ramp=[1,2,3]),dict(ramp=None),dict(window=[3,3]),
                 dict(window=[True,13]),dict(window=[2,121]),dict(window=[1]),dict(window=[-1,25]),
                 dict(note=3),dict(note='n'*401),
                 *(dict(delta_db=x) for x in [None,'1',[],True,-49,13,0,1e-16,float('nan'),-float('inf')])]:
        bad(lambda:work(root,'ride',dict(anchor,**diff)))
    for data in [[[0,17.8],[120,18]],[[0,-96],[120,-94]]]:
        over=deepcopy(ref)
        over['audio_plan']['cues'][0]['gain_points']=data
        bad(lambda:propose(over,dict(anchor,delta_db=3 if data[0][1]>0 else -4),m))
    over=deepcopy(ref);over['timeline']['clips']*=2
    over['audio_plan']['cues'][0].update(length=240,gain_points=[[x,-3] for x in range(1,129)])
    bad(lambda:propose(over,anchor,m))
    single=work(root,'ride',anchor)
    assert not single['committed'] and single['unselected_inverted']==[2]
    intent=single['proposed_adjust']
    assert intent['base_sha256']==m
    change=intent['changes'][0]
    assert change['index']==0 and set(change['set'])=={'gain_points'}
    points=change['set']['gain_points']
    assert points[0]==[0,-6] and points[-1]==[120,-6]
    assert [k for k,v in points]==[0,14,20,29,35,68,72,82,106,120]
    req=dict(base=1,base_sha256=m,window=[0,120],name='Group',compare=True)
    both=work(root,'ride',dict(anchor,indices=[0,1,2],delta_db=[-3.4,4,4]))
    assert not both['unselected_inverted'] and head(root)==ref
    changes=both['proposed_adjust']['changes']
    assert changes[1]['set']==changes[2]['set']
    assert abs(changes[1]['set']['gain_points'][0][1]-4*4/15)<1e-10
    assert abs(changes[1]['set']['gain_points'][-1][1]-4*6/10)<1e-10
    result=work(root,'listen',dict(req,changes=changes))
    wav=lambda x:sf.read(root/x,dtype='float32')[0]
    x,y=[wav(result['files'][k]['path']) for k in ('before','after')]
    factor=np.interp(np.arange(len(x)),np.array([20,35,72,82])*1600,[0,-3.4,-3.4,0])
    assert np.max(abs(y-x*(10**(factor[:,None]/20.))))<2e-7
    idx=np.r_[0:20*1600,82*1600:120*1600]
    assert np.max(abs(x[idx]-y[idx]))<1e-7
    assert np.max(abs(y-x))>.004 and head(root)==ref
    shape=work(root,'ride',dict(anchor,ramp=[60,2]))
    assert [k for k,v in shape['proposed_adjust']['changes'][0]['set']['gain_points']].count(80)==1
    trial=work(root,'audition',dict(both['proposed_adjust'],window=[0,120],name='Trial'))
    assert trial['proposed_adjust']==both['proposed_adjust'] and head(root)==ref
    assert np.array_equal(y,wav(trial['stems']+'/mix-preview.wav'))
    assert all(trial['stems_sha256'][k]==digest(root/trial['stems']/(k+'.wav'))
               for k in ('mix-preview','music','effects','dialogue','remainder'))
    assert work(root,'adjust',both['proposed_adjust'])['rev']==2
    for c,v in zip(head(root)['audio_plan']['cues'],plan['cues']):
        assert {k:q for k,q in c.items() if k!='gain_points'}=={k:q for k,q in v.items() if k!='gain_points'}
    bad(lambda:work(root,'ride',anchor))
    bad(lambda:work(root,'adjust',intent))
    print('Relative gain moves, paired inverse, holds and partial ramps, bad requests, stale base, WAV and editor proof passed.')
