"""Read-only resume tests. Do not call the model or the CLI, even on an incomplete log."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from contextlib import redirect_stdout
from io import StringIO

import choice
import cycle
import progress
import resume


def encode(rows):
    return b''.join(json.dumps(row).encode() + b'\n' for row in rows)


class TestProgress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = (cycle.STORE / 'qwen4.jsonl').read_bytes()
        cls.original = raw.splitlines(keepends=True)[:31]
        cls.saved = b''.join(cls.original)
        cls.rows = [json.loads(line) for line in cls.original]

    def test_resume_at_every_prefix(self):
        for i, row in enumerate(self.rows):
            a = b''.join(self.original[:i])
            part = self.original[i][:28]
            status = progress.inspect('qwen4', a, a + part)
            self.assertEqual(status['next_key'], row['key'])
            self.assertEqual(status['pending_bytes'], len(part))
        self.assertEqual(progress.text_plan(self.rows, False), (13, 20, '1-2029-B-design-1'))

    def test_longer_prefix_wins_both_directions(self):
        for a, b in [(self.saved, self.original[0]), (self.original[0], self.saved)]:
            self.assertEqual(progress.inspect('qwen4', a, b)['attempts'], 31)
        with self.assertRaisesRegex(ValueError, 'Incompatible'):
            progress.inspect('qwen4', self.saved, encode(self.rows[:1]))

    def test_bad_order_is_not_an_extra_attempt(self):
        for rows in [self.rows[1:], self.rows + [self.rows[0]],
                     [dict(self.rows[0], generation_seed=0)], [dict(self.rows[0], model='coder15')],
                     [dict(self.rows[0], signature='bad')], [dict(self.rows[0], total_tokens=0)]]:
            with self.assertRaises(ValueError):
                progress.inspect('qwen4', b'', encode(rows))
        with self.assertRaisesRegex(ValueError, 'Unfinished'):
            progress.inspect('qwen4', self.saved[:-1], b'')

    def test_choice_retries_and_different_branches(self):
        rows = []
        for i, (t, seed, fmt) in enumerate(choice.schedule()):
            steps = [('design',1,False), ('design',2,i%2 == 0)]
            if i%2 == 0:
                steps.append(('edit',1,True))
            steps.append(('reference',1,True))
            for phase, attempt, ok in steps:
                key = f'{t}-{seed}-{fmt}-{phase}-{attempt}'
                self.assertEqual(progress.text_plan(rows, True)[2], key)
                row = dict(key=key, ok=ok, generation_seed=seed+choice.PHASES[phase]+(attempt-1)*1000)
                row['evidence' if ok else 'error'] = 'test'
                if ok and phase != 'design':
                    row['final_read_estimate'] = 2
                rows.append(row)
        self.assertEqual(progress.text_plan(rows, True), (16, 16, None))
        with self.assertRaisesRegex(ValueError, 'extra'):
            progress.text_plan(rows+rows[:1], True)

    def test_snapshot_never_shortens_or_repairs_work(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            archive, work = [Path(tmp)/x for x in ('results','work')]
            for directory in (archive, work):
                (directory/'cycle').mkdir(parents=True)
                (directory/'cycle/input.json').write_bytes((cycle.STORE/'input.json').read_bytes())
            a, b = [d/'cycle/qwen4.jsonl' for d in (archive,work)]
            a.write_bytes(self.original[0])
            b.write_bytes(self.saved + b'{"key":')
            resume.sync('snapshot',['qwen4'],archive,work)
            self.assertEqual(a.read_bytes(), self.saved)
            self.assertEqual(b.read_bytes(), self.saved + b'{"key":')
            with self.assertRaisesRegex(ValueError,'Unfinished'):
                resume.sync('restore',['qwen4'],archive,work)
            b.write_bytes(self.original[0])
            resume.sync('snapshot',['qwen4'],archive,work)
            self.assertEqual(a.read_bytes(), self.saved)
            resume.sync('restore',['qwen4'],archive,work)
            self.assertEqual(b.read_bytes(), self.saved)


if __name__ == '__main__':
    unittest.main()
