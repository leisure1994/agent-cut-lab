"""Recover verified dialogue/effects into a separate local project without changing a rescore.

All times are absolute 30 fps frames except the documented source-sample offsets.
A request supplies explicit [target bed, donor in, donor out] ranges, donor event
indices and any already-extracted voice/effects for each bed. An optional
"composites" list routes previously grouped voice or effect references and
their specified inverse corrections to remainder. Reconstruct every
sample of that input from the donor BEFORE making the split. Do not import the
donor's music into the target music bus. No blind subtraction or source guessing.
"""
import argparse, copy, hashlib, json, os, shutil, sys, tempfile
from pathlib import Path
from collections import Counter
from cutlab import check, exact_int, read, write_new
from engine import head, saved, initialize, require_config, work, name
from prooftracks import TRACKS
from media_integrity import read_local, hash_file, file_id, sha_value
from mixdown import compile_plan
from reconform import open_base, lift
from streammix import curve, compatible, write_stems, read_span

TICK=1600
BLOCK=96000
LIMIT=5e-7
ROLES=('dialogue','effects')

def span(c):
    return c['at'],c['at']+c['length']

def identity(c):
    # Gain can be adjusted independently in a protected target event.
    d={k:v for k,v in c.items() if k not in ('gain_db','media')}
    for k,v in [('source_subframe',0),('fade_in',0),('fade_out',0),('polarity',1),('fade_shape','linear'),('envelopes',[])]:
        d.setdefault(k,v)
    return d

def validate(req):
    check(type(req) is dict and {'donor','target','beds'}<=set(req)<={'donor','target','beds','composites'},
          'use donor, target, beds and optional composites')
    grouped=req.get('composites',[])
    check(type(grouped) is list and len(grouped)<=4096,'invalid composite routing')
    seen=set()
    for row in grouped:
        check(type(row)is list and 1<=len(row)<=32 and all(exact_int(i) and i>=0 and i not in seen for i in row)
              and len(set(row))==len(row),'composites uses unique [bed, inverse, ...] indices')
        seen.update(row)
    for role in ('donor','target'):
        m=req[role]
        check(type(m) is dict and set(m)=={'proof','base_sha256','receipt_sha256'} and
              all(sha_value(m[k]) for k in ('base_sha256','receipt_sha256')),'bind both current revisions and receipts')
        name(m['proof'])
    beds=req['beds']
    check(type(beds) is list and 1<=len(beds)<=4096,'expected nonempty bed list')
    seen=set()
    for b in beds:
        check(type(b) is dict and {'index','reference','take'}<=set(b)<={'index','reference','take','existing'},'invalid bed keys')
        i=b['index'];a=b['reference'];take=b['take'];exist=b.get('existing',[])
        check(exact_int(i) and i>=0 and i not in seen,'duplicate or invalid bed index')
        seen.add(i)
        check(type(a) is list and len(a)==2 and all(exact_int(x)for x in a) and 0<=a[0]<a[1],'invalid donor range')
        check(type(take)is list and 1<=len(take)<=4096 and all(exact_int(x)and x>=0 for x in take) and
              len(set(take))==len(take),'choose unique donor events')
        check(type(exist)is list and len(exist)<=4096 and all(type(z)is list and len(z)==2 and
              all(exact_int(x) and x>=0 for x in z) for z in exist),'existing uses [target index, donor index]')
    check(sum(len(b['take']) for b in beds)<=4096,'too many imported events')

def reroute(plan,rows):
    """Select full-mix reference takes explicitly. Never move a soundtrack by name or heuristic."""
    cues=plan['cues'];out=[]
    for group in rows:
        check(all(k<len(cues)for k in group),'unknown composite index')
        x=cues[group[0]]
        check(x['stem'] in ROLES and x.get('polarity',1)==1,'select a positive dialogue or effect bed')
        l,r=span(x)
        for k in group[1:]:
            c=cues[k];a,b=span(c)
            check(c['stem']==x['stem'] and c.get('polarity',1)==-1 and l<=a<b<=r,
                  'correction must be inverted and inside its composite on the same bus')
        out.append(dict(previous=x['stem'],indices=group,stem='remainder'))
        for k in group:cues[k]['stem']='remainder'
    return out

