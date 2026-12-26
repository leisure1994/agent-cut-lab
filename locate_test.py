"""Exercise direct and repeated uses, held frames, mixed beds, unambiguous clocks, and revision checks."""
from pathlib import Path
import os,sys,json,tempfile,subprocess,shutil,hashlib
import soundfile as sf,numpy as np
from locate import lookup,readings
from cutlab import read
from engine import work,initialize,digest
P=Path(__file__).resolve().parent
def refuse(fn,*args):
    try:fn(*args)
    except ValueError:return
    raise AssertionError(args)
assert readings('03:18','auto')==[('ms',5940),('sf',108)]
assert readings('03:58','auto')==[('ms',7140)]
assert readings('00:03:18','auto')==[('msf',108),('hms',5940)]
assert readings('00:03:18:00','hmsf')==[('hmsf',5940)]
assert readings('64:00:15','msf')==[('msf',115215)]
assert readings('123:29','sf')==[('sf',3719)]
for x,f in [('03:30','sf'),('00:00:60:00','auto'),('00:10:03','ms'),('00:00:00:30','auto'),('03:60','auto'),('03:28','unknown'),('03:18.12','auto'),('𐀀:03','auto'),('-1:10','auto'),('3:2','auto'),(3,'ms'),(True,'auto'),(1080000,'auto')]:
    refuse(readings,x,f)
with tempfile.TemporaryDirectory(prefix='local-time-')as td:
    root=Path(td).resolve()
    tl=read(P/'qa-av/timeline.json');a=tl['clips'][0]
    tl['clips']=[dict(a,end=50),dict(a,id='B',start=70,end=112),dict(a,id='C',start=45,end=69)]
    for n in ['red.mp4','blue.mp4']:shutil.copyfile(P/'qa-av'/n,root/n)
    sf.write(root/'tone.wav',np.zeros((400*1600,2),'f'),48000,subtype='FLOAT')
    sf.write(root/'bed.wav',np.zeros((400*1600,2),'f'),48000,subtype='FLOAT')
    initialize(root,tl,'trailer')
    q=work(root,'locate',dict(time='03:18'))
    assert q['frames']==116 and q['readings'][0]['state']=='outside_programme'and q['hits'][0]['at']==108 and q['hits'][0]['context']['audio_mode']=='picture_linked'
    plan=dict(fps=30,unit='frames',length=116,cues=[
        dict(stem='music',media='tone.wav',source=1,source_subframe=77,at=0,length=116),
        dict(stem='remainder',media='bed.wav',source=0,at=0,length=53,fade_out=7),
        dict(stem='remainder',media='bed.wav',source=272,at=46,length=70,fade_in=7),
        dict(stem='remainder',media='tone.wav',source=3,at=7,length=30,polarity=-1,delay_samples=.25)])
    layers=[dict(id='hold',lane=2,asset='blue.mp4',at=20,length=7,source=8,frame_map=[8,9,9,9,10,14,15],enabled=False),
            dict(id='cad',lane=2,asset='blue.mp4',at=40,source=0,length=20,cadence24=0),
            dict(id='end',lane=3,asset='blue.mp4',at=56,source=115,length=5,cadence24=4)]
    lanes=dict(zh=[dict(start=45,end=62,text='切点')],en=[dict(start=45,end=62,text='seam')])
    assert work(root,'edit',dict(base=0,audio_plan=plan,layers=layers,caption_tracks=lanes))['rev']==1
    h=digest(root/'revisions/000001.json')
    def call(**q):return work(root,'locate',dict(base=1,base_sha256=h,**q))
    y=call(time=50,radius=0);j=y['hits'][0]['context']
    assert y['base_sha256']==h and j['picture']['source_frame']==70 and j['picture']['clip']=='B'
    assert j['nearest_cuts'][0]['source_jump_frames']==20 and j['window_music_bridged']==1 and j['window_picture_cuts']==1
    assert j['window_mix_jump_count']==1 and j['window_mix_jumps'][0]['source_jump_samples']==226*1600
    assert j['music_indices']==[0]and len(j['captions'])==2 and j['sound'][0]['source_sample_48k']==51*1600+77
    assert call(time=60,asset='red.mp4')['readings'][0]['v1_gaps'][0]['skipped']==[50,70]
    un=call(time=69,asset='red.mp4')
    assert un['total']==0 and un['readings'][0]['state']=='not_used_at_time'
    first=call(time=45,asset='red.mp4',limit=1);assert first['total']==2 and first['next_offset']==1
    assert first['hits'][0]['at']==45 and call(time=45,asset='red.mp4',offset=1)['hits'][0]['at']==92
    b=call(time=9,asset='blue.mp4')
    assert any(v['programme_span']==[21,24] and not v['enabled'] for v in b['hits'])
    assert call(time=0,asset='blue.mp4')['hits'][0]['programme_span']==[40,42]
    assert call(time=119,asset='blue.mp4')['hits'][0]['programme_span']==[59,61]
    assert call(time=118,asset='blue.mp4')['hits'][0]['programme_span']==[58,59]
    assert call(time=1,asset='tone.wav')['hits'][0]['programme_samples_48k']==[0,1523]
    s=call(time=3,asset='tone.wav');assert s['total']==2 and s['hits'][1]['polarity']==-1 and s['hits'][1]['delay_samples']==.25
    assert s['hits'][0]['programme_span']==[1,3]and s['hits'][0]['programme_samples_48k']==[3123,4723]
    assert call(time=56,asset='not-present.wav')['readings'][0]['state']=='unknown_asset'
    assert call(time=116)['readings'][0]['state']=='outside_programme'
    for q in [{},{'time':50,'base':0},{'time':True},{'time':0,'base_sha256':True},{'time':3,'offset':1},
       {'time':47,'radius':901},{'time':34,'limit':17},{'time':30,'radius':False},{'time':5,'base':1,'offset':2},
       {'time':'3:22','asset':None},{'time':5,'asset':'../outside'},{'time':5,'asset':'C:/search'},
       {'time':5,'asset':'data\\movie.mp4'},{'time':5,'result':'elsewhere'}]:
        refuse(work,root,'locate',q)
    payload=dict(base=1,base_sha256=h,time='03:18',radius=20)
    req=root/'query.json';req.write_text(json.dumps(payload),'utf8')
    cmd=[sys.executable,'-B',str(P/'engine.py'),str(root)]
    out=subprocess.run([*cmd,'locate',str(req)],capture_output=True,text=True,check=True,timeout=40)
    messages=[dict(jsonrpc='2.0',method=m,id=i,params=arg)for i,(m,arg)in enumerate([('initialize',{}),('tools/list',{}),
        ('tools/call',dict(name='locate',arguments=payload)),('tools/call',dict(name='locate',arguments=dict(payload,base=0)))],1)]
    z=subprocess.run([*cmd,'mcp'],input='\n'.join(map(json.dumps,messages)),capture_output=True,text=True,check=True,timeout=40)
    v,t,r,err=[json.loads(m)['result']for m in z.stdout.splitlines()]
    assert v['serverInfo']['version']=='0.18.2'and len(t['tools'])==18
    assert next(e for e in t['tools']if e['name']=='locate')['inputSchema']['required']==['time']
    assert json.loads(r['content'][0]['text'])==json.loads(out.stdout)==work(root,'locate',payload)
    assert err['isError'] and work(root,'status',{})['rev']==1 and digest(root/'revisions/000001.json')==h
    assert not list((root/'outputs').iterdir())
    print('PASS both clocks, source gaps, repeats, cadence, muted retimes, subframes, 226 frame carry, CLI, stdio, unchanged revision')