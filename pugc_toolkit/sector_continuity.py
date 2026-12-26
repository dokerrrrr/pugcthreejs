"""Identify cutout/decal source surfaces. Names are not opacity evidence."""
from __future__ import annotations
import re


def appearance_only(mat):
    """Only recognizable cutout/decal material names; bark, soil or turf are
    not interchangeable with an alpha-card leaf. Names are not an opacity proof.
    """
    tok=set(re.findall(r"[a-z]+",str(mat).lower()))
    return bool(tok & {"decal","decals","weed","weeds","leaf","leaves","ivy","grassblade","grassblades","billboard","sprites","fern","ferns","flowers"}) or bool(tok & {"foliage","tree","grass"} and tok & {"card","cards","blade","blades","tuft","tufts"})
