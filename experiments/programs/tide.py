"""Free design extension of H. Run with showcase.py, not as a standalone module."""
import numpy as np
from scipy.spatial.transform import Rotation
from pugc_toolkit.placement_geometry import terrain_height,terrain_path

island=terrain_path(None)
ground=lambda x,y:terrain_height(island,x,y)

def timber(k,p,q,width):
    # Align a native wood post along an arbitrary 3-D vector. Center the rounding error.
    p,q=np.array(p,float),np.array(q,float)
    length=np.linalg.norm(q-p)
    v=(q-p)/length
    u=np.cross([0,1,0] if abs(v[1])<.97 else [1,0,0],v)
    u/=np.linalg.norm(u)
    quat=Rotation.from_matrix(np.stack((u,np.cross(v,u),v),axis=1)).as_quat()
    m,t,d=(12067,25.2,200) if length<330 else (12068,30.2,600.14) if length<830 else (12069,30.4,1200.2)
    h=round(length/d,2)
    w=round(width/t,2)
    origin=(p+q-v*d*h)/2
    ops.append(dict(op='add',id=k,fields=dict(objectId=m,at_cm=origin.tolist(),assembly='tide',
        rotation_xyzw=quat.tolist(),scale=[w,w,h])))

# Deck, timber fascias and embedded piles.
for i in range(8):
    x=56600+300*i
    panel(x,Y,Z-20,300,700,k=f'deck{i}')
    for s in (-1,1):
        y=Y+s*305
        g=ground(x,y)-20
        timber(f'pile{i}.{s}',(x,y,g),(x,y,Z-15),46)
        timber(f'edge{i}.{s}',(x-150,Y+s*346,Z-12),(x+150,Y+s*346,Z-12),23)
        a(f'rail{i}.{s}',12042,x,Y+s*337,Z,0,1.48,1,.88)

# Paired ribs twist around an undulating spine with hanging pendants.
last={}
for i in range(19):
    t=i/18
    x=56720+103*i
    ridge=(x+55*cos(pi*t),Y+105*sin(2*pi*t),Z+560+165*cos(pi*2*t))
    nodes={'ridge':ridge}
    for s in (-1,1):
        phase=sin(2*pi*t+s*.6)
        footpoint=(x,Y+s*(236+18*phase),Z)
        wing=(x+18*cos(pi*t),Y+s*(370+42*phase),Z+372+112*sin(pi*t+s*1.5))
        k=f'{i}.{s}'
        timber('leg'+k,footpoint,wing,19)
        timber('wing'+k,wing,ridge,24)
        nodes['lip'+str(s)]=wing
        for j in (1,2,3):
            u=j/4
            nodes[f'lace{s}.{j}']=(1-u)*np.array(wing)+u*np.array(ridge)
    if i:
        for name,v in nodes.items():
            timber(f'{name}.{i}',last[name],v,15 if name.startswith('lace') else 25)
    if i%3==0:
        a(f'light{i}',16159,*ridge,0,1.9,1.9,1.9)
    last=nodes

for i in range(5):
    for s in (-1,1):
        bench(56920+360*i,Y+155*s,90*(s+1),Z,f'bench{i}.{s}')
a('end',16163,58704,Y,Z,45,1.05,1.05,1.05)
for s in (-1,1):
    for i in range(8):
        x=56540+135*i
        y=Y+s*(498+120*sin(2*i))
        a(f'rock{i}.{s}',15015,x,y,ground(x,y),i*47,1,1,.85)
    for j in range(5):
        x,y=56580+182*j,Y+s*(812+80*cos(j))
        a(f'juniper{j}.{s}',15002,x,y,ground(x,y),j*70,.26,.26,.21+.04*(j%3))
    a(f'ash{s}',15008,56700,Y+s*870,ground(56700,Y+s*870),65*s,.52,.52,.56)
