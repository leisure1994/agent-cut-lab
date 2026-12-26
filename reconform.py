"""Apply an independently verified local picture and mix correspondence to a shorter recut.
No proprietary input, guessing edit order, changing clocks, overwrites, or touching source projects.
Input is two full Cut Lab proofs plus an explicit mapping. A new local project is created.
"""
from pathlib import Path
import argparse,copy,hashlib,json,os,shutil,tempfile,sys
from cutlab import check,exact_int,read,write_new
from cutcore import spans
from engine import head,require_config,digest,name,saved,proof_inputs,initialize,work
from prooftracks import TRACKS

def open_base(root,label,identity,*,allow_duck=False):
    require_config(root)
    d=head(root);n=spans(d['timeline'])[1];tag=name(label)
    proof=read(root/'receipts'/(tag+'.json'))
    check(proof['mode'] in ('preview','deliver') and proof['window']==[0,n] and proof['rev']==d['rev']
          and proof.get('audio_plan_source')=='revision' and proof.get('revision_sha256')==identity
          and digest(saved(root,d['rev']))==identity,'expected current revision-bound proof')
    check(isinstance(proof.get('input_sha256'),dict) and proof['input_sha256'],'missing proof input hashes')
    p=root/'outputs'/(tag+'.mp4')
    check(p.resolve()==p and digest(p)==proof['sha256'],'picture proof changed')
    plan=d['audio_plan']
    check(plan.get('unit')=='frames' and plan.get('fps')==30 and (allow_duck or not plan.get('duck')),
          'reconform expects explicit 30p sound, no global ducking')
    check(hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(',',':')).encode()).hexdigest()==proof.get('audio_plan_sha256'),
          'audio plan changed')
    hashes=proof_inputs(root,d['timeline'],plan,proof['input_sha256'],layers=d.get('layers'))
    return d,hashes

def inherit(c,skip,length):
    """Keep each contributing ramp on its original clock, including trimmed transitions."""
    check(0<=skip<skip+length<=c['length'],'ramp outside parent event')
    items=[]
    if any(c.get(k) for k in ('fade_in','fade_out')):
        items.append(dict(offset=0,**{k:c[k] for k in ('length','fade_in','fade_out','fade_shape') if k in c}))
    for item in c.get('envelopes',[]):items.append(dict(item))
    out=[]
    for r in items:
        a=r['offset']+skip
        if a<r.get('fade_in',0) or a+length>r['length']-r.get('fade_out',0):
            out.append(dict(r,offset=a))
    return out

def retime_automation(clip,parent,skip,trim,n):
    """Sum dB ramps on the union of their knots. The first and last points hold outside."""
    a,b=clip.get('gain_points',[]),parent.get('gain_points',[])
    if not a and not b:return
    if a and not b and not skip and n==clip['length']:return copy.deepcopy(a)
    def db(pts,t):
        if not pts:return 0
        if t<=pts[0][0]:return pts[0][1]
        for (l,x),(r,y) in zip(pts,pts[1:]):
            if t==r:return y
            if t<r:return x+(y-x)*((t-l)/(r-l))
        return pts[-1][1]
    knots=sorted({0,n}|{x-skip for x,d in a if skip<x<skip+n}|{x-trim for x,d in b if trim<x<trim+n})
    result=[[t,db(a,t+skip)+db(b,t+trim)] for t in knots]
    check(len(result)<=128 and all(-96<=d<=18 for t,d in result),
          'combined automation exceeds 128 points or -96..+18 dB, simplify the mix first')
    return result

def lift(clip,parent,relocate):
    """Map one donor event into one programme-time occurrence of a reference bed."""
    check('delay_samples' not in parent, 'cannot inherit a filter from a composite parent')
    x,y=parent['source'],clip['at']
    a,b=max(x,y),min(x+parent['length'],y+clip['length'])
    if b<=a:return
    n=b-a;skip=a-y;trim=a-x
    out=dict(clip,media=relocate(clip['media']),at=parent['at']+trim,
             source=clip['source']+skip,length=n,gain_db=clip.get('gain_db',0)+parent.get('gain_db',0))
    ramp=retime_automation(clip,parent,skip,trim,n)
    if ramp:out['gain_points']=ramp
    if parent.get('polarity',1)<0:out['polarity']=-clip.get('polarity',1)
    if skip or n<clip['length']:
        for k in ('fade_in','fade_out','fade_shape','envelopes'):out.pop(k,None)
        stack=inherit(clip,skip,n)
    else:stack=copy.deepcopy(clip.get('envelopes',[]))
    stack+=inherit(parent,trim,n)
    if stack:out['envelopes']=stack
    return out

