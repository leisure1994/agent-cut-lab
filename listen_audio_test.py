"""Real 48k waveform, polarity, nonzero subframe, cut, duck overlap, before/after and MCP checks."""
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
    song=dict(stem='music',at=0,source=2,source_subframe=1554,length=120,gain_db=-2.25,media='take.wav',
              fade_in=8,fade_out=6,fade_shape='equal_power',gain_points=[[0,-6],[29,-3],[68,2],[106,-6]])
    voice=dict(stem='dialogue',at=24,source=1,length=52,gain_db=-1.5,media='take.wav',fade_in=2,fade_out=1)
    eq=dict(voice,stem='remainder',polarity=-1)
    fx=dict(stem='effects',at=91,source=5,length=13,media='take.wav',gain_db=-34)
    plan=dict(length=120,fps=30,unit='frames',cues=[song,voice,eq,fx],duck=dict(ranges=[[29,58],[57,72]],gain_db=-5,attack=9,release=8))
    assert work(root,'edit',dict(base=0,audio_plan=plan))['rev']==1
    ref=head(root);m=hashlib.sha256(saved(root,1).read_bytes()).hexdigest()
    req=dict(base=1,base_sha256=m,name='Dry',window=[11,81])
    n,events,_,duck=compile_plan(root,plan)
    oracle=root/'oracle';oracle.mkdir()
    write_stems(events,duck,0,n,oracle)
    v=work(root,'listen',req);assert not v['committed'] and v['base']==1 and v['mode']=='listen'
    assert json.loads((root/'outputs/listen-Dry/listen.json').read_text('utf8'))==v
    assert v['samples']==112000 and len(v['files'])==1
    x=get(root/v['files']['current']['path']);y=sf.read(oracle/'mix-preview.wav',dtype='float32')[0]
    assert np.array_equal(x,y[11*1600:81*1600])
    bad(lambda:work(root,'listen',req))
    for k,buses,silent in [('iso',['music'],False),('cancel',['remainder','dialogue'],True),('silent',['effects'],True)]:
        r=work(root,'listen',dict(req,name=k,buses=buses))
        q=get(root/r['files']['current']['path'])
        if silent:assert not np.any(q)
        else:assert np.array_equal(q,x)
    changes=[dict(target='sound',index=0,set=dict(gain_points=[[0,-6],[29,-3],[68,-2],[106,-6]]))]
    prop=dict(req,name='Proposed',compare=True,changes=changes)
    r=work(root,'listen',prop);b=get(root/r['files']['before']['path']);a=get(root/r['files']['after']['path'])
    assert np.array_equal(b,x) and np.array_equal(b[:18*1600],a[:18*1600]) and not np.array_equal(b,a)
    idx=np.flatnonzero((a!=b).any(1))
    assert r['difference']['absolute_span_48k']==[int(idx[0])+11*1600,int(idx[-1])+11*1600+1]
    assert r['difference']['changed_samples']==len(idx) and not r['committed']
    assert not (root/'receipts/Proposed.json').exists()
    for other in [dict(base=False),dict(base=2),dict(base_sha256='x'),dict(window=[0,121]),dict(window=[10,10]),
                  dict(window=[True,5]),dict(buses=['music','music']),dict(buses=[]),dict(buses=['xyz']),
                  dict(compare=1),dict(compare=True),dict(name='../unsafe'),dict(name='A/../B'),
                  dict(changes=[]),dict(changes=changes,buses=['effects']),dict(note=1),dict(size='hd'),
                  dict(changes=[dict(target='picture',index=0,set=dict(start=30))]),
                  dict(changes=[dict(target='sound',index=3,set=dict(gain_db=-2))])]:
        check=dict(req,name='bad');check.update(other)
        bad(lambda:work(root,'listen',check))
        assert not (root/'outputs/listen-bad').exists()
    for args in (dict(indices=[]),dict(indices=[0,0]),dict(indices=[True]),dict(indices=[3]),
                 dict(indices=[1],buses=['dialogue']),dict(indices=[4]),dict(indices=[-1]),
                 dict(indices=[1],changes=[dict(target='sound',index=0,set=dict(gain_db=-17))])):
        bad(lambda:work(root,'listen',dict(req,name='bad',**args)))
        assert not (root/'outputs/listen-bad').exists()
    solo={}
    for sel in [[0],[1],[2],[1,2]]:
        row=work(root,'listen',dict(req,name='Solo'+''.join(map(str,sel)),indices=sel))
        wave=get(root/row['files']['current']['path'])
        assert row['indices']==sel and row['inverted']==([2] if 2 in sel else [])
        solo[tuple(sel)]=wave
    assert np.array_equal(solo[0,],x) and np.array_equal(solo[1,],-solo[2,])
    assert not solo[1,2].any() and solo[1,].any()
    edit=work(root,'listen',dict(req,indices=[1],compare=True,name='SoloEdit',
                   changes=[dict(target='sound',index=1,set=dict(gain_db=-7.5))]))
    assert np.array_equal(get(root/edit['files']['before']['path']),solo[1,])
    assert np.max(abs(get(root/edit['files']['after']['path'])-solo[1,]*10**(-6/20)))<5e-8
    # A valid pass with a deliberate zero difference must not silently shift audio outside its selection.
    change=[dict(target='sound',index=0,set=dict(fade_out=4))]
    r=work(root,'listen',dict(req,name='Equal',changes=change,compare=True))
    assert r['difference']==dict(changed_samples=0,absolute_span_48k=None,peak_abs=0.)
    hashes={fn:digest(root/fn)for fn in ['take.wav','red.mp4','blue.mp4']}
    proof=dict(mode='preview',audio_plan_source='revision',output='outputs/Full.mp4',rev=1,window=[0,120],revision_sha256=m,input_sha256=hashes)
    (root/'receipts/Full.json').write_text(json.dumps(proof),encoding='utf8')
    r=work(root,'listen',dict(req,name='Bound',verify_from='Full'))
    assert r['source_check']=='sha256' and r['source_count']==1
    sf.write(root/'take.wav',z[::-1],48000,subtype='FLOAT')
    bad(lambda:work(root,'listen',dict(req,name='Mismatch',verify_from='Full')))
    assert not (root/'outputs/listen-Mismatch').exists()
    sf.write(root/'take.wav',z,48000,subtype='FLOAT')
    # The real CLI and stdio tool must publish only under their own names, leaving R1 unchanged.
    case=dict(prop,name='Local')
    q=root/'action.json';q.write_text(json.dumps(case),encoding='utf8')
    res=subprocess.run([sys.executable,'-B',str(P/'engine.py'),str(root),'listen',str(q)],text=True,capture_output=True)
    assert res.returncode==0,res.stderr
    check=json.loads(res.stdout)
    assert check['files']['after']['pcm_sha256']==hashlib.sha256(a.tobytes()).hexdigest()
    calls=[('initialize',{}),('tools/list',{}),('tools/call',dict(name='listen',arguments=dict(prop,name='Live'))),
           ('tools/call',dict(name='listen',arguments=dict(req,name='Invalid',compare=True))),('tools/call',dict(name='status',arguments={}))]
    raw=''.join(json.dumps(dict(id=i+1,jsonrpc='2.0',method=m,params=args))+'\n'for i,(m,args)in enumerate(calls))
    res=subprocess.run([sys.executable,'-B',str(P/'engine.py'),str(root),'mcp'],input=raw,text=True,capture_output=True,timeout=120)
    assert res.returncode==0,res.stderr
    data=[json.loads(z)['result'] for z in res.stdout.splitlines()]
    entry=next(x for x in data[1]['tools'] if x['name']=='listen')
    assert entry['inputSchema']['properties']['changes']['items']['properties']['target']['enum']==['sound']
    assert data[3]['isError'] and json.loads(data[4]['content'][0]['text'])['rev']==1
    assert json.loads(data[2]['content'][0]['text'])['files']['after']['pcm_sha256']==check['files']['after']['pcm_sha256']
    assert digest(saved(root,1))==req['base_sha256'] and head(root)==ref and not (root/'tone.json').exists()
    assert not list((root/'outputs').glob('.ear-*'))
    print('listen passed',len(idx),'changed, all PCM, dry window, four buses, cancellation, stale data, invalid requests, CLI and MCP')
