"""Local end-to-end reconform. Checks trims, source cadence, overlap gain, lock, and proof mismatches."""
from pathlib import Path
import copy, tempfile,shutil,math
import numpy as np,soundfile as sf
from reconform import run,inherit,lift,read
from engine import initialize,work,digest,head,saved
P=Path(__file__).resolve().parent
def invalid(f):
    try:f()
    except (ValueError,FileExistsError):return
    raise AssertionError('invalid reconform accepted')
with tempfile.TemporaryDirectory() as td:
    base=Path(td).resolve();donor=base/'long';target=base/'short';out=base/'new'
    a=np.arange(120*1600)
    wave=np.stack((.07*np.sin(a*.03),.15*np.cos(a*.12)),axis=1).astype('float32')
    for root in (donor,target):
        root.mkdir()
        for f in ['red.mp4','blue.mp4']:shutil.copyfile(P/'qa-av'/f,root/f)
        # Reuse the same source files, including optional RIFF timestamps.
        # Separately encoded float WAVs can have byte-different PEAK chunks.
        if root==donor:
            sf.write(root/'speech.wav',wave,48000,subtype='FLOAT')
            sf.write(root/'bed.wav',-wave,48000,subtype='FLOAT')
        else:
            for name in ('speech.wav','bed.wav'):shutil.copyfile(donor/name,root/name)
    def init(root,trim,n,cues,layers):
        tl=dict(schema='cutlab-1',fps=30,revision=0,clips=[dict(id='c',asset='red.mp4',start=trim,end=trim+n,limit=120,locked=True)])
        initialize(root,tl,'film')
        plan=dict(unit='frames',fps=30,length=n,cues=cues)
        assert work(root,'edit',dict(base=0,layers=layers,audio_plan=plan,caption_tracks={'zh':[dict(start=1,end=n-1,text='好')],'en':[]}))['rev']==1
        proof=work(root,'preview',dict(name='baseline'))
        return dict(proof='baseline',base_sha256=proof['revision_sha256'])
    def ev(a,n,stem='remainder',s=0,**kw):return dict(at=a,length=n,media='bed.wav' if stem=='remainder' else 'speech.wav',
                                                      source=s,stem=stem,**kw)
    layer=dict(id='src',asset='blue.mp4',source=8,at=2,lane=2,length=48,cadence24=0)
    r1=init(donor,0,54,[ev(0,17),ev(17,37,s=17),ev(0,32,'music',3,fade_in=20,fade_out=10,source_subframe=1201,gain_db=-3),
                        ev(13,9,'dialogue',2,source_subframe=71,fade_in=1)], [layer])
    r2=init(target,9,30,[ev(0,30,gain_db=-5,fade_in=3,fade_out=12,fade_shape='equal_power'),
                 ev(5,9,'dialogue',2,source_subframe=71,fade_in=1,gain_db=-4),ev(10,20,'effects',12)],[])
    req=dict(donor=r1,target=r2,picture={'c':[9,39]},audio=[[0,8,38]],overrides=[[1,0,3]])
    # Picture sees source frames 9..38. The sound edit starts one frame earlier.
    for bad in [dict(overrides=[[1,0,2]]),dict(audio=[]),dict(audio=[[0,8,37]]),dict(audio=[[0,8,38]]*2),
                dict(picture={'c':[8,38]}),dict(target=dict(r2,base_sha256='a'*64)),dict(overrides=[[1,0,3]]*2)]:
        invalid(lambda:run(donor,target,dict(req,**bad),out,linked=True))
        assert not out.exists()
    result=run(donor,target,req,out,linked=True)
    assert result['rev']==1 and result['layers']==1 and result['events']==5 and not result['gaps']
    d=head(out);layer=d['layers'][0];assert layer['at']==0 and layer['source']==15 and layer['length']==30 and layer['cadence24']==0
    assert d['timeline']['clips'][0]['locked'] and d['caption_tracks']==head(target)['caption_tracks']
    assert (out/'edit/red.mp4').samefile(target/'red.mp4') and head(target)['rev']==1
    plan=d['audio_plan']['cues'];assert plan[3]['gain_db']==-4 and plan[4]['stem']=='effects'
    assert len(plan[2]['envelopes'])==2 and plan[2]['source']==11 and plan[2]['length']==24
    invalid(lambda:run(donor,target,req,out))
    info=work(out,'preview',dict(name='proof',window=[4,26]))
    assert info['qa']['decoded_frames']==22
    audio=out/info['stems']
    zz,_=sf.read(audio/'music.wav')
    i=np.arange(4*1600,26*1600)
    k=i/1600
    aa=(np.sin(np.pi/2*np.clip((30-k)/12,0,1))*np.clip((24-k)/10,0,1)*np.clip((k+8)/20,0,1))*10**(-8/20)
    assert abs(zz-wave[11*1600+1201+i]*aa[:,None]).max()<1.e-7
    invalid(lambda:work(out,'adjust',dict(base=1,changes=[dict(target='sound',index=2,set=dict(length=26))])))
    assert head(out)['rev']==1 and digest(saved(target,1))==r2['base_sha256']
    other=base/'copy';assert run(donor,target,req,other)['media']=='copied'
    assert not (other/'edit/red.mp4').samefile(target/'red.mp4')
    from reconform import preserve_target
    part=dict(donor=r1,target=r2,picture={'c':[9,39]},mode='picture_only')
    invalid(lambda:run(donor,target,dict(part,overrides=[]),base/'ambiguous'))
    invalid(lambda:run(donor,target,dict(part,mode='implicit'),base/'implicit'))
    invalid(lambda:run(donor,target,dict(part,picture={'c':[9,37]}),base/'length'))
    old=head(target)
    sound=dict(old['audio_plan'],cues=old['audio_plan']['cues']+[ev(0,29,'music',1,gain_db=-5)],duck=dict(ranges=[[6,22]],gain_db=-5,attack=3,release=2))
    title=dict(id='title_H',asset='red.mp4',source=10,lane=2,at=4,length=18,fade_out=4,opacity=.74)
    work(target,'edit',dict(base=1,layers=[title],audio_plan=sound))
    check_audio=work(target,'preview',dict(name='art'))
    part['target']=dict(proof='art',base_sha256=check_audio['revision_sha256'])
    invalid(lambda:run(donor,target,dict(req,target=part['target']),base/'unrequested'))
    art=base/'trailer'
    result=run(donor,target,part,art,linked=True)
    state=head(art)
    assert result['layers']==2 and result['events']==len(sound['cues'])
    assert state['layers'][0]==dict(layer,at=0,id='relayer_0000',source=15,length=30,asset='mapped/blue.mp4')
    assert state['layers'][1]==dict(title,lane=3,asset='edit/red.mp4')
    assert state['audio_plan']==dict(sound,cues=[dict(c,media='edit/'+c['media']) for c in sound['cues']])
    assert state['caption_tracks']==old['caption_tracks']
    cooked=work(art,'preview',dict(name='proof'))
    for bus in ('mix-preview','remainder','dialogue','music','effects'):
        a=target/check_audio['stems']/(bus+'.wav');b=art/cooked['stems']/(bus+'.wav')
        x,sr=sf.read(a,dtype='float32')
        y,s=sf.read(b,dtype='float32')
        assert x.shape==y.shape==(48000,2) and sr==s==48000 and np.array_equal(x,y),(bus,float(abs(x-y).max()))
        raw,derived=a.read_bytes(),b.read_bytes()
        if raw!=derived:
            assert len(raw)==len(derived) and raw[raw.index(b'data'):] == derived[derived.index(b'data'):]
            print('WAV metadata only',bus,[i for i,(s,t) in enumerate(zip(raw,derived)) if s!=t][:24])
    assert read(art/'reconform.json')['mode']=='picture_only'
    invalid(lambda:preserve_target(head(donor),dict(head(target),layers=[dict(title,lane=8)]),part['picture'],lambda a,b:True,lambda who,path:path))
    assert head(target)['rev']==2 and head(donor)['rev']==1
    (target/'bed.wav').write_bytes(b'different')
    invalid(lambda:run(donor,target,part,base/'moved'))
    print('PASS separate linked/copied projects, exact source clocks, inherited fades, locks, preserved title stack and ducking, stale or corrupted media')