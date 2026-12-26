"""Bilingual lanes, rendered subsets, independent changes + reload through CLI/MCP."""
from pathlib import Path
import json,subprocess,shutil,sys,tempfile
import subtitle_tracks as sub
from prooftracks import sidecars,ass_line
H=Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as td:
    p=Path(td)/'双语 拷贝';p.mkdir()
    for n in ['red','blue','black']:shutil.copyfile(H/'qa-av'/(n+'.mp4'),p/(n+'.mp4'))
    def action(k,args,ok=True):
        q=p/'request.json';q.write_text(json.dumps(args,ensure_ascii=False),'utf-8')
        r=subprocess.run([sys.executable,'-B',str(H/'engine.py'),str(p),k,str(q)],capture_output=True,encoding='utf-8',timeout=60)
        assert (r.returncode==0)==ok,(r.stdout,r.stderr)
        return json.loads(r.stdout) if ok else r.stderr
    t=json.loads((H/'qa-av'/'timeline.json').read_text(encoding='utf-8'))
    action('init',t)
    s='1\n00:00:00,033 --> 00:00:02,000\n第一句。\n\n1\n00:00:00,033 --> 00:00:02,000\nFirst.\n\n2\n00:00:02,033 --> 00:00:03,300\n第二句。\nNext.\n'
    (p/'one.srt').write_text(s,encoding='utf-8-sig')
    q=action('subtitles',{'asset':'one.srt'})
    audit=q.pop('audit')
    assert q['base']==0 and audit['paired']==2 and audit['unpaired']==0 and audit['blocks']==3
    a=sub.combine(q['caption_tracks']);assert a[0]==dict(start=1,end=60,text='第一句。\nFirst.')
    x=sub.for_burn(a,[[10,20],[30,70]])
    assert [(v['start'],v['end']) for v in x]==[(1,10),(20,30),(70,99)]
    assert r'\fnArial' in ass_line(a[0]['text'],'cinema-bi')
    assert 'local' in action('subtitles',dict(asset='../one.srt'),False) or 'relative' in action('subtitles',dict(asset='../one.srt'),False)
    for m in [[[0,121]],[[20,40],[21,60]],[[0,False]]]:
        assert 'baked' in action('edit',dict(**q,baked_ranges=m),False)
    for m in [[[0,121]],[[20,40],[21,60]],[[0,False]],[[-2,0]],[[1,1]]]:
        assert 'caption_top' in action('edit',dict(**q,caption_top=m),False)
    top=[[0,27],[77,92]]
    assert sub.window_positions(top,12,90)==[[0,15],[65,78]]
    assert list(sub.position_spans(4,100,top))==[(4,27,True),(27,77,False),(77,92,True),(92,100,False)]
    height=[[27,44,165],[62,73,435]]
    assert sub.window_height(height,36,68)==[[0,8,165],[26,32,435]]
    assert list(sub.positioned(26,62,top,height))==[(26,27,True),(27,44,165),(44,62,False)]
    for m in [[[0,121,180]],[[27,45,120]],[[27,48,951]],[[0,5,240]],[[38,42,False]],[[30,50,430],[45,53,310]],[[24,42]]]:
        assert 'caption_y' in action('edit',dict(**q,caption_top=top,caption_y=m),False)
    sidecars(p,a,'cinema-bi',top,height)
    ass=(p/'captions.ass').read_text('utf8')
    assert ass.count(r'{\an8}')==2 and ass.count('Dialogue: 0,')==8 and ass.count(r'\pos(960,')==2
    assert (p/'captions.srt').read_text('utf-8-sig').count('-->')==2
    action('edit',dict(**q,caption_mode='both',caption_style='cinema-bi',baked_ranges=[[0,61]],caption_top=top,caption_y=height))
    resp=action('preview',dict(name='one',window=[0,119]))
    assert resp['caption_top']==top and resp['caption_y']==height
    assert resp['burn_count']==1 and resp['caption_count']==2 and resp['languages']['zh']['count']==2
    assert 'First.' in (p/resp['srt']).read_text(encoding='utf-8-sig')
    resp=action('preview',dict(name='two',window=[1,60],caption_mode='en'))
    assert resp['caption_count']==1 and not resp['burn_captions'] and resp['burn_count']==0
    action('edit',dict(base=1,caption_mode='en',baked_ranges=None,caption_top=None))
    assert action('status',{})['caption_mode']=='en'
    action('edit',dict(base=2,restore=1))
    assert action('status',{})['caption_top']==top and action('status',{})['caption_y']==height
    assert action('status',{})['baked_ranges']==[[0,61]]
    reqs=[dict(id=i,jsonrpc='2.0',method=m,params=v) for i,(m,v) in enumerate([
          ('initialize',{}),('tools/call',dict(name='subtitles',arguments={'asset':'one.srt'}))],1)]
    raw=subprocess.run([sys.executable,'-B',str(H/'engine.py'),str(p),'mcp'],capture_output=True,
             input='\n'.join(map(json.dumps,reqs)),encoding='utf-8',timeout=20,check=True)
    parsed=json.loads(json.loads(raw.stdout.splitlines()[-1])['result']['content'][0]['text'])
    assert parsed['caption_tracks']==q['caption_tracks'] and parsed['base']==3
print('OK independent SRT, range masks, immutable language tracks, stdin bridge and regenerated sidecars')