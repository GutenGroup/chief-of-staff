"""Tests for hooks/session-gate.py: only the Chief of Staff creates sessions. Each call runs the real script in a scratch
HOME. Run: python3 -m unittest discover -s tests"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(HERE, "hooks", "session-gate.py")
START = "mcp__ccd_session__start_session"
HAND = "mcp__ccd_session__hand_off_to_session"


class SessionGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.ni = os.path.join(self.home, ".claude", "needs-input")
        os.makedirs(self.ni)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, obj):
        with open(os.path.join(self.ni, name), "w") as f:
            f.write(obj if isinstance(obj, str) else json.dumps(obj))

    def call(self, tool, session="coo1", tool_input=None, host=""):
        env = dict(os.environ, HOME=self.home)
        for k in ("COS_CONFIG", "COS_STATE_DIR", "CLAUDE_CODE_HOST_SESSION_ID"):
            env.pop(k, None)
        if host:
            env["CLAUDE_CODE_HOST_SESSION_ID"] = host
        payload = {"session_id": session, "tool_name": tool, "tool_input": tool_input or {}}
        r = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True,
                           env=env, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout) if r.stdout.strip() else None
        return (out or {}).get("hookSpecificOutput", {}).get("permissionDecision"), out

    def cos(self):
        self.write("cos-state.json", {"cosSessionId": "local_cos1", "setupDoneAt": "2026-01-01T00:00Z"})

    def test_chief_of_staff_allowed(self):
        self.cos()
        self.assertIsNone(self.call(START, session="cos1")[0])
        self.assertIsNone(self.call(HAND, session="x", host="local_cos1")[0])

    def test_coo_denied_with_routes(self):
        self.cos()
        for tool in (START, HAND):
            d, out = self.call(tool)
            self.assertEqual(d, "deny")
            why = out["hookSpecificOutput"]["permissionDecisionReason"]
            for word in ("Only the Chief of Staff creates sessions", "coo-worker", "cos.py submit", "Chief of Staff"):
                self.assertIn(word, why)

    def test_star_session_in_roles_json_counts(self):
        self.write("cos-state.json", {"setupDoneAt": "2026-01-01T00:00Z"})
        self.write("roles.json", {"sessions": {"local_star": "Chief of Staff", "coo1": "Acme COO"}})
        self.assertIsNone(self.call(START, session="star")[0])
        self.assertEqual(self.call(START, session="coo1")[0], "deny")

    def test_stale_state_id_with_new_roles_row_allowed(self):
        self.write("cos-state.json", {"cosSessionId": "local_old1"})
        self.write("roles.json", {"sessions": {"local_new1": "Chief of Staff"}})
        self.assertIsNone(self.call(START, session="new1")[0])
        self.assertEqual(self.call(START, session="old2")[0], "deny")

    def test_role_match_is_exact_and_unicode_aware(self):
        star = "\u2b50 \U0001d402\U0001d407\U0001d408\U0001d404\U0001d405 \U0001d40e\U0001d405 \U0001d412\U0001d413\U0001d400\U0001d405\U0001d405 \u2b50"
        self.write("cos-state.json", {"setupDoneAt": "2026-01-01T00:00Z"})
        self.write("roles.json", {"sessions": {"star1": star, "dep1": "Deputy Chief of Staff", "sh1": "Shared Chief of Staff"}})
        self.assertIsNone(self.call(START, session="star1")[0])
        self.assertEqual(self.call(START, session="dep1")[0], "deny")
        self.assertEqual(self.call(START, session="sh1")[0], "deny")

    def test_local_prefixed_state_id_bare_host_id(self):
        self.cos()
        self.assertIsNone(self.call(START, session="cli-other", host="cos1")[0])

    def test_deny_writes_ledger_row(self):
        self.cos()
        self.call(START)
        rows = [json.loads(l) for l in open(os.path.join(self.ni, "ask-ledger.jsonl"))]
        self.assertEqual([(r["hook"], r["decision"], r["summary"]) for r in rows], [("session-gate", "deny", START)])
        self.assertTrue(rows[0]["ts"])
        self.call(START, session="cos1")
        self.assertEqual(len(open(os.path.join(self.ni, "ask-ledger.jsonl")).readlines()), 1)

    def test_deny_text_does_not_name_claim(self):
        self.cos()
        self.assertNotIn("claim", self.call(START)[1]["hookSpecificOutput"]["permissionDecisionReason"])

    def test_no_chief_of_staff_set_up_allows(self):
        self.assertIsNone(self.call(START)[0])  # no state file at all
        self.write("cos-state.json", {"setupDoneAt": "2026-01-01T00:00Z"})
        self.assertIsNone(self.call(START)[0])  # state without a Chief of Staff id

    def test_unreadable_state_allows(self):
        self.write("cos-state.json", "{not json")
        self.assertIsNone(self.call(START)[0])

    def test_remote_agent_denied_other_isolation_allowed(self):
        self.cos()
        self.assertEqual(self.call("Agent", tool_input={"isolation": "remote", "prompt": "x"})[0], "deny")
        self.assertIsNone(self.call("Agent", tool_input={"isolation": "worktree"})[0])
        self.assertIsNone(self.call("Agent", tool_input={"prompt": "x"})[0])
        self.assertIsNone(self.call("Agent", session="cos1", tool_input={"isolation": "remote"})[0])

    def test_other_tools_untouched_and_bad_input_fails_open(self):
        self.cos()
        self.assertIsNone(self.call("Bash")[0])
        r = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True,
                           env=dict(os.environ, HOME=self.home))
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""))

    def test_registered_for_all_three_tools(self):
        d = json.load(open(os.path.join(HERE, "hooks", "hooks.json")))["hooks"]["PreToolUse"]
        m = [e["matcher"] for e in d if any("session-gate.py" in a for h in e["hooks"] for a in h["args"])]
        self.assertEqual(len(m), 1)
        for t in (START, HAND, "Agent"):
            self.assertIn(t, m[0])




class ClaimTest(unittest.TestCase):
    COS = os.path.join(HERE, "bin", "cos.py")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.ni = os.path.join(self.home, ".claude", "needs-input")
        os.makedirs(self.ni)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cos(self, host, *args):
        env = dict(os.environ, HOME=self.home, CLAUDE_CODE_HOST_SESSION_ID=host)
        for k in ("COS_CONFIG", "COS_STATE_DIR"):
            env.pop(k, None)
        return subprocess.run([sys.executable, self.COS, "whoami"] + list(args), capture_output=True, text=True, env=env, timeout=30)

    def read(self, name):
        return json.load(open(os.path.join(self.ni, name)))

    def test_claim_rewrites_stale_id_and_row(self):
        open(os.path.join(self.ni, "cos-state.json"), "w").write(json.dumps({"cosSessionId": "local_old1", "x": 1}))
        open(os.path.join(self.ni, "roles.json"), "w").write(json.dumps({"sessions": {"local_old1": "Chief of Staff", "c1": "Acme COO"}}))
        r = self.run_cos("local_new1", "--claim", "--replace", "local_old1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read("cos-state.json"), {"cosSessionId": "local_new1", "x": 1})
        self.assertEqual(self.read("roles.json")["sessions"], {"c1": "Acme COO", "local_new1": "Chief of Staff"})
        self.assertIn("already current", self.run_cos("local_new1", "--claim").stdout)

    def test_claim_refused_from_listed_coo_or_vp(self):
        open(os.path.join(self.ni, "roles.json"), "w").write(json.dumps({"sessions": {"local_c1": "Acme COO", "local_v1": "Production VP"}}))
        for sid in ("local_c1", "local_v1"):
            r = self.run_cos(sid, "--claim")
            self.assertEqual(r.returncode, 1)
            self.assertIn("refused", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.ni, "cos-state.json")))

    def seed(self, state=None, rows=None):
        if state is not None:
            open(os.path.join(self.ni, "cos-state.json"), "w").write(json.dumps(state))
        if rows is not None:
            open(os.path.join(self.ni, "roles.json"), "w").write(json.dumps({"sessions": rows}))

    def ledger(self):
        p = os.path.join(self.ni, "ask-ledger.jsonl")
        return [json.loads(l) for l in open(p).read().splitlines()] if os.path.exists(p) else []

    def test_worker_refused(self):
        self.seed({"cosSessionId": "local_cos1"}, {"local_cos1": "Chief of Staff", "local_w1": "Acme worker"})
        r = self.run_cos("local_w1", "--claim", "--replace", "local_cos1")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.read("cos-state.json")["cosSessionId"], "local_cos1")

    def test_unlisted_with_cos_present_refused_and_logged(self):
        self.seed({"cosSessionId": "local_cos1"}, {"local_cos1": "Chief of Staff"})
        self.assertEqual(self.run_cos("local_x1", "--claim").returncode, 1)
        self.assertEqual(self.run_cos("local_x1", "--claim", "--replace", "local_wrong").returncode, 1)
        self.assertEqual(self.read("cos-state.json")["cosSessionId"], "local_cos1")
        rows = self.ledger()
        self.assertEqual([r["decision"] for r in rows], ["refused", "refused"])
        self.assertEqual(rows[0]["summary"].split(" (")[0], "cos1 -> local_x1")

    def test_replace_with_right_id_succeeds_and_logs_old_to_new(self):
        self.seed({"cosSessionId": "local_cos1"}, {"local_cos1": "Chief of Staff"})
        r = self.run_cos("local_x1", "--claim", "--replace", "cos1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read("cos-state.json")["cosSessionId"], "local_x1")
        self.assertEqual(self.read("roles.json")["sessions"], {"local_x1": "Chief of Staff"})
        last = self.ledger()[-1]
        self.assertEqual((last["decision"], last["summary"]), ("claim", "cos1 -> local_x1"))

    def test_unlisted_claims_when_no_seat_holder(self):
        self.assertEqual(self.run_cos("local_x1", "--claim").returncode, 0)
        self.assertEqual(self.read("cos-state.json")["cosSessionId"], "local_x1")

    def test_whoami_without_claim_writes_nothing(self):
        self.assertEqual(self.run_cos("local_a1").returncode, 0)
        self.assertEqual(os.listdir(self.ni), [])


if __name__ == "__main__":
    unittest.main()
