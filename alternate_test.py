"""Real round trip. Keep an alternate in an editable stack without changing review picture, music or subtitles."""
from pathlib import Path
import hashlib,shutil,tempfile,json,sys,subprocess,copy
import numpy as np,soundfile as sf
from PIL import Image
from engine import work,initialize,head,saved,digest
from cutlab import ffmpeg,read
from reuse_picture import packets,picture_key,visible_key
from exchange_tracks import publish,event_runs
from exchange import sdk
from layers import parts
HERE=Path(__file__).resolve().parent
def refuse(fn,*args,**kwargs):
    try:fn(*args,**kwargs)
    except (ValueError,TypeError,FileNotFoundError):return
    raise AssertionError('invalid change accepted')
def decode(path):
    data=subprocess.check_output([ffmpeg(),'-v','error','-nostdin','-i',str(path),'-an','-pix_fmt','rgb24','-vf','scale=32:18','-f','rawvideo','-'])
    return np.frombuffer(data,dtype='uint8').reshape(-1,18,32,3)
def invoke(root,name,args):
    lines=[dict(jsonrpc='2.0',id=i,method=method,params=body) for i,(method,body) in enumerate([
        ('initialize',{}),('tools/list',{}),('tools/call',dict(name=name,arguments=args))],1)]
    child=subprocess.run([sys.executable,'-B',str(HERE/'engine.py'),str(root),'mcp'],
       input='\n'.join(map(json.dumps,lines))+'\n',text=True,capture_output=True,encoding='utf8',check=True,timeout=120)
    x,y,z=[json.loads(l)['result'] for l in child.stdout.splitlines()]
    assert x['serverInfo']['version']=='0.18.2'
    q=next(v for v in y['tools']if v['name']=='preview')['inputSchema']['properties']
    assert q['share_identical']==dict(type='boolean')
    assert not z.get('isError'),z
    return json.loads(z['content'][0]['text'])
