"""Tests for `cos gate clear`: the auto-clear decision works only from observed values, waits for live work, never asks
the owner in the plugin's own flow, and skips a call the app would prompt for. Run: python3 -m unittest discover -s tests"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "bin"))
import cos_gate  # noqa: E402

NOW = "2027-01-02T12:00:00Z"
OBS = {"role": "coo", "session": "s1", "tokens": "150000", "state-at": "2027-01-02T11:59:00Z", "activity-at": "2027-01-02T11:58:00Z",
       "crons": "0", "background": "0", "subagents": "0", "queued": "0", "on-screen": "no", "owner-active": "no",
       "permission-mode": "auto", "remote-control": "no"}


def obs(**kw):
    d = dict(OBS)
    d.update({k.replace("_", "-"): v for k, v in kw.items()})
    return d


def decide(o, record=None, final=False, now=NOW, allow=None, limit=100000):
    return cos_gate.clear_decision("coo", o, limit, record, final, now, allow)


READY = {"ready_at": "2027-01-02T11:59:50Z"}


class DecisionTest(unittest.TestCase):
    def test_below_the_limit_nothing_happens(self):
        self.assertEqual(decide(obs(tokens="99999"))[0], 1)

    def test_a_passed_check_is_not_yet_a_clear(self):
        self.assertEqual(decide(obs())[0], 7)

    def test_final_needs_a_recent_passed_check(self):
        self.assertEqual(decide(obs(), {}, True)[0], 7)
        self.assertEqual(decide(obs(), {"ready_at": "2027-01-02T11:00:00Z"}, True)[0], 7)          # too old
        self.assertEqual(decide(obs(), {"ready_at": "2027-01-02T11:59:59Z"}, True)[0], 7)          # same instant: no re-check
        self.assertEqual(decide(obs(), READY, True)[0], 0)

    def test_stale_state_is_refused(self):
        self.assertEqual(decide(obs(**{"state_at": "2027-01-02T11:00:00Z"}), READY, True)[0], 3)
        self.assertEqual(decide(obs(**{"state_at": "2027-01-02T11:58:00Z"}), READY, True)[0], 3)   # equal to the activity

    def test_live_work_is_waited_for_never_killed(self):
        for k, v in (("background", "1"), ("subagents", "2"), ("queued", "1"), ("on_screen", "yes"), ("owner_active", "yes")):
            code, text = decide(obs(**{k: v}), READY, True)
            self.assertEqual(code, 4, k)
            self.assertIn("nothing is stopped or killed", text)

    def test_busy_with_crons_waits_before_the_crons_go(self):
        self.assertEqual(decide(obs(crons="1", background="1"), READY, True)[0], 4)
        self.assertEqual(decide(obs(crons="1"), READY, True)[0], 8)   # crons are the last step, only when nothing else blocks

    def test_a_prompting_mode_skips_the_call(self):
        code, text = decide(obs(**{"permission_mode": "default"}), READY, True)
        self.assertEqual(code, 5)
        self.assertIn("approval dialog", text)
        self.assertEqual(decide(obs(**{"permission_mode": "acceptEdits"}), READY, True)[0], 5)
        for mode in ("auto", "bypassPermissions", "bypass"):
            self.assertEqual(decide(obs(**{"permission_mode": mode}), READY, True)[0], 0, mode)

    def test_an_allow_rule_lifts_the_dialog(self):
        o = obs(**{"permission_mode": "default"})
        self.assertEqual(decide(o, READY, True, allow=[cos_gate.CLEAR_TOOL_RULE])[0], 0)
        self.assertEqual(decide(o, READY, True, allow=["Bash(ls:*)"])[0], 5)

    def test_remote_control_cannot_clear(self):
        self.assertEqual(decide(obs(**{"remote_control": "yes"}), READY, True)[0], 5)

    def test_cooldown_and_backoff(self):
        self.assertEqual(decide(obs(), dict(READY, final_at="2027-01-02T11:50:00Z"), True)[0], 6)
        self.assertEqual(decide(obs(), dict(READY, final_at="2027-01-02T11:00:00Z"), True)[0], 0)
        rec = dict(READY, failures=1, last_failure_at="2027-01-02T11:57:00Z")
        self.assertEqual(decide(obs(), rec, True)[0], 6)                                            # 3 min < 5 min
        self.assertEqual(decide(obs(), dict(rec, last_failure_at="2027-01-02T11:50:00Z"), True)[0], 0)
        rec3 = dict(READY, failures=3, last_failure_at="2027-01-02T11:30:00Z")
        self.assertEqual(decide(obs(), rec3, True)[0], 6)                                           # 30 min < 45 min

    def test_the_self_clear_goes_through_the_same_gate(self):
        o = obs(role="cos", session="self", tokens="100000")
        self.assertEqual(cos_gate.clear_decision("cos", o, 100000, None, False, NOW, None)[0], 7)
        self.assertEqual(cos_gate.clear_decision("cos", dict(o, background="1"), 100000, READY, True, NOW, None)[0], 4)
        self.assertEqual(cos_gate.clear_decision("cos", o, 100000, READY, True, NOW, None)[0], 0)

    def test_no_decision_text_is_a_question_to_the_owner(self):
        for o, rec, fin in ((obs(), None, False), (obs(background="1"), READY, True), (obs(crons="2"), READY, True),
                            (obs(**{"state_at": "2027-01-02T10:00:00Z"}), READY, True),
                            (obs(**{"permission_mode": "default"}), READY, True)):
            text = decide(o, rec, fin)[1]
            self.assertNotIn("?", text)
            self.assertNotRegex(text.lower(), r"ask the owner|ask you|wait for (an )?(answer|yes|approval)")


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.ni = os.path.join(self.home, ".claude", "needs-input")
        os.makedirs(self.ni)

    def tearDown(self):
        self.tmp.cleanup()

    def cos(self, *args, extra_env=None):
        env = dict(os.environ, HOME=self.home, COS_NO_OPEN="1")
        env.pop("COS_CONFIG", None)
        env.pop("CLAUDE_SESSION_ID", None)
        env.pop("CLAUDE_CODE_SESSION_ID", None)
        env.update(extra_env or {})
        return subprocess.run([sys.executable, os.path.join(HERE, "bin", "cos.py"), *args], capture_output=True, text=True, env=env)

    def gate(self, final=False, drop=(), **kw):
        o = obs(**kw)
        args = ["gate", "clear"]
        for k, v in o.items():
            if k not in drop:
                args += ["--" + k, v]
        if final:
            args.append("--final")
        return self.cos(*args, "--now", NOW)

    def test_missing_values_are_refused_not_defaulted(self):
        for k in OBS:
            r = self.gate(drop=(k,))
            self.assertEqual(r.returncode, 2, k + r.stdout)
            self.assertIn("--" + k, r.stdout)
        self.assertEqual(self.cos("gate", "clear").returncode, 2)

    def test_a_trailing_flag_with_no_value_is_refused(self):
        r = self.cos("gate", "clear", *sum((["--" + k, v] for k, v in list(OBS.items())[:-1]), []), "--remote-control")
        self.assertEqual(r.returncode, 2)

    def test_unreadable_values_are_refused(self):
        self.assertEqual(self.gate(tokens="lots").returncode, 2)
        self.assertEqual(self.gate(**{"on_screen": "maybe"}).returncode, 2)
        self.assertEqual(self.gate(**{"state_at": "yesterday"}).returncode, 2)
        self.assertEqual(self.gate(role="nobody").returncode, 2)

    def test_check_then_final_then_cooldown_then_backoff(self):
        self.assertEqual(self.gate(final=True).returncode, 7)          # no passed check yet
        self.assertEqual(self.gate().returncode, 7)                    # the check passes and is recorded
        rec = json.load(open(os.path.join(self.ni, "clear-gate.json")))
        rec["s1"]["ready_at"] = "2027-01-02T11:59:50Z"                 # the clock is injected, so age the check
        json.dump(rec, open(os.path.join(self.ni, "clear-gate.json"), "w"))
        self.assertEqual(self.gate(final=True).returncode, 0)
        self.assertEqual(self.cos("gate", "clear-result", "--session", "s1", "refused", "--now", NOW).returncode, 0)
        r = self.gate()                                                # refused call: backoff
        self.assertEqual(r.returncode, 6, r.stdout)
        self.assertEqual(self.cos("gate", "clear-result", "--session", "s1", "ok", "--now", NOW).returncode, 0)
        self.assertEqual(json.load(open(os.path.join(self.ni, "clear-gate.json")))["s1"]["failures"], 0)

    def test_aliases_use_the_vp_and_cos_limits(self):
        self.assertEqual(self.gate(role="comm", tokens="124999").returncode, 1)
        self.assertEqual(self.gate(role="comm", tokens="125000").returncode, 7)
        self.assertEqual(self.gate(role="ceo", tokens="99999").returncode, 1)
        self.assertEqual(self.gate(role="worker", tokens="100000").returncode, 7)

    def test_a_seat_is_kept_after_a_self_clear(self):
        roles = {"sessions": {"local_cos1": "Chief of Staff", "local_coo1": "Acme COO"}}
        state = {"cosSessionId": "local_cos1", "selfClearedAt": "2027-01-02T11:59:59Z"}
        paths = {"roles.json": roles, "cos-state.json": state}
        for n, d in paths.items():
            json.dump(d, open(os.path.join(self.ni, n), "w"))
        before = {n: open(os.path.join(self.ni, n)).read() for n in paths}
        self.gate(role="cos", session="local_cos1")
        self.gate(role="cos", session="local_cos1", final=True)
        self.cos("gate", "clear-result", "--session", "local_cos1", "ok", "--now", NOW)
        for n in paths:
            self.assertEqual(open(os.path.join(self.ni, n)).read(), before[n], n)

    def test_permissions_apply_is_refused_from_a_role_session(self):
        json.dump({"sessions": {"local_coo1": "Acme COO"}}, open(os.path.join(self.ni, "roles.json"), "w"))
        r = self.cos("permissions", "--apply", extra_env={"CLAUDE_SESSION_ID": "local_coo1"})
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("refused", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude", "settings.json")))


class ConfigTest(unittest.TestCase):
    def status(self, yaml_text):
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, ".claude"))
            open(os.path.join(home, ".claude", "cos-config.yaml"), "w").write(yaml_text)
            env = dict(os.environ, HOME=home, COS_NO_OPEN="1")
            env.pop("COS_CONFIG", None)
            return subprocess.run([sys.executable, os.path.join(HERE, "bin", "cos.py"), "status"], capture_output=True, text=True, env=env).stdout

    def test_an_install_still_on_the_old_defaults_gets_the_new_ones(self):
        out = self.status("clear_at_cos: 150000\nclear_at_vp: 200000\nclear_at_coo: 150000\n")
        self.assertIn("Chief of Staff 100000, Production VP 125000, COOs 100000, workers 100000", out)

    def test_the_owners_own_values_are_kept(self):
        out = self.status("clear_at_cos: 150000\nclear_at_vp: 300000\nclear_at_coo: 150000\n")
        self.assertIn("Chief of Staff 150000, Production VP 300000, COOs 150000", out)

    def test_the_shipped_example_leaves_the_keys_commented_out(self):
        text = open(os.path.join(HERE, "config.example.yaml")).read()
        for k in ("clear_at_cos", "clear_at_vp", "clear_at_coo", "clear_at_worker"):
            self.assertIn("# %s:" % k, text)
            self.assertNotRegex(text, r"(?m)^%s:" % k)


class ShippedTextTest(unittest.TestCase):
    def read(self, *p):
        return open(os.path.join(HERE, *p), encoding="utf-8").read()

    def test_github_skill_has_the_gate_and_no_false_claims(self):
        s = self.read("skills", "chief-of-staff", "SKILL.md")
        for needle in ("cos gate clear", "--final", "never killed", "crons go last", "clear-result", "selfClearedAtPrev",
                       "The app's own approval dialog", 'session_id:"self"'):
            self.assertIn(needle, s, needle)
        self.assertNotIn("after your yes", s)
        self.assertNotIn("TaskStop", s)
        self.assertNotIn("stop its background", s)

    def test_workers_do_not_get_the_coo_state_or_loop(self):
        s = self.read("skills", "chief-of-staff", "SKILL.md")
        row = [l for l in s.split("\n") if l.startswith("| Interactive worker")][0]
        self.assertIn("workers/<its title>.md", row)
        self.assertIn("never `_COO_STATE.md`", row)
        self.assertIn("no loop", row)
        self.assertNotIn("/project-coo", row)

    def test_directory_edition_stays_ask_first_and_consistent(self):
        d = self.read("directory", "skills", "chief-of-staff", "SKILL.md")
        self.assertIn("Before any clear, show the user which sessions", d)
        self.assertIn("the user's yes to clearing this session", d)
        self.assertNotIn("plugin asks the owner nothing", d)
        self.assertNotIn("cos permissions", d)
        self.assertIn("clear", self.read("directory", "docs", "AUTONOMY.md"))
        for doc in ("OPERATING", "HOW-IT-WORKS", "FAQ", "REFERENCE"):
            t = self.read("directory", "docs", doc + ".md")
            self.assertNotIn("plugin does not ask you", t, doc)
            self.assertNotIn("plugin's own flow never asks", t, doc)

    def test_permission_rule_is_listed_narrowly_and_only_shown(self):
        import cos
        rules = dict(cos.permission_rules())
        self.assertIn("an idle one this session started", rules["mcp__ccd_session_mgmt__clear_session"])

    def test_model_table_names_the_current_models(self):
        ref = self.read("docs", "REFERENCE.md")
        table = self.read("skills", "chief-of-staff", "SKILL.md") + self.read("docs", "MODELS-AND-COSTS.md")
        for m in ("claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"):
            self.assertIn(m, ref)
            self.assertIn(m, table)


if __name__ == "__main__":
    unittest.main()
