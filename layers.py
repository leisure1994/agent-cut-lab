"""Independent positioned MP4/alpha PNG tracks over a 30 fps scored cut.
Track 2 starts above V1, 8 is topmost. [at,at+length) positions are global.
"""
from pathlib import Path
import re, math
from cutlab import check,media_path,exact_int
from cutcore import spans
from baseline_ingest import parse_mp4

def layer_path(root,value):
    check(isinstance(value,str) and value and ':' not in value and '\\' not in value and
          '\0' not in value and all(v not in ('','.','..') for v in value.split('/')), 'local layer path required')
    p=(root/value).resolve(strict=True)
    check(p.is_relative_to(root.resolve()) and p.is_file() and p.suffix.lower() in ('.png','.mp4'),
          'use a PNG or MP4 under project root for the layer')
    return p

def validate_layers(root,t,layers,plan):
    if layers is None:return
    check(type(layers) is list and len(layers)<=512,'expected at most 512 overlay events')
    if not layers:return
    check(plan is not None, 'layered renders need an explicit audio plan. Overlay audio is never implicit.')
    n=spans(t)[1]
    seen={c['id'] for c in t['clips']}; sz={}; lanes={}
    required=set('id asset source at length lane'.split())
    mapped_total=0
    for c in layers:
        check(type(c) is dict and required<=c.keys()<=required|{'enabled','fade_in','fade_out','opacity','crop_bp','rect_bp','cadence24','frame_map','grade_yuv'},'invalid layer fields')
        check(type(c.get('enabled',True)) is bool,'layer enabled must be a boolean')
        i=c['id'];k=c['lane']
        check(type(i) is str and re.fullmatch('[a-zA-Z0-9_-]{1,80}',i) and i not in seen, 'duplicate or invalid layer ID')
        seen.add(i)
        check(exact_int(k) and 2<=k<=8,'overlay lane must be an integer 2..8')
        a,b,s,fi,fo=(c.get(x,0) for x in ('at','length','source','fade_in','fade_out'))
        check(all(exact_int(x) and x>=0 for x in (a,b,s,fi,fo)) and b>0 and a+b<=n and fi+fo<=b,
              'invalid layer boundaries or fades')
        # Normalized edges in basis points. Reject bool/float and cropped-away regions.
        for key in ('crop_bp','rect_bp'):
            if key in c:
                v=c[key]
                check(type(v) is list and len(v)==4 and all(exact_int(x) and 0<=x<=10000 for x in v)
                      and v[2]-v[0]>=250 and v[3]-v[1]>=250,
                      key+' requires [left,top,right,bottom] in 0..10000, minimum side 250')
        opacity=c.get('opacity',1)
        check(type(opacity) in (int,float) and .0<opacity<=1.,'opacity must be in (0,1]')
        path=layer_path(root,c['asset'])
        if path not in sz:
            if path.suffix.lower()=='.png':
                from PIL import Image
                with Image.open(path) as im:
                    check(im.format=='PNG' and im.width*im.height<=33554432 and not getattr(im,'is_animated',False),'invalid graphic')
                    im.verify()
                sz[path]=None
            else:sz[path]=parse_mp4(path)['frames']
        if 'grade_yuv' in c:
            grade=c['grade_yuv']
            check(sz[path] is not None and type(grade) is list and len(grade)==6 and
                  all(exact_int(z) for z in grade) and all(500<=g<=1600 for g in grade[::2]) and
                  all(-480<=b<=480 for b in grade[1::2]),'grade_yuv requires Y U V gain/shift pairs on a video layer')
        if 'frame_map' in c:
            seq=c['frame_map']
            mapped_total+=b
            check(sz[path] is not None and 'cadence24' not in c,'frame_map needs MP4 without cadence24')
            check(type(seq) is list and len(seq)==b and b<=1800 and mapped_total<=32768,
                  'frame_map needs one index per frame, up to 1800 per layer and 32768 per edit')
            check(all(exact_int(z) and 0<=z<sz[path] for z in seq) and seq[0]==s,
                  'frame_map must start at source and remain in media')
            check(all(0<=y-x<=4 for x,y in zip(seq,seq[1:])), 'frame_map needs forward steps from 0 to 4')
        else:
            check(s==0 if sz[path] is None else s+b<=sz[path], 'overlay exceeds source media')
        if 'cadence24' in c:
            phase=c['cadence24']
            check(sz[path] is not None and exact_int(phase) and phase in CADENCE,
                  'cadence24 is an integer -2..4 for normalized 24p movies')
        lanes.setdefault(k,[]).append((a,a+b))
    for row in lanes.values():
        row.sort()
        check(all(x[1]<=y[0] for x,y in zip(row,row[1:])), 'overlaps require distinct video lanes')

