"""Real generated-file publication checks; management answers are scripted fixtures."""
import copy
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'bin'))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import cos_management as management
import cos_management_publication as publication
import test_management_host as fixtures


class PublicationTest(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.HostTest();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.fleet=self.fixture.root/'fleet';self.fleet.mkdir()
        prepared=self.fixture.prepare();plan=prepared['plan']
        reply=dict(schema=2,plan_id=plan['plan_id'],roles=[copy.deepcopy(r['expected_review']) for r in plan['rows']])
        self.payload=management.management_payload(plan,reply)
    def publish(self,**over):
        args=dict(fleet=self.fleet,surface='codex',host_id='host-1',payload=self.payload,
                  execution=dict(provider_executed=False),observed_at=fixtures.NOW)
        args.update(over);return publication.publish_management(**args)
    def test_actual_role_files_and_manifest_are_immutable_idempotent_projections(self):
        first=self.publish();self.assertEqual(first['status'],'published',first)
        files={p:p.read_bytes() for p in self.fleet.rglob('*.json')}
        self.assertEqual(len(files),3)
        self.assertTrue(all(json.loads(body)['origin']=='machine' for body in files.values()))
        second=self.publish();self.assertEqual(second,first)
        self.assertEqual({p:p.read_bytes() for p in files},files)
        self.assertFalse(first['remote_atomicity_observed']);self.assertFalse(first['authorizes_effects'])
        later=self.publish(observed_at='2026-11-29T20:01:00Z')
        self.assertEqual(later['records'],first['records'])
        self.assertEqual({p:p.read_bytes() for p in files},files)
        self.assertEqual(later['projection_observed_at'],'2026-11-29T20:01:00Z')
    def test_owner_changed_existing_generated_receipt_is_held_without_overwrite(self):
        self.publish();path=next(p for p in self.fleet.rglob('*.json') if not p.name.endswith('.manifest.json'))
        owner=b'Owner correction must be preserved\n';path.write_bytes(owner)
        result=self.publish();self.assertEqual(result['status'],'pending')
        self.assertEqual(path.read_bytes(),owner)
    def test_symlink_or_fifo_record_never_redirects_or_blocks_publication(self):
        self.publish();path=next(p for p in self.fleet.rglob('*.json') if not p.name.endswith('.manifest.json'))
        outside=self.fixture.root/'owner.txt';outside.write_text('owner bytes')
        path.unlink();path.symlink_to(outside)
        self.assertEqual(self.publish()['status'],'pending');self.assertEqual(outside.read_text(),'owner bytes')
        path.unlink();os.mkfifo(path)
        self.assertEqual(self.publish(timeout=2)['status'],'pending')
    def test_foreign_role_host_scope_writes_no_receipts(self):
        self.payload['role_receipts'][0]['host_id']='foreign-host'
        self.assertEqual(self.publish()['status'],'pending')
        self.assertEqual(list(self.fleet.iterdir()),[])
    def test_named_path_replacement_during_readback_is_not_a_current_receipt(self):
        directory=os.open(str(self.fleet),os.O_RDONLY|os.O_DIRECTORY)
        self.addCleanup(os.close,directory)
        value=dict(proof='old exact proof');publication._record(directory,'receipt.json',value)
        target=self.fleet/'receipt.json';replacement=self.fleet/'new.json'
        replacement.write_bytes(target.read_bytes())
        original=os.read;swapped=[False]
        def read(fd,size):
            body=original(fd,size)
            if not swapped[0]:
                swapped[0]=True;os.replace(replacement,target)
            return body
        with patch.object(publication.os,'read',side_effect=read):
            with self.assertRaises(ValueError):publication._record(directory,'receipt.json',value)

    def test_directory_replacement_does_not_claim_projection_is_visible(self):
        actual=publication._record;changed=[False]
        def replace_directory(fd,name,value):
            result=actual(fd,name,value)
            if not changed[0]:
                changed[0]=True
                parent=next((self.fleet/'management-reviews/codex').iterdir())
                parent.rename(parent.with_name('old-directory'))
                parent.mkdir()
            return result
        request=dict(fleet=str(self.fleet),surface='codex',host_id='host-1',payload=self.payload,
                     execution=dict(provider_executed=False),observed_at=fixtures.NOW)
        with patch.object(publication,'_record',side_effect=replace_directory):
            with self.assertRaises(ValueError):publication._publish(request)


if __name__=='__main__':unittest.main()
