"""Tests for bin/cos_codex.py against a fake codex binary in a scratch HOME. Run: python3 -m unittest discover -s tests"""
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COS = os.path.join(HERE, "bin", "cos.py")

FAKE = r'''#!%(python)s
import json, os, sys
home = os.environ["HOME"]
store = os.path.join(home, "projects.json")
mode = open(os.path.join(home, "mode")).read() if os.path.exists(os.path.join(home, "mode")) else ""
args = sys.argv[1:]
if args[:2] == ["features", "list"]:
    for f in "shell_tool unified_exec apps plugins hooks multi_agent code_mode_host memories".split():
        if not (mode == "nofeature" and f == "hooks"):
            print(f, "stable true")
elif args[0] == "app-server":
    for line in sys.stdin:
        m = json.loads(line)
        if "id" not in m:
            continue
        rows = json.load(open(store)) if os.path.exists(store) else []
        p, meth, r = m.get("params") or {}, m["method"], {}
        if meth == "account/rateLimits/read":
            r = {"rateLimits": {"primary": {"usedPercent": 95 if mode == "limit" else 10}, "secondary": None}}
        elif meth == "project/list":
            r = {"data": rows, "nextCursor": None}
        elif meth == "project/create":
            r = {"id": p["idempotencyKey"]}
            rows.append({"id": p["idempotencyKey"], "name": p["name"], "roots": p["roots"], "metadata": p["metadata"]})
        elif meth == "project/delete":
            rows = [x for x in rows if x["id"] != p["projectId"]]
        elif meth == "project/update":
            for x in rows:
                if x["id"] == p["projectId"]:
                    x.update(name=p["name"], roots=p["roots"])
        json.dump(rows, open(store, "w"))
        print(json.dumps({"id": m["id"], "result": r}), flush=True)
else:
    json.dump({"args": args, "stdin": sys.stdin.read(), "env": sorted(os.environ)}, open(os.path.join(home, "exec.json"), "w"))
    if mode == "fail":
        print(json.dumps({"type": "error", "message": "boom"})); sys.exit(1)
    if mode == "tool":
        print(json.dumps({"type": "item.completed", "item": {"type": "command_execution"}}))
    done = "line one\nline two | needs-owner[money]: pay now, needs-Alex: sign [legal]"
    json.dump({"status": "amber", "done": done, "next": "watch"}, open(args[args.index("-o") + 1], "w"))
'''


class CodexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self.tmp.name)
        fake = self.p("codex")
        with open(fake, "w") as f:
            f.write(FAKE % {"python": sys.executable})
        os.chmod(fake, 0o755)
        os.makedirs(self.p(".claude"))
        self.write_config(["Acme", "Beta"])
        self.run_cos("init")
        with open(self.p("data", "fleet", "coo-reports", "Acme.md"), "w") as f:
            f.write("- 2030-01-01T00:00Z | status: green | done: shipped the widget | next: - | needs-owner: none\n")

    def tearDown(self):
        self.tmp.cleanup()

    def p(self, *parts):
        return os.path.join(self.home, *parts)

    def write_config(self, projects):
        with open(self.p(".claude", "cos-config.yaml"), "w") as f:
            f.write('owner_name: "Alex"\ndata_root: %s/data\nfleet_mode: single\nmachine_id: box1\ncodex_bin: %s/codex\n'
                    'codex_projects_dir: %s/mirrors\nprojects: [%s]\n' % (self.home, self.home, self.home, ", ".join(projects)))

    def mode(self, value):
        with open(self.p("mode"), "w") as f:
            f.write(value)

    def run_cos(self, *args, rc=0):
        env = dict(os.environ, HOME=self.home, SECRET_TOKEN="x")
        for k in ("COS_CONFIG", "COS_DATA_ROOT", "COS_OVERLAY", "CODEX_HOME"):
            env.pop(k, None)
        r = subprocess.run([sys.executable, COS] + list(args), capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, rc, r.stdout + r.stderr)
        return r.stdout

    def lines(self):
        with open(self.p("data", "fleet", "coo-reports", "Codex.md")) as f:
            return f.read().splitlines()

    def projects(self):
        with open(self.p("projects.json")) as f:
            return json.load(f)

    def test_report_writes_one_clean_line_newest_first_with_tools_off(self):
        self.run_cos("codex-report")
        self.run_cos("codex-report")
        got = self.lines()
        self.assertEqual(len(got), 2)
        self.assertGreaterEqual(got[0].split(" | ")[0], got[1].split(" | ")[0])
        parts = got[0].split(" | ")
        self.assertEqual(len(parts), 5, got[0])
        self.assertEqual(parts[1], "status: amber")
        self.assertEqual(parts[4], "needs-owner: none")
        self.assertEqual(got[0].lower().count("needs-owner"), 1)
        self.assertNotIn("needs-Alex", got[0])
        self.assertNotIn("[money]", got[0])
        self.assertNotIn("[legal]", got[0])
        seen = json.load(open(self.p("exec.json")))
        args = " ".join(seen["args"])
        for want in ("--ignore-user-config", "--ignore-rules", "--ephemeral", "--sandbox read-only",
                     'approval_policy="never"', 'web_search="disabled"', "--disable shell_tool", "--disable plugins",
                     "--disable apps", "--disable hooks", "--disable multi_agent", "--disable code_mode_host"):
            self.assertIn(want, args)
        self.assertNotIn("dangerously", args)
        self.assertIn("shipped the widget", seen["stdin"])
        self.assertNotIn("SECRET_TOKEN", seen["env"])

    def test_every_failure_is_one_red_line(self):
        for n, (mode, why) in enumerate((("fail", "boom"), ("tool", "used tools"), ("limit", "usage is at 95%"),
                                         ("nofeature", "refusing to run")), 1):
            self.mode(mode)
            self.run_cos("codex-report", rc=1)
            self.assertEqual(len(self.lines()), n)
            self.assertIn("status: red", self.lines()[0])
            self.assertIn(why, self.lines()[0])
            self.assertTrue(self.lines()[0].endswith("needs-owner: none"))

    def test_heading_stays_on_top(self):
        with open(self.p("data", "fleet", "coo-reports", "Codex.md"), "w") as f:
            f.write("# Codex\n\n- old\n")
        self.run_cos("codex-report")
        self.assertEqual(self.lines()[0], "# Codex")
        self.assertEqual(self.lines()[-1], "- old")

    def test_codex_lines_do_not_wake_the_claude_pass(self):
        os.makedirs(self.p(".claude", "needs-input"), exist_ok=True)
        self.run_cos("tick-check")
        self.run_cos("tick-complete")
        self.run_cos("codex-report")
        self.assertIn("SKIP", self.run_cos("tick-peek"))

    def test_codex_commands_print_help_and_refuse_unknown_arguments_without_changes(self):
        def snapshot():
            out = {}
            for d, _dirs, files in os.walk(self.home):
                out[d] = None
                for f in files:
                    with open(os.path.join(d, f), "rb") as fh:
                        out[os.path.join(d, f)] = fh.read()
            return out

        before = snapshot()
        for cmd in ("codex-sync", "codex-report", "codex-schedule"):
            for flag in ("--help", "-h"):
                self.assertIn("usage: cos.py " + cmd, self.run_cos(cmd, flag))
            for bad in (["--hepl"], ["extra"], ["--dry-run", "--force"]):
                self.assertIn("nothing changed", self.run_cos(cmd, *bad, rc=2))
        # help wins over an action flag; a bad value or both actions never act (HOME is the temp folder)
        self.run_cos("codex-schedule", "--install", "--help")
        for bad in (["--minutes"], ["--python", "--install"], ["--install", "--remove"], ["--remove", "--nope"]):
            self.run_cos("codex-schedule", *bad, rc=2)
        self.assertEqual(snapshot(), before)

    def test_sync_mirrors_roles_and_removes_only_its_own(self):
        hand = {"id": "h1", "name": "Acme COO", "roots": [{"path": self.p("mine")}], "metadata": {}}
        json.dump([hand], open(self.p("projects.json"), "w"))
        self.run_cos("codex-sync", "--check", rc=1)
        self.assertEqual(self.projects(), [hand])
        self.assertIn("5 role(s), 5 Codex project(s)", self.run_cos("codex-sync"))
        self.assertEqual(len(self.projects()), 6)
        self.run_cos("codex-sync", "--check")
        self.assertNotIn("  ", self.run_cos("codex-sync"))     # second run changes nothing
        text = open(self.p("mirrors", "Acme", "AGENTS.md")).read()
        for want in ("chief-of-staff:project-coo", "Context/Acme/GOALS.md", "COO_LESSONS.md", "coo-reports/Acme.md",
                     "Never create an automation", "sends or merges"):
            self.assertIn(want, text)
        self.assertIn("chief-of-staff:production-vp", open(self.p("mirrors", "Production_VP", "AGENTS.md")).read())
        with open(self.p("mirrors", "Beta", "notes.txt"), "w") as f:
            f.write("mine")
        self.write_config(["Acme"])
        self.run_cos("codex-sync", "--check", rc=1)
        self.run_cos("codex-sync")
        self.assertEqual(len(self.projects()), 5)
        self.assertIn(hand, self.projects())
        self.assertFalse(os.path.exists(self.p("mirrors", "Beta", "AGENTS.md")))
        self.assertTrue(os.path.exists(self.p("mirrors", "Beta", "notes.txt")))
        self.write_config(["Acme", "Gamma"])
        self.run_cos("codex-sync")
        self.write_config(["Acme"])
        self.run_cos("codex-sync")
        self.assertFalse(os.path.exists(self.p("mirrors", "Gamma")))

    def test_sync_backs_up_a_hand_made_agents_file(self):
        os.makedirs(self.p("mirrors", "Acme"))
        with open(self.p("mirrors", "Acme", "AGENTS.md"), "w") as f:
            f.write("my own rules\n")
        self.run_cos("codex-sync")
        kept = [f for f in os.listdir(self.p("mirrors", "Acme")) if f.startswith("AGENTS.md.bak-")]
        self.assertEqual(open(self.p("mirrors", "Acme", kept[0])).read(), "my own rules\n")

    def test_sync_without_config_changes_nothing(self):
        env = dict(os.environ, HOME=self.home, COS_CONFIG=self.p("missing.yaml"))
        r = subprocess.run([sys.executable, COS, "codex-sync"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2, r.stdout)

    def test_schedule_prints_a_valid_job(self):
        data = plistlib.loads(self.run_cos("codex-schedule", "--minutes", "1,31", "--python", "/x/python3").encode())
        self.assertEqual(data["ProgramArguments"][0], "/x/python3")
        self.assertEqual(data["ProgramArguments"][-1], "codex-report")
        self.assertEqual(data["StartCalendarInterval"], [{"Minute": 1}, {"Minute": 31}])


if __name__ == "__main__":
    unittest.main()
