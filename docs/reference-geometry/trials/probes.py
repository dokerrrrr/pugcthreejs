"""Sealed feature checks; all coordinates are local game XYZ cm."""
from math import cos, sin, tan, radians

def near(p,tol): return ("near",p,tol)
def level(x,y,start_z,z,tol): return ("height",(x,y,start_z),z,tol)
def clear(p,d,length): return ("clear",p,d,length)
def group(rows,ratio=1): return (ratio,rows)

def wing(u,v):
    a=radians(28)
    return (180+cos(a)*u-sin(a)*v,-7+sin(a)*u+cos(a)*v)

A = {
    "wide_entry_clear": group([clear((x,-350,z),(0,1,0),88) for x in (-644,-548) for z in (55,165)]),
    "narrow_entry_clear": group([clear((x,-350,z),(0,1,0),88) for x in (-385,-330) for z in (55,165)]),
    "front_piers_and_lintel": group([near((x,-318,z),25) for x,z in
                                    ((-720,120),(-462,120),(-247,120),(-604,271),(-354,271))],.8),
    **{f"rear_slot_{j}_clear":group([clear((x,346,z),(0,-1,0),88)
                                    for x in (center-25,center+25) for z in (174,202)])
       for j,center in enumerate((-621,-437,-240),1)},
    "rear_dividers_sill": group([near((x,312,z),23) for x,z in
                                 ((-526,187),(-340,187),(-625,127),(-440,249),(-240,127))],.8),
    "stair_connection": group([level(*wing(u,0),100,z,12)
                                for u,z in ((-48,18),(-8,36),(32,54))]),
    "raised_oblique_terrace": group([level(*wing(u,v),160,72,17)
                                     for u in (118,725) for v in (-208,208)]),
    "sloping_canopy_low": group([level(*wing(u,-145),470,386-145*tan(radians(9)),15)
                                  for u in (285,505,700)],.99),
    "sloping_canopy_high": group([level(*wing(u,145),470,386+145*tan(radians(9)),15)
                                   for u in (285,505,700)],.99),
    "four_wing_posts": group([near((*wing(u,v),202),34)
                               for u in (255,705) for v in (-148,148)]),
    "wing_center_open": group([clear((*wing(285,v),205),(cos(radians(28)),sin(radians(28)),0),390)
                                for v in (-110,0,110)]),
}
B = {
    "offset_lower_plane": group([level(x,y,175,76,18) for x in (-1120,-585,320) for y in (-970,-707)],.83),
    "elevated_upper_plane": group([level(x,y,280,149,18) for x in (-1020,-500,570,1140)
                                    for y in (-274,309)],.875),
    "roof_plane": group([level(x,y,635,539,25) for x in (-1020,-520,600,1140)
                          for y in (-274,309)],.875),
    "eight_main_posts": group([near((x,y,232),26) for x in (-825,-260,305,870)
                                for y in (-414,509)]),
    "clear_underside": group([clear((-1020,y,55),(1,0,0),2230) for y in (-274,0,309)]),
    "clear_between_main_posts": group([clear((x,-454,94),(0,1,0),90)
                                       for x in (-540,25,590,1120)]),
    "four_lower_treads": group([level(-825,-1217+36*j,115,19*(j+1),10) for j in range(4)],.75),
    "five_upper_treads": group([level(-680,-584.5+41*j,175,76+14.6*(j+1),9)
                                 for j in range(5)],.8),
    "north_south_frame_witnesses": group([near((x,y,344),20) for x in (-430,-160,110,380,650,920,1190)
                                           for y in (-386,481)],.78),
    "clear_frame_bays": group([clear((x,-416,320),(0,1,0),72)
                                for x in (-290,-40,240,510,805,1055)],.83),
    "unframed_west_terrace": group([clear((x,-431,320),(0,1,0),105) for x in (-1010,-715,-505)]),
}
PROBES={"A":A,"B":B}
