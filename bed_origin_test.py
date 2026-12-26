"""Regression for recovered clocks, exact partial bins, repeated beds and untrusted/stale maps."""
from pathlib import Path
import json,tempfile,shutil,copy
import numpy as np,soundfile as sf
from cutlab import read
from engine import work,initialize,digest,head
from bed_origin import SCHEMA,NAME
from media_integrity import SCHEMA as I
P=Path(__file__).resolve().parent

def refuse(fn):
    try:fn()
    except (ValueError,OSError):return
    raise AssertionError('unbound audio clock was accepted')

with tempfile.TemporaryDirectory(prefix='origin-clock-')as td:
    root=Path(td).resolve()
    tl=read(P/'qa-av/timeline.json');a=tl['clips'][0]
    tl['clips']=[dict(a,end=50),dict(a,id='B',start=70,end=112),dict(a,id='C',start=45,end=69)]
    for n in ['red.mp4','blue.mp4']:shutil.copyfile(P/'qa-av'/n,root/n)
    (root/'recovered-audio').mkdir()
    L='recovered-audio/bed-0000.wav';R='recovered-audio/bed-0001.wav';A='reference.wav'
    for i,n in enumerate((L,R,A,'song.wav')):
        sf.write(root/n,np.full((400*1600,2),.001*i,'f'),48000,subtype='FLOAT')
    initialize(root,tl,'trailer')
    plan=dict(fps=30,unit='frames',length=116,cues=[
        dict(stem='music',media='song.wav',source=1,source_subframe=77,at=0,length=116),
        dict(stem='remainder',media=L,source=0,at=0,length=53,fade_out=7),
        dict(stem='remainder',media=R,source=2,at=46,length=35,source_subframe=5,fade_in=7),
        dict(stem='remainder',media=A,source=309,at=81,length=10,source_subframe=5),
        dict(stem='remainder',media=R,source=2,at=96,length=20,source_subframe=5),
        dict(stem='remainder',media='song.wav',source=3,at=41,length=30,polarity=-1,delay_samples=.25)])
    assert work(root,'edit',dict(base=0,audio_plan=plan))['rev']==1
    h=digest(root/'revisions/000001.json')
    assert 'origin_map_sha256'not in work(root,'status',{})
    q=work(root,'audio_check',{});assert q['carried_mix']['source_jump_count']==0
    expected={n:digest(root/n) for n in [L,R,A,'song.wav',a['asset']]}
    def put(path,data):
        path.write_text(json.dumps(data),'utf8');return digest(path)
    (root/'receipts').mkdir(exist_ok=True)
    rh=put(root/'receipts/test.json',dict(rev=1,revision_sha256=h,window=[0,116],output='outputs/test.mp4',
        input_sha256=expected,audio_plan_source='revision',mode='preview'))
    pin=dict(schema=I,proof='test',receipt_sha256=rh)
    def link(f,start,n):
        return dict(media=f,sha256=expected[f],parent=A,parent_sha256=expected[A],source_start=start,length=n)
    data=dict(schema=SCHEMA,receipt_sha256=rh,parts_sha256='e'*64,beds=[link(L,2,53),link(R,272,38)])
    def params(d):return dict(base=1,base_sha256=h,origin_map_sha256=put(root/NAME,d))
    opts=params(data)
    def test(v):return work(root,'audio_check',v)
    refuse(lambda:test(opts))
    put(root/'source-integrity.json',pin)
    assert work(root,'status',{})['origin_map_sha256']==opts['origin_map_sha256']
    assert work(root,'verify',{})['match']
    z=test(opts)
    assert z['origin_map']['mapped_events']==3 and z['origin_map']['mapped_files']==2
    assert z['origin_mix']['source_jump_count']==1 and z['carried_mix']==q['carried_mix']
    j=z['origin_mix']['examples'][0]
    assert (j['source_jump_samples'],j['transition'],j['picture_edits'])==(226*1600+5,[46,53],[50])
    assert j['left_file']==L and j['right_file']==R and j['media']==A and j['near_inverted_events']==[5]
    assert not test(dict(opts,window=[54,91]))['origin_mix']['source_jump_count']
    def locate(**args):return work(root,'locate',dict(opts,**args))
    y=locate(time=50,radius=0)['hits'][0]['context']
    assert y['window_mix_jump_count']==0 and y['origin_mix']['source_jump_count']==1
    active={c['index']:c for c in y['sound']}
    assert active[2]['origin_sample_48k']==278*1600+5 and 'origin_media' not in active[5]
    assert locate(asset=A,time=274)['total']==2
    w=locate(asset=A,time=274,limit=1)
    assert w['hits'][0]['programme_samples_48k']==[46*1600,47*1600-5] and w['hits'][0]['target']=='bed_origin' and w['next_offset']==1
    t=locate(asset=A,time=274,limit=1,offset=1)['hits'][0]
    assert t['at']==96 and t['derived_samples_48k']==[3205,4800] and t['derived_media']==R
    assert not work(root,'locate',dict(time=274,asset=A))['hits']
    assert locate(asset=R,time=2)['hits'][0]['target']=='sound'
    for key in ['base','base_sha256']:
        refuse(lambda:test({k:v for k,v in opts.items() if k!=key}))
    for k,v in [('base',0),('base_sha256','c'*64),('origin_map_sha256','1'*64),('origin_map_sha256',None)]:
        refuse(lambda:test(dict(opts,**{k:v})))
    for k,v in [('sha256','3'*64),('parent_sha256','1'*64),('parent',L),('length',37),('source_start',False),('source_start',-1),('parent','../reference.wav'),('extra',9)]:
        alt=copy.deepcopy(data);alt['beds'][1][k]=v
        refuse(lambda:test(params(alt)))
    for patch in [dict(beds=[]),dict(beds=data['beds']*2),dict(receipt_sha256='e'*64),dict(schema='bad')]:
        refuse(lambda:test(params(dict(data,**patch))))
    assert 'origin_map_warning'in work(root,'status',{})
    assert 'origin_mix'not in work(root,'audio_check',{})
    refuse(lambda:locate(time=50))
    assert opts==params(data)
    assert work(root,'verify',{})['match']and digest(root/'revisions/000001.json')==h and head(root)['rev']==1
    print('mapped source clocks, retained direct events, guarded indexes, exact sample ranges, paging and repeated uses passed')