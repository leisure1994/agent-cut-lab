"""Packet-accurate picture lock during a soundtrack change. Real FFmpeg, project API and stdio."""
import sys,json,tempfile,shutil,hashlib,subprocess,copy
from pathlib import Path
import numpy as np
import soundfile as sf
from engine import work,initialize,read,head
from reuse_picture import packets,picture_key,pin
from media_integrity import hash_file
HERE=Path(__file__).resolve().parent
def deny(f,*args):
    try:f(*args)
    except (ValueError,OSError):return
    raise AssertionError('unsafe request accepted')
def mcp(root,task):
    r=[dict(id=1,jsonrpc="2.0",method="initialize",params={}),
       dict(id=2,jsonrpc="2.0",method="tools/list",params={}),
       dict(id=3,jsonrpc="2.0",method="tools/call",params={"name":'preview',"arguments":task})]
    z=subprocess.run([sys.executable,'-B',str(HERE/'engine.py'),str(root),'mcp'],input='\n'.join(map(json.dumps,r)),text=True,
                     encoding='utf8',capture_output=True,timeout=140,check=True)
    a,b,c=[json.loads(s)['result'] for s in z.stdout.splitlines()]
    assert 'reuse_picture' in next(t for t in b['tools'] if t['name']=='preview')['inputSchema']['properties']
    assert not c.get('isError'),c
    return json.loads(c['content'][0]['text'])
with tempfile.TemporaryDirectory(prefix='picture-test-') as scratch:
    top=Path(scratch).resolve()
    a=top/'assembly';b=top/'recut'
    tl=read(HERE/'qa-av/timeline.json')
    plan=dict(unit='frames',fps=30,length=120,cues=[dict(media='bed.wav',at=0,source=0,length=120,gain_db=-3,stem='music')])
    z=[dict(start=9,end=101,text='Hello')]
    for k,root in enumerate([a,b]):
        root.mkdir()
        shutil.copyfile(HERE/'qa-av/red.mp4',root/'red.mp4')
        sf.write(root/'bed.wav',.09*np.sin(np.arange(192000)[:,None]*2*np.pi*(239+k*100)/48000)*np.ones((1,2)),48000,subtype='FLOAT')
        initialize(root,tl,'film')
        work(root,'edit',dict(base=0,captions=z,audio_plan=plan))
    abc=work(a,'preview',dict(name='base'))
    path=a/'receipts/base.json'
    proof=dict(project='assembly',proof='base',receipt_sha256=hash_file(path),video_sha256=abc['sha256'])
    req=dict(name='rescored',reuse_picture=proof)
    result=mcp(b,req)
    assert result['output_check']==dict(sha256=hash_file(b/result['output']),synced=True,reads=3,size=(b/result['output']).stat().st_size)
    assert result['picture_reuse']['packet_proof']==packets(a/abc['output'],120,'preview')==packets(b/result['output'],120,'preview')
    assert abc['sha256']!=result['sha256'] and abc['srt_sha256']==result['srt_sha256']
    assert result['qa']['decoded_frames']==120 and result['rev']==1 and not (b/'tone.json').exists()
    assert result['input_sha256']['bed.wav']==hash_file(b/'bed.wav')!=abc['input_sha256']['bed.wav']
    task=dict(name='reject',reuse_picture=proof)
    from unittest.mock import patch
    import engine
    saved_digest=engine.digest
    def corrupt(p):
        if p.name=='output.mp4':return 'a'*64
        return saved_digest(p)
    with patch.object(engine,'digest',corrupt):
        deny(work,b,'preview',task)
    assert not list((b/'outputs').glob('reject*')) and not (b/'receipts/reject.json').exists()
    def disturbance(path,n):
        result=original(path,n)
        with path.open('ab') as f:f.write(b'X')
        return result
    original=engine.qc_video
    with patch.object(engine,'qc_video',disturbance):
        deny(work,b,'preview',task)
    assert not list((b/'outputs').glob('reject*')) and not (b/'receipts/reject.json').exists()
    for delta in [dict(window=[0,99]),dict(burn_captions=False),dict(size='hd'),dict(audio_plan=plan),
                  *(dict(reuse_picture=dict(proof,**j))for j in [{'project':'../assembly'},{'proof':'../base'},
                   {'video_sha256':'0'*64},{'receipt_sha256':'1'*64},{'extra':0}])]:
        deny(work,b,'preview',dict(task,**delta))
    deny(work,b,'deliver',task)
    revision=head(b)
    clean=copy.deepcopy(revision)
    for field in ('caption_top','caption_y','caption_style','baked_ranges','layers','caption_tracks'):
        assert picture_key(dict(clean,**{field:123}))!=picture_key(clean)
    assert picture_key(dict(clean,note='comment',rev=10,audio_plan={}))==picture_key(clean)
    q=copy.deepcopy(clean)
    q['timeline']['clips'][0]['start']=1
    assert picture_key(q)!=picture_key(clean)
    clip=b/'red.mp4'
    orig=clip.read_bytes()
    shutil.copyfile(HERE/'qa-av/blue.mp4',clip)
    try:work(b,'preview',task)
    except ValueError as exc:
        assert 'red.mp4' in str(exc) and hash_file(clip) in str(exc) and abc['input_sha256']['red.mp4'] in str(exc)
    else:raise AssertionError('incorrect picture accepted')
    clip.write_bytes(orig)
    # Post-pin edits to a media reference must not be accepted, even when content is later restored.
    source,info,guard=pin(b,clean,proof,result['input_sha256'],'preview',True,'both',120)
    raw=source.read_bytes()
    source.write_bytes(raw+b'?')
    deny(guard)
    deny(work,b,'preview',task)
    source.write_bytes(raw)
    work(b,'edit',dict(base=1,captions=[dict(z[0],text='Nouveau')]))
    deny(work,b,'preview',task)
    assert not list((b/'outputs').glob('reject*')) and not (b/'receipts/reject.json').exists()
    print('Real MCP proof and AAC replacement, all 120 picture packets/timestamps preserved. Wrong source, receipt, edits, mode, size and captions rejected.')