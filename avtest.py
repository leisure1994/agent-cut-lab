import array,copy,json,math,subprocess,sys
from pathlib import Path
from avcore import prepare,render
from cutlab import ffmpeg

def file(ff,*args):
    return subprocess.check_output([ff,"-nostdin","-v","error",*map(str,args)],timeout=120)

def amplitude(audio,hz,a,b):
    s=int(a*48000); e=int(b*48000)
    w=2*math.pi*hz/48000
    x=sum(audio[i]*math.sin(w*i) for i in range(s,e)); y=sum(audio[i]*math.cos(w*i) for i in range(s,e))
    return 2*math.hypot(x,y)/(e-s)

def main(root):
    root.mkdir(); ff=ffmpeg()
    for name,freq in (("red",440),("blue",660),("black",880)):
        file(ff,"-f","lavfi","-i",f"color={name}:s=640x360:r=30","-f","lavfi","-i",f"sine=f={freq}:r=48000",
             "-t","4","-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac",root/(name+".mp4"))
    t={"schema":"cutlab-1","revision":0,"fps":30,"clips":[dict(id="A",asset="red.mp4",start=0,end=120,limit=120,locked=False)]}
    p={"base":0,"assets":{"B":["blue.mp4",120],"M":["black.mp4",120]},
       "ops":[["cover",30,90,"B",0],["music","M",0,0.22],["duck",[[45,75]],6,9,0.20]]}
    def put(n,v): (root/n).write_text(json.dumps(v,indent=2),encoding="utf8")
    def rejected(t0,p0):
        try: prepare(t0,p0)
        except ValueError: return True
        return False
    put("timeline.json",t); put("edit.json",p)
    ref=copy.deepcopy(t)
    locked=copy.deepcopy(t); locked["clips"][0]["locked"]=True
    assert rejected(locked,p)
    stale=copy.deepcopy(p); stale["base"]=1
    assert rejected(t,stale)
    overlap=copy.deepcopy(p); overlap["ops"].append(["cover",50,100,"B",0])
    assert rejected(t,overlap)
    implausible=copy.deepcopy(p); implausible["ops"][0][-1]=92
    assert rejected(t,implausible)
    drift=copy.deepcopy(p); drift["ops"][-1][1]=[[45,125]]
    assert rejected(t,drift)
    out=root/"preview.mp4"
    result=render(t,p,root,out)
    assert ref==t
    assert result=={"frames":120,"picture_segments":3,"primary_audio_segments":1,"separate_bgm":True,"duck":True}
    raw=file(ff,"-i",out,"-map","0:v:0","-vf","scale=1:1","-pix_fmt","rgb24","-f","rawvideo","-")
    assert len(raw)==360
    for i in range(120):
        r,g,b=raw[3*i:3*i+3]
        assert (b>r+80) if 30<=i<90 else (r>b+80)
    pcm=array.array("h"); pcm.frombytes(file(ff,"-i",out,"-map","0:a:0","-ac","1","-ar","48000","-f","s16le","-"))
    if sys.byteorder=="big": pcm.byteswap()
    windows=((0.35,0.75),(1.72,2.08),(3.1,3.5))
    d=[amplitude(pcm,440,a,b) for a,b in windows]
    b=[amplitude(pcm,880,a,b) for a,b in windows]
    leaked=max(amplitude(pcm,660,a,b) for a,b in windows)
    duck_db=20*math.log10(b[1]/b[0])
    assert max(d)/min(d)<1.04
    assert -15.0<duck_db< -12.5 and 0.95<b[2]/b[0]<1.05
    assert leaked<0.02*min(d)
    result.update(cover_interval=[30,90],duck_delta_db=round(duck_db,2),dialogue_level_variation_db=round(20*math.log10(max(d)/min(d)),2),overlay_audio_leak_under_2_percent=True,base_unchanged=True,negative_checks=5)
    put("QA-result.json",result);print(json.dumps(result,indent=2))
if __name__=="__main__":main(Path(sys.argv[1]).resolve())
