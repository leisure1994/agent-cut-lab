"""Check independent translucent and opaque overlays across a window and a V1 cut."""
import json,subprocess,sys,tempfile
from pathlib import Path
from PIL import Image
import numpy as np,soundfile as sf
from cutlab import ffmpeg
from engine import initialize,work,head

def regression():
    with tempfile.TemporaryDirectory(prefix='layers-') as folder:
        root=Path(folder)
        exe=ffmpeg()
        def plate(name,col):
            subprocess.run([exe,'-v','error','-nostdin','-f','lavfi','-i',f'color={col}:r=30:s=320x180:d=3','-threads','1','-c:v','libx264','-n',str(root/name)],check=True)
        plate('bg.mp4','black');plate('front.mp4','white')
        Image.new('RGBA',(320,180),(255,28,28,128)).save(root/'title.png')
        sf.write(root/'silence.wav',np.zeros((3*48000,2)),48000,subtype='FLOAT')
        t={'schema':'cutlab-1','fps':30,'revision':0,'clips':[
            dict(id='a',asset='bg.mp4',start=0,end=31,limit=90,locked=False),
            dict(id='b',asset='bg.mp4',start=31,end=90,limit=90,locked=False)]}
        plan=dict(unit='frames',fps=30,length=90,cues=[dict(stem='music',at=0,media='silence.wav',source=0,length=90)])
        e=[dict(id='bar',lane=2,at=11,length=54,source=3,asset='front.mp4',fade_in=30,fade_out=9),
           dict(id='type',lane=3,at=43,length=11,source=0,asset='title.png')]
        initialize(root,t,'film')
        work(root,'edit',dict(base=0,layers=e,caption_style='cinema-zh',audio_plan=plan))
        def render(name,start,end):
            r=work(root,'preview',dict(name=name,window=[start,end]))
            v=subprocess.check_output([exe,'-v','error','-nostdin','-i',str(root/r['output']),'-an','-vf','scale=2:2','-f','rawvideo','-pix_fmt','rgb24','-'])
            return np.frombuffer(v,np.uint8).reshape(-1,2,2,3).mean(axis=(1,2))
        full=render('full',0,90);part=render('part',22,60)
        error=abs(full[22:60]-part).max()
        print('frames',len(full),'error',error,'RGB',[(k,full[k].astype('int').tolist()) for k in (10,11,12,21,30,31,40,42,43,53,54,63,64,65)])
        assert len(full)==90 and len(part)==38 and error<=4
        assert full[10].max()<6 and full[65].max()<6 and full[42].min()>242 and full[54].min()>242
        assert 77<full[21].mean()<92 and 160<full[31].mean()<178
        assert full[43,0]-full[43,1]>90 and full[53,0]-full[53,1]>90
        assert len(r:=json.loads((root/'receipts/full.json').read_text('utf8'))['input_sha256'])==4,r
        for change in [dict(caption_style='script'),dict(layers=[dict(e[1],cadence24=1)]),
                       *[dict(layers=[dict(e[0],cadence24=v)]) for v in (None,False,-3,5,1.,'2')],dict(layers=e+[dict(e[0],id='collision')]),dict(layers=[dict(e[0],asset='../bg.mp4')]),
                       dict(layers=[dict(e[0],at=70)]),dict(layers=[dict(e[1],source=1)]),dict(layers=[dict(e[1],opacity=float('nan'))]),dict(audio_plan=None),
                       *[dict(layers=[dict(e[0],**{k:v})]) for k in ('crop_bp','rect_bp')
                         for v in (None,False,[0,0,9,] ,[-1,0,1000,5000],[False,0,7000,7000],[0,0,5000,10001],
                                   [8000,9000,7000,10000],[0,0,2500,249],[1.0,2,7000,9800])]]:
            try:work(root,'edit',dict(base=1,**change))
            except ValueError:pass
            else:raise AssertionError(change)
        assert head(root)['rev']==1
        work(root,'edit',dict(base=1,layers=[],caption_style='classic'))
        work(root,'edit',dict(base=2,restore=1))
        assert head(root)['layers']==e and head(root)['caption_style']=='cinema-zh'
        pic=Image.new('RGB',(320,180),'blue')
        pic.paste('red',(160,0,320,180))
        pic.save(root/'sides.png')
        subprocess.run([exe,'-v','error','-nostdin','-loop','1','-framerate','30','-i',str(root/'sides.png'),
                        '-frames:v','90','-pix_fmt','yuv420p','-threads','1','-n',str(root/'sides.mp4')],check=True)
        roi=[dict(id='a1',lane=2,asset='front.mp4',at=0,length=80,source=0),
             dict(id='b1',lane=3,asset='sides.mp4',at=8,length=56,source=1,fade_in=10,fade_out=10,
                  crop_bp=[5000,0,10000,10000],rect_bp=[2500,0,7500,5000]),
             dict(id='c1',lane=4,asset='sides.png',at=12,length=50,source=0,
                  crop_bp=[0,0,5000,10000],rect_bp=[2500,5000,7500,10000])]
        work(root,'edit',dict(base=3,layers=roi))
        def boxes(name,start,end):
            r=work(root,'preview',dict(name=name,window=[start,end]))
            raw=subprocess.check_output([exe,'-v','error','-nostdin','-i',str(root/r['output']),'-an',
                '-vf','scale=80:40','-f','rawvideo','-pix_fmt','rgb24','-'])
            return np.frombuffer(raw,np.uint8).reshape(-1,40,80,3).astype(float)
        allbox=boxes('box',0,90);part=boxes('slice',13,60)
        assert allbox.shape[0]==90 and part.shape[0]==47
        assert np.mean(abs(allbox[13:60]-part))<1.0
        assert np.min(allbox[:80,3:37,:17])>235 and np.min(allbox[:80,3:37,63:])>235
        assert np.min(allbox[18:54,2:18,22:58,0])>232 and np.max(allbox[18:54,2:18,22:58,1:])<20
        assert np.min(allbox[12:62,22:38,22:58,2])>230 and np.max(allbox[12:62,22:38,22:58,:2])<20
        assert np.min(allbox[64:80])>235 and np.max(allbox[80:])<10
        assert 95<allbox[13,10,32,1]<160 and 95<allbox[59,10,32,1]<160
        print('positioned crop and fill, alpha, source and window tests passed')
        # Each normalized source frame has a different grey code. Include odd
        # lengths, a V1 edge, local previews and the last partial cadence group.
        from layers import CADENCE,cadence_window
        frames=np.array([29+(41*i)%190 for i in range(87)],dtype=np.uint8)
        source=frames[:,None,None]*np.ones((87,72,128),np.uint8)
        subprocess.run([exe,'-v','error','-nostdin','-f','rawvideo','-pix_fmt','gray','-video_size','128x72',
            '-framerate','30','-i','-','-pix_fmt','yuv420p','-threads','1','-crf','0','-n',str(root/'steps.mp4')],
            input=source.tobytes(),check=True)
        # Exercise every phase and crop to force both beginning/end padding.
        events=[];target=np.zeros(90);total=0
        for j,phase in enumerate(CADENCE):
            length=13 if j<6 else 12
            offset=[0,13,23,32,41,50,75][j]
            events.append(dict(id=f'c{j}',lane=2,asset='steps.mp4',at=total,length=length,source=offset,
                         cadence24=phase,crop_bp=[0,0,10000,10000]))
            for z in range(length):
                ii=z+offset
                target[total+z]=frames[min(86,max(0,ii+CADENCE[phase][ii%5]))]
            total+=length
        work(root,'edit',dict(base=4,layers=events))
        grey=boxes('cadence',0,90).mean(axis=(1,2,3))
        assert len(grey)==90
        # Raw gray is converted to television range on encode.
        assert np.max(abs(grey-target))<9,(grey,target)
        for label,a,b in [('short',11,33),('tail',77,90),('one',30,31)]:
            part=boxes(label,a,b).mean(axis=(1,2,3))
            assert len(part)==b-a and np.max(abs(part-grey[a:b]))<4
        for phase in CADENCE:
            for size in range(1,22):
                for left in range(size):
                    for stop in range(left+1,size+1):
                        s,t,chain=cadence_window(left,stop-left,size,phase)
                        assert 0<=s<=left<stop<=t<=size
                        assert all(s<=max(0,min(size-1,i+CADENCE[phase][i%5]))<t for i in range(left,stop))
        print('all cadence phases, preview slices, source tails passed')
        # More than seven inputs crossing jobs. Repeated, offset and held
        # frames must still land at the absolute programme timestamp.
        from layers import parts
        deck=[dict(id=f'seg{j}',lane=2,asset='steps.mp4',at=j*5,length=5,source=(j*4)%75,
                   cadence24=(j%7)-2) for j in range(18)]
        deck+= [dict(id='hold',lane=3,asset='front.mp4',at=0,length=90,source=0,
                    rect_bp=[0,0,2500,10000],fade_in=30,fade_out=28),
                dict(id='flag',lane=4,asset='title.png',at=30,length=21,source=0,
                    rect_bp=[7500,0,10000,10000])]
        def check_parts(l,r):
            raw=[(0,r-l,dict(asset='bg.mp4',id='bg',start=l,end=r,limit=90))]
            batches=list(parts(raw,list(reversed(deck)),l))
            assert batches[0][0]==l and batches[-1][1]==r and all(a[1]==b[0] for a,b in zip(batches,batches[1:]))
            for x,y,c,ev in batches:
                assert len(ev)<=7 and x==c['start'] and y==c['end'] and y>x
                for frame in range(x,y):
                    def live(rows):
                        return [e['id'] for e in rows if e['at']<=frame<e['at']+e['length']]
                    assert live(ev)==live(deck)
            return batches
        assert len(check_parts(0,90))==4
        for a in range(0,85,4):
            for b in range(a+1,91,8):check_parts(a,b)
        work(root,'edit',dict(base=5,layers=list(reversed(deck))))
        full=boxes('batched',0,90);slice_=boxes('batched-part',18,72)
        assert full.shape[0]==90 and slice_.shape[0]==54 and np.mean(np.abs(slice_-full[18:72]))<1.4
        yy=full[:,8:32,26:54].mean(axis=(1,2,3))
        for j,v in enumerate(yy):
            e=deck[j//5];pos=e['source']+j%5
            ix=max(0,min(86,pos+CADENCE[e['cadence24']][pos%5]))
            assert abs(v-frames[ix])<9,(j,v,frames[ix])
        assert full[30:60,9:30,4:15].min()>232
        assert np.all(full[30:51,19,70,0]>full[30:51,19,70,2]+80)
        print('bounded overlay batches, coincident layers, active fades and reversed order passed')
        from layers import validate_layers
        from reconform import picture_map
        steps=[0]*18+list(range(0,85,2))+[85,86]+[86]*27
        assert len(steps)==90
        def event(seq,ix=0):
            return dict(id='mapped'+str(ix),asset='steps.mp4',at=0,source=seq[0],length=len(seq),lane=2+ix,frame_map=seq)
        t=head(root)['timeline']
        vals=[event(steps)]
        test=vals[0]
        for bad in [dict(test,source=1),dict(test,frame_map=None),dict(test,length=45),
                    dict(test,cadence24=0),event([0,0,False]),event([2,0]),event([5,10]),
                    event([86,87]),event([0.,1]),dict(test,asset='title.png')]:
            try:validate_layers(root,t,[bad],plan)
            except ValueError:pass
            else:raise AssertionError(bad)
        mapped=work(root,'edit',dict(base=6,layers=vals))
        assert mapped['rev']==7
        item=work(root,'tracks',dict(base=7,window=[30,57],targets=['layer']))['events'][0]
        assert item['source_frame_map']==steps[30:57] and item['source_frames']==[steps[30],steps[56]+1]
        allbox=boxes('mapped',0,90).mean(axis=(1,2,3))
        assert np.max(abs(allbox-frames[steps]))<9,(allbox,frames[steps])
        for lab,a,b in [('still',0,10),('fast',21,58),('one-last',89,90),('hold-last',57,88)]:
            v=boxes(lab,a,b).mean(axis=(1,2,3))
            assert len(v)==b-a and np.max(abs(v-allbox[a:b]))<4
        # Recut across a source acceleration. Holds must survive slicing.
        out,decisions,gaps=picture_map(dict(timeline=t,layers=vals),dict(timeline=t),
                {'a':[0,31],'b':[31,90]},lambda a,b:a==b,lambda k,p:p)
        assert len(out)==2 and not gaps
        assert [z['source'] for z in out]==[0,steps[31]] and sum((z['frame_map'] for z in out),[])==steps
        work(root,'adjust',dict(base=7,changes=[dict(target='layer',index=0,set={'frame_map':[0]*90})]))
        assert np.max(abs(boxes('all-hold',0,90).mean(axis=(1,2,3))-frames[0]))<9
        overlap=[event(steps,i) for i in range(7)]
        def check_jobs(l,r):
            raw=[(0,r-l,dict(asset='bg.mp4',id='bg',start=l,end=r,limit=90))]
            jobs=list(parts(raw,overlap,l))
            assert l==jobs[0][0] and r==jobs[-1][1] and all(a[1]==b[0] for a,b in zip(jobs,jobs[1:]))
            for a,b,c,ev in jobs:
                assert a<b and len(ev)==7 and sum(max(b-a,steps[b-1]-steps[a]+1) for e in ev)<=64
        for a in range(0,90,7):
            for b in range(a+1,91,5):check_jobs(a,b)
        print('forward retiming, held tails, single-frame windows, source clocks, remapping and bounded batches passed')
        for grade in [None,False,[],[1000,0,1000,0,1000,0.0],[1000,0,1000,0,1000,True],
                      [1000,0,1000,0,1601,0],[1000,0,1000,-481,1000,0],[499,0,1000,0,1000,0]]:
            try:validate_layers(root,t,[dict(vals[0],grade_yuv=grade)],plan)
            except ValueError:pass
            else:raise AssertionError(grade)
        try:validate_layers(root,t,[dict(id='title',lane=2,at=43,length=11,source=0,asset='title.png',grade_yuv=[1000,0]*3)],plan)
        except ValueError:pass
        else:raise AssertionError('still grade')
        rule=[650,60,1100,80,1200,-100]
        work(root,'edit',dict(base=8,layers=[dict(vals[0],grade_yuv=rule)]))
        coloured=boxes('graded',0,90)
        avg=coloured.mean(axis=(1,2))
        assert avg.shape==(90,3)
        assert np.max(abs(avg[:,1]-(.65*frames[steps]+12)))<9,avg
        assert np.min(avg[:,2]-avg[:,0])>23
        assert np.max(abs(boxes('graded-tail',46,81).mean(axis=(1,2))-avg[46:81]))<4
        work(root,'adjust',dict(base=9,changes=[dict(target='layer',index=0,set={'grade_yuv':None})]))
        assert head(root)['layers']==vals
        print('bounded YUV fit, channel order, frame maps and reset passed')
if __name__=='__main__':regression()