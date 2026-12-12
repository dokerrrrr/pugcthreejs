"""Use only synthetic responses in memory and previously archived pairs. No inference, no CLI."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import profile_spec as spec
import profile_trial as trial
import profile_report as metrics
import resume


class ProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.controls = json.loads((spec.STORE/'controls.json').read_text())
        cls.examples = {r['task']:r for r in cls.controls['examples']}

    def test_control_evidence(self):
        self.assertEqual(spec.signature(),self.controls['signature'])
        for entry in self.controls['examples']:
            proof = entry['evidence']
            result = trial.examine(spec.STORE/'maps',entry['task'],proof['levels'])
            self.assertEqual(result,proof)
        for row in self.controls['rejects']:
            verdict = spec.assess(row['task'],row['interface'],row['text'])
            self.assertEqual({k:row[k] for k in verdict},verdict)

    def test_formula_limits(self):
        for source in ['i.bit_length()', 'abs(*i)', '[10]*15', 'i if i else i', '10**100000',
                       'i << 5', '10/0', '10//(i+1)', 'a=1', 'abs(True)', 'i\n20', 'i'*1025]:
            self.assertFalse(spec.assess(0,'F',source)['ok'],source)
        self.assertFalse(spec.assess(0,'J','1 1 2 2 4')['ok'])
        self.assertTrue(spec.assess(0,'J','1 1 2 3 3')['ok'])

    def test_bounded_offer_is_separate(self):
        h = spec.expand(0,[1,1,2,3,3])
        for defect in (0,1,5):
            q = h.copy()
            q[defect] += 1
            self.assertEqual(spec.nearby(0,q)['status'],'unique')
            self.assertEqual(spec.nearby(0,q)['proposal'], h)
        self.assertEqual(spec.nearby(0,[20]*11)['status'],'outside')
        self.assertEqual(spec.nearby(0,None)['status'],'unreadable')
        self.assertEqual(spec.nearby(0,spec.expand(0,[2]*5))['status'],'tie')

    def make_rows(self, name, mode):
        requests = spec.requests(name)
        req = next(requests)
        rows = []
        while req:
            target = self.examples[req['task']]
            levels = target['evidence']['levels']
            ok = mode=='all' or (mode=='witness' and req['phase']=='R1')
            text = {'L':' '.join(map(str,levels)), 'J':' '.join(map(str,target['steps'])),
                    'F':str(levels)+'[i+5]'}[req['interface']] if ok else 'bad'
            record = dict(**req, prompt_tokens=9, completion_tokens=2, total_tokens=11,
                          validation_sec=0.3, seconds=1.5, text=text, finish='stop', cli=[],
                          **spec.assess(req['task'],req['interface'],text))
            if ok:
                record.update(evidence=target['evidence'],cli=target['cli'],final_text=spec.FINAL,
                              final_read_estimate=7)
            rows.append(record)
            try:
                req = requests.send(record)
            except StopIteration:
                break
        return rows

    def test_accounting(self):
        with TemporaryDirectory() as tmp:
            for mode in ('all','none','witness'):
                rows = self.make_rows('qwen4',mode)
                n = 18 if mode=='all' else 54
                self.assertEqual(len(rows),n)
                self.assertEqual(spec.prefix('qwen4',rows),(18,None))
                self.assertEqual(spec.prefix('qwen4',rows[:-1])[1]['key'],rows[-1]['key'])
                with self.assertRaises(ValueError):
                    spec.prefix('qwen4',rows[1:])
                with self.assertRaises(ValueError):
                    spec.prefix('qwen4',[dict(rows[0],prompt='altered')])
                (Path(tmp)/'qwen4.jsonl').write_bytes(encode(rows))
                groups = metrics.cases('qwen4',Path(tmp))
                report = metrics.report('qwen4',groups)
                self.assertEqual(report['actual']['tokens'],11*n)
                for m in report['forms'].values():
                    self.assertEqual(m['R1']['passed'],6 if mode!='none' else 0)
                    self.assertEqual(m['R1']['rescued'],6 if mode=='witness' else 0)
                    self.assertEqual(m['R0']['per_success'],11 if mode=='all' else None)
                    self.assertEqual(m['R1']['per_success'],dict(all=11,none=None,witness=22)[mode])

    def test_pair_and_prefix_transaction(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            src, dst = [Path(tmp)/x for x in ('original','archive')]
            for model in ('qwen4','coder15'):
                rows = self.make_rows(model,'all')[:4]
                (src/'profile/maps').mkdir(exist_ok=True,parents=True)
                (src/f'profile/{model}.jsonl').write_bytes(encode(rows))
                for entry in rows:
                    for ext in ('.pugc','.pugc.json'):
                        rel = Path('maps')/(entry['evidence']['name']+ext)
                        (src/'profile'/rel).write_bytes((spec.STORE/rel).read_bytes())
            names = ['profile-qwen4','profile-coder15']
            resume.sync('snapshot',names,dst,src)
            restored = src.parent/'restored'
            resume.sync('restore',names,dst,restored)
            for path in src.rglob('*'):
                if path.is_file():
                    self.assertEqual(path.read_bytes(),(restored/path.relative_to(src)).read_bytes())
            bad = next((src/'profile/maps').glob('*.pugc.json'))
            bad.write_bytes(b'wrong')
            clean = src.parent/'empty'
            with self.assertRaisesRegex(ValueError,'Invalid file'):
                resume.sync('snapshot',names,clean,src)
            self.assertFalse(clean.exists())


def encode(rows):
    return b''.join(json.dumps(row).encode()+b'\n' for row in rows)


if __name__=='__main__':
    unittest.main()
