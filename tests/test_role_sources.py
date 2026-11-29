import hashlib
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
from cos_role_sources import collect_sources, resolve_role_sources


class SourceTests(unittest.TestCase):
    def test_historical_alias_five_files_are_reused_without_writes(self):
        with tempfile.TemporaryDirectory() as root:
            files = ['Context/Historical/coo/' + name + '_Growth.md'
                     for name in ('PERSONA', 'PLAYBOOK', 'KNOWLEDGE', 'LESSONS', 'SCORECARD')]
            bindings = resolve_role_sources(root, 'Acme_Growth', files)
            for name, path in zip(('persona', 'playbook', 'knowledge', 'lessons', 'scorecard'), files):
                self.assertEqual(bindings[name], str(Path(root) / path))
            self.assertEqual(list(Path(root).iterdir()), [])
            mapped = resolve_role_sources(root, 'Acme_Growth', {'goals_primary': 'Context/Historical/GOALS.md'})
            self.assertEqual(mapped['goals_primary'], str(Path(root) / 'Context/Historical/GOALS.md'))

    def test_ambiguous_or_malformed_sources_do_not_guess(self):
        for value in (False, ['a/PERSONA.md', 'b/PERSONA.md'], {'persona': None}):
            with self.assertRaises(ValueError):
                resolve_role_sources('/work', 'Acme', value)
        with self.assertRaises(ValueError):
            resolve_role_sources('/work', '../Acme')

    def test_exact_access_digest_and_missing_partial_are_separate(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'lesson.md'
            content = b'  Dated lesson: check the actual result.\n'
            path.write_bytes(content)
            big = Path(root) / 'large.md'; big.write_bytes(b'x' * 65537)
            out = collect_sources({'lessons': str(path), 'missing': root + '/absent', 'large': str(big)})
            self.assertFalse(out['complete'])
            row = out['snapshots']['lessons']
            self.assertEqual(row['revision'], hashlib.sha256(content).hexdigest())
            self.assertEqual(row['body'], content.decode())
            self.assertEqual(out['snapshots']['missing']['read_state'], 'missing')
            self.assertEqual(out['snapshots']['large']['read_state'], 'partial')
            self.assertIsNone(out['snapshots']['large']['body'])
            self.assertEqual(path.read_bytes(), content)

    @unittest.skipUnless(os.name == 'posix', 'FIFO child deadline requires POSIX')
    def test_blocked_open_has_total_deadline_and_no_false_access(self):
        with tempfile.TemporaryDirectory() as root:
            path = root + '/blocked'; os.mkfifo(path)
            start = time.monotonic()
            out = collect_sources({'lessons': path}, timeout=.15)
            self.assertLess(time.monotonic() - start, 2)
            self.assertFalse(out['complete'])
            self.assertEqual(out['snapshots'], {})


if __name__ == '__main__':
    unittest.main()
