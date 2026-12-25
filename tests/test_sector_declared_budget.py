import unittest
from pugc_toolkit.sector_plan import fixed_exterior_contract
class Declared(unittest.TestCase):
 def samples(self):
  row=lambda i,g,p,force=False:dict(id=str(i),owner=g,priority=p,minimum=False,force=force)
  return {'shared':[row(0,'shared',3)],'target':[row(1,'target',9)],'rest':[row(2,'rest',3),row(3,'rest',1),row(4,'rest',2)]},{'shared':[],'target':[row(5,'target',4),row(6,'target',5)],'rest':[row(7,'rest',0)]}
 def test_reserved_and_locked(self):
  s,d=self.samples();out,drop=fixed_exterior_contract(s,d,2,5);self.assertEqual({r['id'] for r in out['rest']},{'2','4'});self.assertEqual({r['id'] for r in out['target']},{'1','6'});self.assertEqual(out['shared'],s['shared'])
 def test_no_borrow_if_exterior_has_no_demand(self):
  s,d=self.samples();out,_=fixed_exterior_contract(s,d,8,10);self.assertEqual(len(out['rest']),4);self.assertEqual(len(out['shared']+out['target']),2)
 def test_reject_locked_overflow(self):
  s,d=self.samples();s['rest'][0]['force']=True;s['rest'][1]['force']=True
  with self.assertRaises(ValueError):fixed_exterior_contract(s,d,1,4)
