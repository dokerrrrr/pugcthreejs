"""Bounded Source material keys; resource labels, never host paths."""
import re

def canon(name):
    if not isinstance(name,str):return None
    q=name.replace('\\','/').strip().casefold()
    if q.startswith('materials/'):q=q[len('materials/'):]
    if not q or len(q)>300 or any(v in ('','.','..') for v in q.split('/')) or not re.fullmatch(r'[a-z0-9 _./+\-]+',q):return None
    return q

