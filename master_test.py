
import json, sys, tempfile, time, shutil
from pathlib import Path
from engine import work, initialize
r0=Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as dr:
    r=Path(dr)
    shutil.copyfile(r0/"qa-av"/"red.mp4",r/"red.mp4")
    shutil.copyfile(r0/"qa-av"/"blue.mp4",r/"blue.mp4")
    count=46 if "--long" in sys.argv else 3
    clips=[dict(id="s"+str(i),asset=("red.mp4" if i%2 else "blue.mp4"),start=(1 if i==0 else 0),end=120,limit=120,locked=False) for i in range(count)]
    t=dict(schema="cutlab-1",revision=0,fps=30,clips=clips)
    initialize(r,t,"trailer")
    before=time.monotonic()
    cut=work(r,"deliver",{"name":"verified","size":"preview" if "--long" in sys.argv else "hd"})
    assert cut["window"]==[0,count*120-1]
    assert cut["qa"]["decoded_audio"]
    print(json.dumps({"seconds":round(time.monotonic()-before,3),"scenes":count,**cut}))

