"""Portable handoff test on the public Cut Lab entry points and real OTIO SDK."""
import sys,tempfile,subprocess,shutil,wave,json
from pathlib import Path
from array import array
from math import sin,tau
from exchange import sdk

HERE=Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as td:
    base=Path(td)
    p=base/"图 声";p.mkdir()
    for n in ("red","blue"):shutil.copyfile(HERE/"qa-av"/(n+".mp4"),p/(n+".mp4"))
    wav=p/"sound.wav"
    with wave.open(str(wav),"wb") as h:
        h.setparams((2,2,48000,0,"NONE","not compressed"))
        raw=array('h')
        for i in range(96000):raw.extend([round(3000*sin(tau*i*218/48000)),round(2079*sin(tau*i*312/48000))])
        h.writeframes(raw.tobytes())
    t=dict(schema="cutlab-1",fps=30,revision=0,clips=[
        dict(id="R",asset="red.mp4",start=5,end=24,limit=120,locked=False),
        dict(id="B",asset="blue.mp4",start=4,end=45,limit=120,locked=False)])
    ap=dict(length=60,unit="frames",fps=30,cues=[
        dict(stem="music",media="sound.wav",source=0,at=0,length=60,fade_in=4,fade_out=19,gain_db=-1),
        dict(stem="effects",media="sound.wav",source=0,at=10,length=30,gain_db=-15.200000000000001),
        dict(stem="effects",media="sound.wav",source=10,at=20,length=30,fade_in=2,fade_out=3,gain_db=-4),
        dict(stem="effects",media="sound.wav",source=15,at=40,length=12,fade_in=1,fade_out=4,gain_db=-2.5)],
        duck=dict(ranges=[[3,13],[38,43]],attack=7,release=8,gain_db=-6.1))
    def engine(op,doc):
        a=p/"args.json";a.write_text(json.dumps(doc),encoding="utf8")
        return json.loads(subprocess.check_output([sys.executable,str(HERE/"engine.py"),str(p),op,str(a)]))
    engine("init",t)
    engine("edit",dict(base=0,audio_plan=ap,captions=[dict(start=10,end=31,text="光与声音。")]))
    receipt=engine("preview",dict(name="complete"))
    assert sorted(receipt["input_sha256"])==["blue.mp4","red.mp4","sound.wav"]
    assert "input_sha256" not in engine("preview",dict(name="piece",window=[0,33]))
    def exchange(proof,folder,ok,linked=False):
        q=subprocess.run([sys.executable,str(HERE/"exchange_tracks.py"),str(p),proof,str(folder)]+(["--linked-picture"] if linked else []),
                         text=True,capture_output=True,encoding="utf-8",timeout=120)
        assert (q.returncode==0)==ok,(q.returncode,q.stdout,q.stderr)
        return json.loads(q.stdout) if ok else q.stderr
    assert "full proof" in exchange("piece",base/"piece",False) and not (base/"piece").exists()
    dest=base/"handoff"
    rep=exchange("complete",dest,True)
    assert rep["video_clips"]==2 and rep["audio_lanes"]==3 and rep["audio_events"]==4 and rep["captions"]==1
    assert rep["inputs_verified"]==3
    from exchange_tracks import sdk_matches,raw_cue_table
    assert raw_cue_table(dest/"complete.otio")==dict(enumerate(ap["cues"])) and rep["raw_cues_exact"]==4
    q=ap["cues"][1]
    assert sdk_matches(dict(q,gain_db=-15.2),q)
    for change in [dict(gain_db=-15.20000000000001),dict(at=11),dict(source=False),dict(extra=1)]:
        assert not sdk_matches(dict(q,**change),q)
    assert "unused" in exchange("complete",dest,False)
    red=p/"red.mp4"
    src=red.read_bytes()
    red.write_bytes((p/"blue.mp4").read_bytes())
    err=exchange("complete",base/"picture-swapped",False)
    assert "source media changed since proof: red.mp4" in err and not (base/"picture-swapped").exists()
    red.write_bytes(src)
    old=wav.read_bytes()
    wav.write_bytes(old[:-1]+bytes([old[-1]^1]))
    err=exchange("complete",base/"sound-swapped",False)
    assert "source media changed since proof: sound.wav" in err and not (base/"sound-swapped").exists()
    wav.write_bytes(old)
    doc=p/"revisions"/"000001.json"
    d0=doc.read_bytes()
    doc.write_bytes(d0+b" ")
    assert "revision data changed" in exchange("complete",base/"changed-json",False)
    doc.write_bytes(d0)
    moved=base/"moved-with-unicode-字幕";dest.rename(moved)
    o=sdk()
    tl=o.adapters.read_from_file(str(moved/"complete.otio"))
    assert all((moved/item.media_reference.target_url).is_file() for item in tl.find_clips())
    assert "光与声音。" in (moved/"complete.srt").read_text(encoding="utf-8-sig")
    engine("edit",dict(base=1,captions=[]))
    assert "full proof" in exchange("complete",base/"stale",False)
    from PIL import Image
    Image.new("RGBA",(256,144),(0,0,80,90)).save(p/"overlay.png")
    z=[dict(start=0,end=21,text="第一幕")]
    en=[dict(start=3,end=20,text="First scene")]
    layers=[dict(id="text",asset="overlay.png",lane=4,at=8,length=44,source=0,opacity=.72,fade_in=3,fade_out=10),
            dict(id="alt",asset="blue.mp4",lane=2,at=32,length=20,source=45,cadence24=-1,crop_bp=[600,800,9400,9800],rect_bp=[2000,0,8000,7400])]
    ap['cues'][0].update(gain_points=[[0,-0.8],[9,-15.200000000000001],[35,0],[60,-7]])
    ap['cues'][2].update(source_subframe=919,fade_shape="equal_power",polarity=-1,
                         envelopes=[dict(length=62,offset=2,fade_in=17,fade_out=4,fade_shape='equal_power')])
    ap['cues'].append(dict(media='sound.wav',at=5,length=11,source=3,source_subframe=100,stem='remainder'))
    engine("edit",dict(base=2,audio_plan=ap,layers=layers,captions=None,caption_tracks=dict(zh=z,en=en),caption_mode='both',baked_ranges=[[0,2]]))
    record=engine("preview",dict(name="overlays"))
    assert record['languages']['zh']['count']==1 and record['languages']['en']['count']==1
    multi=exchange('overlays',base/'interop',True)
    assert multi['video_lanes']==3 and multi['overlays']==2 and multi['languages']==dict(zh=1,en=1)
    assert (base/'interop'/'overlays.en.srt').exists() and (base/'interop'/'overlays.zh.srt').exists()
    assert multi['picture_storage']=='self-contained'
    assert 'direct subfolder' in exchange('overlays',base/'outside',False,True)
    target=p/'linked'
    link=exchange('overlays',target,True,True)
    assert link['picture_storage']=='project-relative' and link['picture_assets']==3
    assert not list((target/'media').glob('*.mp4')) and not list((target/'media').glob('*.png'))
    assert len(list((target/'media').glob('*.wav')))==5
    assert link['max_pcm_error']==multi['max_pcm_error']
    tl=o.adapters.read_from_file(str(target/'overlays.otio'))
    alt=next(c for c in tl.video_tracks()[1] if c.name=='alt')
    assert alt.metadata['cutlab_handoff']['cadence24']==-1
    assert list(alt.metadata['cutlab_handoff']['crop_bp'])==layers[1]['crop_bp']
    assert list(alt.metadata['cutlab_handoff']['rect_bp'])==layers[1]['rect_bp']
    assert tl.metadata['cutlab_handoff']['picture_storage']=='project-relative'
    assert all((target/item.media_reference.target_url).is_file() for item in tl.find_clips())
    assert set(item.media_reference.target_url for tr in tl.video_tracks() for item in tr.find_clips())=={'../blue.mp4','../red.mp4','../overlay.png'}
    assert not list(p.glob('.handoff-*'))
    assert 'unused' in exchange('overlays',target,False,True)
    engine("edit",dict(base=3,caption_y=[[0,21,275]]))
    reuse=engine("preview",dict(name="moved",reuse_stems="overlays"))
    assert reuse['stems_verified_from']=="overlays" and len(reuse['stems_sha256'])==5
    assert reuse['stems']==record['stems'] and reuse['caption_y']==[[0,21,275]]
    assert not (p/'outputs'/'moved-stems').exists()
    linked=exchange('moved',p/'reused',True,True)
    assert linked['max_pcm_error']==multi['max_pcm_error']
    tl=o.adapters.read_from_file(str(p/'reused'/'moved.otio'))
    assert json.loads(tl.metadata['cutlab_handoff']['caption_y_json'])==[[0,21,275]]
    def refused(args,part):
        a=p/'args.json';a.write_text(json.dumps(args),encoding='utf8')
        r=subprocess.run([sys.executable,str(HERE/"engine.py"),str(p),'preview',str(a)],capture_output=True,text=True)
        assert r.returncode!=0 and part in r.stderr,(r.returncode,r.stderr)
        assert not (p/'outputs'/(args['name']+'.mp4')).exists()
    refused(dict(name='bad',reuse_stems='overlays',window=[0,51]),'full preview')
    refused(dict(name='bad',reuse_stems='../overlays'),'invalid name')
    import soundfile as sf
    wave_path=p/record['stems']/'effects.wav'
    with sf.SoundFile(wave_path,'r+') as f:
        f.seek(47033)
        f.write([[.25,.75]])
    refused(dict(name='bad',reuse_stems='overlays'),'stem differs')
    assert 'stems changed' in exchange('moved',p/'invalid',False,True)
    ap['cues'][0]['gain_db']=-42
    engine('edit',dict(base=4,audio_plan=ap))
    refused(dict(name='bad',reuse_stems='overlays'),'mix plan differs')
    # Return to the unchanged mix and verify that source clocks are preserved
    # exactly when ordinary OTIO readers ignore custom time effects.
    engine('edit',dict(base=5,restore=3))
    clocks=[90,91,91,91,93,94,95,96,100,104,108,112,114,115,116,117,118,119,119,119]
    setting={'target':'layer','index':1,'set':dict(cadence24=None,source=clocks[0],frame_map=clocks,grade_yuv=[1000,0,1170,-21,1120,13])}
    engine('adjust',dict(base=6,changes=[setting]))
    newproof=engine('preview',dict(name='timed'))
    assert newproof['rev']==7 and newproof['qa']['decoded_frames']==60
    from exchange_tracks import publish
    timed=p/'timed-otio'
    value=publish(p,'timed',timed,linked_picture=True,link_events=target/'media')
    assert value['mapped_layers']==1 and value['otio_overlay_clips']>2
    assert len(value['event_sha256'])==5 and value['event_storage']=='immutable-hardlinks'
    assert all((timed/k).samefile(target/k) for k in value['event_sha256'])
    reopened=o.adapters.read_from_file(str(timed/'timed.otio'))
    track=reopened.video_tracks()[1]
    timeline=[]
    for c in track.find_clips():
        a=int(c.source_range.start_time.value);b=int(c.duration().value)
        assert c.range_in_parent().start_time.value==32+len(timeline) and 0<=a<a+b<=120
        timeline.extend(range(a,a+b))
    assert timeline==clocks
    # Detect an event that has the right rate, length and filename but one wrong sample.
    forged=base/'wrong-events'
    shutil.copytree(target/'media',forged)
    with sf.SoundFile(forged/'a002.wav','r+') as bad:
        bad.seek(510);bad.write([[.333,.125]])
    try:publish(p,'timed',p/'wrong',linked_picture=True,link_events=forged)
    except ValueError as exc:assert 'cue PCM mismatch' in str(exc)
    else:raise AssertionError('swapped cue')
    assert not (p/'wrong').exists() and not list(p.glob('.handoff-*'))
    print(json.dumps(dict(ok=True,reopen=True,layered=multi,swapped_picture_sound_and_revision_rejected=True,**rep),ensure_ascii=True))