def sound_map(src,dst,audio_spans,overrides,same_audio,remap):
    """Audio reference and picture reference may be intentionally different at a J/L cut.
    audio_spans explicitly lists each recut bed with donor reference in/out.
    overrides bind a pre-existing source cue to the exact matching donor event.
    """
    dc=src['audio_plan']['cues'];tc=dst['audio_plan']['cues']
    n=src['audio_plan']['length'];length=dst['audio_plan']['length']
    beds=sorted([q for q in dc if q['stem']=='remainder'],key=lambda c:c['at'])
    cursor=0
    for q in beds:
        check(q['at']==cursor,'donor remainder must be a partition')
        cursor+=q['length']
    check(cursor==n,'missing remainder')
    check(type(audio_spans) is list and type(overrides) is list,'expected bed and override lists')
    indexed={}
    for row in audio_spans:
        check(type(row) is list and len(row)==3 and all(exact_int(j) for j in row),'use [bed index, reference in, reference out]')
        i,a,b=row
        check(i not in indexed and 0<=i<len(tc) and tc[i]['stem']=='remainder','unknown or repeated bed')
        check(0<=a<b<=n and b-a==tc[i]['length'] and not tc[i].get('source_subframe') and 'delay_samples'not in tc[i],'bad bed clock')
        indexed[i]=dict(tc[i],source=a)
    check(set(indexed)=={i for i,c in enumerate(tc) if c['stem']=='remainder'} and indexed,'map every recut bed')
    covered={};used=set()
    for row in overrides:
        check(type(row) is list and len(row)==3 and all(exact_int(j) for j in row),'use [existing cue, bed, donor cue]')
        k,i,j=row
        check(i in indexed and 0<=j<len(dc) and dc[j]['stem']!='remainder' and 0<=k<len(tc) and k not in indexed and
              (i,j) not in covered and k not in used,'unknown or repeated override')
        covered[i,j]=k;used.add(k)
    events=[];audit=[];found=set()
    for i,c in enumerate(tc):
        if i not in indexed:
            if i not in used:
                audit.append(dict(index=len(events),keep=i))
                events.append(dict(c,media=remap('target',c['media'])))
            continue
        parent=indexed[i]
        for j,src_cue in enumerate(dc):
            def link(path):
                if (i,j) in covered:return path
                return remap('donor',path)
            cue=lift(src_cue,parent,link)
            if cue is None:continue
            link_info=dict(index=len(events),bed=i,donor=j,inherited=bool(cue.get('envelopes')))
            if (i,j) in covered:
                k=covered[i,j];prior=tc[k]
                check(same_audio(prior['media'],src_cue['media']),'replaced source mismatch')
                def same(c):
                    z={k:v for k,v in c.items() if k not in ('media','gain_db')}
                    for key,val in [('source_subframe',0),('fade_in',0),('fade_out',0),('fade_shape','linear'),('envelopes',[])]:
                        z.setdefault(key,val)
                    return z
                check(same(prior)==same(cue),'a retained cue needs the same source clock, fades and role')
                found.add(k);link_info.update(retained=k,gain_delta_db=round(prior.get('gain_db',0)-cue['gain_db'],6))
                cue=dict(prior,media=remap('target',prior['media']))
            events.append(cue);audit.append(link_info)
            check(len(events)<=4096,'more than 4096 events after reconform')
    check(used==found,'a requested override never occurred')
    return dict(unit='frames',fps=30,length=length,cues=events),audit

