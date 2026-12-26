"""Public CLI / decoded audio tests; no fixtures or models to download."""
from array import array
import json,math,subprocess,sys,tempfile,wave
from pathlib import Path
from mixdown import RATE,run
SCRIPT=Path(__file__).with_name('mixdown.py')
def tone(path,freq,seconds,level=.32):
    a=array('h')
    for i in range(round(RATE*seconds)):
        v=round(32767*level*math.sin(i*math.tau*freq/RATE));a.extend((v,v))
    with wave.open(str(path),'wb') as w:
        w.setparams((2,2,RATE,0,'NONE','not compressed'));w.writeframes(a.tobytes())
def audio(path):
    from cutlab import ffmpeg
    a=array('f');a.frombytes(subprocess.check_output([ffmpeg(),'-v','error','-i',str(path),'-f','f32le','-c:a','pcm_f32le','-']))
    return a[::2]
def mag(a,freq,at,d=.05):
    part=a[round(at*RATE):round((at+d)*RATE)]
    return 2*abs(sum(v*complex(math.cos(i*freq*math.tau/RATE),math.sin(i*freq*math.tau/RATE)) for i,v in enumerate(part)))/len(part)
def eq(a,b,atol=.003):assert abs(a-b)<atol,(a,b)
def main():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        for name,freq,sec in [('music',440,2.5),('dialogue',600,1.5),('effects',900,1)]:
            tone(root/f'{name}.wav',freq,sec)
        run('-f','lavfi','-i','color=s=64x64:r=30','-i',root/'dialogue.wav','-c:v','libx264','-c:a','aac','-shortest',root/'dialogue.mp4')
        def invoke(p,name='test'):
            (root/'plan.json').write_text(json.dumps(p),encoding='utf8')
            return subprocess.run([sys.executable,str(SCRIPT),str(root),str(root/'plan.json'),str(root/name)],capture_output=True,text=True)
        p={'unit':'frames','fps':30,'length':60,'cues':[
            {'stem':'dialogue','media':'dialogue.mp4','at':15,'source':3,'length':30,'gain_db':-6},
            {'stem':'music','media':'music.wav','at':0,'source':0,'length':60},
            {'stem':'effects','media':'effects.wav','at':22,'source':4,'length':12,'gain_db':-6,'fade_in':3,'fade_out':3},
            {'stem':'effects','media':'effects.wav','at':49,'source':10,'length':3,'gain_db':-12}],
            'duck':{'ranges':[[15,45]],'attack':3,'release':6,'gain_db':-12}}
        result=invoke(p)
        assert result.returncode==0,result.stderr
        receipt=json.loads(result.stdout)
        for name in ['music','dialogue','effects','mix-preview']:
            assert len(audio(root/'test'/f'{name}.wav'))==2*RATE
        m=audio(root/'test'/'music.wav');s=audio(root/'test'/'effects.wav');d=audio(root/'test'/'dialogue.wav');a=audio(root/'test'/'mix-preview.wav')
        eq(mag(m,440,.10),.3199);eq(mag(m,440,.75),.3199*10**(-12/20));eq(mag(m,440,1.75),.3199)
        assert min(mag(m,440,.10),.23)>mag(m,440,.43)>mag(m,440,.75)
        eq(mag(d,600,.2),0);eq(mag(d,600,.80),.32*10**(-6/20),.03);eq(mag(d,600,1.7),0)
        assert mag(s,900,.74)<mag(s,900,.87)
        assert mag(s,900,1.09)<mag(s,900,.87)
        eq(mag(s,900,1.65),.32*10**(-12/20))
        eq(mag(a,440,.85),mag(m,440,.85));eq(mag(a,600,.85),mag(d,600,.85));eq(mag(a,900,.85),mag(s,900,.85))
        assert max(abs(v-x-y-z) for v,x,y,z in zip(a,m,d,s))<1e-6
        assert receipt['metrics']['integrated_lufs'] is not None and receipt['metrics']['true_peak_dbtp'] is not None
        assert invoke(p).returncode==2 # does not overwrite
        def bad(p0,name,expect):
            r=invoke(p0,name);assert r.returncode==2 and expect in r.stderr,(r.returncode,r.stderr)
            assert not (root/name).exists()
        q=json.loads(json.dumps(p));q['cues'][0]['source']=50;bad(q,'too-short','source audio shorter')
        q=json.loads(json.dumps(p));q['cues'][0]['at']=31;bad(q,'overflow','cue exceeds')
        q=json.loads(json.dumps(p));q['cues'][0]['media']='../dialogue.mp4';bad(q,'outside','relative path')
        q=json.loads(json.dumps(p));q['duck']['ranges']=[[1,61]];bad(q,'bad-duck','outside timeline')
        q=json.loads(json.dumps(p));q['cues'][2]['fade_in']=10;bad(q,'bad-fade','fades overlap')
        q={'length':1,'cues':[{'stem':'effects','media':'effects.wav','at':0,'source':7,'length':1}]}
        edge=invoke(q,'one-sample');assert edge.returncode==0,edge.stderr
        assert len(audio(root/'one-sample'/'mix-preview.wav'))==1
        print(json.dumps({'duration_samples':len(a),'duck_measured_db':round(20*math.log10(mag(m,440,.75)/mag(m,440,.10)),3),'metrics':receipt['metrics'],'checks':21},indent=2))
if __name__=='__main__':main()

