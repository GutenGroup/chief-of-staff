"""Principals, orders, approvals and authority changes in a shared instance. Local bare repository, throwaway keys,
no network. Presence keys carry a passphrase that only the test's askpass program answers.
Run: python3 -m unittest discover -s tests"""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "bin"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import cos_orders as O  # noqa: E402
import cos_shared as S  # noqa: E402
import test_shared_store as base  # noqa: E402  (the module, so its tests are not collected twice)

PHRASE = "only-a-test-phrase"


class SharedOrders(unittest.TestCase):
    path = base.SharedStore.path
    run_git = base.SharedStore.run_git
    plain_commit = base.SharedStore.plain_commit
    clone = base.SharedStore.clone
    keygen = base.SharedStore.keygen
    pub = base.SharedStore.pub
    head = base.SharedStore.head

    def setUp(self):
        base.SharedStore.setUp(self)
        askpass = self.path("askpass")
        with open(askpass, "w") as f:
            f.write("#!/bin/sh\necho %s\n" % PHRASE)
        os.chmod(askpass, 0o700)
        os.environ.update(SSH_ASKPASS=askpass, SSH_ASKPASS_REQUIRE="force", DISPLAY="test:0")
        for name in ("ann-p", "bob-p", "carol", "carol-p"):
            self.keys[name] = self.keygen(name, PHRASE if name.endswith("-p") else "")
        raw = self.path("genesis")
        self.run_git(None, "init", "--quiet", "--initial-branch=main", raw)
        files = {"instance.yaml": "name: Acme\n", "principals/ann.yaml": self.entry("ann"),
                 "principals/bob.yaml": self.entry("bob")}
        self.pinned = self.plain_commit(raw, files, push=False)
        self.run_git(raw, "push", "--quiet", "--force", self.remote, "main")

    def keygen(self, name, phrase=""):
        key = self.path("key-" + name)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", phrase, "-C", name, "-f", key], check=True,
                       timeout=60)
        return key

    def entry(self, name):
        return "id: %s\nordinary_key: %s\npresence_key: %s\n" % (name, self.pub(name), self.pub(name + "-p"))

    def store(self, who, presence=True, cache=None):
        return S.Store(self.path(cache or "cache-" + who), self.remote, self.pinned, key=self.keys[who],
                       signer="principals/%s/ordinary" % who,
                       presence_key=self.keys.get(who + "-p") if presence else None)

    def states(self, store):
        return {e["words"]: e["state"] for e in O.ledger(store).values()}

    # ---- orders
    def test_orders_say_who_gave_them_and_ordinary_ones_raise_no_prompt(self):
        a = self.store("ann", presence=False)
        os.environ.update(SSH_ASKPASS="/nonexistent")
        path = O.give(a, "draft the plan", "plans/q1")
        e = O.ledger(self.store("bob"))[path]
        self.assertEqual((e["principal"], e["key"], e["state"]), ("ann", "ordinary", "open"))
        self.assertTrue(O.authorize(a, path, "ordinary", "draft the plan")[0])

    def test_access_orders_need_the_presence_key(self):
        a = self.store("ann")
        step = [{"kind": "access", "what": "give Sam read access to the plan"}]
        path = O.give(a, "give Sam read access", "access/sam", steps=step)
        self.assertEqual(O.ledger(a)[path]["key"], "presence")
        self.assertTrue(O.authorize(a, path, "access", step[0]["what"])[0])
        self.assertFalse(O.authorize(a, path, "access", "give Sam write access to the plan")[0])
        self.assertFalse(O.authorize(a, path, "key", step[0]["what"])[0])

    def test_an_ordinary_order_never_runs_an_access_step_whatever_it_was_labelled(self):
        a = self.store("ann")
        path = O.give(a, "tidy up and add Sam", "team", steps=[{"kind": "ordinary", "what": "tidy up"},
                                                              {"kind": "ordinary", "what": "add Sam"}])
        for kind in O.ACCESS_KINDS:
            ok, why = O.authorize(a, path, kind, "add Sam")
            self.assertEqual((ok, "presence key" in why), (False, True), kind)
        self.assertTrue(O.authorize(a, path, "ordinary", "tidy up")[0], "a refused step holds only itself")

    def test_a_computer_without_a_presence_key_cannot_give_or_approve(self):
        a, plain = self.store("ann"), self.store("bob", presence=False)
        before = self.head()
        with self.assertRaisesRegex(S.StoreError, "no presence key"):
            O.give(plain, "add Sam", "team", steps=[{"kind": "access", "what": "add Sam"}])
        self.assertEqual(self.head(), before)
        it = O.item(a, "money", "pay invoice 1")
        with self.assertRaisesRegex(S.StoreError, "no presence key"):
            O.approve(plain, it)
        open_key = self.store("bob")
        open_key.presence_key = self.keys["carol"]  # a key that signs without a person
        with self.assertRaisesRegex(S.StoreError, "without a person"):
            O.approve(open_key, it)
        open_key.presence_key = self.keys["bob-p"] + ".pub"  # held by an agent: refused too
        with self.assertRaisesRegex(S.StoreError, "without a person"):
            O.approve(open_key, it)
        self.assertEqual(O.approved(a, it), "")

    def test_any_one_principal_approves_with_the_presence_key_only(self):
        a, b = self.store("ann"), self.store("bob")
        it = O.item(a, "legal", "sign the lease")
        b.add_record("approvals/approve", {"type": "approval", "item": it, "digest": O._digest(O._item(b, it))})
        self.assertEqual(O.approved(a, it), "", "the ordinary key never approves")
        for cls in O.APPROVAL_CLASSES:
            path = O.give(a, "do " + cls, "x/" + cls)
            self.assertFalse(O.authorize(a, path, cls, "do " + cls)[0])
        O.approve(b, it)
        self.assertEqual(O.approved(a, it), "bob")
        self.assertEqual(O.approved(a, O.item(a, "legal", "another")), "")

    def test_conflicts_hold_both_until_one_is_withdrawn_by_its_giver(self):
        a, b = self.store("ann"), self.store("bob")
        one = O.give(a, "hire", "hiring")
        two = O.give(b, "freeze hiring", "hiring")
        other = O.give(b, "book the room", "office")
        O.conflict(a, one, two, "cannot both be done")
        self.assertEqual(self.states(a), {"hire": "held", "freeze hiring": "held", "book the room": "open"})
        self.assertFalse(O.authorize(a, two, "ordinary", "freeze hiring")[0])
        O.withdraw(b, one)  # not bob's to withdraw
        self.assertEqual(self.states(a)["hire"], "held")
        O.withdraw(b, two)
        self.assertEqual(self.states(a), {"hire": "open", "freeze hiring": "withdrawn", "book the room": "open"})
        self.assertEqual(O.ledger(a)[other]["state"], "open")

    def test_only_the_same_principal_replaces_and_either_can_stop(self):
        a, b = self.store("ann"), self.store("bob")
        one = O.give(a, "v1", "launch/site")
        O.give(b, "not yours", "launch/site", replaces=one)
        self.assertEqual(self.states(a)["v1"], "open")
        O.give(a, "v2", "launch/site", replaces=one)
        self.assertEqual(self.states(a)["v1"], "replaced")
        O.stop(b, "launch")
        self.assertEqual(self.states(a), {"v1": "replaced", "not yours": "stopped", "v2": "stopped"})
        O.give(a, "v3", "launch/site")
        self.assertEqual(self.states(a)["v3"], "open")

    def test_unsigned_relayed_and_unlisted_orders_are_findings(self):
        raw = self.clone("raw")
        body = '{"type": "order", "by": "principals/ann/ordinary", "words": "x", "scope": "x", "steps": []}'
        self.plain_commit(raw, {"orders/a.json": body})
        self.plain_commit(raw, {"orders/b.json": body.replace("ann", "carol")}, key="carol")
        self.assertEqual({e["state"] for e in O.ledger(self.store("ann")).values()}, {"finding"})

    # ---- authority
    def test_adding_a_principal_needs_every_other_presence_key(self):
        a, b = self.store("ann"), self.store("bob")
        proposal = a.propose({"principals/carol.yaml": self.entry("carol")})
        self.assertFalse(a.confirm(proposal))
        self.assertEqual(a.read("principals/carol.yaml"), (None, None))
        found = a.refresh()["proposals"][proposal]
        b.add_record("approvals/confirm", {"proposal": proposal, "digest": S.digest(found["changes"], found["base"])})
        self.assertEqual(a.read("principals/carol.yaml"), (None, None), "the ordinary key never confirms")
        carol = self.store("carol")
        with self.assertRaises(S.StoreError):
            O.give(carol, "too early", "x")
        self.assertTrue(b.confirm(proposal))
        self.assertEqual(a.read("principals/carol.yaml")[0], self.entry("carol"))
        path = O.give(carol, "hello", "x")
        self.assertEqual(O.ledger(a)[path]["principal"], "carol")
        self.assertEqual(self.store("ann", cache="fresh").principals(self.store("ann", cache="fresh").refresh()),
                         {"ann", "bob", "carol"})

    def test_removing_a_principal_needs_the_others_and_ends_their_orders(self):
        a, b = self.store("ann"), self.store("bob")
        theirs = O.give(b, "bob's order", "x")
        it = O.item(a, "money", "pay")
        O.approve(b, it)
        proposal = a.propose({"principals/bob.yaml": None})
        self.assertTrue(a.confirm(proposal), "two principals: either can remove the other")
        self.assertEqual(O.ledger(a)[theirs]["state"], "finding")
        self.assertEqual(O.approved(a, it), "")
        with self.assertRaises(S.StoreError):
            O.give(b, "again", "x")

    def test_removing_a_principal_does_not_undo_their_stop(self):
        a, b = self.store("ann"), self.store("bob")
        mine = O.give(a, "launch", "launch")
        O.stop(b, "launch")
        self.assertTrue(a.confirm(a.propose({"principals/bob.yaml": None})))
        self.assertEqual(O.ledger(a)[mine]["state"], "stopped")

    def test_confirmations_do_not_survive_a_change_of_authority(self):
        a, b = self.store("ann"), self.store("bob")
        waiting = a.propose({"principals/carol.yaml": self.entry("carol")})
        a.confirm(waiting)
        other = a.propose({"instance.yaml": "name: New\n"})
        a.confirm(other)
        self.assertTrue(b.confirm(other))
        self.assertFalse(b.confirm(waiting), "ann confirmed under the old authority")
        self.assertTrue(a.confirm(waiting))

    def test_a_proposal_cannot_leave_nobody_able_to_confirm(self):
        a, b = self.store("ann"), self.store("bob")
        proposal = a.propose({"principals/ann.yaml": None, "principals/bob.yaml": None})
        self.assertFalse(a.confirm(proposal))
        keyless = a.propose({"principals/ann.yaml": "id: ann\nordinary_key: %s\n" % self.pub("ann"),
                             "principals/bob.yaml": "id: bob\nordinary_key: %s\n" % self.pub("bob")})
        a.confirm(keyless)
        self.assertFalse(b.confirm(keyless))
        state = a.refresh()
        self.assertEqual(a.required(state, state["proposals"][proposal]["changes"]), set(),
                         "nobody is left to confirm, so it can never apply")
        self.assertEqual(a.principals(a.refresh()), {"ann", "bob"})

    def test_a_stale_or_edited_proposal_never_applies(self):
        a, b = self.store("ann"), self.store("bob")
        first = a.propose({"instance.yaml": "name: One\n"})
        second = a.propose({"instance.yaml": "name: Two\n"})
        a.confirm(second)
        self.assertTrue(b.confirm(second))
        a.confirm(first)
        self.assertFalse(b.confirm(first))
        self.assertEqual(a.read("instance.yaml")[0], "name: Two\n")
        third = a.propose({"instance.yaml": "name: Three\n"})
        a.confirm(third)
        raw = self.clone("raw")
        self.plain_commit(raw, {third: '{"by": "principals/ann/ordinary"}'}, key="bob")
        with self.assertRaises(S.StoreError):
            b.confirm(third)
        self.assertEqual(a.read("instance.yaml")[0], "name: Two\n")


if __name__ == "__main__":
    unittest.main()
