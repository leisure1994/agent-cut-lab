"""PCM audition on the programme clock. Does not render video or create a new revision.
A single folder is published by rename, with the WAV(s) and their receipt kept together.
"""
from pathlib import Path
import hashlib,json,os,shutil,tempfile
from cutlab import check,exact_int
from cutcore import spans
from mixdown import compile_plan,local
from streammix import compatible,write_stems
from media_integrity import file_id,load_baseline,hash_file,read_local
from track_window import request,bounds

BUSES=('dialogue','music','effects','remainder')
def listen(root,rev,args):
    import numpy as np
    import soundfile as sf
    required={'name','base','window'}
    check(type(args) is dict and required<=args.keys()<=required|{'base_sha256','changes','note','buses','indices','verify_from','compare'},
          'listen needs name, base, window and optional buses or indices, compare, changes, base_sha256, verify_from, note')
    check(exact_int(args['base']) and args['base']==rev['rev'],'stale base')
    label=args['name']
    import re
    check(type(label) is str and re.fullmatch('[A-Za-z0-9_-]{1,48}',label),'invalid listen name')
    check(type(args.get('note','')) is str and len(args.get('note',''))<=400,'invalid note')
    win=args['window']
    check(type(win) is list and len(win)==2 and all(exact_int(k) for k in win) and
          0<=win[0]<win[1]<=spans(rev['timeline'])[1] and win[1]-win[0]<=1800,'listen needs 1..1800 frames')
    a,b=win
    check('audio_plan' in rev and rev['audio_plan'].get('unit')=='frames' and rev['audio_plan'].get('fps')==30,
          'listen requires a saved 30 fps audio plan')
    plan=rev['audio_plan']
    check('verify_from' not in args or type(args['verify_from']) is str,'invalid verification proof')
    baseline=load_baseline(root,args.get('verify_from'))
    project=root/'revisions'/('%06d.json'%rev['rev'])
    doc,identity=read_local(project)
    check(doc==rev and ('base_sha256' not in args or identity==args['base_sha256']),'base fingerprint mismatch')
    current={c['stem'] for c in plan['cues']}
    buses=args.get('buses',[k for k in BUSES if k in current])
    check(type(buses) is list and 1<=len(buses)<=4 and all(type(k) is str and k in BUSES and k in current for k in buses)
          and len(set(buses))==len(buses),'choose distinct buses present in this audio plan')
    buses=[k for k in BUSES if k in buses]
    selected=None
    if 'indices' in args:
        indices=args['indices']
        check('buses' not in args,'choose indices or buses, not both')
        check(type(indices) is list and 1<=len(indices)<=128 and
              all(exact_int(i) and 0<=i<len(plan['cues']) for i in indices) and
              len(set(indices))==len(indices),'choose distinct sound indices, up to 128')
        selected=set(indices)
        buses=[k for k in BUSES if any(plan['cues'][i]['stem']==k for i in selected)]
    compare=args.get('compare',False)
    check(type(compare) is bool and (not compare or 'changes' in args),'compare needs an audio change')
    proposal=None
    if 'changes' in args:
        intent={k:args[k] for k in ('base','changes','note') if k in args}
        change=request(rev,intent)
        check('audio_plan' in change and all(v['target']=='sound' for v in args['changes']),'listen accepts sound changes only')
        proposal=change['audio_plan']
        for command in args['changes']:
            i=command['index']
            check(selected is None or i in selected,'change outside solo selection')
            check(plan['cues'][i]['stem'] in buses and any(x<b and y>a for x,y in
                  (bounds('sound',p['cues'][i]) for p in (plan,proposal))),'change outside selected window or buses')
    if selected is not None:
        for i in selected:
            check(any(x<b and y>a for x,y in
                (bounds('sound',p['cues'][i]) for p in (plan,proposal or plan))),'solo selection outside window')
    check((root/'outputs').resolve(strict=True)==root/'outputs' and (root/'outputs').is_dir(),'invalid output directory')
    out=root/'outputs'/('listen-'+label)
    check(not os.path.lexists(out),'listen output already exists')
    n=(b-a)*1600
    check(shutil.disk_usage(out.parent).free>32*1024*1024+8*n*(6+int(compare)),'insufficient space for a listening pass')
    sources={}
    def files(p):
        for index,c in enumerate(p['cues']):
            if selected is not None and index not in selected:continue
            if c['stem'] in buses and c['at']<b and a<c['at']+c['length']:
                path=local(root,c['media'])
                check(path.suffix.lower()=='.wav' and path==root/c['media'],'listen needs local conformed WAVs')
                sources[c['media']]=path
    files(plan)
    if proposal:files(proposal)
    before={k:file_id(v) for k,v in sources.items()}
    def verify():
        check(all(file_id(v)==before[k] for k,v in sources.items()),'audio changed during listen')
        if baseline:
            for k,path in sorted(sources.items()):
                check(k in baseline['expected'] and hash_file(path)==baseline['expected'][k],
                      'media verification failed: '+k)
            check(load_baseline(root,args.get('verify_from'))==baseline,'media reference changed during listen')
    verify()
    compiled=[]
    versions=[('current',plan)]
    if proposal:versions=([('before',plan)] if compare else [])+[('after',proposal)]
    for key,p in versions:
        # Validate the full plan before filtering. Preserve event order, global duck
        # timing and immutable cue indices even for coincident takes of the same file.
        length,events,needed,duck=compile_plan(root,p)
        check(length==spans(rev['timeline'])[1]*1600 and compatible(needed),'listen needs a conform of all cues to 48 kHz stereo WAVs')
        if selected is None:
            events={path:[c for c in rows if c[0] in buses] for path,rows in events.items()}
        else:
            cursor={path:iter(rows) for path,rows in events.items()}
            wanted={path:[] for path in events}
            for index,c in enumerate(p['cues']):
                keypath=local(root,c['media'])
                item=next(cursor[keypath])
                if index in selected:wanted[keypath].append(item)
            events=wanted
        compiled.append((key,events,duck))
    report=dict(mode='listen',committed=False,base=rev['rev'],base_sha256=identity,
                window=win,samples=n,sample_rate=48000,channels=2,buses=buses,
                source_check='sha256' if baseline else 'identity_size_mtime',source_count=len(sources),
                note=args.get('note',''),changes=args.get('changes',[]),files={})
    if selected is not None:
        report['indices']=sorted(selected)
        report['inverted']=[i for i in sorted(selected) if plan['cues'][i].get('polarity',1)<0]
    if baseline:report['verified_from']=baseline['proof']
    with tempfile.TemporaryDirectory(dir=out.parent,prefix='.ear-') as tmp:
        stage=Path(tmp)/'ready'
        stage.mkdir()
        for key,events,duck in compiled:
            with tempfile.TemporaryDirectory(dir=tmp,prefix='buses-') as scratch:
                write_stems(events,duck,a*1600,b*1600,Path(scratch))
                track=stage/(key+'.wav')
                (Path(scratch)/'mix-preview.wav').rename(track)
                total=0;pk=0.;power=0.;sync=hashlib.sha256()
                for x in sf.blocks(track,blocksize=96000,dtype='float32'):
                    sync.update(x.tobytes());pk=max(pk,float(abs(x).max()))
                    power+=float(np.sum(x.astype('float64')**2))
                    total+=len(x)
                check(total==n,'incomplete output')
                report['files'][key]=dict(path=(out/track.name).relative_to(root).as_posix(),
                    sha256=hash_file(track),pcm_sha256=sync.hexdigest(),peak=pk,over_unity=pk>=1,rms=(power/(2*n))**.5)
        if compare:
            with sf.SoundFile(stage/'before.wav') as u,sf.SoundFile(stage/'after.wav') as v:
                first=last=None;changed=0;peak=0.
                for l in range(0,n,96000):
                    x=u.read(96000,dtype='float32');y=v.read(96000,dtype='float32')
                    idx=np.flatnonzero(np.any(x!=y,axis=1))
                    if not len(idx):continue
                    if first is None:first=a*1600+l+int(idx[0])
                    last=a*1600+l+int(idx[-1])+1
                    changed+=len(idx)
                    peak=max(peak,float(np.max(abs(x.astype('float64')-y))))
            report['difference']=dict(changed_samples=changed,absolute_span_48k=[first,last] if changed else None,peak_abs=peak)
        verify()
        check(read_local(project)==(rev,identity),'project changed during listen')
        current_revs=[int(k.stem) for k in project.parent.glob('*.json') if re.fullmatch(r'\d{6}',k.stem)]
        check(current_revs and max(current_revs)==rev['rev'],'head changed during listen')
        check(not os.path.lexists(out),'listen output appeared during render')
        with (stage/'listen.json').open('x',encoding='utf8') as h:json.dump(report,h,ensure_ascii=False,indent=2,allow_nan=False)
        stage.rename(out)
    return report
