"""Real codec, CLI and stdio coverage of waveform checks. Run in isolated temporary projects."""
from pathlib import Path
import hashlib,json,os,sys,tempfile,shutil,subprocess
import numpy as np,soundfile as sf
from engine import initialize,head,work,digest,saved
from cutlab import read,ffmpeg
from sync_check import match,movie_check,anchors,Delivery
HERE=Path(__file__).resolve().parent
def reject(fn,*args,**kw):
    try:fn(*args,**kw)
    except (ValueError,FileNotFoundError,TypeError):return
    raise AssertionError('invalid sync proof accepted')
def ask(root,args,ok=True):
    messages=[dict(jsonrpc='2.0',id=i,method=m,params=p)for i,(m,p)in enumerate([
        ('initialize',{}),('tools/list',{}),('tools/call',dict(name='sync_check',arguments=args)),
        ('tools/call',dict(name='status',arguments={}))],1)]
    z=subprocess.run([sys.executable,'-B',str(HERE/'engine.py'),str(root),'mcp'],
        input='\n'.join(map(json.dumps,messages))+'\n',capture_output=True,text=True,encoding='utf8',check=True,timeout=120)
    x,y,r,s=[json.loads(q)['result']for q in z.stdout.splitlines()]
    assert x['serverInfo']['version']=='0.18.2' and len(y['tools'])==18
    a=next(q for q in y['tools']if q['name']=='sync_check')
    assert a['inputSchema']['required']==['proof'] and a['inputSchema']['properties']['anchors']['maxItems']==128
    assert json.loads(s['content'][0]['text'])['rev']==1
    if ok:
        assert not r.get('isError'),r
        return json.loads(r['content'][0]['text'])
    assert r.get('isError')is True
def wav(path,x):sf.write(str(path),x,48000,subtype='FLOAT')
def signal2(n,seed=174):
    rng=np.random.default_rng(seed)
    z=rng.normal(size=(n+4,2))
    return (sum(z[k:k+n] for k in range(5))*.04).astype('float32')
def changed(p,fn):
    prior=p.read_bytes()
    try:
        p.write_bytes(fn(prior))
        reject(work,root,'sync_check',request)
    finally:p.write_bytes(prior)
a=signal2(64000);b=a[24000:36000]
for delta in (-8701,-49,-48,0,3,100,8924):
    m=match(b,a,24000-delta,speech=True)
    assert m['samples']==delta and m['state']==('shift' if abs(delta)>48 else 'match'),m
for delta in (-1000,-2,-1,0,1,2,1200):
    m=match(b,a,24000-delta)
    assert m['samples']==delta and m['state']==('shift' if abs(delta)>1 else 'match')
