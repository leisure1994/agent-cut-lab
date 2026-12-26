"""Re-use exactly the reviewed video stream when replacing a scored soundtrack.
Only applies to whole, revision-driven preview renders. A caller explicitly pins a sibling
or same-project receipt and MP4. There is no media discovery or path from a receipt.
"""
from pathlib import Path
import hashlib, re, json, subprocess, os, shutil
from cutlab import check, exact_int, ffmpeg
from cutcore import spans
from media_integrity import sha_value, hash_file, read_local, file_id
from master import SIZES

FIELDS={'project','proof','receipt_sha256','video_sha256'}

def picture_key(rev):
    # Unknown revision fields must match as well. Sound is deliberately independent.
    value={k:v for k,v in rev.items() if k not in ('rev','mix','audio_plan','note','timeline')}
    value['timeline']={k:v for k,v in rev['timeline'].items() if k!='revision'}
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def visible_key(rev):
    """Compare the rendered stack, preserving frame maps, layer order and all non-audio settings.

    Reserving a new invisible lane below a title stack can shift every title lane.
    Only absolute lane numbers can differ. Relative order and distinct lanes must match.
    Hidden media still belong to the input manifest. They cannot affect the video stream.
    """
    layers=rev.get('layers',[])
    check(type(layers) is list and all(type(e) is dict and type(e.get('enabled',True)) is bool
          and exact_int(e.get('lane')) and 2<=e['lane']<=8 for e in layers),'invalid layer stack')
    active=[dict(e) for e in layers if e.get('enabled',True)]
    lanes={k:i+2 for i,k in enumerate(sorted({e['lane'] for e in active}))}
    for e in active:
        e.pop('enabled',None)
        e['lane']=lanes[e['lane']]
    doc=dict(rev)
    if active:doc['layers']=active
    else:doc.pop('layers',None)
    return picture_key(doc)

def packets(path,n,size):
    import av
    with av.open(str(path),options={'protocol_whitelist':'file,pipe'}) as f:
        check(len(f.streams.video)==1 and len(f.streams.audio)==1,'expected a single picture and sound')
        v=f.streams.video[0]
        check(v.frames==n and v.average_rate==30 and v.start_time==0 and v.codec_context.name=='h264'
              and (v.width,v.height)==tuple(SIZES[size]) and v.format.name=='yuv420p',
              'source picture format or length differs')
        indices=bytearray(n)
        h=hashlib.sha256(v.codec_context.extradata or b'')
        count=0
        for p in f.demux(v):
            if not p.size:continue
            check(p.pts is not None and p.dts is not None and p.duration*v.time_base*30==1 and not p.is_corrupt,
                  'invalid picture timing')
            i=p.pts*v.time_base*30
            check(i.denominator==1 and 0<=i<n and not indices[int(i)],'picture timestamp repeated or out of range')
            indices[int(i)]=1
            h.update(str([p.pts,p.dts,p.duration,p.size,str(p.time_base)]).encode())
            h.update(bytes(p))
            count+=1
        check(count==n and all(indices),'incomplete picture timestamps')
        return dict(packets=count,video_sha256=h.hexdigest())

def pin(root,rev,req,expected,size,burn,mode,n):
    check(type(req) is dict and set(req)==FIELDS and all(sha_value(req[k]) for k in ('receipt_sha256','video_sha256')),
          'reuse_picture needs project, proof, receipt_sha256 and video_sha256')
    for key in ('project','proof'):
        check(type(req[key]) is str and re.fullmatch('[a-zA-Z0-9_-]{1,48}',req[key]),'invalid picture '+key)
    check(root==root.resolve(strict=True) and root.parent!=root and size in SIZES,'invalid project or size')
    origin=root.parent/req['project']
    check(origin.resolve(strict=True)==origin and origin.is_dir(),'use an adjacent local project')
    label=req['proof']
    r=origin/'receipts'/(label+'.json')
    doc,ident=read_local(r)
    check(ident==req['receipt_sha256'],'picture proof receipt changed')
    j=doc.get('rev')
    check(exact_int(j) and 0<=j<=999999 and doc.get('mode') in ('preview','deliver')
          and doc.get('audio_plan_source')=='revision' and doc.get('window')==[0,n]
          and doc.get('size')==size and doc.get('burn_captions') is burn and doc.get('sha256')==req['video_sha256']
          and doc.get('qa',{}).get('decoded_frames')==n and doc.get('qa',{}).get('decoded_audio') is True
          and doc.get('output')=='outputs/'+label+'.mp4','ineligible picture proof')
    src=origin/'outputs'/(label+'.mp4')
    path=origin/'revisions'/('%06d.json'%j)
    prior,sha=read_local(path)
    check(prior.get('rev')==j and sha==doc.get('revision_sha256') and prior['timeline'].get('revision')==j and
          spans(prior['timeline'])[1]==n and visible_key(prior)==visible_key(rev),'picture edit, layers or captions differ')
    check(not rev['mix']['ops'] and not prior['mix']['ops'] and bool(prior.get('audio_plan')),'expected explicit audio plan')
    if prior.get('caption_tracks'):
        check(doc.get('caption_mode')==mode,'caption mode differs')
    names={v['asset'] for v in rev['timeline']['clips']}|{v['asset'] for v in rev.get('layers') or [] if v.get('enabled',True)}
    for k in sorted(names):
        prior_hash=doc.get('input_sha256',{}).get(k)
        current_hash=expected.get(k)
        check(prior_hash is not None and prior_hash==current_hash,
              f'picture source fingerprint differs: {k} expected {prior_hash}, read {current_hash}')
    for file in [src,path,r]:
        check(file.resolve(strict=True)==file and file.is_file(),'need verified local picture files')
    before={file:file_id(file) for file in (src,path,r)}
    check(hash_file(src)==req['video_sha256'],'picture MP4 changed')
    proof=packets(src,n,size)
    def guard():
        check(all(file.resolve(strict=True)==file and file_id(file)==info for file,info in before.items())
              and read_local(path)==(prior,sha) and read_local(r)==(doc,ident) and hash_file(src)==req['video_sha256'],
              'picture proof changed during render')
    return src,dict(source=req,source_revision=j,source_revision_sha256=sha,picture_key=picture_key(rev),
                    picture_assets=len(names),packet_proof=proof,visible_picture_key=visible_key(rev),
                    disabled_layers=sum(e.get('enabled',True) is False for e in rev.get('layers',[]))),guard

