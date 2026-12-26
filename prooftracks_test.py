"""CLI and MCP tests for a real cropped mix and a versioned text track."""
import json, subprocess, sys, tempfile, shutil
from pathlib import Path
from cutlab import ffmpeg

HERE=Path(__file__).resolve().parent
def output(*args):
    return subprocess.check_output([ffmpeg(), "-nostdin", "-v", "error", *map(str,args)])
def samples(p):
    return output("-i",p,"-f","f32le","-ac","2","-")
def check_709(p):
    q=subprocess.run([ffmpeg(),"-nostdin","-hide_banner","-i",str(p),"-vf","showinfo",
                      "-frames:v","1","-an","-f","null","-"],capture_output=True,check=True)
    assert all(k in q.stderr for k in (b"color_range:tv",b"color_space:bt709",
                                      b"color_primaries:bt709",b"color_trc:bt709")),q.stderr[-1800:]
def gray(p):
    return output("-i",p,"-vf","crop=500:80:70:255,format=gray","-f","rawvideo","-")
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp).resolve()/"有空格 project"
    root.mkdir()
    for s in ("red","blue"):
        shutil.copyfile(HERE/"qa-av"/(s+".mp4"),root/(s+".mp4"))
    def cli(op,opts=None,ok=True):
        payload=root/"input.json"
        payload.write_text(json.dumps(opts or {},ensure_ascii=False),encoding="utf8")
        cmd=[sys.executable,str(HERE/"engine.py"),str(root),op,str(payload)]
        if op=="init":cmd+=["--kind","film"]
        result=subprocess.run(cmd,capture_output=True,encoding="utf8",timeout=120)
        assert (result.returncode==0)==ok,(op,result.stderr,result.stdout)
        return json.loads(result.stdout) if ok else result.stderr
    def mcp(op,args):
        req=[dict(id=1,jsonrpc="2.0",method="initialize",params={}),
             dict(id=2,jsonrpc="2.0",method="tools/call",params={"name":op,"arguments":args})]
        p=subprocess.run([sys.executable,str(HERE/"engine.py"),str(root),"mcp"],
                 input="\n".join(map(json.dumps,req)),text=True,capture_output=True,check=True,timeout=90)
        item=json.loads(p.stdout.splitlines()[-1])["result"]
        assert not item.get("isError"),item
        return json.loads(item["content"][0]["text"])
    t=json.loads((HERE/"qa-av"/"timeline.json").read_text(encoding="utf8"))
    t["clips"]=[dict(t["clips"][0],id=f"s{i}",asset=("red" if i<6 else "blue")+".mp4",
                     start=i,end=i+10) for i in range(12)]
    assert cli("init",t)["rev"]==0
    plan=dict(unit="frames",fps=30,length=120,cues=[
        dict(stem="music",media="red.mp4",source=0,at=0,length=120,fade_in=45,fade_out=38,gain_db=-4),
        dict(stem="effects",media="blue.mp4",source=1,at=6,length=103,fade_in=25,fade_out=40,gain_db=-3),
        dict(stem="dialogue",media="blue.mp4",source=50,at=34,length=38,gain_db=-4)],
        duck={"ranges":[[30,55],[71,82]],"attack":13,"release":20,"gain_db":-8})
    caps=[dict(start=8,end=33,text="第二下。"),dict(start=42,end=62,text="I remember."),dict(start=74,end=108,text="晚安。")]
    assert mcp("edit",dict(base=0,audio_plan=plan,captions=caps))["rev"]==1
    assert cli("status",{"full":True})["audio_plan"]==plan
    assert mcp("status",{"full":True})["captions"]==caps
    full=cli("preview",dict(name="full"))
    lo,hi=21,91
    part=mcp("preview",dict(name="part",window=[lo,hi]))
    assert part["mix"]["samples"]==(hi-lo)*1600 and part["qa"]["decoded_frames"]==hi-lo
    for stem in ("dialogue","music","effects","mix-preview"):
        raw=samples(root/full["stems"]/(stem+".wav"))
        sliced=samples(root/part["stems"]/(stem+".wav"))
        assert len(raw)==120*1600*8 and len(sliced)==(hi-lo)*1600*8
        assert raw[lo*1600*8:hi*1600*8]==sliced,stem
    srt=(root/part["srt"]).read_text(encoding="utf-8-sig")
    assert "00:00:00,000 --> 00:00:00,400" in srt and "00:00:02,333" in srt and "第二下。" in srt
    frames=gray(root/part["output"])
    marked=[i for i in range(hi-lo) if max(frames[i*40000:(i+1)*40000])>132]
    expected=[i for i in range(hi-lo) if any(s["start"]<=lo+i<s["end"] for s in caps)]
    assert marked==expected,(marked,expected)
    clean=cli("preview",dict(name="clean",window=[lo,hi],burn_captions=False))
    assert not clean["burn_captions"] and max(gray(root/clean["output"]))<132
    for proof in (full,part,clean):
        check_709(root/proof["output"])
    assert "already exists" in cli("preview",dict(name="clean"),False)
    assert "approval" in cli("deliver",dict(name="fail"),False)
    assert "caption" in cli("edit",dict(base=1,captions=caps+caps),False)
    assert "plain text" in cli("edit",dict(base=1,captions=[dict(caps[0],text=r"{\p1}ASS")]),False)
    assert "30 fps" in cli("edit",dict(base=1,audio_plan=dict(plan,length=119)),False)
    seq=cli("status",dict(full=True))["timeline"]
    seq["clips"][0]["end"]=9
    assert "replacement audio_plan" in cli("edit",dict(base=1,timeline=seq),False)
    assert "replacement captions" in cli("edit",dict(base=1,timeline=seq,audio_plan=None),False)
    assert cli("edit",dict(base=1,audio_plan=None,captions=None))["rev"]==2
    assert cli("status")["audio_cues"]==0
    assert cli("edit",dict(base=2,restore=1))["rev"]==3
    assert cli("status",dict(full=True))["captions"]==caps
    assert cli("status",dict(full=True))["audio_plan"]==plan
    assert cli("edit",dict(base=3,audio_plan=None))["rev"]==4
    linked=cli("preview",dict(name="linked",window=[0,20]))
    assert linked["burn_captions"] and linked["qa"]["decoded_frames"]==20
    print(json.dumps(dict(ok=True, clips=12, exact_stems=4, tested_frames=len(expected),
          sampled_frames=hi-lo, source_frames=[lo,hi], methods=["CLI","MCP"], 
          full_audio_samples=full["mix"]["samples"],piece_audio_samples=part["mix"]["samples"],
          checks=["fade","duck","reaction","clean","stale tracks","invalid text","restore","film gate","linked","scored SDR colour tags"])))