def parts(clips,layers,offset):
    """Group sequential overlays into bounded decode jobs, preserving absolute time.
    A boundary occurs at a layer start or within a mapped run. Continuing layers retain their
    source position and fade envelope in the next job. Seven lanes can coincide.
    """
    # Disabled alternates still validate and reserve their lanes. They must never
    # create rendering boundaries or disturb an adjacent fade/retime/colour conversion.
    layers=[e for e in (layers or []) if e.get('enabled',True)]
    for lo,hi,c in clips:
        a=lo+offset;b=hi+offset
        events=sorted((e for e in (layers or []) if e['at']<b and e['at']+e['length']>a),
                      key=lambda e:(e['at'],e['lane']))
        x=a
        while x<b:
            rest=[e for e in events if e['at']+e['length']>x]
            # Avoid restarting long reads at every edit. Stop before introducing
            # an eighth input, including when multiple lanes start together.
            y=rest[7]['at'] if len(rest)>7 else b
            # FFmpeg shuffleframes holds a whole block. Limit all live maps to 64
            # held source frames combined. This also bounds command-line length.
            maps=[e for e in rest if 'frame_map' in e and e['at']<y]
            y=min([y]+[e['at'] for e in maps if e['at']>x])
            here=[e for e in maps if e['at']<=x]
            if here:
                from bisect import bisect_right
                cap=64//len(here)
                for e in here:
                    z=e['frame_map'];at=e['at'];u=x-at;v=min(y-at,len(z),u+cap)
                    if v+at<y or z[v-1]-z[u]>=cap:
                        y=min(y,at+bisect_right(z,z[u]+cap-1,u,v))
            check(x<y<=b,'too many overlapping layers')
            active=sorted((e for e in rest if e['at']<y),key=lambda e:e['lane'])
            src={**c,'start':c['start']+x-a,'end':c['start']+y-a}
            yield x,y,src,active
            x=y

# Optional normalized 24p cadence. The input was conformed by source_bin
# (fps=30:round=near) and the duplicate of each five is at source 2.
# Entries are relative source sample offsets, indexed by ABSOLUTE source
# phase. A rotation keeps every shuffle inside its own group of five.
CADENCE={
    -2:(-1,-1,-1,0,0),
    -1:(0,-1,-1,0,0),
     0:(0,-1,0,0,0),
     1:(0,0,0,0,0),
     2:(0,0,1,0,0),
     3:(0,0,1,1,0),
     4:(0,0,1,1,1),
}
def cadence_window(source,n,total,phase):
    """Return absolute decode handles and a frame-exact local filter.
    The source file owns the cadence clock, including inside preview windows.
    Tails never read past EOF. No interpolation and no changes to audio.
    """
    check(phase in CADENCE and 0<=source<source+n<=total,'invalid cadence window')
    if phase==1:return source,source+n,''
    offsets=CADENCE[phase]
    for anchor in range(5):
        grid=[j+offsets[(anchor+j)%5] for j in range(5)]
        if min(grid)>=0 and max(grid)<5:break
    else:raise ValueError('invalid cadence rotation')
    a=source-(source-anchor)%5
    b=source+n+(anchor-source-n)%5
    left=max(0,a);right=min(total,b)
    start=source-a
    pad=''
    if a<0 or b>total:
        pad=f'tpad=start_mode=clone:start={left-a}:stop_mode=clone:stop={b-right},'
    order=' '.join(str(v) for v in grid)
    chain=(f"settb=1/30,setpts=N,{pad}shuffleframes=mapping='{order}',"
           f"trim=start_frame={start}:end_frame={start+n},")
    return left,right,chain

def mapped_window(seq):
    """A monotonic source clock on normalized 30p media. No interpolation.
    A single read can serve acceleration, holds and mixed motion. Pad only
    to fill the final shuffle block. The output clock is reset by layer_graph.
    """
    a=seq[0];b=seq[-1]+1
    m=max(len(seq),b-a)
    check(m<=64,'mapped block too large')
    if b-a==len(seq) and all(v==a+i for i,v in enumerate(seq)):return a,b,''
    pad='tpad=stop_mode=clone:stop='+str(m-(b-a))+',' if b-a<m else ''
    order=' '.join(str(j-a) for j in seq)+(' 0'*(m-len(seq)))
    return a,b,(f"settb=1/30,setpts=N,{pad}shuffleframes=mapping='{order}',"
                f"trim=start_frame=0:end_frame={len(seq)},")

