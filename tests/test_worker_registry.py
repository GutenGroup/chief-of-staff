import copy
import os
import sys
import unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), 'bin'))
from cos_worker_registry import register_worker

class WorkerRegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry={'chief':{'threadId':'chief','hostId':'local'},'roles':[{'role':'Product','threadId':'coo','hostId':'local'}],'workers':[], 'claims':{'existing':'preserve'}, 'futureField':[1]}
        self.observation={'threadId':'worker','hostId':'local','ownerRole':'Product','taskId':'task','cwd':'/Users/owner/product/subdir'}
        self.roots={'Product':['/Users/owner/product']}
    def call(self, **kwargs):
        return register_worker(self.registry,self.observation,self.roots,**kwargs)
    def test_register_and_idempotent_merge_preserves_unknown_state(self):
        before=copy.deepcopy(self.registry); result=self.call()
        self.assertTrue(result['ok']);self.assertEqual(self.registry,before)
        self.assertEqual(result['worker']['projectRoot'],'/Users/owner/product')
        self.assertEqual(result['registry']['claims'],before['claims'])
        result['registry']['workers'][0]['future']='keep';self.registry=result['registry']
        again=self.call();self.assertTrue(again['ok']);self.assertEqual(len(again['registry']['workers']),1)
        self.assertEqual(again['worker']['future'],'keep')
    def test_unknown_role_and_role_chats_rejected(self):
        for changes in ({'ownerRole':'Unknown'},{'threadId':'coo'},{'threadId':'chief'}):
            original=self.observation.copy();self.observation.update(changes)
            self.assertFalse(self.call()['ok']);self.observation=original
    def test_archived_ids_never_restore(self):
        self.assertFalse(self.call(archive_manifest={'threads':[{'threadId':'worker','hostId':'local'}]})['ok'])
        self.registry['workers']=[dict(self.observation,archived=True)]
        self.assertFalse(self.call()['ok'])
        self.registry['workers']=[dict(self.observation,doNotRestore=True)]
        self.assertFalse(self.call()['ok'])
    def test_owner_task_duplicate_and_cwd_conflicts_fail_closed(self):
        for change in ({'ownerRole':'Chief_of_Staff'},{'taskId':'other'},{'cwd':'/Users/owner/product/other'}):
            self.registry['workers']=[dict(self.observation,**change)]
            self.assertFalse(self.call()['ok'])
        self.registry['workers']=[dict(self.observation),dict(self.observation)]
        self.assertFalse(self.call()['ok'])
        self.registry['workers']=[dict(self.observation,threadId='other')]
        self.assertFalse(self.call()['ok'])
    def test_cwd_requires_exact_root_or_descendant(self):
        for cwd in ('/tmp/work','/private/tmp/work','/Users/owner/product-copy','/Users/owner/product/../other','relative','/Users/owner'):
            self.observation['cwd']=cwd;self.assertFalse(self.call()['ok'],cwd)
        self.observation['cwd']='/Users/owner/product';self.assertTrue(self.call()['ok'])
        self.roots['Product']=['/tmp/owner/project'];self.assertFalse(self.call()['ok'])
    def test_same_id_different_host_is_distinct_and_archive_is_host_scoped(self):
        self.assertTrue(self.call(archive_manifest=[{'threadId':'worker','hostId':'remote'}])['ok'])
        self.registry['workers']=[dict(self.observation,hostId='remote',taskId='remote-task')]
        self.assertTrue(self.call()['ok'])

    def test_malformed_registry_returns_gap_without_mutation(self):
        for replacement in ({'roles':[{'role':{}}]}, {'workers':[{}]}, {'chief':'invalid'}):
            before=copy.deepcopy(self.registry);self.registry.update(replacement)
            current=copy.deepcopy(self.registry);result=self.call()
            self.assertFalse(result['ok']);self.assertEqual(self.registry,current)
            self.registry=before

    def test_duplicate_canonical_roles_and_role_chat_identities_fail_closed(self):
        self.registry['roles'].append({'role':'Product','threadId':'other-coo','hostId':'local'})
        self.assertEqual(self.call()['gaps'],['duplicate_canonical_role'])
        self.registry['roles'][-1]={'role':'Other','threadId':'coo','hostId':'local'}
        self.assertEqual(self.call()['gaps'],['duplicate_role_chat_identity'])
        self.registry['roles'].pop();self.registry['chief']['threadId']='coo'
        self.assertEqual(self.call()['gaps'],['duplicate_role_chat_identity'])

    def test_native_archive_manifest_chat_rows_use_observed_id_field(self):
        manifest={'keep':['other'], 'chats':[{'id':'worker','hostId':'local','kind':'codex','status':'active'}]}
        self.assertEqual(self.call(archive_manifest=manifest)['gaps'],['archived_worker_must_not_restore'])
