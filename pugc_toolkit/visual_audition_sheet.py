"""Compact portable comparison, made only from actual camera-registered renders."""
from PIL import Image,ImageDraw,ImageFont

def sheet(dest,book,result):
    rows=[q for q in result['options'] if q['status']=='available'];cw=350
    size=result['views'][0];src=book/'images'/size['file']
    with Image.open(src) as im:ch=round(cw*im.height/im.width)
    header,caption=65,31;sheet=Image.new('RGB',((len(rows)+1)*cw,header+(ch+caption)*len(result['views'])),(24,31,35));draw=ImageDraw.Draw(sheet)
    try:font=ImageFont.truetype('DejaVuSans.ttf',15);head=ImageFont.truetype('DejaVuSans.ttf',20)
    except OSError:font=head=ImageFont.load_default()
    draw.text((9,5),'Same-camera comparison in the current scene. No choice made.',font=head,fill='white')
    draw.text((9,36),'Source render | unchanged native map | available trial copies. Clickable review and separate photographs: AUDITION.html',font=font,fill=(205,214,215))
    for j,cam in enumerate(result['views']):
        y=header+j*(ch+caption);files=[book/'images'/cam['file']]+[dest/q['key']/'views'/q['views'][j]['file'] for q in rows]
        labels=['SOURCE / camera '+str(cam['source_camera_number'])]+[('KEEP CURRENT' if q['key']=='keep' else q['key'].upper())+' / '+str(q['native_count'])+' props' for q in rows]
        for i,(path,label) in enumerate(zip(files,labels)):
            with Image.open(path) as im:
                if im.width<=0 or im.height<=0:raise ValueError('Empty frame.')
                out=im.convert('RGB').resize((cw-2,ch-2),Image.Resampling.LANCZOS)
            x=cw*i;sheet.paste(out,(x,y));draw.text((x+4,y+ch+3),label,font=font,fill=(165,230,216) if i==1 else 'white')
    sheet.save(dest/'AUDITION.jpg',quality=91)
