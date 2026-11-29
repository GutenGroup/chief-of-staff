import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'bin'))
from cos_worker_runtime import persist

class WorkerRuntimeTests(unittest.TestCase):
    def test_local_transaction_preserves_existing_fields_and_is_idempotent(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as directory:
            root=Path(directory);registry=root/'registry.json'
            registry.write_text(json.dumps({'roles':[{'role':'Acme','threadId':'role','hostId':'local'}],'keep':'unchanged'}))
            observation={'threadId':'worker','hostId':'local','ownerRole':'Acme','taskId':'task','cwd':str(root)}
            for _ in range(2):
                result=persist({},registry,observation,{'Acme':[str(root)]},surface='codex')
                self.assertTrue(result['ok'],result)
            saved=json.loads(registry.read_text())
            self.assertEqual(saved['keep'],'unchanged')
            self.assertEqual(len(saved['workers']),1)

    def test_unknown_cross_surface_authority_is_not_reused(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as directory:
            observation={'threadId':'worker','hostId':'local','ownerRole':'Acme','taskId':'task','cwd':directory}
            with patch('cos_worker_runtime.subprocess.run') as call:
                result=persist({'enabled_surfaces':['codex','claude'],'worker_registry_command':['driver']},
                               'registry',observation,{'Acme':[directory]},surface='claude')
            self.assertFalse(result['ok']);call.assert_not_called()

    def test_synced_registry_never_uses_local_lock(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as directory:
            observation={'threadId':'worker','hostId':'local','ownerRole':'Acme','taskId':'task','cwd':directory}
            result=persist({},Path(directory)/'Dropbox/registry.json',observation,{'Acme':[directory]},surface='codex')
            self.assertEqual(result['gaps'],['atomic_worker_registry_authority_required'])

    def test_symlink_cwd_cannot_escape_approved_root(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as directory:
            base=Path(directory);root=base/'project';other=base/'other';root.mkdir();other.mkdir()
            (root/'link').symlink_to(other)
            registry=base/'registry.json';registry.write_text(json.dumps({'roles':[{'role':'Acme','threadId':'role'}]}))
            observation={'threadId':'worker','hostId':'local','ownerRole':'Acme','taskId':'task','cwd':str(root/'link')}
            result=persist({},registry,observation,{'Acme':[str(root)]},surface='codex')
            self.assertFalse(result['ok'])
            self.assertNotIn('workers',json.loads(registry.read_text()))

if __name__=='__main__':unittest.main()
