import copy
import unittest
from unittest.mock import Mock
from test_coordination import cc, Clock, cfg

class TransitionTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.c = cc.Coordinator(cfg('/unused', coordination_backend='command', coordination_scope='cross-host', coordination_command=['unused']), clock=self.clock)
        self.c._cmd = Mock(side_effect=AssertionError('IO forbidden'))
        self.c._local = Mock(side_effect=AssertionError('IO forbidden'))
        self.state = {'task_id':'t','counter':0}
    def call(self, op='acquire', surface='codex', owner='owner', **kw):
        return self.c.transition(op,self.state,dict(op=op,task_id='t',surface=surface,owner_id=owner,**kw))
    def test_no_io_atomicity_or_caller_changes_on_denial(self):
        a,changed=self.call()
        self.assertTrue(changed and a['execute']); self.assertNotIn('atomic',a)
        before=copy.deepcopy(self.state)
        b,changed=self.call(surface='claude')
        self.assertFalse(changed or b['execute']); self.assertEqual(before,self.state)
        self.c._cmd.assert_not_called(); self.c._local.assert_not_called()
    def test_exact_receipt_and_expired_holder_release(self):
        a,_=self.call(lease_seconds=10)
        before=copy.deepcopy(self.state)
        denied,changed=self.call('release',receipt_id='wrong')
        self.assertFalse(changed or denied['accepted']); self.assertEqual(before,self.state)
        self.clock.t+=11
        denied,changed=self.call('renew',receipt_id=a['receipt_id'])
        self.assertFalse(changed or denied['accepted'])
        released,changed=self.call('release',receipt_id=a['receipt_id'])
        self.assertTrue(changed and released['accepted'])
    def test_recurring_due_blocks_sequential_ticks(self):
        a,_=self.call(recurring_seconds=60)
        released,_=self.call('release',receipt_id=a['receipt_id'])
        denied,changed=self.call(surface='claude')
        self.assertFalse(changed or denied['execute'])
        self.clock.t+=61
        b,changed=self.call(surface='claude')
        self.assertTrue(changed and b['execute']); self.assertGreater(b['fencing_token'],a['fencing_token'])
    def test_malformed_state_and_nonfinite_arguments_leave_original(self):
        for extra in ({'lease_seconds':float('inf')},{'recurring_seconds':True}):
            before=copy.deepcopy(self.state); result,changed=self.call(**extra)
            self.assertFalse(changed or result['execute']); self.assertEqual(before,self.state)
        self.state['counter']=-1; before=copy.deepcopy(self.state)
        result,changed=self.call(); self.assertFalse(changed or result['execute']); self.assertEqual(before,self.state)

    def test_nonempty_missing_identity_or_counter_is_not_repaired(self):
        for malformed in ({'counter':0}, {'task_id':'t'}, {'unexpected':True}):
            self.state=copy.deepcopy(malformed)
            result,changed=self.call()
            self.assertFalse(changed or result['execute'])
            self.assertEqual(self.state,malformed)
        self.state={}
        result,changed=self.call()
        self.assertTrue(changed and result['execute'])
