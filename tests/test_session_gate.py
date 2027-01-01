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


if __name__ == "__main__":
    unittest.main()
