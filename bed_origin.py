"""Read an explicitly pinned single-hop origin index for recovered programme beds.
Only nominal source clocks change in the audit. No samples or revision events change.
The index is a caller-attested mapping. Use verify for byte integrity and listen for music.
"""
import os,re
from cutlab import check,exact_int
from cutcore import spans
from media_integrity import read_local,sha_value,load_baseline
from score import carried_jumps,SAMPLES

NAME='audio-origins.json'
SCHEMA='cutlab-audio-origins-1'

def advertise(root):
    p=root/NAME
    if not os.path.lexists(p):return {}
    try:
        data,h=read_local(p)
        if data.get('schema')==SCHEMA:return dict(origin_map_sha256=h)
    except (ValueError,OSError,TypeError,RuntimeError,RecursionError):
        pass
    return dict(origin_map_warning='Invalid local origin index. Direct file clocks only.')

def resolve(root,rev,args,identity):
    """Use only keys already on the pinned list. Never dereference paths supplied by the index."""
    check(exact_int(args.get('base'))and args['base']==rev['rev'] and args.get('base_sha256')==identity,
          'origin lookup needs current base and base_sha256')
    want=args['origin_map_sha256']
    check(sha_value(want),'expected origin_map_sha256')
    info,index=read_local(root/NAME)
    check(index==want and set(info)=={'schema','receipt_sha256','parts_sha256','beds'}and info['schema']==SCHEMA
          and sha_value(info['parts_sha256']),'changed or invalid origin map')
    baseline=load_baseline(root)
    check(baseline and baseline['index_sha256'] and info['receipt_sha256']==baseline['receipt_sha256'],
          'origin index needs its pinned source-integrity receipt')
    expected=baseline['expected']
    rows=info['beds'];links={}
    check(type(rows)is list and 0<len(rows)<=4096,'invalid origin bed count')
    for z in rows:
        check(type(z)is dict and set(z)=={'media','sha256','parent','parent_sha256','source_start','length'},
              'invalid origin record')
        f=z['media'];p=z['parent'];a=z['source_start'];n=z['length']
        check(type(f)is str and type(p)is str and f!=p and f not in links and
              re.fullmatch(r'recovered-audio/bed-[0-9]{4}\.wav',f)and
              f in expected and p in expected and p.lower().endswith('.wav')and
              expected[f]==z['sha256']and expected[p]==z['parent_sha256'],'unknown, duplicate or conflicting bed origin')
        check(exact_int(a)and exact_int(n)and 0<=a<a+n<=2147483647,'invalid source frame span')
        links[f]=z
    check(not any(z['parent']in links for z in rows),'nested origin maps are not supported')
    cues=(rev.get('audio_plan')or {}).get('cues',[])
    virtual=[];matched={};files=set()
    for i,c in enumerate(cues):
        f=c['media'];z=links.get(f)
        if not z:
            virtual.append(c);continue
        check(c['stem']=='remainder' and c.get('polarity',1)==1 and not c.get('delay_samples')and
              0<=(c['source']+c['length'])*SAMPLES+c.get('source_subframe',0)<=z['length']*SAMPLES,
              'only positive in-range residual events may use a mapped source')
        virtual.append(dict(c,media=z['parent'],source=c['source']+z['source_start']))
        matched[i]=z;files.add(f)
    check(matched,'no mapped beds in this edit')
    summary=dict(origin_map_sha256=index,parts_sha256=info['parts_sha256'],receipt_sha256=info['receipt_sha256'],
                 mapped_events=len(matched),mapped_files=len(files),unused_files=len(rows)-len(files),
                 scope='Explicit clock metadata, pinned receipt and map digests. No fresh media hash, no inference of dry stems or audible jumps. Use verify and listen.')
    check(read_local(root/NAME)[1]==want and load_baseline(root)==baseline,'audio origins changed during lookup')
    return dict(cues=virtual,matched=matched,summary=summary)

def audit(origin,rev,window,limit=64):
    a,b=window
    cuts=[x for x,y,c in spans(rev['timeline'])[0]if a<x<b]
    r=carried_jumps(origin['cues'],a,b,cuts)
    rows=r['examples'][:limit]
    for z in rows:
        for slot in ('previous','index'):
            i=z[slot];z['left_file'if slot=='previous'else'right_file']=rev['audio_plan']['cues'][i]['media']
    return dict(r,examples=rows,examples_truncated=r['source_jump_count']>len(rows),
                mapped_in_window=sum(c['at']<b and c['at']+c['length']>a for i,c in enumerate(origin['cues'])if i in origin['matched']))