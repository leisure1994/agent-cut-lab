"""Dense edit regression with late windows, overlapping ducking and noninteger starts."""
import json,sys,tempfile
from pathlib import Path
import numpy as np, soundfile as sf
from mixdown import mixdown,compile_plan
from cutlab import validate
from engine import initialize,work

def run():
    n=48044
    length=n*1600
    with tempfile.TemporaryDirectory(prefix='tailmix-') as td:
        root=Path(td)
        xx=np.arange(3*48000,dtype='float64')
        data=np.stack([np.sin(xx*.03)*.1,np.cos(xx*.09)*.19],axis=1).astype('float32')
        sf.write(root/'s.wav',data,48000,subtype='FLOAT')
        item=lambda at,k,src=0,stem='effects':dict(stem=stem,media='s.wav',at=at,source=src,length=k,gain_db=-3)
        dense=[item(i*290,30) for i in range(160)]
        final=item(n-81,81,7,'music')
        final.update(fade_in=19,fade_out=17,gain_db=-6)
        dense.append(final)
        dense.append(item(n-51,50,30,'dialogue'))
        duck={'attack':3,'release':7,'gain_db':-10,'ranges':[[i*300,i*300+12] for i in range(34)]+[[n-66,n-43],[n-44,n-16]]}
        plan=dict(unit='frames',length=n,fps=30,cues=dense,duck=duck)
        lo=length-1600*79+123;hi=length-37
        receipt=mixdown(root,plan,root/'late',window_samples=(lo,hi))
        assert receipt['renderer']=='block-pcm' and receipt['samples']==hi-lo
        mix,sr=sf.read(root/'late'/'mix-preview.wav',dtype='float64')
        assert sr==48000 and mix.shape==(hi-lo,2)
        k=np.arange(lo,hi,dtype='int64')
        music_t=k-(n-81)*1600
        fades=np.minimum(1,np.minimum(music_t/(19*1600),((81*1600)-music_t)/(17*1600)))
        gain=np.ones(len(k))
        for a,b in duck['ranges'][-2:]:
            y=(k-a*1600)/4800+1;z=(b*1600-k)/11200+1
            gain=np.minimum(gain,1+(10**(-10/20)-1)*np.maximum(0,np.minimum(1,np.minimum(y,z))))
        target=data[music_t+7*1600].astype('float64')*(fades*gain*10**(-6/20))[:,None]
        m=(k>=(n-51)*1600)&(k<(n-1)*1600)
        target[m]+=data[k[m]-(n-51)*1600+30*1600]*10**(-3/20)
        error=float(abs(target-mix).max())
        assert error<1.e-7, error
        plan2=dict(unit="frames",fps=30,length=90,cues=[
            dict(media="s.wav",at=0,source=0,length=52,source_subframe=211,stem="remainder",fade_out=12,fade_shape="equal_power"),
            dict(media="s.wav",at=40,source=0,length=50,source_subframe=887,stem="dialogue",fade_in=12,fade_shape="equal_power")])
        sample=mixdown(root,plan2,root/"slip",window_samples=(41*1600+13,56*1600))
        y,_=sf.read(root/"slip"/"mix-preview.wav")
        x=np.arange(41*1600+13,56*1600)
        w=(np.pi*.5*np.clip((x-64000)/(12*1600),0,1))[:,None]
        truth=data[x+211]*np.cos(w)+data[x-64000+887]*np.sin(w)
        assert abs(truth-y).max()<1.e-7 and sample['stems']['remainder']==1
        tone=item(0,70,2,'dialogue')
        tone.update(source_subframe=1501,gain_db=-8,fade_in=15,fade_out=13,
                    envelopes=[dict(length=93,offset=7,fade_in=48,fade_out=42,fade_shape='equal_power'),
                               dict(length=72,offset=1,fade_in=2,fade_out=19)])
        full=dict(unit='frames',fps=30,length=70,cues=[tone])
        assert mixdown(root,full,root/'cascade')['renderer']=='block-pcm'
        x=np.arange(70*1600)
        k=x/1600
        direct=np.minimum(1,np.minimum(k/15,(70-k)/13))
        inherited=np.sin(np.pi*.5*np.minimum(1,np.minimum((k+7)/48,(86-k)/42)))
        inherited*=np.minimum(1,np.minimum((k+1)/2,(71-k)/19))
        target=data[x+2*1600+1501]*(direct*inherited*10**(-.4))[:,None]
        fullmix,_=sf.read(root/'cascade'/'mix-preview.wav')
        assert abs(target-fullmix).max()<2.e-8
        mixdown(root,full,root/'subset',window_samples=(6313,99500))
        subset,_=sf.read(root/'subset'/'dialogue.wav')
        assert np.array_equal(fullmix[6313:99500],subset)
        for bad in [None,[],[{}],tone['envelopes']*5,[dict(length=73,offset=4,fade_in=1)],
                    [dict(length=70,offset=True,fade_out=2)],[dict(length=70,offset=0,fade_in=20,fade_out=60)],
                    [dict(length=70,offset=0,fade_in=12,fade_shape='invalid')]]:
            try:compile_plan(root,dict(full,cues=[dict(tone,envelopes=bad)]))
            except ValueError:pass
            else:raise AssertionError('invalid ramp accepted')
        for val in (True,-1,1600,17.7):
            plan2['cues'][0]['source_subframe']=val
            try:compile_plan(root,plan2)
            except ValueError:pass
            else:raise AssertionError("bad subframe accepted")
        # Read a partial window intersecting only silence, and test truncation away from this window.
        short=mixdown(root,plan,root/'space',window_samples=(70*1600,80*1600))
        z,_=sf.read(root/'space'/'mix-preview.wav')
        assert not np.any(z)
        dense[0]['source']=80
        try:compile_plan(root,plan)
        except ValueError as exc:assert 'shorter' in str(exc)
        else:raise AssertionError('missed truncation outside the preview')
        tl={'schema':'cutlab-1','revision':0,'fps':30,'clips':[
            dict(id='e'+str(i),asset='media/s.mp4',start=0,end=300 if i<160 else 44,limit=300,locked=False) for i in range(161)]}
        validate(tl)
        print(json.dumps(dict(kind='synthetic regression only',frames=n,cuts=len(tl['clips']),cues=len(dense),
                         window=[lo,hi],max_error=error,checked=hi-lo,silence=True,source_bounds=True)))
if __name__=='__main__':run()