"""End-to-end workspace through CLI and real local stdio JSON-RPC."""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE=Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as d:
    base=Path(d)
    r=base/"project";r.mkdir()
    for stem in ("red","blue","black"): shutil.copyfile(HERE/"qa-av"/(stem+".mp4"),r/(stem+".mp4"))
    def write(n,o):
        p=base/(n+".json");p.write_text(json.dumps(o),encoding="utf8");return p
    def cli(action,p=None,ok=True,kind=None):
        args=[sys.executable,str(HERE/"engine.py"),str(r),action]
        if p is not None:args+=[str(p)]
        if kind:args+=["--kind",kind]
        q=subprocess.run(args,encoding="utf8",capture_output=True,timeout=60)
        assert (q.returncode==0)==ok,(args,q.stdout,q.stderr)
        return json.loads(q.stdout) if ok else q.stderr
    t=json.loads((HERE/"qa-av"/"timeline.json").read_text(encoding="utf8"))
    cli("init",write("timeline",t),kind="film")
    assert cli("status")["rev"]==0
    assert cli("inspect")["counts"]["short_at_edge"]==0
    assert "threshold" in cli("inspect",write("bad_inspect",{"short_frames":False}),ok=False)
    assert "window" in cli("inspect",write("bad_window",{"window":[0,121]}),ok=False)
    from inspect_edit import report
    probe=dict(t,clips=[dict(t['clips'][0],id=str(j),start=a,end=b) for j,(a,b) in enumerate([(0,20),(20,23),(23,43),(49,54),(54,87)])])
    result=report(dict(rev=0,timeline=probe,caption_tracks={'en':[dict(start=0,end=10,text='This line is too long.')],'zh':[]}),{})
    assert result['short_at_edge'][0]['id']=='3' and result['short_in_source'][0]['id']=='1'
    assert result['caption_flags'][0]['reason']==['short','dense']
    assert cli("status")["rev"]==0
    assert "approval" in cli("deliver",write("d",{"name":"blocked"}),ok=False)
    proof=cli("preview",write("p",{"name":"sample","window":[10,80]}))
    assert proof["qa"]["decoded_frames"]==70 and proof["qa"]["decoded_audio"]
    # The actual fixture is an audible reference sine, not silence.
    assert -100<proof["qa"]["true_peak_dbtp"]<0
    gate=cli("tone",write("a",{"decision":"approve","preview":"sample","comment":"Test fixture approval only."}))
    assert gate["rev"]==0
    bad=write("bad",{"base":7,"cut":{"base":7,"ops":[["lock","A"]]}})
    assert "stale" in cli("edit",bad,ok=False)
    assert cli("status")["rev"]==0
    m=json.loads((HERE/"qa-av"/"edit.json").read_text(encoding="utf8"))
    cli("edit",write("mix",{"base":0,"mix":m}))
    assert "replacement" in cli("edit",write("mismatch",{"base":1,"cut":{"base":1,"ops":[["lock","A"]]}}),ok=False)
    final=cli("deliver",write("f",{"name":"full"}))
    assert final["qa"]["decoded_frames"]==120 and final["rev"]==1
    assert cli("evidence",write("e",{"clip":"A"}))["cache"] is False
    assert cli("evidence",write("e2",{"clip":"A"}))["cache"] is True
    restored=cli("edit",write("undo",{"base":1,"restore":0}))
    assert restored["rev"]==2 and restored["mix_ops"]==0
    native_audio={"unit":"frames","fps":30,"length":120,"cues":[
        {"stem":"dialogue","media":"red.mp4","at":0,"source":0,"length":120,"gain_db":-3},
        {"stem":"music","media":"black.mp4","at":0,"source":0,"length":120,"gain_db":-17},
        {"stem":"effects","media":"blue.mp4","at":40,"source":40,"length":20,"gain_db":-12}],
        "duck":{"ranges":[[22,75]],"attack":3,"release":5,"gain_db":-8}}
    st=cli("deliver",write("stems",{"name":"with_stems","audio_plan":native_audio}))
    assert st["qa"]["decoded_frames"]==120 and (r/st["stems"]/"dialogue.wav").is_file()
    cli("edit",write("lock",{"base":2,"cut":{"base":2,"ops":[["lock","A"]]}}))
    assert "locked" in cli("edit",write("undo2",{"base":3,"restore":0}),ok=False)
    requests=[
        {"jsonrpc":"2.0","id":i,"method":method,"params":params}
        for i,method,params in [
        (1,"initialize",{}),(2,"tools/list",{}),(3,"tools/call",{"name":"status","arguments":{"window":[10,70]}}),
        (4,"tools/call",{"name":"tone","arguments":{"decision":"approve"}}),
        (5,"tools/call",{"name":"guide","arguments":{"kind":"trailer"}}),
        (7,"tools/call",{"name":"inspect","arguments":{"window":[0,60]}}),
        (6,"tools/call",{"name":"evidence","arguments":{"clip":"A","contact":[3,30,90]}})]]
    p=subprocess.run([sys.executable,str(HERE/"engine.py"),str(r),"mcp"],input="\n".join(map(json.dumps,requests)),
        capture_output=True,encoding="utf8",check=True,timeout=30)
    data=[json.loads(x)["result"] for x in p.stdout.splitlines()]
    assert {x["name"] for x in data[1]["tools"]}=={"status","edit","subtitles","evidence","preview","tone","guide","deliver","inspect","tracks","adjust","audition","verify","audio_check","listen","ride","sync_check","locate"}
    assert json.loads(data[2]["content"][0]["text"])["window"]==[["A",0,120,1]]
    assert data[3]["isError"]
    assert not data[4].get("isError"),data[4]
    assert json.loads(data.pop(5)["content"][0]["text"])["counts"]["shots"]==1
    assert data[5]["content"][1]["mimeType"]=="image/jpeg",data[5]
    assert data[5]["content"][1]["data"].startswith("/9j/")
    print(json.dumps({"ok":True,"qa":final["qa"],"proof_frames":70,"master_frames":120,"mcp_tools":len(data[1]["tools"]),
        "tested":["film gate","immutable revisions","stale base","mix invalidation","lock protects rollback","cached audio","stdio","genre contract"]}))

