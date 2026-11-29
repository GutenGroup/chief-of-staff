import sys
import subprocess
import os
import json
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import cos_runtime as runtime
import cos_adapters as adapters

class RuntimeTests(unittest.TestCase):
    def test_missing_approval_stops_dispatch(self):
        result = runtime.selection('chief', 'codex', {}, {}, None)
        self.assertEqual(result['decision']['status'], 'gap')
        self.assertNotIn('native_dispatch', result)

    def test_nonquality_failures_cannot_escalate(self):
        result = runtime.selection('chief', 'codex', {}, {}, None, failures=[
            {'kind': 'transport', 'passed': False, 'source': 'api', 'evidence': '401'}])
        self.assertEqual(result['quality_failures'], 0)

    def test_duplicate_failure_is_one_check(self):
        failure = {'kind': 'quality_verification', 'passed': False, 'source': 'ci',
                   'evidence': 'run/123', 'task_id': 'task', 'run_id': '123'}
        result = runtime.selection('chief', 'codex', {}, {}, None, failures=[failure, failure])
        self.assertEqual(result['quality_failures'], 1)

    def test_cloud_capabilities_stay_separate(self):
        for surface in ('chatgpt', 'perplexity', 'botreeve'):
            self.assertFalse(adapters.CAPABILITIES[surface]['execute'])
            with self.assertRaises(ValueError):
                adapters.command(surface, 'unused', {'status':'selected','model':'m','effort':'low'}, 'out')

    def test_commands_preserve_user_controls(self):
        decision = {'status':'selected', 'model':'known', 'effort':'medium'}
        codex = adapters.command('codex','codex',decision,'out')
        claude = adapters.command('claude','claude',decision,'out')
        self.assertIn('model_reasoning_effort="medium"', codex)
        self.assertEqual(claude[claude.index('--effort')+1], 'medium')
        for args in (codex, claude):
            self.assertFalse(any('bypass' in a or 'ignore-user' in a or 'ephemeral' in a for a in args))

    def test_codex_prefix_selects_surface_before_config(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = home/'config.yaml'
            config.write_text('primary_surface: claude\nenabled_surfaces:\n  - claude\n  - codex\ndata_root: '+str(home/'data')+'\n')
            env = dict(os.environ, HOME=directory, COS_CONFIG=str(config))
            env.pop('COS_SURFACE', None)
            script = "import sys;sys.argv=['cos.py','codex-roster'];import cos;print(cos.C.SURFACE)"
            proc = subprocess.run([sys.executable,'-c',script], env=env,
                        cwd=str(Path(runtime.__file__).parent), capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), 'codex')

    def test_receipt_atomic_write(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'receipt.json'
            runtime.write(path, {'dispatched':False})
            self.assertEqual(runtime.read(path), {'dispatched':False})

if __name__ == '__main__':
    unittest.main()
