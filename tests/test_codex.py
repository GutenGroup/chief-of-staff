"""Tests for bin/cos_codex.py against a fake codex binary in a scratch HOME. Run: python3 -m unittest discover -s tests"""
import json
import datetime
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
        elif meth == "project/read":
            r = {"project": next(x for x in rows if x["id"] == p["projectId"])}
        elif meth == "thread/list":
            if p.get("includeAttachedThreads"):
                print(json.dumps({"id": m["id"], "error": {"message": "includeAttachedThreads requires a non-empty searchTerm"}}), flush=True)
                continue
            listed = [{"id": "occupied", "projectId": None}] if mode == "occupied" else []
            if mode == "attached":
                acme = next(x for x in rows if x["name"] == "Acme COO")
                if "projectId" in p:
                    listed = []  # ordinary project lists hide the attached member
                elif p.get("attachedToThreadId") == "parent" and p.get("archived"):
                    listed = [{"id": "attached-child", "projectId": acme["id"]}]
                elif "attachedToThreadId" not in p and not p.get("archived"):
                    listed = [{"id": "parent", "projectId": None}]
                else:
                    listed = []
            r = {"data": listed, "nextCursor": None}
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

    def test_workspace_map_groups_related_roles_without_combining_identity(self):
        mapping = self.p("workspaces.json")
        with open(mapping, "w") as f:
            json.dump({"Acme": "Acme business", "Beta": "Acme business"}, f)
        with open(self.p(".claude", "cos-config.yaml"), "a") as f:
            f.write("codex_workspace_map: %s\n" % mapping)
        self.run_cos("codex-sync")
        projects = self.projects()
        self.assertEqual(len(projects), 4)
        grouped = next(p for p in projects if p["name"] == "Acme business")
        with open(os.path.join(grouped["roots"][0]["path"], "AGENTS.md")) as f:
            text = f.read()
        self.assertIn("Context/Acme/GOALS.md", text)
        self.assertIn("Context/Beta/GOALS.md", text)
        self.assertIn("separate standing chat", text)
        self.assertNotIn("You are the Acme COO", text)
        self.assertNotIn("You are the Beta COO", text)
        self.assertIn("Apply this section only", text)
        self.run_cos("codex-sync", "--check")

    def test_role_roster_fingerprint_changes_with_canonical_goals(self):
        rows = json.loads(self.run_cos("codex-roster"))["roles"]
        acme = next(r for r in rows if r["role"] == "Acme")
        self.assertEqual(acme["title"], "Acme COO")
        self.assertIn(self.p("data", "fleet", "coo-reports", "Acme.md"), acme["sourceFiles"])
        self.assertIn(self.p("data", "Context", "Acme", "GOALS.md"), acme["sourceFiles"])
        with open(self.p("data", "Context", "Acme", "GOALS.md"), "a") as f:
            f.write("\nA new canonical goal\n")
        changed = next(r for r in json.loads(self.run_cos("codex-roster"))["roles"] if r["role"] == "Acme")
        self.assertNotEqual(acme["sourceFingerprint"], changed["sourceFingerprint"])
        self.assertFalse(os.path.exists(self.p("projects.json")))

    def test_new_dated_decision_changes_role_fingerprint(self):
        def fingerprint():
            return next(r for r in json.loads(self.run_cos("codex-roster"))["roles"] if r["role"] == "Acme")["sourceFingerprint"]
        before = fingerprint()
        directory = self.p("data", "Context", "Acme", "decisions")
        os.makedirs(directory)
        with open(os.path.join(directory, "2030-01-01.md"), "w") as f:
            f.write("New owner decision\n")
        self.assertNotEqual(before, fingerprint())

    def test_native_mode_never_recreates_registry_duplicates(self):
        with open(self.p(".claude", "cos-config.yaml"), "a") as f:
            f.write("codex_organization_mode: native\n")
        self.assertIn("registry sync disabled", self.run_cos("codex-sync"))
        self.assertFalse(os.path.exists(self.p("projects.json")))
        self.assertFalse(os.path.exists(self.p("mirrors")))

    def test_cleanup_requires_empty_owned_registry_and_preserves_native_projects_and_files(self):
        self.run_cos("codex-sync")
        hand = {"id": "native", "name": "Keep", "roots": [], "metadata": {}}
        json.dump(self.projects() + [hand], open(self.p("projects.json"), "w"))
        snapshot = self.p("native.json")
        json.dump({"capturedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(), "complete": True, "projects": [hand]}, open(snapshot, "w"))
        with open(self.p(".claude", "cos-config.yaml"), "a") as f:
            f.write("codex_organization_mode: native\n")
        self.mode("occupied")
        self.run_cos("codex-clean-registry", "--apply", "--native-snapshot", snapshot, rc=1)
        self.assertEqual(len(self.projects()), 6)
        self.mode("")
        self.run_cos("codex-clean-registry", "--apply", "--native-snapshot", snapshot)
        self.assertEqual(self.projects(), [hand])
        self.assertTrue(os.path.exists(self.p("mirrors", "Acme", "AGENTS.md")))
        self.run_cos("codex-sync")
        self.assertEqual(self.projects(), [hand])

    def test_cleanup_protects_native_roots_when_id_namespaces_differ(self):
        self.run_cos("codex-sync")
        acme = next(p for p in self.projects() if p["name"] == "Acme COO")
        snapshot = self.p("native.json")
        with open(snapshot, "w") as f:
            json.dump({"capturedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(), "complete": True,
                       "projects": [{"projectId": "legacy-native-id", "path": acme["roots"][0]["path"]}]}, f)
        with open(self.p(".claude", "cos-config.yaml"), "a") as f:
            f.write("codex_organization_mode: native\n")
        self.run_cos("codex-clean-registry", "--apply", "--native-snapshot", snapshot)
        self.assertEqual(self.projects(), [acme])
        self.assertTrue(os.path.exists(self.p("mirrors", "Acme", "AGENTS.md")))

    def test_cleanup_preserves_project_with_hidden_archived_attached_member(self):
        self.run_cos("codex-sync")
        acme = next(p for p in self.projects() if p["name"] == "Acme COO")
        snapshot = self.p("native.json")
        with open(snapshot, "w") as f:
            json.dump({"capturedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(), "complete": True,
                       "projects": []}, f)
        with open(self.p(".claude", "cos-config.yaml"), "a") as f:
            f.write("codex_organization_mode: native\n")
        self.mode("attached")
        self.run_cos("codex-clean-registry", "--apply", "--native-snapshot", snapshot, rc=1)
        self.assertEqual(self.projects(), [acme])
        self.assertTrue(os.path.exists(self.p("mirrors", "Acme", "AGENTS.md")))

    def test_sync_help_has_no_side_effects(self):
        text = self.run_cos("codex-sync", "--help")
        self.assertIn("usage:", text)
        self.assertFalse(os.path.exists(self.p("projects.json")))
        self.assertFalse(os.path.exists(self.p("mirrors")))

    def test_only_codex_report_files_are_left_out_of_the_tick(self):
        reports = self.p("data", "fleet", "coo-reports")
        env = dict(os.environ, HOME=self.home)
        for k in ("COS_CONFIG", "COS_DATA_ROOT", "COS_OVERLAY"):
            env.pop(k, None)
        code = "import sys; sys.path.insert(0, %r); import cos; print(cos.tick_inputs())" % os.path.dirname(COS)

        def changes(name):
            """True when a new line in this report file changes what the tick guard compares."""
            seen = []
            for _ in range(2):
                r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
                self.assertEqual(r.returncode, 0, r.stderr)
                seen.append(r.stdout)
                with open(os.path.join(reports, name), "a") as f:
                    f.write("- line\n")
            return seen[0] != seen[1]

        for name in ("Codex.md", "Acme.Codex.md", "Codex_Sync.md", "CodexNotes.md"):
            open(os.path.join(reports, name), "a").close()
        for quiet in ("Codex.md", "Acme.Codex.md", "Production_VP.Codex.md"):
            self.assertFalse(changes(quiet), quiet)
        for seen in ("Codex_Sync.md", "CodexNotes.md", "Acme.md"):
            self.assertTrue(changes(seen), seen)
        with open(self.p(".claude", "cos-config.yaml"), "a") as f:
            f.write("codex_report_file: %s\n" % os.path.join(reports, "Mirror.md"))
        self.assertFalse(changes("Mirror.md"))
        self.assertTrue(changes("Codex.md"))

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

    def test_each_mirror_names_a_readable_role_skill_file(self):
        def skill_paths(folder):
            text = open(self.p("mirrors", folder, "AGENTS.md")).read()
            return [l.strip()[3:-1] for l in text.splitlines() if l.strip().startswith("- `") and l.endswith("SKILL.md`")]

        self.run_cos("codex-sync")
        for folder, skill in (("Acme", "project-coo"), ("Production_VP", "production-vp"),
                              ("Chief_of_Staff", "chief-of-staff"), ("Communication_VP", "communication-vp")):
            paths = skill_paths(folder)
            self.assertEqual(len(paths), 1, folder)      # no plugin installed: the copy shipped with this release
            self.assertTrue(paths[0].endswith(os.path.join("chatgpt", "skills", skill, "SKILL.md")), paths)
            self.assertTrue(os.path.isfile(paths[0]))
        self.assertIn("read this whole file", open(self.p("mirrors", "Acme", "AGENTS.md")).read())

        def install(version):
            d = self.p(".codex", "plugins", "cache", "market", "chief-of-staff", version, "skills", "project-coo")
            os.makedirs(d)
            open(os.path.join(d, "SKILL.md"), "w").write("x")
            return os.path.join(d, "SKILL.md")

        install("0.9.0")                                  # older than this release: not used
        self.run_cos("codex-sync")
        self.assertIn(os.path.join("chatgpt", "skills"), skill_paths("Acme")[0])
        newer = install("99.0.0")
        self.run_cos("codex-sync")
        self.assertEqual(skill_paths("Acme"), [newer])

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
        for want in ("chief-of-staff:project-coo", "Context/Acme/GOALS.md", "COO_LESSONS.md", "coo-reports/Acme.Codex.md",
                     "One identity", "configured atomic work-board", "native authorized chats", "_COO_STATE.Codex.md", "coo-reports/Acme.Codex.md"):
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

    def test_catalog_and_runtime_share_explicit_binary_and_machine_provenance(self):
        config=self.p('.claude','cos-config.yaml')
        with open(config,'a') as handle:handle.write('codex_binary: /configured/current-codex\n')
        code='import cos_codex,json; e=cos_codex.child_env();print(json.dumps([cos_codex.codex_bin(),e.get("COS_CAPTURE_ORIGIN"),e.get("GUTENOS_CAPTURE_ORIGIN")]))'
        env=dict(os.environ,HOME=self.home,COS_CONFIG=config,PYTHONPATH=os.path.join(HERE,'bin'))
        result=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,env=env)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout),['/configured/current-codex','machine','machine'])

    def test_schedule_prints_a_valid_job(self):
        data = plistlib.loads(self.run_cos("codex-schedule", "--minutes", "1,31", "--python", "/x/python3").encode())
        self.assertEqual(data["ProgramArguments"][0], "/x/python3")
        self.assertEqual(data["ProgramArguments"][-1], "codex-report")
        self.assertEqual(data["StartCalendarInterval"], [{"Minute": 1}, {"Minute": 31}])


if __name__ == "__main__":
    unittest.main()
