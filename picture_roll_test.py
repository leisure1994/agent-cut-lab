"""Programme-clock picture rolls, through the real stdio and CLI paths plus all rejection cases."""
from pathlib import Path
import hashlib,shutil,tempfile,json,sys,subprocess,copy
import numpy as np,soundfile as sf
from PIL import Image
from engine import work,initialize,head,saved,digest
from cutlab import ffmpeg,read
from track_window import request,view
from cutcore import spans
from picture_roll import describe
HERE=Path(__file__).resolve().parent

def bad(fn,*args):
    try:fn(*args)
    except (ValueError,TypeError,FileNotFoundError):return
    raise AssertionError('invalid move accepted')
def invoke(root,name,args):
    lines=[dict(jsonrpc='2.0',id=i,method=method,params=body) for i,(method,body) in enumerate([
        ('initialize',{}),('tools/list',{}),('tools/call',dict(name=name,arguments=args))],1)]
    child=subprocess.run([sys.executable,'-B',str(HERE/'engine.py'),str(root),'mcp'],
       input='\n'.join(map(json.dumps,lines))+'\n',text=True,capture_output=True,encoding='utf8',check=True,timeout=120)
    x,y,z=[json.loads(l)['result'] for l in child.stdout.splitlines()]
    assert x['serverInfo']['version']=='0.18.2'
    api={q['name']:q['inputSchema']['properties']for q in y['tools']}
    for k in ('adjust','audition','listen'):
        assert ('picture'in api[k]['changes']['items']['properties']['target']['enum'])==(k!='listen')
    assert not z.get('isError'),z
    return json.loads(z['content'][0]['text'])
def frames(path):
    data=subprocess.check_output([ffmpeg(),'-v','error','-nostdin','-i',str(path),'-an','-pix_fmt','rgb24','-vf','scale=32:18','-f','rawvideo','-'])
    return np.frombuffer(data,dtype='uint8').reshape(-1,18,32,3)
def pcm(path):
    x,s=sf.read(path,dtype='float32',always_2d=True)
    assert s==48000 and x.shape[1]==2
    return x
def move(i,p,right):
    return dict(target='picture',index=i,set=dict(roll_to=p,right_id=right))
