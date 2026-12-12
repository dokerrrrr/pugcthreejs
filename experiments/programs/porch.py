for i in range(8):
    x=X-1400+400*i
    for j in (-1,1):
        a(f'post{i}.{j}',12088,x,Y+j*w/2,Z)
    lid('lid'+str(i),x,Y,Z+H,400,w+100)
    a('seat'+str(i),16052,x+35*(i==4),Y-120,Z,15*(i==4))
