"""Import local UTF-8 time-matched Chinese and English SRTs into independent lanes.
A derived display track is calculated on demand, never persisted as a second truth.
The original SRT is read-only. All times use [in,out) at 30 fps.
"""
from pathlib import Path
import hashlib,re
from cutlab import check

MODES=('zh','en','both')
HAN=re.compile(r'[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003134f]')
TC=r'(\d{2,3}):([0-5]\d):([0-5]\d)[,.](\d{3})'
TIMES=re.compile(TC+r'[ \t]+-->[ \t]+'+TC,re.ASCII)
def frames(h,m,s,ms):
    return (((int(h)*60+int(m))*60+int(s))*1000+int(ms))*30//1000+(int(ms)*30%1000>=500)

def validate(lanes,n):
    from prooftracks import validate_cues
    check(type(lanes) is dict and set(lanes)=={'zh','en'}, 'caption_tracks requires zh and en lanes')
    for v in lanes.values():
        validate_cues(v,n)
        check(all('\n' not in c['text'] and len(c['text'])<=110 for c in v),'use one plain text line per language')
    check(lanes['zh'] or lanes['en'],'no subtitle events')
    return lanes

def parse(data,n,layout='auto'):
    check(layout in ('auto','zh-first','en-first'), 'unknown language order')
    text=data.decode('utf-8-sig').replace('\r\n','\n').replace('\r','\n').strip()
    lanes={'zh':[],'en':[]};removed=[];ids={'zh':[],'en':[]}
    blocks=re.split(r'\n[ \t]*\n(?:[ \t]*\n)*',text)
    check(0<len(blocks)<=1600,'SRT expects 1..1600 blocks')
    for pos,block in enumerate(blocks,1):
        lines=[l.strip() for l in block.split('\n')]
        check(len(lines) in (3,4) and re.fullmatch(r'[0-9]{1,9}',lines[0]),f'invalid SRT block {pos}')
        m=TIMES.fullmatch(lines[1])
        check(m is not None, f'invalid SRT time at block {pos}')
        a,b=frames(*m.groups()[:4]),frames(*m.groups()[4:])
        check(0<=a<b<=n,f'SRT time outside edit or collapsed at 30 fps, block {pos}')
        rows=lines[2:]
        for j,row in enumerate(rows):
            if layout=='auto':language='zh' if HAN.search(row) else 'en'
            else:
                check(len(rows)==2,'explicit language order requires two-line blocks')
                language=('zh','en')[j] if layout=='zh-first' else ('en','zh')[j]
            # Only remove ZWNJ between punctuation/whitespace in an otherwise Latin line.
            clean=re.sub(r'(?<=\s)\u200c(?=[、,.，。])','',row) if language=='en' else row
            if row!=clean:removed.append({'block':pos,'language':language,'removed':'U+200C','count':len(row)-len(clean)})
            lanes[language].append({'start':a,'end':b,'text':clean})
            ids[language].append((a,b,pos,int(lines[0])))
    for lane in lanes.values():lane.sort(key=lambda t:(t['start'],t['end']))
    validate(lanes,n)
    spans=[{(e['start'],e['end']) for e in v} for v in lanes.values()]
    return lanes,{'sha256':hashlib.sha256(data).hexdigest(),'blocks':len(blocks),'changes':removed,
                  'counts':{k:len(v) for k,v in lanes.items()},'paired':len(spans[0]&spans[1]),
                  'unpaired':len(spans[0]^spans[1]),'fps':30,'time_rounding':'nearest, half up',
                  'sources':{k:[[p,i] for a,b,p,i in sorted(v)] for k,v in ids.items()}}

def local(root,asset,n,layout='auto'):
    check(type(asset) is str and asset and ':' not in asset and '\\' not in asset and
          not any(x in ('','.','..') for x in asset.split('/')),'relative SRT path required')
    p=(root/asset).resolve(strict=True)
    check(p.is_relative_to(root.resolve()) and p.suffix.lower()=='.srt' and p.is_file() and
          p.stat().st_size<=2_000_000,'expected small local SRT under project root')
    return parse(p.read_bytes(),n,layout)

