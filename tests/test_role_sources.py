import hashlib
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
from cos_role_sources import collect_sources, resolve_role_sources
import cos_role_sources


class SourceTests(unittest.TestCase):
    def test_partial_source_middle_edit_changes_observation_without_full_digest_claim(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'large.md';path.write_text('A'*100000)
            first=collect_sources({'journal':str(path)})['snapshots']['journal']
            path.write_text('A'*50000+'B'+'A'*49999)
            second=collect_sources({'journal':str(path)})['snapshots']['journal']
            self.assertEqual(first['read_state'],'partial')
            self.assertIsNone(first['revision']);self.assertIsNone(second['revision'])
            self.assertEqual(first['excerpts'],second['excerpts'])
            self.assertNotEqual(first['file_observation_id'],second['file_observation_id'])

    def test_explicit_binding_file_cannot_silently_fall_back_or_erase_duplicates(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'bindings.json'
            for body in (None,'{bad','{"Acme":[],"Acme":["other/GOALS.md"]}'):
                if body is not None:path.write_text(body)
                with self.assertRaises(ValueError):cos_role_sources.load_role_bindings(str(path))
            path.write_text('{"Acme":["Context/Historical/GOALS.md"]}')
            self.assertEqual(cos_role_sources.load_role_bindings(str(path)),{'Acme':['Context/Historical/GOALS.md']})
            self.assertEqual(cos_role_sources.load_role_bindings(None),{})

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

    def test_unique_historical_goals_and_state_override_unfinished_default(self):
        paths = resolve_role_sources('/work', 'Wellbeing', [
            'Context/Personal/Wellbeing/GOALS.md', 'Context/Personal/Wellbeing/_COO_STATE.md'])
        self.assertEqual(paths['goals_primary'], '/work/Context/Personal/Wellbeing/GOALS.md')
        self.assertEqual(paths['state'], '/work/Context/Personal/Wellbeing/_COO_STATE.md')
        with self.assertRaises(ValueError):
            resolve_role_sources('/work', 'Wellbeing', ['Context/A/GOALS.md', 'Context/B/GOALS.md'])

    def test_historical_raw_lesson_projection_is_reused_not_shadowed(self):
        paths = resolve_role_sources('/work', 'Acme_Growth', [
            'Context/Historical/growth/COO_LESSONS.md', 'Context/Historical/coo/LESSONS_Growth.md'])
        self.assertEqual(paths['lesson_log'], '/work/Context/Historical/growth/COO_LESSONS.md')
        self.assertEqual(paths['lessons'], '/work/Context/Historical/coo/LESSONS_Growth.md')

    def test_optional_missing_decisions_is_not_required_source_failure(self):
        with tempfile.TemporaryDirectory() as root:
            goals = Path(root) / 'GOALS.md'; goals.write_text('Real current objective.\n')
            out = collect_sources({'goals_primary': str(goals), 'decisions': root + '/DECISIONS.md'},
                                  required=['goals_primary'])
            self.assertTrue(out['required_complete'])
            self.assertFalse(out['complete'])  # optional absence is still not a full-source read
            self.assertEqual(out['required_gaps'], [])
            self.assertIn('decisions:missing', out['gaps'])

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
            self.assertEqual(len(out['snapshots']['large']['excerpts']), 2)
            self.assertEqual(path.read_bytes(), content)

    def test_large_state_excerpts_retain_exact_unicode_byte_provenance(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'state.md'
            raw = ('a' + '\U0001f642' * 20000 + '\nLatest checked result.').encode()
            path.write_bytes(raw)
            row = collect_sources({'state': str(path)})['snapshots']['state']
            self.assertEqual(row['read_state'], 'partial')
            self.assertIsNone(row['revision'])
            for excerpt in row['excerpts']:
                exact = raw[excerpt['byte_start']:excerpt['byte_end']]
                self.assertEqual(exact.decode(), excerpt['body'])
                self.assertEqual(hashlib.sha256(exact).hexdigest(), excerpt['digest'])
            self.assertIn('Latest checked result.', row['excerpts'][-1]['body'])

    def test_atomic_named_path_replacement_does_not_certify_old_rule(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'lesson.md'; path.write_text('Old owner rule.')
            real_open = open

            class ReplacedRead:
                def __enter__(self):
                    self.stream = real_open(path, 'rb'); return self
                def __exit__(self, *_): self.stream.close()
                def fileno(self): return self.stream.fileno()
                def read(self, size):
                    body = self.stream.read(size)
                    replacement = Path(root) / 'replacement'; replacement.write_text('New owner rule.')
                    os.replace(replacement, path)
                    return body
            with mock.patch('builtins.open', return_value=ReplacedRead()):
                row = cos_role_sources._collect({'lessons': str(path)})['lessons']
            self.assertEqual(row['read_state'], 'changed')
            self.assertIsNone(row['body'])
            self.assertEqual(path.read_text(), 'New owner rule.')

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
