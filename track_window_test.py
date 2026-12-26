"""Drive real stdio calls, stage one versioned multi-event change and restore the base."""
import json,shutil,tempfile,pathlib,subprocess,sys,wave,struct,math
from engine import initialize,work
from cutlab import read
from track_window import view,request
P=pathlib.Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as tmp:
    R=pathlib.Path(tmp).resolve()
    for f in ['red.mp4','blue.mp4']:shutil.copyfile(P/'qa-av'/f,R/f)
    with wave.open(str(R/'tone.wav'),'wb') as out:
        out.setparams((2,2,48000,0,'NONE',''))
        out.writeframes(b''.join(struct.pack('<hh',k,k) for k in (int(3900*math.sin(i/17.)) for i in range(192000))))
    t=read(P/'qa-av'/'timeline.json');t['clips'][0]['locked']=True
    initialize(R,t,'film')
    layers=[dict(id='V2',asset='blue.mp4',at=25,length=24,lane=2,source=5,cadence24=3)]
    plan=dict(fps=30,unit='frames',length=120,cues=[
      dict(stem='dialogue',media='tone.wav',source=1,source_subframe=19,at=4,length=48),
      dict(stem='music',media='tone.wav',source=0,at=0,length=120,fade_in=30)],
      duck=dict(ranges=[[51,80]],gain_db=-3,attack=5,release=5))
    lanes=dict(zh=[dict(start=3,end=14,text='前'),dict(start=27,end=43,text='夜里')],en=[dict(start=26,end=42,text='at night')])
    def call(k,**kw):return work(R,k,kw)
    def fail(k,**kw):
        try:call(k,**kw)
        except (ValueError,OSError):return
        raise AssertionError((k,kw))
    def mcp(k,**payload):
        lines=[dict(jsonrpc='2.0',id=1,method='initialize',params={}),
               dict(jsonrpc='2.0',id=2,method='tools/call',params=dict(name=k,arguments=payload))]
        r=subprocess.run([sys.executable,'-B',str(P/'engine.py'),str(R),'mcp'],input='\n'.join(map(json.dumps,lines)),
             capture_output=True,text=True,check=True,timeout=50)
        result=json.loads(r.stdout.splitlines()[-1])['result']
        assert not result.get('isError'),result
        return json.loads(result['content'][0]['text'])
    assert call('tracks',window=[0,120])['audio_mode']=='picture_linked'
    assert call('edit',base=0,audio_plan=plan,layers=layers,caption_tracks=lanes,baked_ranges=[[30,31]],caption_top=[[20,24]])['rev']==1
    base=call('status',full=True)
    one=mcp('tracks',window=[30,47],limit=3)
    assert one['base']==1 and one['total']==6 and one['next_offset']==3 and one['duck']['ranges']==[[51,80]]
    two=call('tracks',window=[30,47],base=1,offset=3)
    assert mcp('tracks',window=[30,47],base=1,base_sha256=one['base_sha256'],offset=3)==two
    for bad in ('f'*64,None,True,[],{},1):
        fail('tracks',window=[30,47],base=1,base_sha256=bad)
    both=one['events']+two['events']
    assert both==call('tracks',window=[30,47])['events'] and two['next_offset'] is None
    assert both[0]['source_frames']==[30,47] and both[0]['event']['locked']
    assert both[2]['source_samples_48k']==[43219,70419]
    assert both[3]['source_frames']==[10,27] and both[3]['source_delta_by_mod5']==[0,0,1,1,0]
    assert one['baked_ranges']==[[30,31]] and 'caption_top' not in one
    assert call('tracks',window=[49,52],targets=['layer'])['events']==[]
    assert call('tracks',window=[85,87]).get('duck') is None
    for query in (dict(window=[0,0]),dict(window=[0,121]),dict(window=[0,1],offset=1),dict(window=[0,5],base=True),
                  dict(window=[1,5],limit=257),dict(window=[0,3],targets=['zh','zh']),dict(window=[0,5],targets=['fake'])):fail('tracks',**query)
    def op(k,i,**fields):return dict(target=k,index=i,set=fields)
    ok=op('sound',0,gain_db=-6,source_subframe=25,fade_in=2,fade_shape='equal_power')
    for bad in [op('layer',0,opacity=0),op('layer',0,at=118),op('layer',99,at=5),op('layer',0,asset='red.mp4'),
               op('layer',0,source=100),op('layer',0,crop_bp=[0,0,0,1]),op('layer',0,source=None),op('picture',0,locked=False),
               op('zh',0,end=38),op('en',0,text='<tag>'),op('zh',1,text='夜里'),op('sound',1,media='red.mp4'),
               op('sound',1,gain_db=90),op('sound',1,source_subframe=1600),op('zh',True,end=14),ok]:
        fail('adjust',base=1,changes=[ok,bad])
    assert call('status',full=True)==base
    fingerprint=one['base_sha256']
    assert len(fingerprint)==64
    changes=[ok,op('layer',0,opacity=.7,cadence24=None),op('zh',1,text='夜色中'),op('en',0,start=27)]
    for opts in [dict(window=[0,0]),dict(window=[91,99]),dict(window=[0,121]),dict(window=[False,14]),
                 dict(size='4k'),dict(base=0),dict(base_sha256='wrong'),dict(reuse_stems='stale'),
                 dict(audio_plan=plan),dict(name='../test'),dict(changes=[op('zh',0,text='{}')])]:
        fail('audition',**{**dict(name='wrong',base=1,changes=[ok],window=[1,43]),**opts})
    assert not (R/'receipts'/'wrong.json').exists()
    fail('adjust',base=1,changes=[ok],base_sha256='wrong')
    proof=mcp('audition',name='try',window=[25,49],base=1,base_sha256=fingerprint,changes=changes)
    assert proof['rev']==1 and proof['committed'] is False and proof['mode']=='audition'
    assert proof['proposed_adjust']==dict(base=1,base_sha256=fingerprint,changes=changes)
    assert proof['qa']['decoded_frames']==24 and proof['audio_plan_source']=='audition'
    assert proof['proposal_sha256'] and 'input_sha256' not in proof
    assert '夜色中' in (R/proof['languages']['zh']['srt']).read_text('utf8')
    fail('tone',preview='try',decision='approve',comment='never')
    fail('audition',name='try',window=[25,49],base=1,changes=changes)
    full=call('audition',base=1,name='all',window=[0,120],changes=[ok])
    assert 'revision_sha256' not in full and 'input_sha256' not in full
    fail('preview',name='bad-reuse',reuse_stems='all')
    assert call('status',full=True)==base and not (R/'revisions'/'000002.json').exists()
    res=mcp('adjust',**proof['proposed_adjust'])
    fail('audition',name='again',window=[25,49],**proof['proposed_adjust'])
    assert res['rev']==2
    fail('adjust',base=1,changes=[ok])
    fail('tracks',window=[30,47],offset=3,base=1)
    changed=call('status',full=True)
    assert changed['audio_plan']['cues'][0]['gain_db']==-6 and changed['audio_plan']['duck']==plan['duck']
    assert changed['caption_tracks']['zh'][1]['text']=='夜色中' and changed['caption_tracks']['en'][0]['start']==27
    assert changed['layers'][0]['opacity']==.7 and 'cadence24' not in changed['layers'][0]
    assert changed['timeline']['clips']==base['timeline']['clips']
    committed=call('preview',name='changed',window=[25,49])
    assert committed['qa']['decoded_frames']==24 and committed['sha256']==proof['sha256']
    assert committed['srt_sha256']==proof['srt_sha256']
    assert call('edit',base=2,restore=1)['rev']==3
    recovered=call('status',full=True)
    assert all(recovered[k]==base[k] for k in ('audio_plan','layers','caption_tracks','caption_top','baked_ranges'))
    assert not (R/'tone.json').exists()
    print('PASS tracks adjustment, indexed paging and sample positions, preview, immutable base and restoration')
