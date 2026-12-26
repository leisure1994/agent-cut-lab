"""Operation through MCP plus a stable hash guard across full proofs, previews and proposed edits."""
import json,shutil,tempfile,pathlib,subprocess,sys,wave,struct,math,hashlib
from engine import initialize,work
from cutlab import read
import engine,media_integrity
P=pathlib.Path(__file__).resolve().parent
def mcp(k,**payload):
    lines=[dict(jsonrpc='2.0',id=1,method='initialize',params={}),
           dict(jsonrpc='2.0',id=2,method='tools/call',params=dict(name=k,arguments=payload))]
    r=subprocess.run([sys.executable,'-B',str(P/'engine.py'),str(R),'mcp'],input='\n'.join(map(json.dumps,lines)),
        capture_output=True,text=True,check=True,timeout=90)
    result=json.loads(r.stdout.splitlines()[-1])['result']
    assert not result.get('isError'),result
    return json.loads(result['content'][0]['text'])
def call(action,**args):return work(R,action,args)
def reject(action,msg,**args):
    try:call(action,**args)
    except (ValueError,OSError) as e:
        assert msg in str(e),(msg,str(e))
        if 'name' in args:
            tag=args['name']
            assert not (R/'receipts'/(tag+'.json')).exists() and not list((R/'outputs').glob(tag+'*'))
        assert not (R/'.write.lock').exists()
        return
    raise AssertionError(args)
with tempfile.TemporaryDirectory() as tmp:
    R=pathlib.Path(tmp).resolve()
    for f in ['red.mp4','blue.mp4']:shutil.copyfile(P/'qa-av'/f,R/f)
    with wave.open(str(R/'tone.wav'),'wb') as out:
        out.setparams((2,2,48000,0,'NONE',''))
        out.writeframes(b''.join(struct.pack('<hh',k,k) for k in (int(6000*math.sin(i/17.)) for i in range(192000))))
    t=read(P/'qa-av'/'timeline.json');initialize(R,t,'film')
    layers=[dict(id='insert',asset='blue.mp4',at=25,length=24,lane=2,source=5,frame_map=[5+k//2 for k in range(24)])]
    plan=dict(fps=30,unit='frames',length=120,cues=[dict(stem='dialogue',media='tone.wav',source=0,at=0,length=120)])
    call('edit',base=0,audio_plan=plan,layers=layers)
    fresh=call('verify',base=1)
    assert not fresh['match'] and fresh['checked']==3 and len(fresh['unverified'])==3
    reject('verify','stale',base=True)
    reject('verify','invalid media',window=[1,False])
    reject('verify','invalid media',window=None)
    reject('verify','invalid verification',verify_from='../escape')
    reject('verify','invalid verification',verify_from=None)
    reject('verify','unknown verify',filename='any')
    old=call('preview',name='proof')
    assert 'media_verification' not in old and len(old['input_sha256'])==3
    audit=mcp('verify',verify_from='proof',base=1,detail=True)
    assert audit['match'] and audit['observed_sha256']==old['input_sha256']
    verified=mcp('preview',verify_from='proof',name='verified',window=[20,40])
    assert verified['media_verification']=={k:v for k,v in dict(audit,window=[20,40]).items() if k!='base_sha256'}
    assert 'input_sha256' not in verified
    reject('verify','complete revision-bound',verify_from='verified')
    receipt=R/'receipts'/'proof.json';oldreceipt=receipt.read_bytes()
    pin=R/'source-integrity.json'
    cfg=dict(schema='cutlab-source-integrity-1',proof='proof',receipt_sha256=hashlib.sha256(oldreceipt).hexdigest())
    pin.write_text(json.dumps(cfg),'utf8')
    reject('verify','conflicts',verify_from='other')
    assert call('verify',window=[0,25])['checked']==2
    v=call('verify',window=[49,52])
    assert v['checked']==2 and v['match'] and v['index_sha256']==media_integrity.hash_file(pin)
    def flip(p,i=308):
        original=p.read_bytes()
        new=original[:i]+bytes((original[i]^128,))+original[i+1:]
        assert len(original)==len(new)
        p.write_bytes(new)
        return original
    f=R/'tone.wav';b=flip(f)
    args=dict(name='candidate',base=1,changes=[dict(target='sound',index=0,set=dict(gain_db=-5))],window=[10,49])
    report=mcp('verify',window=[10,49])
    assert report['different']==['tone.wav'] and not report['match']
    reject('preview','tone.wav differs',name='audio_corrupt')
    reject('audition','tone.wav differs',**args)
    f.write_bytes(b)
    f=R/'blue.mp4';b=flip(f,len(f.read_bytes())//2)
    assert call('verify',window=[0,25])['match'] and not call('verify',window=[24,26])['match']
    reject('preview','blue.mp4 differs',name='picture_corrupt',window=[25,44])
    f.write_bytes(b)
    f=R/'red.mp4';b=flip(f,len(f.read_bytes())//2)
    assert call('verify',window=[0,25])['different']==['red.mp4']
    reject('preview','red.mp4 differs',name='bad_source',window=[20,38])
    f.write_bytes(b)
    receipt.write_bytes(oldreceipt+b' ')
    reject('verify','receipt changed')
    receipt.write_bytes(oldreceipt)
    # Alter one sample only after QA. Publication must still fail.
    qa=engine.qc_video
    wavefile=R/'tone.wav';orig=wavefile.read_bytes()
    def late(*x):
        ret=qa(*x);flip(wavefile);return ret
    try:
        engine.qc_video=late
        reject('audition','tone.wav differs',**args)
    finally:
        wavefile.write_bytes(orig);engine.qc_video=qa
    assert mcp('audition',**args)['media_verification']['match']
    verified=mcp('preview',name='another')
    assert verified['input_sha256']==old['input_sha256'] and verified['media_verification']['checked']==3
    assert 'observed_sha256' not in verified['media_verification']
    assert call('status')['rev']==1 and not (R/'tone.json').exists()
    call('adjust',base=1,changes=args['changes'])
    assert call('verify',base=2)['match']
    cfg['proof']='../../any';pin.write_text(json.dumps(cfg),'utf8')
    reject('verify','invalid verification')
    print("PASS: same-size bit changes before and after render, WAV/MP4, scopes, receipt, stale base, verified MCP audition and full proof")
