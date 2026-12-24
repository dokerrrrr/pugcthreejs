"""Local, linked comparisons: measured source geometry and *actual* saved native
pairs at the same pose. No original texture, mesh or game content is exported."""
from pathlib import Path
from hashlib import sha256
import math,os,shutil
import numpy as np
from PIL import Image,ImageDraw

def renderer_path(explicit):
    if explicit:
        q=Path(explicit)
        if not q.is_file() or not os.access(q,os.X_OK):raise ValueError("The requested Chromium executable is unavailable.")
        return q
    named=os.environ.get('PUGC_CHROMIUM') or os.environ.get('CHROME_PATH')
    for item in (named,shutil.which('chromium'),shutil.which('chromium-browser'),shutil.which('google-chrome')):
        if item and Path(item).is_file() and os.access(item,os.X_OK):return Path(item)
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:q=Path(pw.chromium.executable_path)
        if q.is_file() and os.access(q,os.X_OK):return q
    except (ImportError,RuntimeError,OSError):pass
    return None

def publish(dest,pairs,spec,raw,meshes,textures,cli,chromium=None,preview=True,titles=('Baseline','Structural')):
    if not len(raw)==2 or not all(len(fr)==len(spec['cameras']) for fr in raw):raise ValueError("Missing paired camera evidence.")
    dest=Path(dest);out=dest/'views';out.mkdir();rows=[];native=renderer_path(chromium) if preview else None
    for i,cam in enumerate(spec['cameras']):
        _,ref,base,err=raw[0][i];_,_,cand,ce=raw[1][i]
        mask=np.all(err==[170,122,197],axis=2);y,x=np.indices(mask.shape);ref=ref.copy();ref[mask&(((x+y)%5)<2)]=[154,104,163]
        geo=[]
        for tag,im in [('source-known',ref),('baseline-geometry',base),('structures-geometry',cand),('structures-errors',ce)]:
            f=out/(f'{i+1:02d}-{tag}.png');Image.fromarray(im).save(f);geo.append(f)
        rows.append({'camera':cam['id'],'source':geo[0].name,'baseline_mesh':geo[1].name,'structures_mesh':geo[2].name,'delta':geo[3].name})
    def contact(name,columns,headers):
        width=280;ht=175;panel=Image.new('RGB',(width*len(columns),26+(ht+20)*len(rows)),(23,27,34));d=ImageDraw.Draw(panel)
        for j,title in enumerate(headers):d.text((j*width+5,6),title,fill=(234,237,243))
        for i,row in enumerate(rows):
            top=26+i*(ht+20)
            for j,k in enumerate(columns):
                image=Image.open(out/row[k]).convert('RGB').resize((width,ht),Image.Resampling.BILINEAR)
                panel.paste(image,(j*width,top));d.text((j*width+4,top+ht+1),row['camera'],fill=(210,215,222))
        panel.save(dest/name,quality=90,subsampling=0)
    contact('geometry-views.jpg',('source','baseline_mesh','structures_mesh','delta'),('Original geometry (unknown hatched)',titles[0]+' native mesh',titles[1]+' native mesh','Red: missing / blue: added'))
    reason=None
    if native:
        # Fixed viewpoints intentionally do not change with proposal or renderer.
        # Up to four positions from the actual source; do not cherry-pick views.
        for i,cam in enumerate(spec['cameras']):
            for tag,src in pairs:
                width,height=640,400
                vf=2*math.degrees(math.atan(math.tan(math.radians(cam['hfov_deg']/2))*height/width))
                path=out/f'{i+1:02d}-{tag}-native.png';report=out/f'{i+1:02d}-{tag}-native.json'
                data=cli('preview',src,'--receipt',str(src)+'.json','--eye-cm',*cam['eye_cm'],'--target-cm',*cam['target_cm'],'--fov-deg',vf,'--clip-cm',3,35000,'--size',width,height,'--no-island','--mode','textured','--textures',textures,'--meshes',meshes,'--style','material-check','--chromium',native,'--offline','--out',path,'--report',report)
                if data['pugc_sha256']!=sha256(Path(src).read_bytes()).hexdigest() or not path.is_file():raise ValueError("Renderer could not confirm the requested native map identity.")
                rows[i][tag+'_native']=path.name;rows[i][tag+'_coverage']=data.get('coverage','unknown')
        contact('textured-views.jpg',('source','baseline_native','structures_native'),('Original geometry; NOT albedo',titles[0]+' native textured',titles[1]+' native textured'))
    else:reason=('Native texture rendering was disabled explicitly.' if not preview else 'No local browser executable found; give --chromium for verified textured comparisons. Geometry-only comparison is available.')
    return {'geometry_sheet':'geometry-views.jpg','texture_sheet':'textured-views.jpg' if native else None,'texture_skip_reason':reason,'poses':rows,'source_representation':'Original triangulated geometry, not original textures; uncertain nearer geometry hatched. Images are finite diagnostic evidence, not an in-client test.'}