def arrangement(src,dst,req,hashes):
    dc=src['cues'];tc=dst['cues']
    check(not src.get('duck'),'pre-render donor global ducking first')
    check(len(tc)+sum(len(x['take'])for x in req['beds'])<=4096,'too many combined events')
    result=[];used=set();mapped=set()
    for spec in req['beds']:
        i=spec['index'];a,b=spec['reference']
        check(i<len(tc),'unknown bed')
        parent=tc[i]
        check(parent['stem']=='remainder' and parent.get('polarity',1)==1 and not parent.get('source_subframe') and
              b<=src['length'] and b-a==parent['length'],'choose a positive frame-aligned remainder matching the donor range')
        desired=set(spec['take']);skip=set()
        local=dict(parent,source=a)
        for k,j in spec.get('existing',[]):
            check(k<len(tc)and k not in used and j<len(dc)and j not in skip|desired and dc[j]['stem'] in ROLES,
                  'ambiguous retained event')
            copy_event=lift(dc[j],local,lambda x:x)
            check(copy_event and identity(copy_event)==identity(tc[k]) and
                  hashes['target'][tc[k]['media']]==hashes['donor'][dc[j]['media']],'existing source or clock differs')
            used.add(k);skip.add(j)
        def same_window(q):
            x,y=span(q)
            return x<b and a<y
        check(all(j<len(dc) and dc[j]['stem'] in ROLES and dc[j].get('polarity',1)==1 and same_window(dc[j])
                  for j in desired),'only contributing positive dialogue/effects can be recovered')
        for j in desired:
            event=lift(dc[j],local,lambda x:x)
            sig=(hashes['donor'][event['media']],event['at'],event['source'],event.get('source_subframe',0),event['length'])
            check(sig not in mapped,'repeated extraction of the same clock')
            mapped.add(sig)
            for original in tc:
                if original['stem'] not in ROLES:continue
                if (hashes['target'][original['media']],original['at'],original['source'],original.get('source_subframe',0),
                    original['length'])==sig:
                    raise ValueError('target already contains this event')
        relevant=[j for j,c in enumerate(dc)if j not in skip and same_window(c)]
        check(any(dc[j]['stem']=='remainder' for j in relevant),'donor needs an independently reconstructed bed')
        result.append((i,a,b,desired,relevant,local))
    return result