with tempfile.TemporaryDirectory(prefix='roll-check-')as tmp:
    root=Path(tmp).resolve()/'source';root.mkdir()
    for f in ('red.mp4','blue.mp4','black.mp4'):shutil.copyfile(HERE/'qa-av'/f,root/f)
    base=read(HERE/'qa-av/timeline.json')
    base['clips']=[dict(id=k,asset=colour+'.mp4',start=14,end=54,limit=120,locked=False)for k,colour in zip('ABC',['red','blue','red'])]
    initialize(root,base,'trailer')
    c=move(0,44,'B');d=move(1,76,'C')
    assert all('roll' not in e for e in work(root,'tracks',dict(window=[0,120]))['events'])
    bad(work,root,'adjust',dict(base=0,changes=[c]))
    a=np.sin(np.arange(121*1600)*.039)*.24
    sf.write(root/'score.wav',np.stack((a,.57*a),1),48000,subtype='FLOAT')
    plan=dict(unit='frames',fps=30,length=120,cues=[dict(media='score.wav',at=0,source=0,source_subframe=72,
              length=120,stem='music',gain_points=[[0,-3],[32,2],[84,-7],[120,-12]]),
              dict(media='score.wav',at=17,source=21,source_subframe=521,length=79,stem='dialogue',gain_db=-10,fade_in=7,fade_out=5)],
              duck=dict(ranges=[[33,48],[67,93]],attack=3,release=7,gain_db=-6))
    Image.new('RGBA',(160,90),(18,191,16,90)).save(root/'title.png')
    title=dict(id='graphic',asset='title.png',lane=3,at=41,source=0,length=6)
    alt=dict(id='alternate',asset='blue.mp4',enabled=False,lane=2,at=14,source=1,length=70)
    work(root,'edit',dict(base=0,audio_plan=plan,layers=[alt,title],caption_tracks={k:[dict(start=31,end=84,text=t)]for k,t in [('zh','字幕'),('en','Line')]},caption_mode='both',caption_top=[[50,69]],baked_ranges=[[2,8]]))
    rev=head(root);pin=digest(saved(root,1));seq,n=spans(rev['timeline'])
    assert n==120
    ask=invoke(root,'tracks',dict(base=1,window=[35,83],targets=['picture']))
    u,v,w=ask['events'];assert u['roll']['range_inclusive']==[26,79] and v['roll']['range_inclusive']==[66,119]
    assert u['roll']['seam']==40 and u['roll']['right_id']=='B' and u['roll']['overlays']==[1] and 'roll'not in w
    assert not u['roll']['continuous_source']
    intent=dict(base=1,base_sha256=pin,changes=[d,c])
    for group in [[move(0,40,'B')],[move(0,44,'C')],[move(0,25,'B')],[move(0,80,'B')],[move(1,121,'C')],[c,c],[move(1,70,'C'),move(0,72,'B')],[move(True,77,'C')],[move(1,74.,'C')],[move(1,True,'C')],[move(2,89,'C')],[dict(c,set=dict(c['set'],asset='blue.mp4'))],[dict(c,set={'roll_to':44})],[c,dict(target='sound',index=1,set={'gain_db':-5})]]:
        bad(work,root,'adjust',dict(intent,changes=group))
    for variant in [dict(intent,base=0),dict(intent,base_sha256='0'*64)]:
        bad(work,root,'adjust',variant)
    for baked,point in [([[41,44]],42),([[39,40]],39),([[40,43]],41),([[35,50]],42)]:
        bad(request,dict(rev,baked_ranges=baked),dict(base=1,changes=[move(0,point,'B')]))
    q=copy.deepcopy(rev);q['timeline']['clips'][1]['locked']=True
    assert not describe(q,spans(q['timeline'])[0],0)
    bad(request,q,dict(base=1,changes=[c]))
    q=copy.deepcopy(rev);q['timeline']['clips'][0]['limit']=55
    bad(request,q,dict(base=1,changes=[c]))
    q=copy.deepcopy(rev);q['timeline']['clips'][1].update(asset='red.mp4',start=54,end=94)
    assert describe(q,spans(q['timeline'])[0],0)['continuous_source']
    bad(work,root,'listen',dict(intent,name='NoAudioChange',window=[0,120]))
    bad(work,root,'audition',dict(intent,name='NotCovered',window=[42,80]))
    bad(work,root,'edit',dict(base=1,cut=dict(base=1,ops=[['roll','A','B',44,5]])))
    assert head(root)==rev and digest(saved(root,1))==pin
    first=work(root,'preview',dict(name='Before'))
    test=invoke(root,'audition',dict(intent,name='Test',window=[10,110],verify_from='Before'))
    assert test['committed'] is False and test['proposed_adjust']['changes']==[d,c] and test['rev']==1
    assert test['picture_rolls'][0]['changed']==[76,80]and test['picture_rolls'][1]['active_overlays']==[1]
    assert test['audio_plan_sha256']==first['audio_plan_sha256'] and test['media_verification']['match']
    assert head(root)==rev
    payload=root/'apply.json';payload.write_text(json.dumps(test['proposed_adjust']),'utf8')
    commit=subprocess.run([sys.executable,'-B',str(HERE/'engine.py'),str(root),'adjust',str(payload)],
                          text=True,capture_output=True,encoding='utf8',check=True)
    result=json.loads(commit.stdout);assert result['picture_rolls']==test['picture_rolls']and result['rev']==2
    ed=head(root);ss,n=spans(ed['timeline'])
    assert [end for start,end,clip in ss]==[44,76,120] and n==120
    assert [(e['start'],e['end'])for a,b,e in ss]==[(14,58),(18,50),(10,54)]
    assert all(ed.get(k)==rev.get(k)for k in ('audio_plan','layers','caption_mode','caption_tracks','caption_top','baked_ranges'))
    bad(work,root,'adjust',intent)
    bad(work,root,'preview',dict(name='RejectReuse',reuse_picture=dict(project=root.name,proof='Before',
      video_sha256=first['sha256'],receipt_sha256=digest(root/'receipts/Before.json'))))
    after=work(root,'preview',dict(name='After',reuse_stems='Before'))
    assert after['stems_sha256']==first['stems_sha256']and first['srt_sha256']==after['srt_sha256']
    for bus in first['stems_sha256']:
        assert np.array_equal(pcm(root/first['stems']/(bus+'.wav'))[16000:176000],pcm(root/test['stems']/(bus+'.wav')))
    picks=[]
    for r,origin in [(first,0),(test,10),(after,0)]:
        f=frames(root/r['output']);ch=np.argmax(f[:,12:15,3:8,:].mean((1,2)),1)
        picks.append(list(ch[np.array([39,40,43,44,75,76,79,80])-origin]))
    assert picks[0]==[0,2,2,2,2,2,2,0]and picks[1]==picks[2]==[0,0,0,2,2,0,0,0],picks
    restored=work(root,'edit',dict(base=2,restore=1))
    assert restored['rev']==3 and head(root)['timeline']['clips']==rev['timeline']['clips']and head(root)['audio_plan']==plan
    print('PASS CLI + stdio: two independent V1 rolls changed the intended frames. All stems, captions and overlays held. Rollback and rejections passed.')