assert match(a[:1100],a,0,speech=True)['state']=='too_short'
assert match(a[:15000]*0,a,0)['state']=='silent'
assert match(a[:12000],a,0)['samples']==0
assert match(a[-12000:],a,52000)['samples']==0
s=np.sin(np.arange(60000)*np.pi/50.0)*.2
tone=np.stack((s,s*.8),axis=1)
assert match(tone[5000:26000],tone,5000)['state']=='ambiguous'
assert match(tone,tone,0)['state']=='ambiguous'
assert match(a,a,0)['state']=='match'
assert match(a[:4200],a[:4200],0)['state']=='too_short'
assert match(b,a[::-1],24000)['state']=='weak'
assert match(b,-a,24000)['state']!='match'
opposed=np.stack([a[:,0],-a[:,0]],axis=1)
assert match(opposed[24000:36000],opposed,24000)['state']=='match'
assert match(a[10000:20000],a,22000)['state']=='boundary'
reject(match,b,np.full_like(a,np.nan),24000)
with tempfile.TemporaryDirectory(prefix='local-clock-')as td:
    root=Path(td).resolve()
    tl=read(HERE/'qa-av/timeline.json')
    shutil.copyfile(HERE/'qa-av/red.mp4',root/'red.mp4')
    x=signal2(147*1600);wav(root/'ref.wav',x)
    y=x[4000:].copy();wav(root/'spoken.wav',y)
    # Carry one sample-accurate, offset take across the programme and another known late reference.
    plan=dict(unit='frames',fps=30,length=120,cues=[
        dict(stem='dialogue',media='spoken.wav',at=0,source=2,source_subframe=77,length=90,fade_in=2),
        dict(stem='effects',media='spoken.wav',at=90,source=98,source_subframe=34,length=30),
        dict(stem='remainder',media='ref.wav',at=6,source=0,length=31,gain_db=-18)])
    initialize(root,tl,'trailer')
    assert work(root,'edit',dict(base=0,audio_plan=plan))['rev']==1
    v=work(root,'preview',dict(name='Verified'))
    assert v['mix']['renderer']=='block-pcm'
    r=saved(root,1);sha=digest(r)
    rule=dict(index=0,reference='ref.wav',sample=7277);wrong=dict(index=1,reference='ref.wav',sample=4000+98*1600+34-7265)
    request=dict(base=1,base_sha256=sha,proof='Verified',anchors=[rule,wrong])
    path=root/'request.json';path.write_text(json.dumps(request),'utf8')
    p=subprocess.run([sys.executable,'-B',str(HERE/'engine.py'),str(root),'sync_check',str(path)],
            capture_output=True,text=True,timeout=120)
    assert p.returncode==0,p.stderr
    real=json.loads(p.stdout);assert real==ask(root,request)
    d=real['delivery'];assert d['assessment']=='matched' and d['blocks']==8 and d['exact']==8,d
    assert real['pcm_recomputed'] and real['bus_hashes_present']and not real['committed']
    ends=d['endpoints']
    assert ends['container_us']==4000000 and ends['audio_end_exact']==ends['video_end_exact']=='4'
    assert ends['audio_minus_video_samples']==0 and ends['decoded_minus_audio_end_samples']==d['decoder_tail_padding']
    assert 'strictly_under'not in ends
    assert not ask(root,dict(request,under_seconds=4))['delivery']['endpoints']['strictly_under']
    good=ask(root,dict(request,under_seconds=5))['delivery']['endpoints']
    assert good['strictly_under']and good['decoded_with_padding_under']and set(good['margins_seconds'].values())=={1.}
    for limit in [0,-1,86401,4.0,None,'5',True]:reject(work,root,'sync_check',dict(request,under_seconds=limit))
    from sync_check import end_report
    from fractions import Fraction as F
    h=F(1200);a=h-F(1,48000)
    # AAC alignment padding by itself does not lengthen the film.
    z=end_report(1199999979,a,a,a,a,1200*48000+64,80000,1200)
    assert z['strictly_under']and not z['decoded_with_padding_under']
    assert not end_report(1200000000,a,h,a,h,1200*48000,80000,1200)['strictly_under']
    reject(end_report,1200000000,h,h,h,h-F(1,48000),1200*48000,50000,1200)
    reject(end_report,1200000010,h,h,h,h,1200*48000,50000,1200)
    assert real['anchors']['states']==dict(match=1,shift=1)
    assert [u['samples']for u in real['anchors']['events']]==[0,7265]
    ask(root,dict(request,proof='../../outside'),False)
    ask(root,dict(request,anchors=[dict(rule,index=False)]),False)
    for bad in [{},dict(request,base=False),dict(request,base=2),dict(request,base_sha256='a'*64),
                dict(request,anchors=[] ,save=True),dict(request,anchors='text'),dict(request,proof='../bad'),
                dict(request,anchors=[rule]*129),dict(request,anchors=[rule,rule])]:
        reject(work,root,'sync_check',bad)
    for bad in [dict(reference='missing.wav'),dict(reference='spoken.wav'),dict(reference='../ref.wav'),
                dict(index=2),dict(index=-1),dict(index=500),dict(sample=1e4),dict(sample=True),
                dict(sample=-1),dict(sample=len(x)),dict(unused=0)]:
        reject(work,root,'sync_check',dict(request,anchors=[dict(rule,**bad)]))
    clip=root/v['output'];pcm=root/v['stems']/'mix-preview.wav'
    for path in (clip,pcm,root/'spoken.wav'):
        changed(path,lambda q:q[:-1]+bytes([q[-1]^12]))
    receipt=root/'receipts/Verified.json'
    def changed_receipt(**mods):
        changed(receipt,lambda q:json.dumps(dict(json.loads(q),**mods)).encode())
    for patch in [dict(output='../test.mp4'),dict(stems='../private'),dict(rev=2),dict(mode='audition'),
                  dict(size='wrong'),dict(sha256='0'*64),dict(window=[0,50]),
                  dict(stems_sha256={}),dict(audio_plan_sha256='0'*64)]:
        changed_receipt(**patch)
    # Compare synthetic late and early AAC with an untouched picture and the correct bus.
    m,sr=sf.read(pcm,dtype='float32',always_2d=True);assert len(m)==120*1600
    for delta in (5248,-3301):
        sig=np.zeros_like(m)
        if delta>0:sig[delta:]=m[:-delta]
        else:sig[:delta]=m[-delta:]
        alt=root/(str(delta)+'.wav');wav(alt,sig);out=alt.with_suffix('.mp4')
        subprocess.run([ffmpeg(),'-v','error','-nostdin','-n','-i',str(clip),'-i',str(alt),
            '-map','0:v','-map','1:a','-c:v','copy','-c:a','aac','-b:a','256k',str(out)],check=True,timeout=120)
        diag=movie_check(out,pcm,120,'preview')
        assert diag['assessment']=='review'and diag['states'].get('shift',0)>=6 and diag['top_offsets'][0][0]==delta,diag
    silent=root/'mute.wav';wav(silent,np.zeros_like(m))
    assert movie_check(clip,silent,120,'preview')['states']['unexpected_audio']==8
    with sf.SoundFile(silent)as z:
        o=Delivery(z,120)
        for k in range(0,len(m),1024):o.feed(np.zeros((1024,2),'float32'))
        assert o.result()['assessment']=='insufficient_signal'
        reject(o.feed,np.zeros((1024,2),'float32'))

    # Twelve-second context can distinguish a loop that remains ambiguous across five seconds.
    def make_context_fixture(label,seconds,loop):
        n=seconds*48000
        wave=signal2(n)
        for lo,hi in loop:
            phase=np.arange((hi-lo)*48000)*2*np.pi/100
            sinusoid=np.stack((np.sin(phase)*.1,np.cos(phase)*.1),axis=1)
            wave[lo*48000:hi*48000]=sinusoid
        alt=root/(label+'.wav');wav(alt,wave);out=alt.with_suffix('.mp4')
        subprocess.run([ffmpeg(),'-v','error','-nostdin','-n','-i',str(alt),'-c:a','aac','-b:a','256k',str(out)],
                       check=True,timeout=120)
        return out,alt,n
    from sync_check import context_checks
    def ambiguous(x):
        return dict(state='ambiguous',span_48k=[x*48000,x*48000+24000],samples=0)
    raw_items=[ambiguous(0),ambiguous(8),ambiguous(15)]
    basic=dict(states=dict(match=29,ambiguous=3),review_examples=raw_items,assessment='review',reliable=29)
    out,alt,n=make_context_fixture('Repeated',16,[(0,1),(5,12),(15,16)])
    # Read left edge, middle and final frame in arbitrary order.
    raw_items.reverse()
    C=context_checks(out,alt,n,basic)
    assert C['assessment']=='consistent_in_context'and C['confirmed_in_context']==3 and C['unresolved']==0,C
    assert [len(x['passes']) for x in C['items']]==[1,2,1] and C['items'][1]['passes'][0]['state']=='ambiguous'
    assert all(x['passes'][-1]['samples']==0 for x in C['items'])
    assert basic['assessment']=='review'and raw_items[1]==ambiguous(8)
    for bad in ('shift','weak','boundary','unexpected_audio'):
        assert context_checks(out,alt,n,dict(basic,states=dict(basic['states'],**{bad:1})))['assessment']=='review'
    assert context_checks(out,alt,n,dict(basic,review_examples=raw_items[:1]))['unresolved']==2
    assert context_checks(out,alt,n,dict(basic,review_examples=[dict(ambiguous(8),samples=321)]))['unresolved']==3
    out,alt,n=make_context_fixture('OnlyATone',4,[(0,4)])
    C=context_checks(out,alt,n,dict(states=dict(ambiguous=1),review_examples=[ambiguous(2)],assessment='insufficient_signal',reliable=0))
    assert C['assessment']=='insufficient_signal' and C['unresolved']==1 and C['confirmed_in_context']==0 and len(C['items'][0]['passes'])==1,C
    assert real['delivery_context']['assessment']=='matched'and not real['delivery_context']['items']
    print('PASSED context checks on repeated, limited, and insufficient signals on real AAC')

    assert digest(r)==sha and head(root)['rev']==1 and digest(clip)==v['sha256']
    print('PASSED sync_check real CLI/stdio, AAC early and late, original cues, stereo, silence, ambiguity, stale and corrupt files')
