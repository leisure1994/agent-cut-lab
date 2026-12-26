"""Frame-exact input seeks only for a checked zero-origin, CFR 30 Hz MOV movie.
For unverified assets fall back to the original frame-from-zero pipeline.
"""
from cutlab import check

def cfr30(src, cache):
    if src not in cache:
        try:
            import av
            from baseline_ingest import parse_mp4
            n=parse_mp4(src)['frames']
            with av.open(str(src), options={'protocol_whitelist':'file,pipe'}) as ct:
                s=ct.streams.video[0]
                if (s.frames==n and s.average_rate==30 and s.start_time==0 and
                    ct.start_time==0 and s.duration and s.duration*s.time_base*30==n):
                    cache[src]=n
                else:cache[src]=None
        except (ImportError,ValueError,OSError,TypeError,AttributeError,IndexError,ZeroDivisionError):
            cache[src]=None
    return cache[src]

def seek(src,a,b,cache):
    """An integer second of preroll avoids fractional seek rounding and fps duplication.
    The return value is (input arguments, remaining leading frames, known CFR).
    """
    n=cfr30(src,cache)
    if n is None:return [],a,False
    check(0<=a<b<=n,'frame range exceeds verified 30 fps media '+src.name)
    sec=max(0,a//30-1)
    return (['-ss',str(sec)] if sec else []),a-30*sec,True

def runs(clips):
    """Combine only directly adjoining, forward ranges of the same asset.
    Keep every underlying editorial cut in the project and interchange files.
    """
    pending=None
    for l,r,c in clips:
        if pending is not None:
            a,b,k=pending
            if b==l and c['asset']==k['asset'] and k['end']==c['start'] and k['limit']==c['limit']:
                pending=(a,r,{**k,'end':c['end']})
                continue
            yield pending
        pending=(l,r,c)
    if pending is not None:yield pending
