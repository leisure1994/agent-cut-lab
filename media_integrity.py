"""Media fingerprints for published edits and narrow auditions.
Do not follow paths from previous receipts. Only hash active, allowed project assets.
All operations are local and read-only. A mismatch never triggers repair or re-baselining.
"""
import hashlib,json,re,os
from cutcore import spans
from cutlab import check,exact_int,media_path

GUARD="source-integrity.json"
SCHEMA="cutlab-source-integrity-1"

def file_id(p):
    s=p.stat()
    return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns

def hash_file(p):
    start=file_id(p)
    with p.open("rb") as f:
        check(os.path.samestat(os.fstat(f.fileno()),p.stat()),"file replaced before hashing: "+p.name)
        h=hashlib.sha256()
        while block:=f.read(1024*1024):h.update(block)
    check(file_id(p)==start,"file changed while hashing: "+p.name)
    return h.hexdigest()

def sha_value(key):
    return type(key) is str and re.fullmatch("[a-f0-9]{64}",key) is not None

def read_local(p):
    check(p.resolve(strict=True)==p and p.is_file() and p.stat().st_size<=2_000_000,"invalid local proof or media index")
    data=p.read_bytes()
    check(len(data)<=2_000_000,"proof or media index too large")
    doc=json.loads(data.decode("utf-8-sig"))
    check(type(doc) is dict,"invalid proof or media index")
    return doc,hashlib.sha256(data).hexdigest()

def load_baseline(root,requested=None):
    marker=root/GUARD
    info={};fingerprint=None
    if os.path.lexists(marker):
        info,fingerprint=read_local(marker)
        check(info.get("schema")==SCHEMA and set(info)=={"schema","proof","receipt_sha256"} and sha_value(info["receipt_sha256"]),
              "invalid source-integrity.json")
    name=info["proof"] if info else requested
    if not info and requested is None:return None
    check(type(name) is str and re.fullmatch("[a-zA-Z0-9_-]{1,48}",name) is not None,"invalid verification proof")
    check(requested is None or name==requested,"proof conflicts with local source-integrity.json")
    q,receipt=read_local(root/"receipts"/(name+".json"))
    check(not info or receipt==info["receipt_sha256"],"pinned proof receipt changed: "+name)
    expected=q.get("input_sha256")
    check(q.get("mode") in ("preview","deliver") and q.get("audio_plan_source")=="revision" and
          q.get("output")=="outputs/"+name+".mp4" and type(expected) is dict and expected
          and all(sha_value(v) for v in expected.values()),"verify_from requires a complete revision-bound audio/video proof")
    rev=q.get("rev")
    check(exact_int(rev) and 0<=rev<=999999 and sha_value(q.get("revision_sha256")),"invalid proof revision")
    base,identity=read_local(root/"revisions"/("%06d.json"%rev))
    check(identity==q["revision_sha256"] and base["rev"]==rev and q["window"]==[0,spans(base["timeline"])[1]],
          "verification proof revision changed")
    refs={c["asset"] for c in base['timeline']['clips']}|{e['asset'] for e in base.get('layers') or []}
    refs.update(c["media"] for c in base["audio_plan"]["cues"])
    check(set(expected)==refs,"verification proof media list changed")
    return dict(proof=name,proof_rev=rev,receipt_sha256=receipt,index_sha256=fingerprint,expected=expected)

def inputs(root,t,plan,layers,window=None,mix=None):
    from mixdown import local
    from layers import layer_path
    seq,n=spans(t)
    if window is None:a,b=0,n
    else:
        check(type(window) is list and len(window)==2 and all(exact_int(k) for k in window) and
              0<=window[0]<window[1]<=n,"invalid media verification window")
        a,b=window
    active={c["asset"]:media_path(root,c["asset"]) for l,r,c in seq if l<b and r>a}
    for c in layers or []:
        if c["at"]<b and c["at"]+c["length"]>a:
            active[c['asset']]=layer_path(root,c['asset'])
    if plan:
        for c in plan['cues']:
            if c['at']<b and c['at']+c['length']>a:
                active[c['media']]=local(root,c['media'])
    elif mix and mix.get("ops"):
        for rec in mix['assets'].values():active[rec[0]]=media_path(root,rec[0])
    return active

def compare(root,d,window,baseline,*,strict=False,expected_now=None):
    sources=inputs(root,d["timeline"],d.get("audio_plan"),d.get("layers"),window,d.get("mix"))
    known=baseline["expected"] if baseline else {}
    identities={};different=[];unverified=[];total=0
    # expected_now is supplied only by the render path, never by untrusted clients.
    check(expected_now is None or set(sources)==set(expected_now),"media changed during verification")
    for key,path in sorted(sources.items()):
        if expected_now is None:
            sig=hash_file(path)
        else:sig=expected_now[key]
        identities[key]=sig;total+=path.stat().st_size
        if key not in known:unverified.append(key)
        elif sig!=known[key]:different.append(key)
        if strict and different:
            raise ValueError("media verification failed: "+key+" differs from "+baseline["proof"]+
                             " (expected "+known[key]+", read "+sig+"). No render published.")
        if strict and unverified and not baseline["index_sha256"]:
            raise ValueError("no media fingerprint in "+baseline["proof"]+" for "+key+"; check the proof or leave out verify_from for new media")
    meta={k:v for k,v in (baseline or {}).items() if k!="expected"}
    return dict(meta,match=bool(known) and not (different or unverified),different=different,
                unverified=unverified,checked=len(sources),bytes=total,window=window,
                revision=d["rev"],observed_sha256=identities)

def audit(root,d,args):
    check(type(args) is dict and set(args)<={"verify_from","window","base","detail"},"unknown verify option")
    check("base" not in args or exact_int(args['base']) and args['base']==d["rev"],"stale base")
    check(type(args.get("detail",False)) is bool,"detail must be boolean")
    check("verify_from" not in args or type(args["verify_from"]) is str,"invalid verification proof")
    p=root/"revisions"/("%06d.json"%d["rev"])
    saved,start=read_local(p);check(saved==d,"revision changed before verification")
    baseline=load_baseline(root,args.get("verify_from"))
    w=args.get("window",[0,spans(d["timeline"])[1]])
    check(w is not None,"invalid media verification window")
    result=compare(root,d,w,baseline)
    check(read_local(p)[1]==start and baseline==load_baseline(root,args.get("verify_from")),"proof or revision changed during verification")
    result["base_sha256"]=start
    if not args.get("detail",False):result.pop("observed_sha256")
    return result