def picture_map(src,dst,clock,equal,remap):
    """Split at independent V1 edges while preserving absolute MP4 source phases."""
    s,n=spans(src['timeline']);t,total=spans(dst['timeline'])
    check(type(clock) is dict and set(clock)=={c['id'] for _,_,c in t},'supply all recut picture positions, null for unmapped')
    layers=[];rows=[];gaps=[]
    check(not dst.get('layers'),'target layers require an explicit lane merge before reconform')
    for l,h,c in t:
        pair=clock[c['id']]
        if pair is None:
            gaps.append([l,h,'unmapped']);continue
        check(type(pair) is list and len(pair)==2 and all(exact_int(j) for j in pair),'bad reference span')
        x,y=pair
        check(0<=x<y<=n and h-l==y-x,'picture duration changed')
        matches=[]
        for u,v,p in s:
            a,b=max(u,x),min(v,y)
            if b<=a:continue
            if equal(c['asset'],p['asset']) and c['start']+a-x==p['start']+a-u:matches.append((a,b))
            else:gaps.append([l+a-x,l+b-x,'different base picture'])
        for j,e in enumerate(src.get('layers') or []):
            a,b=max(x,e['at']),min(y,e['at']+e['length'])
            if b<=a:continue
            # No copying over a title or alternate version without a common underlying frame.
            check(sum(max(0,min(v,b)-max(u,a)) for u,v in matches)==b-a,
                  'mismatched base below overlay '+e['id']+' in '+c['id'])
            check(not ((a!=e['at'] or b-a!=e['length']) and (e.get('fade_in') or e.get('fade_out'))),
                  'explicit video fade remap required')
            off=a-e['at'] if e['asset'].lower().endswith('.mp4') else 0
            row=dict(e,source=e['source']+off,at=l+a-x,length=b-a,id='relayer_%04d'%len(layers),asset=remap('donor',e['asset']))
            if 'frame_map' in row:
                row['frame_map']=e['frame_map'][off:off+b-a]
                row['source']=row['frame_map'][0]
            rows.append(dict(layer=len(layers),donor=j,clip=c['id'],source_clock=[a,b]))
            layers.append(row)
            check(len(layers)<=512,'over 512 overlays after reconform')
    return layers,rows,gaps

def preserve_target(src,dst,clock,equal,remap):
    """Keep an existing title stack and the full target mix. Add donor picture below the titles.
    Global ducking and event clocks are unchanged. No donor audio is imported in this mode.
    """
    layers,rows,gaps=picture_map(src,dict(dst,layers=[]),clock,equal,remap)
    # A donor at V2..Vk requires k-1 additional lanes. Never cover or flatten titles.
    step=max((l['lane'] for l in layers),default=1)-1
    check(len(layers)+len(dst.get('layers') or [])<=512,'more than 512 layers after preserving titles')
    for i,e in enumerate(dst.get('layers') or []):
        lane=e['lane']+step
        check(lane<=8,'not enough video lanes to preserve target titles')
        rows.append(dict(layer=len(layers),keep=i,original_lane=e['lane'],lane=lane))
        layers.append(dict(e,asset=remap('target',e['asset']),lane=lane))
    plan=copy.deepcopy(dst['audio_plan'])
    for cue in plan['cues']:cue['media']=remap('target',cue['media'])
    events=[dict(index=i,keep=i) for i in range(len(plan['cues']))]
    return layers,rows,gaps,plan,events

def validate_request(req):
    check(type(req) is dict,'reconform expects an object')
    video_only=req.get('mode')=='picture_only'
    required={'donor','target','picture'}|({'mode'} if video_only else {'audio','overrides'})
    check(set(req)==required,'use donor, target, picture and either audio + overrides or mode=picture_only')
    for key in ['donor','target']:
        info=req[key]
        check(type(info) is dict and set(info)=={'proof','base_sha256'},'proof and base_sha256 required')
        name(info['proof'])
        check(type(info['base_sha256']) is str and len(info['base_sha256'])==64,'expected base fingerprint')