def render(binding,audio,out,n,size):
    src,record,guard=binding
    check(not os.path.lexists(out) and audio.is_file() and audio.resolve(strict=True)==audio,'invalid mix or target')
    check(shutil.disk_usage(out.parent).free>src.stat().st_size+max(50*1024**2,n*1600),'insufficient room to mux soundtrack')
    cmd=[ffmpeg(),'-hide_banner','-nostdin','-loglevel','error','-xerror','-protocol_whitelist','file,pipe',
         '-i',str(src),'-protocol_whitelist','file,pipe','-i',str(audio),'-map','0:v:0','-map','1:a:0',
         '-map_chapters','-1','-map_metadata','-1','-c:v','copy','-c:a','aac','-ar','48000','-b:a','256k',
         '-movflags','+faststart','-n',str(out)]
    r=subprocess.run(cmd,capture_output=True,timeout=max(120,min(3600,n//4)))
    check(not r.returncode,'soundtrack mux failed: '+r.stderr[-400:].decode('utf8','replace'))
    check(packets(out,n,size)==record['packet_proof'],'remux changed encoded picture or timestamps')
    guard()
    return dict(method='verified picture stream copy, new PCM to AAC',picture_reuse=record)

def share_proof(root,binding,dest,revision,mix,stems):
    """Explicit opt-in for an identical preview within one project. Never open the parent for writing.
    The engine has checked the active picture, all input hashes and the entire rebounced PCM.
    Only accept a current, fully guarded original proof with its own audio stems.
    """
    src,record,guard=binding
    req=record['source'];name=req['proof']
    check(root.resolve(strict=True)==root and req['project']==root.name and src==root/'outputs'/(name+'.mp4'),
          'only identical local proofs can be shared')
    check(src.resolve(strict=True)==src and dest.resolve()==dest and dest.parent.parent==src.parent and
          not os.path.lexists(dest) and not os.path.samefile(root,root.parent),'unexpected share path')
    prior,rh=read_local(root/'receipts'/(name+'.json'))
    prior_rev,identity=read_local(root/'revisions'/('%06d.json'%record['source_revision']))
    check(rh==req['receipt_sha256'] and identity==record['source_revision_sha256'] and
          prior['mode']=='preview' and prior['audio_plan_source']=='revision' and
          prior.get('stems')=='outputs/'+name+'-stems' and prior.get('stems_sha256')==stems and
          prior.get('mix')==mix and prior.get('output_check')==dict(sha256=req['video_sha256'],reads=3,
          synced=True,size=src.stat().st_size),'share requires checked original full preview, stems and receipt')
    def encoding(plan):
        return json.dumps(plan,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    check(encoding(prior_rev['audio_plan'])==encoding(revision['audio_plan']) and
          hashlib.sha256(encoding(revision['audio_plan'])).hexdigest()==prior['audio_plan_sha256'],
          'shared programme audio plan differs')
    names={c['media'] for c in revision['audio_plan']['cues']}
    check(all(hash_file(root/k)==prior['input_sha256'].get(k) for k in sorted(names)),
          'shared programme source audio changed')
    guard()
    os.link(src,dest)
    check(src.samefile(dest) and src.resolve()==src and dest.resolve()==dest,'identical proof link failed')
    return dict(method='identical programme, shared immutable preview',picture_reuse=record)
