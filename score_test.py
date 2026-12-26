"""The same passage must null against an inverted cue and survive cuts and arbitrary window seeks."""
from pathlib import Path
import json,shutil,tempfile,copy
import numpy as np,soundfile as sf
from score import inspect_score
from streammix import curve
from mixdown import compiled_envelopes,compile_plan
from engine import initialize,work,head
from reconform import lift
from exchange_tracks import envelope,sdk_matches
P=Path(__file__).resolve().parent
def invalid(call):
    try:call()
    except ValueError:return
    raise AssertionError('invalid change accepted')
with tempfile.TemporaryDirectory() as td:
    root=Path(td).resolve()
    for k in ('red.mp4','blue.mp4'):shutil.copyfile(P/'qa-av'/k,root/k)
    x=np.arange(1600*140)
    wave=np.stack((.21*np.sin(.17*x),.11*np.cos(.06*x)),axis=1).astype('float32')
    sf.write(root/'w.wav',wave,48000,subtype='FLOAT')
    clips=[dict(id='c'+str(i),asset='red.mp4' if i%2 else 'blue.mp4',start=2,end=32,limit=120,locked=False) for i in range(4)]
    initialize(root,dict(schema='cutlab-1',fps=30,revision=0,clips=clips),'film')
    assert work(root,'audio_check',{})['mode']=='picture_linked'
    mp=[[0,-6.25],[17,-2],[39,-7],[86,0],[117,-20]]
    cue=dict(at=0,length=120,media='w.wav',source=7,source_subframe=919,stem='music',gain_points=mp,
             fade_in=7,fade_out=2,fade_shape='equal_power',gain_db=-2)
    plan=dict(unit='frames',fps=30,length=120,cues=[cue,dict(cue,stem='effects',polarity=-1)])
    for change in [dict(gain_points=z) for z in (None,[],[[0,1]],[[0,1],[0,2]],[[0,0],[2,0],[1,1]],
            [[0,0],[121,1]],[[1,0],[60,19]],[[0,-97],[30,-12]],[[0,0],[True,0]],[[0,False],[10,0]],
            [[0,float('nan')],[60,0]],[[0,0],[60,'+1']],[[0,0],[60,1,2]],[[0,0]]*129)]+[
             dict(polarity=z) for z in (True,0,-2,1.0,'-1')]:
        invalid(lambda:compile_plan(root,dict(plan,cues=[dict(cue,**change)])))
    work(root,'edit',dict(base=0,audio_plan=plan))
    first=work(root,'audio_check',dict(base=1))
    assert first['picture_cuts']==first['single_event_cuts_bridged']==3 and first['events'][0]['gain_points']==5
    assert first['source_clock_changes']==0 and first['music_frames']==120
    valid=work(root,'preview',dict(name='full'))
    q=root/valid['stems']
    music=sf.read(q/'music.wav',dtype='float32')[0]
    assert not sf.read(q/'mix-preview.wav',dtype='float32')[0].any()
    assert np.array_equal(-music,sf.read(q/'effects.wav',dtype='float32')[0])
    t=np.arange(0,120*1600)/1600.
    gain=10**((-2+np.interp(t,*zip(*mp)))/20)
    gain*=np.sin(np.pi*.5*np.minimum(1.,t/7))*np.sin(np.pi*.5*np.minimum(1.,(120-t)/2))
    assert np.max(abs(wave[7*1600+919:127*1600+919]*gain[:,None]-music))<4.e-8
    partial=work(root,'preview',dict(name='excerpt',window=[19,116]))
    assert np.array_equal(sf.read(root/partial['stems']/'music.wav',dtype='float32')[0],music[19*1600:116*1600])
    assert np.array_equal(envelope(np,cue,len(music),None),gain.astype('float32'))
    assert sdk_matches(cue,cue) and not sdk_matches(dict(cue,gain_points=mp[:-1]),cue)
    # Trim through two simultaneous nonlinear ramps with independent clocks.
    parent=dict(source=15,length=70,at=1,gain_points=[[0,-4],[35,-2],[48,0]],polarity=-1)
    child=lift(cue,parent,lambda s:s)
    assert child['polarity']==-1 and child['gain_points'][0][0]==0 and child['gain_points'][-1][0]==70
    assert np.max(np.abs(envelope(np,child,70*1600,None)+gain[15*1600:85*1600]*10**(np.interp(t[:70*1600],*zip(*parent['gain_points']))/20)))<4.e-8
    bad=dict(base=1,changes=[dict(target='sound',index=0,set=dict(gain_points=[[0,0],[0,-1]]))])
    invalid(lambda:work(root,'adjust',bad))
    assert head(root)['rev']==1
    ch=dict(base=1,base_sha256=first['base_sha256'],changes=[dict(target='sound',index=0,set=dict(gain_points=[[0,-3],[110,0]]))])
    proof=work(root,'audition',dict(ch,name='hear',window=[8,27]))
    assert head(root)['rev']==1 and proof['window']==[8,27]
    assert work(root,'adjust',ch)['rev']==2
    invalid(lambda:work(root,'adjust',ch))
    assert work(root,'adjust',dict(base=2,changes=[dict(target='sound',index=0,set=dict(gain_points=None))]))['rev']==3
    assert 'gain_points' not in head(root)['audio_plan']['cues'][0]
    def m(a,b,s,**kw):return dict(stem='music',media='w.wav',at=a,length=b-a,source=s,**kw)
    testplan=dict(plan,cues=[m(0,30,4),m(30,60,34,fade_in=3),m(60,86,7,source_subframe=52),
                        m(80,103,9),m(106,110,35),m(110,120,39)])
    work(root,'edit',dict(base=3,audio_plan=testplan))
    result=work(root,'audio_check',dict(limit=2))
    assert result['adjacent_same_asset_jumps']==1 and result['source_clock_changes']==2 and result['gain_joins_to_review']==1
    assert result['music_gap_examples']==[[103,106]] and result['single_event_cuts_bridged']==1 and result['music_overlaps']==1
    assert result['next_offset']==2 and result['events'][1]['join']=='continuous_clock'
    row=work(root,'audio_check',dict(base=4,offset=2,limit=1))['events'][0]
    assert row['clock_delta_samples']==-57*1600+52 and row['join']=='source_jump'
    assert work(root,'audio_check',dict(window=[50,60]))['events'][0]['source_samples_48k']==[54*1600,64*1600]
    for args in [dict(base=1),dict(limit=0),dict(offset=3),dict(window=[15,121]),dict(offset=10,base=4),dict(extra=True)]:
        invalid(lambda:work(root,'audio_check',args))
    print('PASS 120 frames, 3 picture cuts, continuous PCM, irregular windows, sample polarity null, dB ramps, overlaps, warnings, revision guards, audition and adjust')

    # A carried mixed bed can skip 226 frames while the score bus stays continuous.
    paired=dict(plan,cues=[dict(m(0,60,0),stem='remainder'),dict(m(53,120,279),stem='remainder'),
                    dict(m(53,120,0),stem='remainder',polarity=-1),m(0,120,0)])
    cr=inspect_score(dict(head(root),audio_plan=paired),{'window':[10,78]})
    assert cr['adjacent_same_asset_jumps']==0 and cr['carried_mix']['source_jump_count']==1
    info=cr['carried_mix']['examples'][0]
    assert info['source_jump_samples']==361600 and info['overlap_frames']==7 and info['picture_edits']==[60]
    invalid(lambda:work(root,'audio_check',dict(base=4,base_sha256='0'*64)))
    # Synthesized signal, independent frequency-domain reference. High density noise
    # in two independent channels exposes sign errors and discontinuities at every block.
    from streammix import read_span
    from exchange_tracks import pcm_event
    from score import _estimate
    from engine import digest
    rng=np.random.default_rng(1138)
    n=240000
    x=rng.normal(size=(n,2))*.057
    bins=np.fft.rfftfreq(n)[:,None]
    binsignal=np.fft.rfft(x,axis=0)
    binsignal[bins[:,0]>.41]=0.
    x=np.fft.irfft(binsignal,n=n,axis=0).astype('float32')
    d=.2177
    z=np.fft.irfft(binsignal*np.exp(-2j*np.pi*d*bins),n=n,axis=0).astype('float32')
    sf.write(root/'bed.wav',z,48000,subtype='FLOAT')
    sf.write(root/'raw.wav',x,48000,subtype='FLOAT')
    s=dict(at=0,length=120,media='raw.wav',source=3,source_subframe=1,stem='remainder',polarity=-1)
    raw=dict(s,media='bed.wav',polarity=1)
    base_plan=dict(unit='frames',fps=30,length=120,cues=[raw,s])
    for v in (True,False,None,[],.50001,-.501,float('inf'),float('nan'),'0.1'):
        invalid(lambda:compile_plan(root,dict(base_plan,cues=[dict(s,delay_samples=v)])))
    invalid(lambda:compile_plan(root,dict(base_plan,cues=[dict(raw,delay_samples=d)])))
    work(root,'edit',dict(base=4,audio_plan=base_plan))
    opts=dict(base=5,window=[0,120],phase_pairs=[[0,1]])
    invalid(lambda:work(root,'audio_check',opts))
    proof=work(root,'preview',dict(name='Source'))
    mark=root/'source-integrity.json'
    mark.write_text(json.dumps(dict(schema='cutlab-source-integrity-1',proof='Source',receipt_sha256=digest(root/'receipts/Source.json'))),'utf8')
    rep=work(root,'audio_check',opts)
    item=rep['phase']['measurements'][0]
    assert item['decision']=='audition' and item['high_band_change_db'] < -40,item
    assert abs(item['fit']['delay_samples']-d)<.0006
    assert 'delay_samples' not in head(root)['audio_plan']['cues'][1]
    for pairs in (None,[],[1],[[]],[[1,0]],[[False,1]],[[0,1],[0,1]],[[0,-1]],[[0,2]]):
        invalid(lambda:work(root,'audio_check',dict(opts,phase_pairs=pairs)))
    for args in (dict(base=5,phase_pairs=[[0,1]]),dict(window=[0,120],phase_pairs=[[0,1]])):
        invalid(lambda:work(root,'audio_check',args))
    for bad in (np.zeros_like(z),rng.normal(size=x.shape)*.04):
        assert _estimate(np,bad,x)['state']!='measured'
    tone=np.column_stack([np.sin(np.arange(n)*.5*np.pi)]*2)
    assert _estimate(np,tone,tone)['state']!='measured'
    backwards=_estimate(np,x,z)
    assert backwards['state']=='measured'and abs(backwards['delay_samples']+d)<.001
    request=rep['phase']['proposed_adjust']
    work(root,'listen',dict(request,name='Check',window=[5,105],compare=True))
    assert head(root)['rev']==5
    assert work(root,'adjust',request)['rev']==6
    report=work(root,'audio_check',dict(opts,base=6))
    assert report['phase']['proposed_adjust']is None
    assert report['phase']['measurements'][0]['decision']=='aligned_within_tolerance'
    assert work(root,'tracks',dict(base=6,window=[2,4],targets=['sound']))['events'][1]['event']['delay_samples']==item['fit']['delay_samples']
    work(root,'listen',dict(base=6,name='Whole',window=[0,120]))
    full_z=sf.read(root/'outputs/listen-Whole/current.wav',dtype='float32')[0]
    listen_z=sf.read(root/'outputs/listen-Check/after.wav',dtype='float32')[0]
    assert np.array_equal(full_z[8000:168000],listen_z)
    assert np.max(abs(full_z))<.00012,np.max(abs(full_z))
    cue=head(root)['audio_plan']['cues'][1]
    pcm_event(sf,np,root,cue,None,root/'event.wav')
    pcm_event(sf,np,root,cue,None,root/'event.wav',compare=True)
    individual=sf.read(root/'event.wav',dtype='float32')[0]
    assert np.array_equal(full_z,individual+z[4801:4801+192000])
    # Verify the FIR halos at file edges, at mix block boundaries, and after a trim.
    for frac in (-.5,0,.2177,.5):
        settings=compiled_envelopes(dict(s,delay_samples=frac),1600)
        def get(a,b):return read_span(sf,np,root/'raw.wav',a,b-a,settings)
        for a,b,c0 in [(0,201,2400),(94236,96000,103978),(n-2197,n-1,n)]:
            assert np.array_equal(get(a,c0),np.concatenate((get(a,b),get(b,c0))))
        if frac==0:assert np.array_equal(x[:10000],get(0,10000))
    assert work(root,'adjust',dict(base=6,changes=[dict(target='sound',index=1,set=dict(delay_samples=None))]))['rev']==7
    assert 'delay_samples' not in head(root)['audio_plan']['cues'][1]
    sf.write(root/'raw.wav',x*.5,48000,subtype='FLOAT')
    invalid(lambda:work(root,'audio_check',dict(opts,base=7)))
    print('PASS phase fitting, 226-frame carried source jump, independent sinc reference, exact listen/solo/OTIO render, no-op bypass and guards')
