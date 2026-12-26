"""Regression for exact source recovery, partial fades, already lifted voices and failure cases."""
from pathlib import Path
import os,tempfile,copy,shutil,subprocess,sys,json,hashlib
import numpy as np,soundfile as sf
from recover_parts import reroute,branch,read,write_new,hash_file,validate
from engine import head,work,initialize
from streammix import curve
P=Path(__file__).resolve().parent

def fail(fn):
    try:fn()
    except (ValueError,OSError):return
    raise AssertionError('invalid split accepted')

def wav(path,x):sf.write(path,x,48000,subtype='FLOAT')
def load(path):return sf.read(path,dtype='float32')[0]
def ev(k,t,a,n,src=0,**other):return dict(stem=t,media=k+'.wav',at=a,length=n,source=src,**other)
with tempfile.TemporaryDirectory() as td:
    root=Path(td).resolve();d=root/'long';t=root/'short';z=root/'split'
    for p in (d,t):
        p.mkdir();shutil.copy2(P/'qa-av/red.mp4',p/'red.mp4')
    idx=np.arange(60*1600)
    dx=np.stack([.05*np.sin(idx*.018),.04*np.sin(idx*.08)],axis=1).astype('float32')
    fx=np.stack([.03*np.cos(idx*.009),.01*np.sin(idx*.04)],axis=1).astype('float32')
    score=np.stack([.09*np.cos(idx*.051),.08*np.sin(idx*.019)],axis=1).astype('float32')
    bed=np.full_like(dx,.005)
    for key,arr in [('voice',dx),('echo',fx),('old',score),('room',bed)]:wav(d/(key+'.wav'),arr)
    def make(p,n,cues,duck=False):
        init=dict(schema='cutlab-1',fps=30,revision=0,clips=[dict(id='r',asset='red.mp4',start=0,end=n,limit=120,locked=True)])
        initialize(p,init,'film')
        plan=dict(unit='frames',fps=30,length=n,cues=cues)
        if duck:plan['duck']=dict(ranges=[[4,8]],attack=3,release=5,gain_db=-8)
        r=work(p,'edit',dict(base=0,caption_tracks={'zh':[dict(start=2,end=8,text='停')],'en':[]},layers=[],
                    audio_plan=plan))
        assert r['rev']==1
        q=work(p,'preview',dict(name='proof'))
        return dict(proof='proof',base_sha256=q['revision_sha256'],receipt_sha256=hash_file(p/'receipts/proof.json'))
    s1=make(d,48,[ev('room','remainder',0,48),ev('old','music',0,48,gain_db=-2),
                  ev('voice','dialogue',3,31,source_subframe=774,fade_in=10,fade_out=4,gain_points=[[0,-7],[21,0],[31,-1]]),
                  ev('echo','effects',11,8,src=5,source_subframe=39)])
    raw=load(d/'outputs/proof-stems/mix-preview.wav').copy()
    raw[11*1600:19*1600]-=fx[5*1600+39:13*1600+39]
    wav(t/'r.wav',raw);wav(t/'music.wav',-score)
    shutil.copyfile(d/'echo.wav',t/'echo.wav')
    s2=make(t,26,[ev('r','remainder',0,26,src=7,gain_db=-4,fade_in=5,fade_out=6,fade_shape='equal_power',gain_points=[[1,-2],[23,2]]),
                  ev('echo','effects',4,8,src=5,source_subframe=39,gain_db=1,gain_points=[[0,-1.4545454545454546],[8,0.]]),
                  ev('music','music',0,26,src=2,gain_db=-7)],True)
    # Exact knots of the inherited parent ramp at local 4 and 12.
    req=dict(donor=s1,target=s2,beds=[dict(index=0,reference=[7,33],take=[2],existing=[[1,3]])])
    from reconform import lift
    inherited=lift(head(d)['audio_plan']['cues'][3],head(t)['audio_plan']['cues'][0],lambda p:p)
    fixed=dict(inherited,gain_db=1)
    before=head(t)
    if before['audio_plan']['cues'][1]!=fixed:
        new=copy.deepcopy(before['audio_plan']);new['cues'][1]=fixed
        assert work(t,'edit',dict(base=1,audio_plan=new))['rev']==2
        h=work(t,'preview',dict(name='current'))
        s2.update(proof='current',base_sha256=h['revision_sha256'],receipt_sha256=hash_file(t/'receipts/current.json'))
    before=head(t);w=t/'outputs'/(s2['proof']+'-stems')
    first=req['beds'][0]
    for wrong in [{'take':[1]},{'take':[2,2]},{'take':[True]},{'take':[2,3]},{'reference':[8,34]},
                  {'existing':[]},{'existing':[[1,2]]},{'index':1},{'reference':[8,33]},{'take':[-1]},{'take':[]}]:
        fail(lambda:branch(d,t,dict(req,beds=[dict(first,**wrong)]),z,linked=True))
        assert not z.exists() and head(t)==before
    fail(lambda:branch(d,t,dict(req,target=dict(s2,receipt_sha256='a'*64)),z))
    fail(lambda:branch(d,t,req,t/'unsafe'))
    fail(lambda:validate(dict(req,beds=[first,first])))
    fail(lambda:validate(dict(req,unrecognized=True)))
    for bad in [None,{},[[]],[[1,True]],[[1,1]],[[0],[2,0]],[[-1]]]:
        fail(lambda:validate(dict(req,composites=bad)))
    sample=dict(cues=[ev('r','dialogue',0,20),ev('correction','dialogue',3,17,polarity=-1),
        ev('music','music',0,26),ev('noise','effects',2,10,polarity=-1),ev('short','dialogue',9,1)])
    for bad in [[[9]],[[2]],[[1]],[[0,3]],[[4,1]],[[0,4]]]:
        fail(lambda:reroute(copy.deepcopy(sample),bad))
    plan=copy.deepcopy(sample)
    assert reroute(plan,[[0,1]])==[dict(previous='dialogue',indices=[0,1],stem='remainder')]
    for i,c in enumerate(plan['cues']):
        assert c==dict(sample['cues'][i],stem='remainder') if i in (0,1) else c==sample['cues'][i]
    write_new(root/'split.json',req)
    proc=subprocess.run([sys.executable,'-B',str(P/'recover_parts.py'),str(d),str(t),str(root/'split.json'),str(z),'--linked'],
        capture_output=True,text=True,timeout=90)
    assert proc.returncode==0,(proc.stdout,proc.stderr)
    receipt=json.loads(proc.stdout);u=head(z)
    bed0=read(z/'parts.json')['beds'][0]
    assert (bed0['source_media'],bed0['source_start'],bed0['source_sha256'])==('r.wav',7,hash_file(t/'r.wav'))
    assert receipt['added']==1 and receipt['beds']==1 and receipt['events']==4
    assert receipt['null_test']['max_abs_error']<1e-7 and receipt['null_test']['music_sample_identical']
    assert u['audio_plan']['cues'][2]==before['audio_plan']['cues'][2] and u['caption_tracks']==before['caption_tracks']
    assert u['audio_plan']['cues'][3]['source_subframe']==774 and len(u['audio_plan']['cues'][3]['envelopes'])==2
    assert not (z/'r.wav').exists() and (z/'recovered-audio/source/voice.wav').samefile(d/'voice.wav')
    proof=work(z,'preview',dict(name='new'))
    for bus in ('mix-preview','music'):
        a=load(w/(bus+'.wav'));b=load(z/proof['stems']/(bus+'.wav'))
        assert np.max(abs(a-b))<1.e-7
        if bus=='music':assert np.array_equal(a,b)
    a=work(z,'listen',dict(base=1,name='one',window=[2,15],compare=True,
            changes=[dict(target='sound',index=3,set=dict(gain_db=-17))]))
    assert a['difference']['changed_samples']>16000 and head(t)==before and head(z)==u
    fail(lambda:branch(d,t,req,z))
    out=root/'copy'
    branch(d,t,req,out)
    assert not (out/'recovered-audio/source/voice.wav').samefile(d/'voice.wav')
    assert not (out/'red.mp4').samefile(t/'red.mp4')
    # Trailer: dialogue bus contains the old full mix and a negative cue.
    u=copy.deepcopy(before['audio_plan'])
    u['cues'][0]['stem']='dialogue'
    u['cues'].append(ev('music','dialogue',4,14,gain_db=-13,polarity=-1))
    r=work(t,'edit',dict(base=before['rev'],audio_plan=u))
    h=work(t,'preview',dict(name='trailer'))
    param=dict(req,target=dict(proof='trailer',base_sha256=h['revision_sha256'],receipt_sha256=hash_file(t/'receipts/trailer.json')),
               composites=[[0,3]])
    sub=root/'trailer-parts'
    split=branch(d,t,param,sub,linked=True)
    assert split['null_test']['max_abs_error']<1.e-7
    assert [c['stem'] for c in head(sub)['audio_plan']['cues']]==['remainder','effects','music','remainder','dialogue']
    (d/'voice.wav').rename(d/'original-voice.wav')
    wav(d/'voice.wav',-dx)
    fail(lambda:branch(d,t,param,root/'changed'))
    assert not (root/'changed').exists() and not list(root.glob('.unpack-*'))
    print('recovery, fades, timing, integrity, CLI and listening passed',receipt['null_test']['max_abs_error'])