def combine(lanes,mode='both'):
    """Split the display at all language changes, preserving independent source cue bounds."""
    check(mode in MODES, 'invalid caption mode')
    if mode!='both':return [dict(x) for x in lanes[mode]]
    events={}
    for lang,row in lanes.items():
        for item in row:
            events.setdefault(item['start'],{})[lang]=item['text']
            events.setdefault(item['end'],{})[lang]=None
    display=[];active={};prev=0
    for t,changes in sorted(events.items()):
        txt='\n'.join(active[k] for k in ('zh','en') if active.get(k))
        if t>prev and txt:
            if display and display[-1]['end']==prev and display[-1]['text']==txt:display[-1]['end']=t
            else:display.append(dict(start=prev,end=t,text=txt))
        active.update(changes);prev=t
    return display

def visible(d,mode=None):
    if d.get('caption_tracks'):
        return combine(d['caption_tracks'],mode if mode is not None else d.get('caption_mode') or 'both')
    check(mode is None, 'language selection requires independent caption tracks')
    return d.get('captions') or []

def write_srt(path,cues):
    from prooftracks import timecode
    with path.open('x',encoding='utf-8-sig',newline='\n') as f:
        for j,c in enumerate(cues,1):
            f.write(f"{j}\n{timecode(c['start'])} --> {timecode(c['end'])}\n{c['text']}\n\n")


def validate_positions(ranges,n):
    """Optional top-aligned intervals in project frames. Keep text+timing lanes clean."""
    if ranges is None:return
    check(type(ranges) is list and len(ranges)<=512,'invalid caption_top ranges')
    last=0
    for pair in ranges:
        check(type(pair) is list and len(pair)==2 and all(type(t) is int for t in pair)
              and last<=pair[0]<pair[1]<=n,'caption_top ranges must be ordered and non-overlapping')
        last=pair[1]

def window_positions(ranges,a,b):
    return [[max(i,a)-a,min(j,b)-a] for i,j in ranges or [] if i<b and j>a]

def position_spans(a,b,ranges):
    """Yield split [in,out),top flags for ASS only. SRT stays a single event."""
    t=a
    for i,j in ranges or []:
        if j<=t:continue
        if i>=b:break
        if i>t:yield t,i,False
        yield max(i,t),min(b,j),True
        t=min(b,j)
        if t>=b:return
    if t<b:yield t,b,False

def validate_height(rows,n,top=None):
    """Vertical midpoint of a two-line text block, in a 1080-unit safe area."""
    if rows is None:return
    check(type(rows) is list and len(rows)<=512,'invalid caption_y intervals')
    last=0
    for v in rows:
        check(type(v) is list and len(v)==3 and all(type(i) is int for i in v)
              and last<=v[0]<v[1]<=n and 150<=v[2]<=930,
              'caption_y expects ordered [in,out,y], y in 150..930')
        check(not any(a<v[1] and b>v[0] for a,b in top or []),'caption_y intersects caption_top')
        last=v[1]

def window_height(rows,a,b):
    return [[max(i,a)-a,min(j,b)-a,y] for i,j,y in rows or [] if i<b and j>a]

def positioned(a,b,top=None,rows=None):
    """Split only the ASS representation at position boundaries. Don't break sidecars."""
    if not rows:
        yield from position_spans(a,b,top)
        return
    t=a
    for i,j,y in sorted([(i,j,True) for i,j in top or []]+[tuple(v) for v in rows]):
        if j<=t:continue
        if i>=b:break
        if i>t:yield t,i,False
        yield max(i,t),min(j,b),y
        t=min(b,j)
        if t==b:return
    if t<b:yield t,b,False

def validate_baked(ranges,n):
    """Footage that already has subtitles in the pixels. Never burn text twice."""
    if ranges is None:return
    check(type(ranges) is list and len(ranges)<=512,'invalid baked ranges')
    last=0
    for item in ranges:
        check(type(item) is list and len(item)==2 and all(type(v) is int for v in item) and
              last<=item[0]<item[1]<=n,'baked ranges must be ordered and non-overlapping')
        last=item[1]

def for_burn(captions,ranges):
    if not ranges:return list(captions)
    out=[]
    for cue in captions:
        lo,hi=cue['start'],cue['end']
        for a,b in ranges:
            if a>=hi:break
            if b<=lo:continue
            if a>lo:out.append({**cue,'start':lo,'end':a})
            lo=max(lo,b)
            if lo>=hi:break
        if lo<hi:out.append({**cue,'start':lo})
    return out