def render_piece(plan,expected,events,selection,out,a,b):
    """Write the unprocessed residual. Independent source pieces keep their edit handles and fades."""
    import soundfile as sf,numpy as np
    start=a*TICK;end=b*TICK
    mx=0.;squared=0.;peak=0.;energy=Counter();h=hashlib.sha256()
    with sf.SoundFile(out,'x',48000,2,subtype='FLOAT')as dest,sf.SoundFile(expected)as target:
        target.seek(plan['source']*TICK)
        for first in range(start,end,BLOCK):
            stop=min(end,first+BLOCK)
            bed=np.zeros((stop-first,2),np.float64)
            extra=np.zeros_like(bed)
            for j,(_,path,at,src,n,db,fi,fo,shape,inherited) in events:
                l=max(at,first);r=min(at+n,stop)
                if l>=r:continue
                x,y=l-at,r-at
                data=read_span(sf,np,path,src+x,y-x,inherited)
                val=data*curve(np,x,y,n,db,fi,fo,at,None,shape,inherited)[:,None]
                if j in selection:
                    extra[l-first:r-first]+=val
                    energy[j]+=float(np.sum(val.astype('float64')**2))
                else:bed[l-first:r-first]+=val
            z=bed.astype('float32')
            ground=target.read(stop-first,dtype='float32',always_2d=True)
            check(ground.shape==bed.shape and np.isfinite(ground).all(),'invalid target samples')
            err=abs(z.astype('float64')+extra-ground);maximum=float(err.max())
            check(maximum<=LIMIT,'donor sum differs from target bed at reference frame '+str(first//TICK)+
                  ', maximum error '+str(maximum))
            mx=max(mx,maximum);squared+=float((err**2).sum());peak=max(peak,float(abs(z).max()))
            h.update(z.tobytes());dest.write(z)
    check(all(energy[j]>0 for j in selection),'no energy in selected donor event')
    check(dest.closed and sf.info(out).frames==end-start,'wrong residual duration')
    check_hash=hashlib.sha256()
    for block in sf.blocks(out,blocksize=BLOCK,dtype='float32'):
        check_hash.update(block.tobytes())
    check(check_hash.digest()==h.digest(),'residual changed after write')
    return dict(samples=end-start,max_error=mx,rms_error=(squared/(2*(end-start)))**.5,
                pcm_sha256=h.hexdigest(),float_peak=peak,source_indices=sorted(selection))

def compile_events(root,plan):
    n,groups,need,_=compile_plan(root,plan)
    check(compatible(need),'48k stereo WAV required')
    it={p:iter(v)for p,v in groups.items()}
    return [next(it[root/c['media']])for c in plan['cues']]

def null_check(folder,plan,ground):
    import numpy as np,soundfile as sf
    n,v,_,duck=compile_plan(folder,plan);peak=0.;square=0.;count=0;per={}
    check(ground.resolve(strict=True)==ground and ground.is_dir(),'invalid target proof stems')
    for k in ('mix-preview','music'):
        f=ground/(k+'.wav')
        check(f.resolve(strict=True)==f and f.is_file(),'missing proof stem')
        data=sf.info(f)
        check(data.frames==n and data.channels==2 and data.samplerate==48000 and data.subtype=='FLOAT',
              'target needs full duration float stereo')
    with sf.SoundFile(ground/'mix-preview.wav')as old,sf.SoundFile(ground/'music.wav')as oldmusic:
        for a in range(0,n,30*48000):
            b=min(n,a+30*48000)
            with tempfile.TemporaryDirectory(dir=folder)as td:
                q=Path(td)
                write_stems(v,duck,a,b,q)
                for z in sf.blocks(q/'mix-preview.wav',blocksize=BLOCK,dtype='float32'):
                    x=old.read(len(z),dtype='float32')
                    err=abs(x.astype('float64')-z)
                    maximum=float(err.max())
                    check(maximum<=LIMIT,'combined PCM mismatch at sample '+str(count))
                    peak=max(peak,maximum);square+=float((err**2).sum());count+=len(z)
                for z in sf.blocks(q/'music.wav',blocksize=BLOCK,dtype='float32'):
                    check(np.array_equal(z,oldmusic.read(len(z),dtype='float32')),'score bus changed')
                for kind in ('dialogue','effects','music','remainder','mix-preview'):
                    h=per.setdefault(kind,hashlib.sha256())
                    with sf.SoundFile(q/(kind+'.wav'))as f:
                        while buf:=f.buffer_read(BLOCK,dtype='float32'):h.update(bytes(buf))
    check(n==count,'short programme check')
    return dict(samples_per_channel=n,max_abs_error=peak,rms_error=(square/(2*n))**.5,
                music_sample_identical=True,pcm_sha256={k:h.hexdigest()for k,h in per.items()})

def branch(donor,target,req,output,*,linked=False):
    validate(req)
    roots={'donor':donor,'target':target}
    for p in (donor,target,output):
        check(not str(p).startswith(('//','\\\\')) and p.absolute()==p.resolve(),'local unrepointed paths required')
    roots={k:p.resolve(strict=True)for k,p in roots.items()}
    out=output.resolve()
    check(roots['donor']!=roots['target'] and not any(out.is_relative_to(p)for p in roots.values()),
          'choose independent parents and a fresh sibling project')
    check(out.parent.is_dir() and not os.path.lexists(out),'destination exists or its parent is unavailable')
    if linked:check(all(p.stat().st_dev==out.parent.stat().st_dev for p in roots.values()),'same volume required')
    versions={};hashes={};receipts={};media={};known={};pins={}
    for role,root in roots.items():
        binding=req[role]
        h=binding['base_sha256']
        f=root/'receipts'/(binding['proof']+'.json')
        receipt,fp=read_local(f)
        check(fp==binding['receipt_sha256'],'proof receipt changed')
        v,table=open_base(root,binding['proof'],h,allow_duck=role=='target')
        check(read_local(saved(root,v['rev']))==(v,h) and read_local(f)==(receipt,fp),'binding changed')
        check(receipt.get('output')=='outputs/'+binding['proof']+'.mp4' and not v['mix']['ops'],'expected a verified explicit mix')
        versions[role]=v;hashes[role]=table;receipts[role]=receipt
        for rel in table:
            p=root/rel
            check(type(rel)is str and all(c not in ('','.','..') for c in rel.split('/')) and
                  not any(c in rel for c in ('\\',':','\0')) and p.resolve(strict=True)==p and p.is_relative_to(root)
                  and p.is_file() and p.suffix.lower()in ('.wav','.mp4','.png'),'invalid proof media path')
            pins[(role,rel)]=file_id(p)
    src=versions['donor']['audio_plan'];dst=versions['target'];plan=copy.deepcopy(dst['audio_plan'])
    routing=reroute(plan,req.get('composites',[]))
    stages=arrangement(src,plan,req,hashes)
    values=compile_events(roots['donor'],src)
    compile_events(roots['target'],plan)
    music=[(j,row.copy())for j,row in enumerate(plan['cues'])if row['stem']=='music']
    prefix='recovered-audio'
    def use(role,rel):
        key=role,rel
        if key in known:return known[key]
        check(rel in hashes[role],'unknown proof media')
        if role=='target':
            check(rel.split('/')[0].casefold() not in (prefix,'project.json','revisions','receipts','outputs',
                  'parts.json','parts-request.json','source-integrity.json','.write.lock'),'reserved project path')
            local=rel
        else:local=prefix+'/source/'+rel
        check(local.casefold()not in media,'ambiguous file path')
        known[key]=local;media[local.casefold()]=dict(root=role,source=rel,path=local,sha256=hashes[role][rel],
                                                     bytes=pins[key][2])
        return local
    for c in dst['timeline']['clips']+(dst.get('layers')or []):use('target',c['asset'])
    replace={i for i,*_ in stages}
    for j,c in enumerate(plan['cues']):
        if j not in replace:use('target',c['media'])
    for i,a,b,desired,relevant,local in stages:
        for j in sorted(desired):use('donor',src['cues'][j]['media'])
    proof=req['target']['proof']
    check(receipts['target']['stems']=='outputs/'+proof+'-stems','need local complete preview stems')
    ground=roots['target']/receipts['target']['stems']
    space=sum((b-a)*TICK*8 for _,a,b,*_ in stages)+256*1024**2
    if not linked:space+=sum(z['bytes'] for z in media.values())
    check(shutil.disk_usage(out.parent).free>space,'insufficient local space for a safe split')
    report=dict(schema='cutlab-parts-1',roots={k:str(v)for k,v in roots.items()},linked=linked,
                proofs={k:req[k]for k in roots},routing=routing,files=list(media.values()),beds=[],events=[],
                note='Estimated source events. Only the explicit mapping is used. Residual retains room, score corrections, bleed and unmatched sounds. Source clips may be composite. Linked media must remain immutable.')
    with tempfile.TemporaryDirectory(dir=out.parent,prefix='.unpack-')as temp:
        stage=Path(temp)/'project';stage.mkdir()
        for entry in media.values():
            k,rel=entry['root'],entry['source'];p=roots[k]/rel
            dest=stage/entry['path']
            dest.parent.mkdir(parents=True,exist_ok=True)
            check(dest.resolve()==dest and dest.is_relative_to(stage) and not os.path.lexists(dest)
                  and p.resolve(strict=True)==p and file_id(p)==pins[k,rel],'staged source changed')
            if linked:os.link(p,dest)
            else:
                with p.open('rb')as x,dest.open('xb')as y:shutil.copyfileobj(x,y,2**20)
            check(hash_file(dest)==entry['sha256'],'copied input differs: '+entry['path'])
        for i,a,b,desired,relevant,local in stages:
            original=plan['cues'][i]
            asset=prefix+'/bed-%04d.wav'%i
            f=stage/asset;f.parent.mkdir(exist_ok=True)
            check(not os.path.lexists(f)and f.resolve()==f,'residual destination occupied')
            result=render_piece(original,roots['target']/original['media'],[(j,values[j])for j in relevant],desired,f,a,b)
            report['beds'].append(dict(index=i,path=asset,sha256=hash_file(f),reference=[a,b],
                    source_media=original['media'],source_start=original['source'],
                    source_sha256=hashes['target'][original['media']],**result))
            plan['cues'][i]=dict(original,source=0,media=asset)
            for j in sorted(desired):
                lifted=lift(src['cues'][j],local,lambda k:use('donor',k))
                report['events'].append(dict(index=len(plan['cues']),donor=j,bed=i,reference=a+lifted['at']-original['at'],
                                             role=lifted['stem'],at=lifted['at'],length=lifted['length']))
                plan['cues'].append(lifted)
        check(music==[(i,m)for i,m in enumerate(plan['cues'])if m['stem']=='music'],'score edit changed')
        payload={k:copy.deepcopy(dst[k])for k in TRACKS if dst.get(k)is not None}
        payload.update(base=0,audio_plan=plan,note='Verified dialogue and effects lifted from explicitly mapped beds. Target score and picture unchanged.')
        initialize(stage,dst['timeline'],require_config(roots['target'])['kind'])
        change=work(stage,'edit',payload)
        check(change['rev']==1 and head(stage)['audio_plan']==plan,'saved plan changed')
        report['revision_sha256']=hash_file(saved(stage,1))
        report['null_test']=null_check(stage,plan,ground)
        from reuse_picture import picture_key
        check(picture_key(head(stage))==picture_key(dst),'picture or captions changed')
        for role,root in roots.items():
            check(head(root)==versions[role] and read_local(saved(root,versions[role]['rev']))[1]==req[role]['base_sha256']
                  and read_local(root/'receipts'/(req[role]['proof']+'.json'))==(receipts[role],req[role]['receipt_sha256']),
                  'parent revision or receipt changed')
        for (role,rel),state in pins.items():
            path=roots[role]/rel
            check(path.resolve(strict=True)==path and file_id(path)==state,'source changed during branch: '+rel)
        for m in [*media.values(),*report['beds']]:
            check(hash_file(stage/m['path'])==m['sha256'],'input changed after split: '+m['path'])
        for k,obj in [('parts.json',report),('parts-request.json',req)]:
            write_new(stage/k,obj)
            check(read_local(stage/k)[0]==obj,'split report changed')
        check(not os.path.lexists(out) and out.resolve()==out,'destination appeared or changed')
        stage.rename(out)
    return dict(**change,events=len(plan['cues']),added=len(report['events']),beds=len(report['beds']),
                layers=len(dst.get('layers')or []),null_test=report['null_test'],revision_sha256=report['revision_sha256'])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('donor',type=Path);p.add_argument('target',type=Path)
    p.add_argument('request',type=Path);p.add_argument('new_project',type=Path)
    p.add_argument('--linked',action='store_true',help='Share only immutable, same-volume, proof-bound media via hard links.')
    a=p.parse_args()
    try:print(json.dumps(branch(a.donor,a.target,read(a.request),a.new_project,linked=a.linked)))
    except (ValueError,KeyError,RuntimeError,TypeError,AttributeError,OSError)as e:
        print('Refused:',e,file=sys.stderr);return 2
    return 0

if __name__=='__main__':sys.exit(main())