def grade_layer(e):
    """Optional SDR fit for normalized BT.709 studio-range movies.
    Y pivots at code 16, U and V at 128. Preserve a neutral component as-is.
    Gains are per mille, additive shifts in tenths of an 8-bit code value.
    """
    if 'grade_yuv' not in e:return ''
    terms=[]
    for i,(tag,z,hi) in enumerate([('y',16,235),('u',128,240),('v',128,240)]):
        g,b=e['grade_yuv'][2*i:2*i+2]
        if (g,b)==(1000,0):continue
        terms.append(f"{tag}='clip(floor((val-{z})*{g}/1000+{z}+({b})/10+0.5),16,{hi})'")
    return 'format=yuv420p,lutyuv='+':'.join(terms)+',' if terms else ''

def fit_layer(w,h,e):
    """Crop before resizing. Explicit output rectangles fill their box.
    Round matching boundaries to the same even pixel across 4:2:0 cells.
    All unpainted areas are transparent, preserving the underlying video.
    """
    crop=''
    if 'crop_bp' in e:
        # Exact crop permits even boundaries on odd-size sources. Round the
        # endpoints independently so adjacent crops share a common seam.
        x,y,r,b=e['crop_bp']
        def edge(dim,k):
            return f'trunc({dim}*{k}/20000+0.5)*2' if k<10000 else f'trunc({dim}/2)*2'
        left=edge('iw',x);top=edge('ih',y)
        cw=f'max(2\\,{edge("iw",r)}-({left}))'
        ch=f'max(2\\,{edge("ih",b)}-({top}))'
        crop=f'crop=w={cw}:h={ch}:x={left}:y={top}:exact=1,'
    if 'rect_bp' in e:
        x,y,r,b=e['rect_bp']
        def edge(dim,k):return 2*((dim*k+10000)//20000)
        left,top=edge(w,x),edge(h,y)
        width,height=edge(w,r)-left,edge(h,b)-top
        check(width>=2 and height>=2 and width+left<=w and height+top<=h,'empty output rectangle')
        return (crop+f'scale={width}:{height}:out_color_matrix=bt709,format=rgba,'
                f'pad={w}:{h}:{left}:{top}:color=black@0,setsar=1')
    return (crop+f'scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:out_color_matrix=bt709,'
            f'format=rgba,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black@0,setsar=1')

def layer_graph(root,w,h,base,lo,hi,events,cache=None):
    """Decode only intersecting layers. Apply fades in event time, before each slice."""
    args=[];graph=['[0:v:0]'+base+',settb=1/30,setpts=N[base0]']
    for ix,e in enumerate(events,1):
        p=layer_path(root,e['asset']);still=p.suffix.lower()=='.png'
        args+=['-threads','1','-protocol_whitelist','file,pipe']
        if still:args+=['-f','image2','-pattern_type','none','-loop','1','-framerate','30']
        else:args+=['-f','mov']
        left=max(lo,e['at']);right=min(hi,e['at']+e['length'])
        start=left-e['at'];n=right-left
        read_start=0 if still else e['source']+start
        count=n;remap=''
        if not still:
            from fast30 import seek
            if 'frame_map' in e:
                read_start,end,remap=mapped_window(e['frame_map'][start:start+n])
                count=end-read_start
            elif 'cadence24' in e:
                read_start,end,remap=cadence_window(read_start,n,parse_mp4(p)['frames'],e['cadence24'])
                count=end-read_start
            opts,read_start,_=seek(p,read_start,read_start+count,cache if cache is not None else {})
            args+=opts
        args+=['-i',str(p)]
        fi,fo=e.get('fade_in',0),e.get('fade_out',0)
        # Use event-local PTS with time-based fade expressions; reset to part-local PTS for overlay.
        chain=(f'[{ix}:v:0]trim=start_frame={read_start}:end_frame={read_start+count},{remap}settb=1/30,setpts=N+{start},'
               +grade_layer(e)+fit_layer(w,h,e))
        alpha=e.get('opacity',1.)
        if alpha!=1:chain+=f',colorchannelmixer=aa={alpha:.9f}'
        if fi:chain+=f',fade=t=in:st=0:d={fi/30:.9f}:alpha=1'
        if fo:chain+=f',fade=t=out:st={(e["length"]-fo)/30:.9f}:d={fo/30:.9f}:alpha=1'
        chain+=f',settb=1/30,setpts=N+{left-lo},scale=iw:ih:out_color_matrix=bt709:out_range=tv,format=yuva420p[l{ix}]'
        graph.append(chain)
        graph.append(f"[base{ix-1}][l{ix}]overlay=0:0:format=yuv420:eof_action=pass:repeatlast=0:enable='between(n,{left-lo},{right-lo-1})'[base{ix}]")
    return args+['-filter_complex_threads','1','-filter_complex',';'.join(graph),'-map',f'[base{len(events)}]']