with tempfile.TemporaryDirectory(prefix='alternate-check-') as folder:
    root=Path(folder).resolve()/'source';root.mkdir()
    for f in ('red.mp4','blue.mp4','black.mp4'):shutil.copyfile(HERE/'qa-av'/f,root/f)
    Image.new('RGBA',(160,90),(18,191,16,90)).save(root/'title.png')
    a=np.sin(np.arange(121*1600)*.112)*.17
    sf.write(root/'music.wav',np.stack((a,a*.57),-1),48000,subtype='FLOAT')
    plan=dict(unit='frames',fps=30,length=120,cues=[dict(media='music.wav',at=0,source=0,source_subframe=8,
              length=120,stem='music',gain_points=[[5,-4],[30,0],[110,-12]])])
    tl=read(HERE/'qa-av/timeline.json')
    initialize(root,tl,'trailer')
    original=dict(id='titles',asset='title.png',lane=2,at=13,source=0,length=54,fade_in=3,fade_out=7)
    alt=dict(id='replacement',asset='blue.mp4',lane=2,at=22,source=3,length=70,enabled=False,
             frame_map=[3+j//2 for j in range(70)],crop_bp=[100,200,9800,9950],grade_yuv=[1000,0,990,-1,1015,0])
    work(root,'edit',dict(base=0,audio_plan=plan,layers=[original],captions=[dict(start=10,end=76,text='Line')]))
    one=head(root);original_report=work(root,'preview',dict(name='Picture'))
    src=root/original_report['output'];before=src.stat()
    assert original_report['mix']['renderer']=='block-pcm'
    pin=dict(project='source',proof='Picture',video_sha256=original_report['sha256'],receipt_sha256=digest(root/'receipts/Picture.json'))
    title=dict(original,lane=3)
    entry=dict(base=1,layers=[alt,title],note='Keep selected version. Expose retimed source for later comparison.')
    for bad in [dict(enabled=x)for x in (None,0,1,[],{},'false')]+[dict(asset='missing.mp4'),dict(source=121),dict(lane=3)]:
        refuse(work,root,'edit',dict(entry,layers=[dict(alt,**bad),title]))
    assert work(root,'edit',entry)['rev']==2
    rev=head(root);key=digest(saved(root,2))
    assert visible_key(rev)==visible_key(one) and picture_key(rev)!=picture_key(one)
    assert visible_key(dict(rev,layers=[dict(alt,enabled=True),title]))!=visible_key(one)
    assert visible_key(dict(rev,layers=[alt,dict(title,fade_out=5)]))!=visible_key(one)
    assert visible_key(dict(rev,layers=[alt,dict(title,enabled=False)]))!=visible_key(one)
    assert visible_key(dict(rev,layers=[dict(alt,enabled=True),title]))!=visible_key(dict(rev,layers=[dict(alt,enabled=True,lane=3),original]))
    assert [e for x,y,c,z in parts([(0,120,tl['clips'][0])],rev['layers'],0) for e in z]==[title]
    tr=invoke(root,'tracks',dict(window=[37,53],targets=['layer']))
    assert tr['base']==2 and tr['base_sha256']==key and tr['counts']==dict(layer=2)
    assert [v['enabled'] for v in tr['events']]==[True,False]
    assert tr['events'][1]['source_frame_map']==alt['frame_map'][15:31]
    assert invoke(root,'status',{})['disabled_layers']==1
    req=dict(name='Shared',reuse_picture=pin,reuse_stems='Picture',share_identical=True)
    for arg in [dict(req,share_identical=1),{k:v for k,v in req.items()if k!='reuse_picture'},
                {k:v for k,v in req.items()if k!='reuse_stems'},dict(req,window=[2,80]),
                dict(req,reuse_picture=dict(pin,project='different')),dict(req,reuse_picture=dict(pin,proof='alt')),
                dict(req,share_identical='true')]:
        refuse(work,root,'preview',arg)
    shared=invoke(root,'preview',req);assert shared['shared_identical'] and shared['inherited_sync']
    assert shared['input_sha256']['blue.mp4']==digest(root/'blue.mp4')
    assert shared['revision_sha256']==key and shared['picture_reuse']['disabled_layers']==1
    assert (root/shared['output']).samefile(src) and digest(src)==original_report['sha256']==shared['sha256']
    assert shared['srt_sha256']==original_report['srt_sha256'] and shared['stems']==original_report['stems']
    assert not (root/'outputs/Shared-stems').exists() and src.stat().st_mtime_ns==before.st_mtime_ns
    assert work(root,'verify',dict(base=2,verify_from='Shared'))['match']
    normal=work(root,'preview',dict(name='Normal'))
    assert packets(root/normal['output'],120,'preview')==packets(src,120,'preview')
    assert np.array_equal(decode(src),decode(root/normal['output']))
    assert np.array_equal(sf.read(root/normal['stems']/'mix-preview.wav')[0],sf.read(root/shared['stems']/'mix-preview.wav')[0])
    assert work(root,'preview',dict(name='ReplacementAudio',reuse_picture=pin))['picture_reuse']['disabled_layers']==1
    out=root/'transfer'
    verify=publish(root,'Shared',out,linked_picture=True)
    assert verify['disabled_layers']==1 and verify['otio_overlay_clips']==len(event_runs(alt))+1
    o=sdk();doc=o.adapters.read_from_file(str(out/'Shared.otio'))
    assert all(not c.enabled for c in doc.video_tracks()[1].find_clips())
    assert all(c.enabled for c in doc.video_tracks()[2].find_clips())
    assert all(c.enabled for t in doc.audio_tracks() for c in t.find_clips())
    assert all(v==0 for v in verify['max_pcm_error'].values())
    assert all((out/c.media_reference.target_url).exists() for c in doc.find_clips())
    req2=dict(name='Reveal',base=2,base_sha256=key,window=[6,104],
           changes=[dict(target='layer',index=0,set={'enabled':True})])
    altview=invoke(root,'audition',req2)
    assert not altview['committed'] and head(root)==rev
    assert np.array_equal(sf.read(root/altview['stems']/'mix-preview.wav')[0],sf.read(root/shared['stems']/'mix-preview.wav')[0][6*1600:104*1600])
    y=decode(root/altview['output']);assert len(y)==98
    assert y[5,:,:,0].mean()>205 and y[74,:,:,2].mean()>185 and y[92,:,:,0].mean()>205
    assert invoke(root,'adjust',altview['proposed_adjust'])['rev']==3
    assert work(root,'status',{})['disabled_layers']==0
    refuse(work,root,'preview',dict(req,name='Wrong'))
    assert not any((root/'outputs').glob('Wrong*'))
    assert work(root,'adjust',dict(base=3,changes=[dict(target='layer',index=0,set={'enabled':None})]))['rev']==4
    assert 'enabled' not in head(root)['layers'][0] and work(root,'status',{})['disabled_layers']==0
    work(root,'edit',dict(base=4,restore=2))
    assert head(root)['layers']==rev['layers']
    work(root,'adjust',dict(base=5,changes=[dict(target='sound',index=0,set={'gain_db':-2})]))
    refuse(work,root,'preview',dict(req,name='Wrong'))
    assert not any((root/'outputs').glob('Wrong*')) and digest(src)==original_report['sha256']
    print('Real MCP/CLI and OTIO disabled retimes, independent audio, alternate playback, proof links, refusal and restore passed.')