def run(donor,target,req,output,*,linked=False):
    """Both received proofs stay unchanged. A hardlinked branch is opt-in and all links are documented."""
    validate_request(req)
    video_only=req.get('mode')=='picture_only'
    for path in (donor,target,output):
        check(not str(path).startswith(('//','\\\\')),'local projects required')
    roots={'donor':donor.resolve(strict=True),'target':target.resolve(strict=True)}
    out=output.resolve()
    check(out.parent.is_dir() and not os.path.lexists(output) and not os.path.lexists(out),'choose a new project folder')
    check(roots['donor']!=roots['target'] and not any(out.is_relative_to(r) for r in roots.values()),
          'new project must be separate')
    if linked:check(all(r.stat().st_dev==out.parent.stat().st_dev for r in roots.values()),'links need a single local volume')
    versions={};receipts={};assets={};bykey={}
    for key,root in roots.items():
        versions[key],receipts[key]=open_base(root,req[key]['proof'],req[key]['base_sha256'],allow_duck=video_only)
    def same(t,s):return receipts['target'][t]==receipts['donor'][s]
    def asset(k,path):
        key=k,path
        if key in bykey:return bykey[key]
        # Restrict links to media already bound in the two supplied proof receipts.
        check(path in receipts[k] and not any(x in ('','.','..') for x in path.split('/')) and
              not any(x in path for x in ('\\',':','\0')),'unverified asset path')
        root=roots[k];src=root/path
        check(src.resolve(strict=True)==src and src.is_relative_to(root) and src.is_file()
              and src.suffix.lower() in ('.mp4','.png','.wav'),'nonlocal asset')
        rel=('mapped' if k=='donor' else 'edit')+'/'+path
        check(rel.casefold() not in assets,'case collision at '+rel)
        bykey[key]=rel
        assets[rel.casefold()]=dict(root=k,source=path,local=rel,sha256=receipts[k][path],bytes=src.stat().st_size)
        return rel
    src,dst=versions['donor'],versions['target']
    v=copy.deepcopy(dst['timeline'])
    for e in v['clips']:e['asset']=asset('target',e['asset'])
    if video_only:
        layers,decisions,gaps,plan,events=preserve_target(src,dst,req['picture'],same,asset)
    else:
        layers,decisions,gaps=picture_map(src,dst,req['picture'],same,asset)
        plan,events=sound_map(src,dst,req['audio'],req['overrides'],same,asset)
    check(not dst['mix']['ops'] and not src['mix']['ops'],'expected explicit sound on both timelines')
    payload={k:copy.deepcopy(dst[k]) for k in TRACKS if dst.get(k) is not None}
    note=('Local donor picture under existing title stack, full target mix, cue times and automation retained.' if video_only else
          'Source events from verified donor, original recut V1 clock and selected gain adjustments retained.')
    payload.update(base=0,note=note,
        layers=layers,audio_plan=plan)
    report=dict(schema='cutlab-reconform-1',proofs={k:req[k] for k in roots},media_mode='linked' if linked else 'copied',
                roots={k:str(root) for k,root in roots.items()},files=list(assets.values()),video=decisions,
                unmapped=gaps,sound=events)
    if video_only:report['mode']='picture_only'
    check(linked or shutil.disk_usage(out.parent).free>sum(m['bytes'] for m in assets.values())+64000000,
          'insufficient room for independent copies')
    with tempfile.TemporaryDirectory(prefix='.branch-',dir=out.parent) as scratch:
        stage=Path(scratch)/'new';stage.mkdir()
        for m in assets.values():
            srcfile=roots[m['root']]/m['source']
            dest=stage/m['local'];dest.parent.mkdir(parents=True,exist_ok=True)
            if linked:os.link(srcfile,dest)
            else:
                with srcfile.open('rb') as x,dest.open('xb') as y:shutil.copyfileobj(x,y,2**20)
            check(dest.resolve()==dest and digest(dest)==m['sha256'],'source changed during branch')
        initialize(stage,v,require_config(roots['target'])['kind'])
        result=work(stage,'edit',payload)
        check(result['rev']==1,'unexpected new project revision')
        for k,root in roots.items():
            check(digest(saved(root,head(root)['rev']))==req[k]['base_sha256'],'base changed during branch')
        report['output_sha256']=digest(saved(stage,1))
        write_new(stage/'reconform.json',report)
        write_new(stage/'correspondence.json',req)
        check(not os.path.lexists(output) and not os.path.lexists(out),'target already exists')
        stage.rename(out)
    return dict(**result,layers=len(layers),events=len(events),assets=len(assets),
                gaps=gaps,media=report['media_mode'],revision_sha256=report['output_sha256'])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('donor',type=Path);p.add_argument('target',type=Path)
    p.add_argument('request',type=Path);p.add_argument('new_project',type=Path)
    p.add_argument('--linked',action='store_true',help='Explicitly share immutable working media on the same volume using hard links.')
    a=p.parse_args()
    try:
        print(json.dumps(run(a.donor,a.target,read(a.request),a.new_project,linked=a.linked)))
    except (ValueError,KeyError,OSError,TypeError,RuntimeError,AttributeError) as e:
        print('Refused:',e,file=sys.stderr);return 2
    return 0
if __name__=='__main__':sys.exit(main())
