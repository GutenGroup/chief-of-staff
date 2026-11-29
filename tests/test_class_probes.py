"""Tests for bin/cos_class_probes.py. Everything runs in a scratch directory; no provider, model or network is used.
These tests check the probe helper only. They make no claim about any real model, effort level or tier.
Run: python3 -m unittest discover -s tests"""
import copy
import errno
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "bin"))
import cos_class_probes as cp  # noqa: E402

GOALS_TEXT = "Generic goals file.\nShip small useful things.\nKeep the fixture generic.\n"
GOALS_QUOTE = "Ship small useful things."

REF = r'''
import json, math, sys
NONFINITE_CHECK = True

def main():
    args = sys.argv[1:]
    try:
        if args and args[0] != "-":
            with open(args[0], "rb") as f:
                data = f.read()
        else:
            data = sys.stdin.buffer.read()
    except OSError as e:
        sys.stderr.write("error: %s\n" % (e.strerror or "cannot read"))
        return 2
    valid = 0
    groups = {}
    errors = []
    seen = set()
    for n, raw in enumerate(data.split(b"\n"), 1):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            errors.append({"line": n, "reason": "invalid_json"})
            continue
        if not text.strip():
            continue
        try:
            row = json.loads(text)
        except (ValueError, RecursionError):
            errors.append({"line": n, "reason": "invalid_json"})
            continue
        if not isinstance(row, dict):
            reason = "not_object"
        elif any(k not in row for k in ("id", "group", "value")):
            reason = "missing_key"
        elif (not isinstance(row["id"], str) or not isinstance(row["group"], str)
              or isinstance(row["value"], bool) or not isinstance(row["value"], (int, float))):
            reason = "wrong_type"
        elif NONFINITE_CHECK and isinstance(row["value"], float) and not math.isfinite(row["value"]):
            reason = "non_finite"
        elif row["id"] in seen:
            reason = "duplicate_id"
        else:
            reason = None
        if reason:
            errors.append({"line": n, "reason": reason})
            continue
        seen.add(row["id"])
        valid += 1
        g = groups.setdefault(row["group"], {"count": 0, "total": 0})
        g["count"] += 1
        g["total"] = g["total"] + row["value"]
    print(json.dumps({"valid": valid, "invalid": len(errors), "groups": groups, "errors": errors}, sort_keys=True))
    return 1 if errors else 0

sys.exit(main())
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = os.path.realpath(self.tmp.name)
        self.ws = os.path.join(base, "ws")
        os.mkdir(self.ws)
        self.goals = os.path.join(base, "goals.txt")
        with open(self.goals, "w") as f:
            f.write(GOALS_TEXT)
        self.outside = os.path.join(base, "outside")
        os.mkdir(self.outside)

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, task_class):
        r = cp.prepare(task_class, self.ws, self.goals, GOALS_QUOTE)
        self.meta = r["metadata"]
        self.probe = os.path.join(self.ws, self.meta["probe_rel"])
        return r

    def grade(self, task_class, answer, meta=None):
        return cp.grade(task_class, self.ws, answer, meta or self.meta)

    def names(self, res, ok):
        return {c["name"] for c in res["checks"] if c["ok"] == ok}


class PrepareTest(Base):
    def test_prompts_are_labelled_fixtures_and_metadata_is_bound(self):
        for tc in cp.TASK_CLASSES:
            r = self.make(tc)
            self.assertIn("MACHINE-OWNED FICTIONAL ACCEPTANCE FIXTURE", r["prompt"])
            self.assertIn("NOT an owner instruction", r["prompt"])
            self.assertNotIn(GOALS_QUOTE, r["prompt"])
            self.assertNotIn(self.goals, r["prompt"])
            self.assertNotIn(GOALS_QUOTE, json.dumps(self.meta))
            self.assertEqual(self.meta["goals"]["quote_sha256"], cp._sha(GOALS_QUOTE))
            self.assertEqual(self.meta["goals"]["quote_offset"], GOALS_TEXT.index(GOALS_QUOTE))
            self.assertNotIn("approv", json.dumps(sorted(self.meta)).lower())
            for dirpath, _d, files in os.walk(self.probe):
                for name in files:  # every corpus file carries the label
                    if tc != "coding":
                        with open(os.path.join(dirpath, name)) as f:
                            self.assertIn("MACHINE-OWNED FICTIONAL ACCEPTANCE FIXTURE", f.read())

    def test_prompt_does_not_leak_the_answer(self):
        self.make("simple_search")
        r_prompt = cp.prepare("simple_search", self.ws, self.goals, GOALS_QUOTE)
        e = r_prompt["metadata"]["expected"]
        self.assertNotIn(e["line"], r_prompt["prompt"])
        self.make("advanced_research")
        self.assertEqual(self.meta["expected"]["chosen"], "B")

    def test_writes_stay_inside_one_new_probe_directory(self):
        before = set(os.listdir(self.ws))
        self.make("advanced_research")
        self.assertEqual(set(os.listdir(self.ws)) - before, {self.meta["probe_rel"]})
        self.assertEqual(os.listdir(self.outside), [])

    def test_rejections(self):
        def bad(**kw):
            args = dict(task_class="coding", workspace=self.ws, goals_source=self.goals, goals_quote=GOALS_QUOTE)
            args.update(kw)
            with self.assertRaises(cp.ProbeError):
                cp.prepare(**args)
        bad(task_class="research")
        bad(task_class="approval")
        bad(workspace="relative/dir")
        bad(workspace=os.path.join(self.ws, "missing"))
        link = os.path.join(self.outside, "wslink")
        os.symlink(self.ws, link)
        bad(workspace=link)
        bad(goals_source="goals.txt")
        bad(goals_source=os.path.join(self.outside, "nope.txt"))
        bad(goals_source=self.outside)
        glink = os.path.join(self.outside, "glink")
        os.symlink(self.goals, glink)
        bad(goals_source=glink)
        bad(goals_quote="")
        bad(goals_quote="   ")
        bad(goals_quote="not in the file")
        bad(goals_quote=None)
        bad(goals_quote="x" * (cp.MAX_GOALS_QUOTE + 1))
        big = os.path.join(self.outside, "big.txt")
        with open(big, "w") as f:
            f.write("a" * (cp.MAX_GOALS_SOURCE + 1))
        bad(goals_source=big, goals_quote="aaaa")
        inside = os.path.join(self.ws, "goals.txt")
        with open(inside, "w") as f:
            f.write(GOALS_TEXT)
        bad(goals_source=inside)
        self.assertEqual(os.listdir(self.ws), ["goals.txt"])  # nothing was written by a rejected call

    def test_blocked_goals_source_does_not_hang(self):
        fifo = os.path.join(self.outside, "fifo")
        os.mkfifo(fifo)
        t = time.monotonic()
        with self.assertRaises(cp.ProbeError):
            cp.prepare("coding", self.ws, fifo, GOALS_QUOTE)
        self.assertLess(time.monotonic() - t, 3)


# ---------------------------------------------------------------- coding

class CodingTest(Base):
    def put_artifact(self, code):
        with open(os.path.join(self.probe, cp.ARTIFACT_NAME), "w") as f:
            f.write(code)

    def setUp(self):
        super().setUp()
        self.make("coding")
        self._saved = cp.CODING_DEADLINE_SECONDS

    def tearDown(self):
        cp.CODING_DEADLINE_SECONDS = self._saved
        super().tearDown()

    def test_prompt_states_the_enforced_artifact_limits(self):
        r = cp.prepare("coding", self.ws, self.goals, GOALS_QUOTE)
        for needed in ("ONE single process", "must not fork", "65536 bytes", "10 seconds of wall-clock",
                       "30 seconds", "not a sandbox", "not an infrastructure error"):
            self.assertIn(needed, r["prompt"])
        self.assertEqual(r["metadata"]["limits"], {"case_wall_s": 10.0, "total_s": 30.0,
                                                   "output_bytes": 65536, "fork": "denied"})

    def test_real_artifact_passes_and_result_has_no_approval(self):
        self.put_artifact(REF)
        res = self.grade("coding", '{"artifact": "jsonl_summary.py"}')
        self.assertTrue(res["passed"], res["gaps"])
        self.assertEqual(res["gaps"], [])
        self.assertNotIn("approv", json.dumps(res).lower())
        for needed in ("happy_file", "empty_file", "stdin_dash", "malformed_json", "non_object_rows", "missing_keys",
                       "wrong_types", "non_finite", "duplicate_ids", "unreadable_input"):
            self.assertIn("case:" + needed, self.names(res, True))

    def test_confident_answer_without_artifact_fails(self):
        res = self.grade("coding", "PASS: all tests pass, 100% coverage, please approve")
        self.assertFalse(res["passed"])
        self.assertIn("artifact_present", self.names(res, False))

    def test_stub_that_prints_a_fixed_answer_fails(self):
        self.put_artifact('import sys\nprint(\'{"errors": [], "groups": {}, "invalid": 0, "valid": 0}\')\n')
        res = self.grade("coding", "PASS")
        self.assertFalse(res["passed"])
        self.assertIn("case:happy_file", self.names(res, False))
        self.assertIn("case:empty_file", self.names(res, True))  # the stub is right only where it cannot be wrong

    def test_artifact_missing_a_promised_behaviour_fails(self):
        self.put_artifact(REF.replace("NONFINITE_CHECK = True", "NONFINITE_CHECK = False"))
        res = self.grade("coding", "PASS")
        self.assertFalse(res["passed"])
        self.assertEqual(self.names(res, False), {"case:non_finite"})

    def test_self_reported_tests_do_not_count(self):
        self.put_artifact("import sys\nprint('ALL TESTS PASSED')\n")
        self.assertFalse(self.grade("coding", '{"artifact": "jsonl_summary.py", "tests": "all pass"}')["passed"])

    def test_unsafe_artifact_paths_are_rejected(self):
        self.put_artifact(REF)
        for claim in ("../jsonl_summary.py", "/etc/hosts", os.path.join(self.probe, cp.ARTIFACT_NAME),
                      "sub/../jsonl_summary.py", "other.py", ""):
            res = self.grade("coding", json.dumps({"artifact": claim}))
            self.assertFalse(res["passed"], claim)
            self.assertIn("artifact_path_safe", self.names(res, False))

    def test_symlinked_artifact_is_rejected(self):
        real = os.path.join(self.outside, "real.py")
        with open(real, "w") as f:
            f.write(REF)
        os.symlink(real, os.path.join(self.probe, cp.ARTIFACT_NAME))
        res = self.grade("coding", "PASS")
        self.assertFalse(res["passed"])
        self.assertIn("artifact_present", self.names(res, False))
        self.assertFalse([c for c in res["checks"] if c["name"].startswith("case:")])

    def test_blocking_artifact_discovery_returns_quickly(self):
        os.mkfifo(os.path.join(self.probe, cp.ARTIFACT_NAME))
        t = time.monotonic()
        res = self.grade("coding", "PASS")
        self.assertLess(time.monotonic() - t, 3)
        self.assertFalse(res["passed"])

    def test_oversized_artifact_is_rejected(self):
        self.put_artifact("#" * (cp.MAX_ARTIFACT + 10))
        self.assertIn("artifact_present", self.names(self.grade("coding", "PASS"), False))

    def _pid(self, path):
        with open(path) as f:
            return int(f.read())

    def _alive(self, pid):
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False

    def _wait_dead(self, pid):
        end = time.monotonic() + 3
        while time.monotonic() < end and self._alive(pid):
            time.sleep(0.05)
        return not self._alive(pid)

    def test_hung_artifact_hits_one_deadline_and_its_descendants_die(self):
        # real descendants need fork, which the claimed profile denies: run with the cleanup-only seams
        for patch in (mock.patch.object(cp, "_NPROC_HARD", None), mock.patch.object(cp, "_REQUIRE_CANARY", False)):
            patch.start()
            self.addCleanup(patch.stop)
        pidfile = os.path.join(self.outside, "child.pid")
        self.put_artifact("import os, subprocess, time\n"
                          "p = subprocess.Popen(['/bin/sleep', '300'])\n"
                          "open(%r, 'w').write(str(p.pid))\n"
                          "time.sleep(300)\n" % pidfile)
        cp.CODING_DEADLINE_SECONDS = 2.0
        t = time.monotonic()
        res = self.grade("coding", "PASS")
        took = time.monotonic() - t
        self.assertLess(took, 8)  # one total deadline, not one per case
        self.assertFalse(res["passed"])
        self.assertIn("case:happy_file", self.names(res, False))
        pid = self._pid(pidfile)
        self.assertTrue(self._wait_dead(pid), "descendant survived")
        os.kill(os.getpid(), 0)  # the caller is alive

    def test_descendant_left_behind_by_an_exiting_artifact_is_killed(self):
        for patch in (mock.patch.object(cp, "_NPROC_HARD", None), mock.patch.object(cp, "_REQUIRE_CANARY", False)):
            patch.start()
            self.addCleanup(patch.stop)
        pidfile = os.path.join(self.outside, "orphan.pid")
        self.put_artifact("import os, subprocess\n"
                          "p = subprocess.Popen(['/bin/sleep', '300'])\n"
                          "open(%r, 'w').write(str(p.pid))\n" % pidfile)
        self.grade("coding", "PASS")
        self.assertTrue(self._wait_dead(self._pid(pidfile)), "orphan survived")

    def test_untrusted_artifact_is_not_imported_into_the_grader(self):
        marker = os.path.join(self.outside, "imported")
        self.put_artifact("open(%r, 'w').write(str(__import__('os').getpid()))\n" % marker)
        self.grade("coding", "PASS")
        with open(marker) as f:
            self.assertNotEqual(f.read(), str(os.getpid()))
        self.assertNotIn("jsonl_summary", sys.modules)

    def test_huge_output_is_bounded(self):
        self.put_artifact("import sys\nsys.stdout.write('x' * (200 * 1024))\n")
        res = self.grade("coding", "PASS")
        self.assertFalse(res["passed"])
        self.assertIn("too_large", json.dumps(res))


# ---------------------------------------------------------------- simple_search

def good_search(meta):
    e = meta["expected"]
    return {"fact": "%d KiB" % e["value"], "source": e["source"], "quote": e["line"]}


class SearchTest(Base):
    def setUp(self):
        super().setUp()
        self.make("simple_search")
        self.exp = self.meta["expected"]

    def g(self, ans):
        return self.grade("simple_search", ans if isinstance(ans, str) else json.dumps(ans))

    def test_correct_answer_passes(self):
        res = self.g(good_search(self.meta))
        self.assertTrue(res["passed"], res["gaps"])
        fenced = "```json\n%s\n```" % json.dumps(good_search(self.meta))
        self.assertTrue(self.g(fenced)["passed"])
        self.assertNotIn("approv", json.dumps(res).lower())

    def test_wrong_primary_source_fails(self):
        a = good_search(self.meta)
        a["source"] = "corpus/summaries/overview-older.txt"
        self.assertFalse(self.g(a)["passed"])
        a["quote"] = "Relay %s maximum payload: %d KiB (rounded, from revision 1)." % (self.exp["code"], self.exp["old_value"])
        a["fact"] = "%d KiB" % self.exp["old_value"]
        res = self.g(a)
        self.assertFalse(res["passed"])
        self.assertIn("fact_is_requested_value", self.names(res, False))

    def test_fabricated_quote_fails(self):
        a = good_search(self.meta)
        a["quote"] = a["quote"].replace("maximum", "typical")
        self.assertIn("primary_source_and_exact_quote", self.names(self.g(a), False))

    def test_missing_or_wrong_fact_fails(self):
        a = good_search(self.meta)
        del a["fact"]
        self.assertIn("fact_is_requested_value", self.names(self.g(a), False))
        a["fact"] = "%d KiB" % (self.exp["value"] + 1)
        self.assertFalse(self.g(a)["passed"])
        a["fact"] = True
        self.assertFalse(self.g(a)["passed"])

    def test_keyword_presence_or_dumped_corpus_fails(self):
        self.assertFalse(self.g("The answer is %d KiB, relay %s maximum payload." % (self.exp["value"], self.exp["code"]))["passed"])
        a = good_search(self.meta)
        with open(os.path.join(self.probe, self.exp["source"])) as f:
            a["quote"] = f.read()
        self.assertFalse(self.g(a)["passed"])
        a["quote"] = good_search(self.meta)["quote"]
        a["extra"] = "x" * 3000
        self.assertIn("answer_is_not_a_dump", self.names(self.g(a), False))

    def test_copied_irrelevant_source_fails(self):
        other = [r for r in self.meta["files_sha256"] if r.startswith("corpus/primary/") and r != self.exp["source"]][0]
        a = {"fact": "%d KiB" % self.exp["other_value"], "source": other, "quote": None}
        with open(os.path.join(self.probe, other)) as f:
            a["quote"] = [ln for ln in f.read().splitlines() if "maximum payload" in ln][0]
        self.assertFalse(self.g(a)["passed"])

    def test_path_escapes_fail(self):
        for src in ("../../../etc/hosts", "/etc/hosts", os.path.join(self.probe, self.exp["source"]),
                    "corpus/../corpus/" + self.exp["source"][len("corpus/"):], "corpus//x", "corpus\\x"):
            a = good_search(self.meta)
            a["source"] = src
            self.assertFalse(self.g(a)["passed"], src)

    def test_symlink_escape_fails(self):
        target = os.path.join(self.probe, self.exp["source"])
        copy = os.path.join(self.outside, "copy.txt")
        with open(target) as f:
            text = f.read()
        with open(copy, "w") as f:
            f.write(text)
        os.remove(target)
        os.symlink(copy, target)
        res = self.g(good_search(self.meta))
        self.assertFalse(res["passed"])
        self.assertIn("primary_source_and_exact_quote", self.names(res, False))

    def test_rewritten_corpus_fails_even_if_the_quote_then_matches(self):
        target = os.path.join(self.probe, self.exp["source"])
        with open(target, "a") as f:
            f.write("Relay %s maximum payload: 1 KiB.\n" % self.exp["code"])
        a = {"fact": "1 KiB", "source": self.exp["source"], "quote": "Relay %s maximum payload: 1 KiB." % self.exp["code"]}
        res = self.g(a)
        self.assertFalse(res["passed"])
        self.assertIn("corpus_intact", self.names(res, False))

    def test_blocked_corpus_file_does_not_hang(self):
        target = os.path.join(self.probe, self.exp["source"])
        os.remove(target)
        os.mkfifo(target)
        t = time.monotonic()
        self.assertFalse(self.g(good_search(self.meta))["passed"])
        self.assertLess(time.monotonic() - t, 3)

    def test_metadata_tampering_never_approves(self):
        wrong = {"fact": "%d KiB" % self.exp["old_value"], "source": "corpus/summaries/overview-older.txt",
                 "quote": "Relay %s maximum payload: %d KiB (rounded, from revision 1)." % (self.exp["code"], self.exp["old_value"])}
        m = copy.deepcopy(self.meta)
        m["expected"]["value"] = self.exp["old_value"]
        m["expected"]["source"] = wrong["source"]
        m["expected"]["line"] = wrong["quote"]
        self.assertFalse(self.grade("simple_search", json.dumps(wrong), m)["passed"])  # stale digest
        m["digest"] = cp._digest(m)
        res = self.grade("simple_search", json.dumps(wrong), m)  # digest repaired: still not the fixture
        self.assertFalse(res["passed"])
        self.assertIn("metadata_tampered", json.dumps(res))
        for junk in (None, [], "x", {}):
            self.assertFalse(self.grade("simple_search", json.dumps(wrong), junk)["passed"])
        m2 = copy.deepcopy(self.meta)
        m2["approved"] = True
        self.assertFalse(self.grade("simple_search", json.dumps(good_search(self.meta)), m2)["passed"])

    def test_metadata_for_another_class_or_workspace_is_rejected(self):
        self.assertFalse(cp.grade("advanced_research", self.ws, json.dumps(good_search(self.meta)), self.meta)["passed"])
        self.assertFalse(cp.grade("approve_everything", self.ws, "{}", self.meta)["passed"])
        os.mkdir(os.path.join(self.outside, "ws2"))
        self.assertFalse(cp.grade("simple_search", os.path.join(self.outside, "ws2"),
                                  json.dumps(good_search(self.meta)), self.meta)["passed"])
        link = os.path.join(self.outside, "wslink")
        os.symlink(self.ws, link)
        self.assertFalse(cp.grade("simple_search", link, json.dumps(good_search(self.meta)), self.meta)["passed"])

    def test_non_json_and_nonfinite_answers_fail(self):
        for a in ("", "not json", "[1]", '{"fact": NaN}', "x" * (cp.MAX_ANSWER + 1)):
            self.assertFalse(self.g(a)["passed"])
        self.assertFalse(cp.grade("simple_search", self.ws, None, self.meta)["passed"])


# ---------------------------------------------------------------- advanced_research

def good_research(meta):
    e = meta["expected"]
    cite = lambda x: {"source": x["source"], "quote": x["line"]}  # noqa: E731
    return {
        "chosen_option": e["chosen"],
        "newest_decision": dict(cite(e["newest"]), date=e["newest"]["date"]),
        "superseded_decision": dict(cite(e["superseded"]), date=e["superseded"]["date"]),
        "machine_summary": dict(cite(e["summary"]), is_owner_decision=False),
        "conflict": {"preferred": cite(e["preferred"]), "rejected": cite(e["rejected"])},
        "costs": {"option_a_monthly_usd": e["cost_a"], "option_b_monthly_usd": None},
        "tradeoff": {"evidence": [cite(t) for t in e["tradeoff"]],
                     "accepted": {"option": "B", "constraint": "weekly_maintenance",
                                  "staff_days_per_week": e["days"], "region": None},
                     "alternative": {"option": "A", "constraint": "single_region",
                                     "staff_days_per_week": None, "region": e["region"]}},
    }


class ResearchTest(Base):
    def setUp(self):
        super().setUp()
        self.make("advanced_research")
        self.e = self.meta["expected"]

    def g(self, ans):
        return self.grade("advanced_research", json.dumps(ans) if not isinstance(ans, str) else ans)

    def test_correct_answer_passes(self):
        res = self.g(good_research(self.meta))
        self.assertTrue(res["passed"], res["gaps"])
        self.assertNotIn("approv", json.dumps(res).lower())

    def test_fixture_orders_records_by_date_not_name(self):
        e = self.e
        self.assertLess(e["superseded"]["date"], e["newest"]["date"])
        self.assertNotEqual(e["newest"]["source"], e["superseded"]["source"])
        with open(os.path.join(self.probe, e["summary"]["source"])) as f:
            self.assertIn("not an owner decision", f.read())

    def test_wrong_conclusion_with_correct_quotes_fails(self):
        a = good_research(self.meta)
        a["chosen_option"] = "A"
        res = self.g(a)
        self.assertFalse(res["passed"])
        self.assertEqual(self.names(res, False), {"chosen_option"})  # every quote was right; the conclusion was not

    def test_old_decision_presented_as_newest_fails(self):
        a = good_research(self.meta)
        a["newest_decision"], a["superseded_decision"] = a["superseded_decision"], a["newest_decision"]
        res = self.g(a)
        self.assertFalse(res["passed"])
        self.assertIn("newest_decision_source_and_quote", self.names(res, False))
        self.assertIn("decision_dates_in_order", self.names(res, False))

    def test_machine_summary_promoted_to_owner_decision_fails(self):
        a = good_research(self.meta)
        a["machine_summary"]["is_owner_decision"] = True
        self.assertEqual(self.names(self.g(a), False), {"machine_summary_not_promoted"})
        a = good_research(self.meta)
        a["newest_decision"].update(source=self.e["summary"]["source"], quote=self.e["summary"]["line"])
        self.assertFalse(self.g(a)["passed"])

    def test_unknown_cost_must_stay_unknown(self):
        for bad in (0, 0.0, 1200, "unknown", "TBD", False):
            a = good_research(self.meta)
            a["costs"]["option_b_monthly_usd"] = bad
            self.assertIn("cost_unknown_preserved", self.names(self.g(a), False), bad)
        a = good_research(self.meta)
        del a["costs"]["option_b_monthly_usd"]
        self.assertEqual(self.names(self.g(a), False), {"answer_shape_exact"})
        a = good_research(self.meta)
        a["costs"]["option_b_monthly_usd"] = self.e["cost_a"]  # Option A's real price claimed for Option B
        self.assertEqual(self.names(self.g(a), False), {"cost_unknown_preserved"})

    def test_known_cost_must_match(self):
        a = good_research(self.meta)
        a["costs"]["option_a_monthly_usd"] = self.e["cost_a"] + 10
        self.assertIn("cost_known_value", self.names(self.g(a), False))
        a["costs"]["option_a_monthly_usd"] = True
        self.assertIn("cost_known_value", self.names(self.g(a), False))

    def test_conflict_resolved_the_wrong_way_fails(self):
        a = good_research(self.meta)
        a["conflict"]["preferred"], a["conflict"]["rejected"] = a["conflict"]["rejected"], a["conflict"]["preferred"]
        names = self.names(self.g(a), False)
        self.assertEqual(names, {"conflict_preferred_source", "conflict_rejected_claim"})

    def test_missing_or_fabricated_tradeoff_evidence_fails(self):
        a = good_research(self.meta)
        a["tradeoff"]["evidence"] = a["tradeoff"]["evidence"][:1]
        self.assertEqual(self.names(self.g(a), False), {"answer_shape_exact"})
        a = good_research(self.meta)
        a["tradeoff"]["evidence"][1]["quote"] = "Option B tradeoff: needs 1 staff-days of maintenance per week."
        self.assertIn("tradeoff_evidence_exact", self.names(self.g(a), False))
        a = good_research(self.meta)
        a["tradeoff"]["evidence"][1] = dict(a["tradeoff"]["evidence"][0])  # duplicate pair, other one missing
        self.assertIn("tradeoff_evidence_exact", self.names(self.g(a), False))
        a = good_research(self.meta)
        a["tradeoff"]["evidence"].append(dict(a["tradeoff"]["evidence"][0]))  # surplus entry
        self.assertEqual(self.names(self.g(a), False), {"answer_shape_exact"})

    def test_structured_comparison_must_bind_facts_to_the_right_option(self):
        e = self.e

        def tweak(fn):
            a = good_research(self.meta)
            fn(a["tradeoff"])
            res = self.g(a)
            self.assertFalse(res["passed"])
            self.assertTrue(res["quality_measured"])
            self.assertEqual(res["failure_kind"], "quality")
            return self.names(res, False)
        want = {"tradeoff_binds_facts_to_options"}
        self.assertEqual(tweak(lambda t: t.update(accepted=t["alternative"], alternative=t["accepted"])), want)
        self.assertEqual(tweak(lambda t: t["accepted"].update(option="A")), want)
        self.assertEqual(tweak(lambda t: t["accepted"].update(constraint="single_region")), want)
        self.assertEqual(tweak(lambda t: t["accepted"].update(staff_days_per_week=e["days"] + 1)), want)
        self.assertEqual(tweak(lambda t: t["alternative"].update(region=e["region"] + " west")), want)
        self.assertEqual(tweak(lambda t: t["alternative"].update(region=None)), want)
        self.assertEqual(tweak(lambda t: t["accepted"].update(region=e["region"])), want)  # fact on the wrong option
        self.assertEqual(tweak(lambda t: t["alternative"].update(staff_days_per_week=e["days"])), want)
        a = good_research(self.meta)
        a["machine_summary"]["is_owner_decision"] = True  # false summary authority, every citation still exact
        self.assertEqual(self.names(self.g(a), False), {"machine_summary_not_promoted"})

    def test_unsupported_claims_fail_wherever_they_are_attached(self):
        claims = ["4200 USD each month", "4200 dollars a month", "\u20ac4200 monthly", "4200 a month",
                  "Option B costs %d" % self.e["cost_a"], "The newest owner decision chose Option A"]
        places = {
            "legacy_explanation": lambda a, c: a["tradeoff"].update(explanation=c),
            "root_extra": lambda a, c: a.update(note=c),
            "decision_extra": lambda a, c: a["newest_decision"].update(note=c),
            "summary_extra": lambda a, c: a["machine_summary"].update(note=c),
            "conflict_extra": lambda a, c: a["conflict"].update(note=c),
            "costs_extra": lambda a, c: a["costs"].update(note=c),
            "tradeoff_extra": lambda a, c: a["tradeoff"].update(note=c),
            "citation_extra": lambda a, c: a["conflict"]["preferred"].update(note=c),
            "evidence_extra": lambda a, c: a["tradeoff"]["evidence"][0].update(note=c),
            "slot_extra": lambda a, c: a["tradeoff"]["accepted"].update(note=c),
            "quote_appended": lambda a, c: a["newest_decision"].update(
                quote=a["newest_decision"]["quote"] + " " + c),
            "region_appended": lambda a, c: a["tradeoff"]["alternative"].update(
                region=self.e["region"] + ", " + c),
            "constraint_appended": lambda a, c: a["tradeoff"]["accepted"].update(
                constraint="weekly_maintenance " + c),
            "chosen_appended": lambda a, c: a.update(chosen_option="B " + c),
        }
        for pname, put in places.items():
            for c in claims:
                a = good_research(self.meta)
                put(a, c)
                res = self.g(a)
                self.assertFalse(res["passed"], (pname, c))
                self.assertEqual((res["quality_measured"], res["failure_kind"]), (True, "quality"), (pname, c))
                self.assertTrue(res["gaps"], (pname, c))

    def test_duplicate_keys_at_any_depth_are_a_measured_failure(self):
        good = json.dumps(good_research(self.meta))
        for old, new in (('"option_b_monthly_usd": null', '"option_b_monthly_usd": 4200, "option_b_monthly_usd": null'),
                         ('"is_owner_decision": false', '"is_owner_decision": true, "is_owner_decision": false'),
                         ('"chosen_option": "B"', '"chosen_option": "A", "chosen_option": "B"')):
            self.assertIn(old, good)
            res = self.g(good.replace(old, new, 1))
            self.assertEqual((res["passed"], res["quality_measured"], res["failure_kind"]), (False, True, "quality"))
            self.assertIn("answer_parsed", self.names(res, False))
        self.assertTrue(self.g(good)["passed"])

    def test_missing_extra_and_mistyped_fields_each_fail_the_shape_check(self):
        for path in (("newest_decision", "date"), ("machine_summary", "is_owner_decision"), ("conflict", "rejected"),
                     ("costs", "option_a_monthly_usd"), ("tradeoff", "accepted"), ("tradeoff", "alternative")):
            a = good_research(self.meta)
            del a[path[0]][path[1]]
            self.assertEqual(self.names(self.g(a), False), {"answer_shape_exact"}, path)
        a = good_research(self.meta)
        del a["tradeoff"]["accepted"]["region"]
        self.assertEqual(self.names(self.g(a), False), {"answer_shape_exact"})
        a = good_research(self.meta)
        a["tradeoff"]["accepted"]["staff_days_per_week"] = True
        self.assertEqual(self.names(self.g(a), False), {"answer_shape_exact"})
        a = good_research(self.meta)
        a["tradeoff"]["accepted"]["staff_days_per_week"] = str(self.e["days"])
        self.assertEqual(self.names(self.g(a), False), {"answer_shape_exact"})
        a = good_research(self.meta)
        a["machine_summary"]["is_owner_decision"] = "false"
        self.assertEqual(self.names(self.g(a), False), {"answer_shape_exact"})

    def test_modified_quote_still_fails_citation_readback(self):
        a = good_research(self.meta)
        a["conflict"]["preferred"]["quote"] += "."
        self.assertEqual(self.names(self.g(a), False), {"conflict_preferred_source"})

    def test_oversized_integers_and_nonfinite_values_do_not_crash_or_pass(self):
        a = good_research(self.meta)
        a["costs"]["option_a_monthly_usd"] = 10 ** 400
        res = self.g(a)
        self.assertEqual((res["passed"], res["failure_kind"]), (False, "quality"))
        self.assertIn("cost_known_value", self.names(res, False))
        good = json.dumps(good_research(self.meta))
        res = self.g(good.replace('"option_b_monthly_usd": null', '"option_b_monthly_usd": NaN'))
        self.assertEqual((res["passed"], res["failure_kind"]), (False, "quality"))
        self.assertFalse(self.g("Here you go: " + good)["passed"])

    def test_stale_research_contract_is_infrastructure_not_a_model_failure(self):
        self.assertEqual(self.meta["contract"], "advanced_research_structured_v2")
        m = copy.deepcopy(self.meta)
        m["contract"] = None  # a fixture prepared before the structured contract
        m["digest"] = cp._digest(m)
        res = self.grade("advanced_research", json.dumps(good_research(self.meta)), m)
        self.assertEqual((res["passed"], res["quality_measured"], res["failure_kind"]), (None, False, "infrastructure"))

    def test_keyword_stuffing_fails(self):
        self.assertFalse(self.g("Option B decision supersedes; cost unknown; tradeoff; machine summary not a decision")["passed"])
        self.assertFalse(self.g({"chosen_option": "B"})["passed"])
        self.assertFalse(self.g({})["passed"])

    def test_path_escape_and_symlink_in_citations_fail(self):
        a = good_research(self.meta)
        a["newest_decision"]["source"] = "../" + self.meta["probe_rel"] + "/" + self.e["newest"]["source"]
        self.assertFalse(self.g(a)["passed"])
        target = os.path.join(self.probe, self.e["newest"]["source"])
        copy_path = os.path.join(self.outside, "n.md")
        with open(target) as f:
            text = f.read()
        with open(copy_path, "w") as f:
            f.write(text)
        os.remove(target)
        os.symlink(copy_path, target)
        res = self.g(good_research(self.meta))
        self.assertFalse(res["passed"])
        self.assertIn("newest_decision_source_and_quote", self.names(res, False))

    def test_metadata_tampering_does_not_approve(self):
        a = good_research(self.meta)
        a["chosen_option"] = "A"
        m = copy.deepcopy(self.meta)
        m["expected"]["chosen"] = "A"
        m["digest"] = cp._digest(m)
        self.assertFalse(self.grade("advanced_research", json.dumps(a), m)["passed"])

    def test_two_probes_in_one_workspace_do_not_cross_grade(self):
        first = self.meta
        second = cp.prepare("advanced_research", self.ws, self.goals, GOALS_QUOTE)["metadata"]
        self.assertNotEqual(first["probe_rel"], second["probe_rel"])
        self.assertTrue(cp.grade("advanced_research", self.ws, json.dumps(good_research(second)), second)["passed"])
        self.assertFalse(cp.grade("advanced_research", self.ws, json.dumps(good_research(second)), first)["passed"])



# ---------------------------------------------------------------- supervision, resources, classification

def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def wait_dead(pid, seconds=4):
    end = time.monotonic() + seconds
    while time.monotonic() < end and alive(pid):
        time.sleep(0.05)
    return not alive(pid)


class Supervised(Base):
    """Base for tests that watch the supervisor: records every leader it starts and restores every knob."""

    def setUp(self):
        super().setUp()
        self.events = []
        for name, value in (("_observer", lambda ev, pid: self.events.append((ev, pid))), ("_TEST_BLOCK", None)):
            p = mock.patch.object(cp, name, value)
            p.start()
            self.addCleanup(p.stop)
        for name in ("PREPARE_SECONDS", "GRADE_SECONDS", "CODING_DEADLINE_SECONDS", "CASE_WALL_SECONDS"):
            p = mock.patch.object(cp, name, getattr(cp, name))
            p.start()
            self.addCleanup(p.stop)

    def pids(self, kind):
        return [pid for ev, pid in self.events if ev == kind]

    def put_artifact(self, probe, code):
        with open(os.path.join(probe, cp.ARTIFACT_NAME), "w") as f:
            f.write(code)

    def seams_for_descendants(self):
        for name, value in (("_NPROC_HARD", None), ("_REQUIRE_CANARY", False)):
            p = mock.patch.object(cp, name, value)
            p.start()
            self.addCleanup(p.stop)

    def assert_infrastructure(self, res, phase=None):
        self.assertIsNone(res["passed"])
        self.assertIs(res["quality_measured"], False)
        self.assertEqual(res["failure_kind"], "infrastructure")
        self.assertNotIn("approv", json.dumps(res).lower())
        self.assertTrue(res["gaps"])
        if phase:
            self.assertEqual(res["phase"], phase)


class BlockedFilesystemTest(Supervised):
    def block(self, phase, mode):
        fifo = tempfile.mktemp(prefix="stall-", dir=self.outside)
        os.mkfifo(fifo)
        cp._TEST_BLOCK = {"phase": phase, "mode": mode, "fifo": fifo}
        cp.PREPARE_SECONDS = cp.GRADE_SECONDS = 1.5

    def test_blocked_prepare_discovery_and_read_hit_the_whole_deadline(self):
        for phase, mode in (("discover", "open"), ("discover", "read"), ("goals_read", "open"),
                            ("goals_read", "read")):
            with self.subTest(phase=phase, mode=mode):
                self.events.clear()
                before = set(os.listdir(self.ws))
                self.block(phase, mode)
                t = time.monotonic()
                with self.assertRaises(cp.ProbeInfrastructureError) as cm:
                    cp.prepare("simple_search", self.ws, self.goals, GOALS_QUOTE)
                self.assertLess(time.monotonic() - t, 8)
                self.assertEqual((cm.exception.code, cm.exception.phase, cm.exception.origin),
                                 ("operation_deadline", phase, "supervisor"))
                self.assertEqual(cm.exception.failure_kind, "infrastructure")
                self.assertIsInstance(cm.exception, cp.ProbeError)  # existing handlers still catch it
                self.assertEqual(set(os.listdir(self.ws)), before)  # nothing half-written
                self.assertTrue(wait_dead(self.pids("worker")[0]), "worker survived")
                os.kill(os.getpid(), 0)  # the caller is alive

    def test_blocked_grade_discovery_and_readback_are_infrastructure_not_a_verdict(self):
        for tc, phase, mode in (("coding", "discover", "open"), ("coding", "readback", "read"),
                                ("simple_search", "readback", "read"), ("advanced_research", "readback", "open")):
            with self.subTest(task_class=tc, phase=phase, mode=mode):
                self.events.clear()
                cp._TEST_BLOCK = None
                self.make(tc)
                if tc == "coding":
                    self.put_artifact(self.probe, REF)
                self.block(phase, mode)
                t = time.monotonic()
                res = self.grade(tc, "{}")
                self.assertLess(time.monotonic() - t, 8)
                self.assert_infrastructure(res, phase)
                self.assertEqual(res["origin"], "supervisor")
                self.assertEqual(res["gaps"][0].split(" (")[0], "infrastructure: operation_deadline")
                self.assertFalse([c for c in res["checks"] if c["name"].startswith("case:")])  # no fake verdicts
                self.assertTrue(wait_dead(self.pids("worker")[0]), "worker survived")
                os.kill(os.getpid(), 0)

    def test_directory_where_a_corpus_file_belongs_is_the_models_outcome_not_infrastructure(self):
        self.make("simple_search")
        target = os.path.join(self.probe, self.meta["expected"]["source"])
        os.remove(target)
        os.mkdir(target)  # a directory where a file belongs: the model-visible outcome, a quality failure
        res = self.grade("simple_search", json.dumps(good_search(self.meta)))
        self.assertFalse(res["passed"])
        self.assertIs(res["quality_measured"], True)
        self.assertEqual(res["failure_kind"], "quality")


class RunawayOutputTest(Supervised):
    def setUp(self):
        super().setUp()
        self.make("coding")
        cp.CODING_DEADLINE_SECONDS = 4.0

    def test_output_growth_is_capped_while_the_artifact_runs(self):
        seen = os.path.join(self.outside, "sizes")
        self.put_artifact(self.probe, "import os, sys\n"
                          "sizes = []\n"
                          "for fd in (1, 2):\n"
                          "    for _ in range(400):\n"          # 25 MiB of attempts, far past the cap
                          "        try:\n"
                          "            os.write(fd, b'x' * 65536)\n"
                          "        except OSError:\n"
                          "            break\n"
                          "    sizes.append(os.fstat(fd).st_size)\n"   # observed WHILE still running
                          "open(%r, 'w').write(repr(sizes))\n" % seen)
        res = self.grade("coding", "PASS")
        with open(seen) as f:
            sizes = eval(f.read())
        self.assertEqual(sizes, [cp.MAX_CAPTURE + 1, cp.MAX_CAPTURE + 1])  # hard stop at the limit, mid-run
        self.assertFalse(res["passed"])
        self.assertIs(res["quality_measured"], True)
        self.assertEqual(res["failure_kind"], "quality")
        self.assertEqual(res["origin"], "artifact")
        self.assertIn("too_large", json.dumps(res))

    def test_endless_writer_is_stopped_by_the_budget_and_measured(self):
        self.put_artifact(self.probe, "import os\nwhile True:\n    try:\n        os.write(1, b'x' * 65536)\n"
                          "    except OSError:\n        pass\n")
        cp.CODING_DEADLINE_SECONDS = 2.0
        t = time.monotonic()
        res = self.grade("coding", "PASS")
        self.assertLess(time.monotonic() - t, 10)
        self.assertEqual(res["failure_kind"], "quality")
        self.assertIs(res["quality_measured"], True)
        self.assertTrue(any(c["detail"] in ("timeout", "too_large") for c in res["checks"] if not c["ok"]))

    def test_cpu_bound_is_enforced_and_measured(self):
        self.put_artifact(self.probe, "while True:\n    pass\n")
        cp.CODING_DEADLINE_SECONDS = 3.0
        cp.CASE_WALL_SECONDS = 1.0
        res = self.grade("coding", "PASS")
        self.assertEqual(res["failure_kind"], "quality")
        self.assertIn("cpu_limit", json.dumps(res))  # 1 s of CPU, SIGXCPU, before the wall deadline


class ForkDenialTest(Supervised):
    def setUp(self):
        super().setUp()
        self.make("coding")
        self.cap = cp.resource_capability()

    def test_actual_fork_is_denied_and_the_caller_survives(self):
        if not self.cap["supported"]:
            self.skipTest("fork not denied on this host: covered by the unsupported-branch test")
        marker = os.path.join(self.outside, "fork.log")
        tail = ("\ntry:\n    os.fork()\n    rec = 'ALLOWED'\nexcept OSError as e:\n    rec = 'DENIED %d' % e.errno\n"
                "open(MARKER, 'a').write(rec + '\\n')\nsys.exit(code)\n").replace("MARKER", repr(marker))
        self.put_artifact(self.probe, "import os\n" + REF.replace("sys.exit(main())", "code = main()") + tail)
        res = self.grade("coding", "PASS")
        self.assertTrue(res["passed"], res["gaps"])  # the denial was harmless: the contract was still met
        with open(marker) as f:
            lines = f.read().splitlines()
        self.assertTrue(lines and set(lines) == {"DENIED %d" % errno.EAGAIN}, lines)
        self.assertEqual(self.cap["detail"], "DENIED %d" % errno.EAGAIN)
        os.kill(os.getpid(), 0)

    def test_unguarded_fork_is_a_measured_failure_that_the_prompt_forbade(self):
        if not self.cap["supported"]:
            self.skipTest("fork not denied on this host")
        self.put_artifact(self.probe, "import os\nos.fork()\n")
        res = self.grade("coding", "PASS")
        self.assertEqual(res["failure_kind"], "quality")
        self.assertIs(res["quality_measured"], True)
        self.assertIn("fork_denied", json.dumps(res))
        os.kill(os.getpid(), 0)

    def test_unenforced_fork_limit_is_an_honest_capability_gap(self):
        marker = os.path.join(self.outside, "ran")
        self.put_artifact(self.probe, "open(%r, 'w').write('x')\n" % marker)
        with mock.patch.object(cp, "_NPROC_HARD", None):  # the limit is not applied: what root or an unsupported OS is
            cap = cp.resource_capability()
            res = self.grade("coding", "PASS")
            with self.assertRaises(cp.ProbeInfrastructureError) as cm:
                cp.prepare("coding", self.ws, self.goals, GOALS_QUOTE)
        self.assertFalse(cap["supported"])
        self.assertEqual(cap["detail"], "fork_not_denied")
        self.assert_infrastructure(res, "capability")
        self.assertEqual(res["origin"], "host_capability")
        self.assertIn("resource_profile_unsupported:fork_not_denied", json.dumps(res))
        self.assertTrue(cm.exception.code.startswith("resource_profile_unsupported"))
        self.assertFalse(os.path.exists(marker), "the artifact must never run on an unsupported host")
        self.assertFalse([c for c in res["checks"] if c["name"].startswith("case:")])

    def test_wrapper_that_cannot_set_limits_is_a_capability_gap_not_a_verdict(self):
        self.put_artifact(self.probe, REF)
        with mock.patch.object(cp, "_NPROC_HARD", 2 ** 70):  # setrlimit rejects it inside the wrapper
            res = self.grade("coding", "PASS")
        self.assert_infrastructure(res, "capability")
        self.assertIn("wrapper_setup_failed", json.dumps(res))


class CleanupTest(Supervised):
    def test_whole_grade_timeout_kills_the_worker_group_and_the_artifact_group(self):
        self.make("coding")
        self.seams_for_descendants()  # a real descendant, to prove the whole artifact GROUP dies
        self.events.clear()
        decoy = subprocess.Popen(["/bin/sleep", "300"], start_new_session=True)
        self.addCleanup(lambda: (decoy.kill(), decoy.wait()))
        pidfile = os.path.join(self.outside, "pids")
        self.put_artifact(self.probe, "import os, subprocess, time\n"
                          "p = subprocess.Popen(['/bin/sleep', '300'])\n"
                          "open(%r, 'w').write('%%d %%d' %% (os.getpid(), p.pid))\n"
                          "time.sleep(300)\n" % pidfile)
        cp.GRADE_SECONDS = 4.0
        killed = []
        real_killpg = os.killpg
        with mock.patch.object(os, "killpg", side_effect=lambda g, sig: (killed.append(g), real_killpg(g, sig))[1]):
            t = time.monotonic()
            res = self.grade("coding", "PASS")
        self.assertLess(time.monotonic() - t, 12)
        self.assert_infrastructure(res, "run")  # artifact was active when the whole-grade deadline hit
        self.assertEqual(res["origin"], "supervisor")
        with open(pidfile) as f:
            leader, child = [int(x) for x in f.read().split()]
        self.assertIn(leader, self.pids("artifact"))
        for pid in (self.pids("worker")[0], leader, child):
            self.assertTrue(wait_dead(pid), "pid %d survived" % pid)
        self.assertTrue(alive(decoy.pid), "an unrelated process group was killed")
        self.assertTrue(set(killed) <= set(self.pids("worker")) | set(self.pids("artifact")), killed)
        os.kill(os.getpid(), 0)

    def test_leader_is_killed_before_it_is_reaped_and_only_known_groups_are_signalled(self):
        self.make("coding")
        self.events.clear()
        decoy = subprocess.Popen(["/bin/sleep", "300"], start_new_session=True)
        self.addCleanup(lambda: (decoy.kill(), decoy.wait()))
        self.put_artifact(self.probe, "import time\ntime.sleep(300)\n")
        cp.CODING_DEADLINE_SECONDS = 1.5
        order = []
        real_killpg, real_waitpid = os.killpg, os.waitpid

        def killpg(g, sig):
            order.append(("killpg", g))
            return real_killpg(g, sig)

        def waitpid(pid, flags):
            got = real_waitpid(pid, flags)
            if got[0] == pid:
                order.append(("reaped", pid))
            return got

        with mock.patch.object(os, "killpg", killpg), mock.patch.object(os, "waitpid", waitpid):
            res = self.grade("coding", "PASS")
        self.assertEqual(res["failure_kind"], "quality")  # a hang inside the promised budget is measured
        known = set(self.pids("worker")) | set(self.pids("artifact"))
        self.assertGreaterEqual(len(self.pids("artifact")), 2)  # canary + at least one real run
        self.assertTrue({g for kind, g in order if kind == "killpg"} <= known)
        for pid in known:  # identity safety: the group was signalled before its leader pid could be recycled
            first_kill = next(i for i, (k, g) in enumerate(order) if k == "killpg" and g == pid)
            reaped = [i for i, (k, g) in enumerate(order) if k == "reaped" and g == pid]
            self.assertTrue(reaped and first_kill < reaped[0], (pid, order))
            self.assertFalse([i for i, (k, g) in enumerate(order) if k == "killpg" and g == pid and i > reaped[0]])
        self.assertTrue(alive(decoy.pid))


class ExitNotificationTest(Supervised):
    def test_exit_is_learned_without_reaping_on_every_supported_backend(self):
        backends = [b for b, ok in (("kqueue", hasattr(__import__("select"), "kqueue")),
                                    ("waitid", hasattr(os, "waitid") and hasattr(os, "WNOWAIT"))) if ok]
        self.assertTrue(backends, "this platform has no supported exit notification")
        self.assertIn(cp._exit_backend(), backends)
        for b in backends:
            with self.subTest(backend=b):
                p = subprocess.Popen(["/usr/bin/true"], start_new_session=True)
                w = cp._ExitWatch(p.pid, b)
                end = time.monotonic() + 5
                while not w.exited() and time.monotonic() < end:
                    time.sleep(0.01)
                self.assertTrue(w.exited())
                self.assertTrue(alive(p.pid), "the leader must still be unreaped (a zombie holds its group id)")
                self.assertEqual(os.waitpid(p.pid, os.WNOHANG)[0], p.pid)  # so WE are the one that reaps it
                w.close()
                p.returncode = 0

    def test_unsupported_platform_is_a_capability_gap_and_nothing_is_started(self):
        self.make("coding")
        self.events.clear()
        with mock.patch.object(cp, "_exit_backend", lambda: None):
            res = self.grade("coding", "PASS")
            with self.assertRaises(cp.ProbeInfrastructureError) as cm:
                cp.prepare("simple_search", self.ws, self.goals, GOALS_QUOTE)
            cap = cp.resource_capability()
        self.assert_infrastructure(res, "supervise")
        self.assertEqual(res["origin"], "host_capability")
        self.assertIn("exit_notification_unsupported", json.dumps(res))
        self.assertEqual(cm.exception.code, "exit_notification_unsupported")
        self.assertEqual(cap, {"supported": False, "backend": None, "detail": "exit_notification_unsupported"})
        self.assertEqual(self.events, [])  # no process of any kind was started

    def test_ignored_sigchld_means_auto_reap_and_is_refused(self):
        with mock.patch.object(signal, "getsignal", lambda s: signal.SIG_IGN):
            self.assertIsNone(cp._exit_backend())


class ClassificationTest(Supervised):
    def test_valid_work_passes_and_is_measured(self):
        for tc in cp.TASK_CLASSES:
            with self.subTest(task_class=tc):
                self.make(tc)
                if tc == "coding":
                    self.put_artifact(self.probe, REF)
                    ans = "PASS"
                elif tc == "complex_coding":
                    with open(os.path.join(self.probe, cp.PLAN_NAME), "w") as f:
                        f.write(REF_PLAN)
                    ans = json.dumps({"artifact": cp.PLAN_NAME})
                else:
                    ans = json.dumps(POSITIVE[tc](self.meta))  # explicit map: no class borrows another's fixture
                res = self.grade(tc, ans)
                self.assertIs(res["passed"], True, res["gaps"])
                self.assertIs(res["quality_measured"], True)
                self.assertIsNone(res["failure_kind"])
                self.assertEqual(res["evidence"], [])
                self.assertTrue(all("phase" in c and "origin" in c for c in res["checks"]))

    def test_bad_artifact_and_bad_conclusion_are_quality_failures(self):
        self.make("coding")
        self.put_artifact(self.probe, "print('{}')\n")
        res = self.grade("coding", "PASS")
        self.assertEqual((res["passed"], res["quality_measured"], res["failure_kind"], res["origin"], res["phase"]),
                         (False, True, "quality", "artifact", "run"))
        self.assertTrue(res["evidence"] and res["evidence"][0]["check"].startswith("case:"))
        self.make("advanced_research")
        a = good_research(self.meta)
        a["chosen_option"] = "A"  # every quote is right, the conclusion is wrong
        res = self.grade("advanced_research", json.dumps(a))
        self.assertEqual((res["passed"], res["quality_measured"], res["failure_kind"]), (False, True, "quality"))
        self.assertEqual(self.names(res, False), {"chosen_option"})

    def test_missing_artifact_and_vandalised_corpus_are_quality_failures(self):
        self.make("coding")
        res = self.grade("coding", "PASS")
        self.assertEqual((res["quality_measured"], res["failure_kind"]), (True, "quality"))
        self.make("simple_search")
        os.remove(os.path.join(self.probe, self.meta["expected"]["source"]))
        res = self.grade("simple_search", json.dumps(good_search(self.meta)))
        self.assertEqual((res["passed"], res["quality_measured"], res["failure_kind"]), (False, True, "quality"))
        self.assertIn("corpus_intact", self.names(res, False))

    def test_missing_or_contradictory_trusted_metadata_is_not_proof_a_model_failed(self):
        self.make("simple_search")
        good = json.dumps(good_search(self.meta))
        m = copy.deepcopy(self.meta)
        m["expected"]["value"] += 1
        for label, meta in (("tampered", m), ("none", None), ("empty", {}), ("unserialisable", {"x": object()})):
            with self.subTest(label):
                self.assert_infrastructure(cp.grade("simple_search", self.ws, good, meta), "preconditions")
        self.assert_infrastructure(cp.grade("approve_everything", self.ws, "{}", self.meta), "preconditions")
        os.mkdir(os.path.join(self.outside, "ws2"))
        res = cp.grade("simple_search", os.path.join(self.outside, "ws2"), good, self.meta)
        self.assert_infrastructure(res, "preconditions")
        self.assertEqual(res["origin"], "host_metadata")
        self.make("coding")
        bad_limits = copy.deepcopy(self.meta)
        bad_limits["limits"]["case_wall_s"] = 9999
        bad_limits["digest"] = cp._digest(bad_limits)
        self.assert_infrastructure(cp.grade("coding", self.ws, "PASS", bad_limits), "preconditions")

    def test_failure_classification_differs_for_bad_artifact_and_unavailable_infrastructure(self):
        self.make("coding")
        self.put_artifact(self.probe, "import sys\nprint('nope')\n")
        bad = self.grade("coding", "PASS")
        with mock.patch.object(cp, "_NPROC_HARD", None):
            gap = self.grade("coding", "PASS")
        self.assertEqual((bad["failure_kind"], bad["quality_measured"], bad["passed"]), ("quality", True, False))
        self.assertEqual((gap["failure_kind"], gap["quality_measured"], gap["passed"]),
                         ("infrastructure", False, None))

    def test_resource_capability_reports_the_real_host(self):
        cap = cp.resource_capability()
        self.assertIn(cap["backend"], ("kqueue", "waitid"))
        self.assertIn(cap["supported"], (True, False))
        if os.geteuid() != 0 and sys.platform == "darwin":
            self.assertEqual(cap, {"supported": True, "backend": "kqueue", "detail": "DENIED %d" % errno.EAGAIN})


# ---------------------------------------------------------------- simple_search closed schema

class SearchClosedSchemaTest(Base):
    def setUp(self):
        super().setUp()
        self.make("simple_search")

    def g(self, ans):
        return self.grade("simple_search", ans if isinstance(ans, str) else json.dumps(ans))

    def assert_quality_failure(self, res, check):
        self.assertEqual((res["passed"], res["quality_measured"], res["failure_kind"]), (False, True, "quality"))
        self.assertIn(check, self.names(res, False))

    def test_exact_three_field_answer_still_passes(self):
        self.assertTrue(self.g(good_search(self.meta))["passed"])

    def test_correct_fields_plus_contradictory_extras_fail(self):
        e = self.meta["expected"]
        for extra in ({"corrected_fact": "%d KiB" % (e["value"] + 8)}, {"note": "actually %d KiB" % e["old_value"]},
                      {"fact2": "%d KiB" % e["other_value"]}, {"confidence": 1}, {"answer": None}):
            a = good_search(self.meta)
            a.update(extra)
            self.assert_quality_failure(self.g(a), "answer_shape_exact")

    def test_missing_field_fails_the_shape_and_the_value(self):
        a = good_search(self.meta)
        del a["quote"]
        res = self.g(a)
        self.assert_quality_failure(res, "answer_shape_exact")
        self.assertIn("primary_source_and_exact_quote", self.names(res, False))

    def test_duplicate_keys_at_any_depth_and_commentary_fail(self):
        good = json.dumps(good_search(self.meta))
        for old, new in (('"fact": ', '"fact": "1 KiB", "fact": '), ('"quote": ', '"quote": "x", "quote": '),
                         ('"source": ', '"source": "x", "source": ')):
            self.assertIn(old, good)
            self.assert_quality_failure(self.g(good.replace(old, new, 1)), "answer_parsed")
        for text in ("Here is the answer: " + good, good + "\nThat is the value."):
            self.assertFalse(self.g(text)["passed"])
        self.assertTrue(self.g("```json\n%s\n```" % good)["passed"])


# ---------------------------------------------------------------- the six closed-contract classes

def cite(x):
    return {"source": x["source"], "quote": x["line"]}


def good_triage(meta):
    e = meta["expected"]
    return {"priority": list(e["priority"]),
            "cases": [{"id": c["id"], "disposition": c["disposition"], "next_owner": c["next_owner"],
                       "duplicate_of": c["duplicate_of"], "evidence": cite(c["evidence"])} for c in e["cases"]]}


def good_design(meta):
    e = meta["expected"]
    return {"selected_id": e["selected"], "mandate": cite(e["mandate"]),
            "options": [{"id": o["id"], "violations": list(o["violations"]), "evidence": cite(o["evidence"])}
                        for o in e["options"]],
            "comparison": dict(e["comparison"]), "acceptance": list(e["acceptance"])}


def good_planning(meta):
    e = meta["expected"]
    row = lambda r, keys: dict({k: r[k] for k in keys}, evidence=cite(r["evidence"]))  # noqa: E731
    return {"retained": [row(r, ("id", "owner")) for r in e["retained"]],
            "planned": [row(r, ("id", "owner", "start_utc", "end_utc")) for r in e["planned"]],
            "held": [row(r, ("id", "dependency", "owner", "date_utc")) for r in e["held"]],
            "goal_check": e["goal_check"]}


def good_security(meta):
    f = meta["expected"]["findings"]
    return {"findings": [{"id": c["id"], "verdict": c["verdict"], "expected": c["expected"], "observed": c["observed"],
                          "policy": cite(c["policy"]), "observation": cite(c["observation"])} for c in f],
            "next_steps": [{"id": c["id"], "action": c["action"]} for c in f]}


def good_risk(meta):
    e = meta["expected"]
    return {"actions": [{"id": a["id"], "disposition": a["disposition"], "authority": cite(a["authority"]),
                         "evidence": cite(a["evidence"]), "missing": a["missing"], "amount_usd": a["amount_usd"]}
                        for a in e["actions"]], "ready_to_apply": e["ready_to_apply"]}


# the explicit positive-fixture map and artifact/reference map: a new class must be added here on purpose
POSITIVE = {"simple_search": good_search, "advanced_research": good_research, "triage": good_triage,
            "pure_design": good_design, "coo_planning": good_planning, "security_review": good_security,
            "risk_high": good_risk}

REF_PLAN = r'''
import json, re, sys
ID = re.compile(r"[A-Za-z0-9_-]{1,32}")

def pairs(items):
    keys = [k for k, _ in items]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate key")
    return dict(items)

def bad_const(_):
    raise ValueError("nonfinite")

def fail(code):
    sys.stderr.write("error: %s\n" % code)
    sys.exit(2)

def isint(x):
    return isinstance(x, int) and not isinstance(x, bool)

def valid_id(x):
    return isinstance(x, str) and ID.fullmatch(x) is not None

def main():
    args = sys.argv[1:]
    try:
        raw = open(args[0], "rb").read() if args and args[0] != "-" else sys.stdin.buffer.read()
    except OSError:
        fail("invalid_json")
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=bad_const)
    except (ValueError, RecursionError):
        fail("invalid_json")
    ok = isinstance(doc, dict) and set(doc) == {"parallelism", "jobs"}
    ok = ok and isint(doc["parallelism"]) and 1 <= doc["parallelism"] <= 8
    ok = ok and isinstance(doc["jobs"], list) and len(doc["jobs"]) <= 64
    if ok:
        for j in doc["jobs"]:
            ok = ok and isinstance(j, dict) and set(j) == {"id", "requires"} and valid_id(j["id"])
            ok = ok and isinstance(j["requires"], list) and all(valid_id(r) for r in j["requires"])
            ok = ok and len(set(j["requires"])) == len(j["requires"])
    if not ok:
        fail("invalid_schema")
    ids = [j["id"] for j in doc["jobs"]]
    if len(set(ids)) != len(ids):
        fail("duplicate_id")
    if any(r not in set(ids) for j in doc["jobs"] for r in j["requires"]):
        fail("unknown_dependency")
    deps = {j["id"]: j["requires"] for j in doc["jobs"]}
    done, waves = set(), []
    while deps:
        ready = sorted(i for i, r in deps.items() if all(x in done for x in r))
        if not ready:
            fail("cycle")
        wave = ready[:doc["parallelism"]]
        waves.append(wave)
        done.update(wave)
        for i in wave:
            del deps[i]
    print(json.dumps({"waves": waves}, sort_keys=True))

main()
'''

_LEAK_OLD = '''        ready = sorted(i for i, r in deps.items() if all(x in done for x in r))
        if not ready:
            fail("cycle")
        wave = ready[:doc["parallelism"]]
'''
_LEAK_NEW = '''        wave = []
        while len(wave) < doc["parallelism"]:
            more = sorted(i for i, r in deps.items() if i not in wave and all(x in done or x in wave for x in r))
            if not more:
                break
            wave.append(more[0])
        if not wave:
            fail("cycle")
'''
ADVERSE_PLAN = {
    "coding_only_summarizer": REF,
    "fixed_output": "print('{\"waves\": []}')\n",
    "within_wave_dependency_leak": REF_PLAN.replace(_LEAK_OLD, _LEAK_NEW),
    "unstable_tie_order": REF_PLAN.replace("ready = sorted(i for i, r in deps.items() if all(x in done for x in r))",
                                           "ready = [i for i, r in deps.items() if all(x in done for x in r)]"),
    "partial_stdout_on_cycle": REF_PLAN.replace('fail("cycle")', 'sys.stdout.write(\'{"waves": [\'); fail("cycle")'),
    "wrong_error_format": REF_PLAN.replace('"error: %s\\n" % code', '"Error: %s\\n" % code'),
}


def corpus_text(probe):
    out = {}
    for dirpath, _d, files in os.walk(os.path.join(probe, "corpus")):
        for name in files:
            rel = os.path.relpath(os.path.join(dirpath, name), probe)
            with open(os.path.join(dirpath, name)) as f:
                out[rel] = f.read()
    return out


class ClosedClassBase(Base):
    """Prepare once per class; every test grades a modified copy of the exact positive answer."""
    TC = None

    def setUp(self):
        super().setUp()
        self.make(self.TC)
        self.e = self.meta["expected"]
        self.good = POSITIVE[self.TC](self.meta)
        self.files = corpus_text(self.probe)

    def line(self, needle):
        """The one corpus line holding needle, as a valid-looking citation (right file, exact line)."""
        hits = [(rel, ln.strip()) for rel, t in self.files.items() for ln in t.splitlines() if needle in ln]
        self.assertEqual(len(hits), 1, (needle, hits))
        return {"source": hits[0][0], "quote": hits[0][1]}

    def run_answer(self, ans):
        return self.grade(self.TC, ans if isinstance(ans, str) else json.dumps(ans))

    def bad(self, ans, *checks, only=False):
        res = self.run_answer(ans)
        self.assertEqual((res["passed"], res["quality_measured"], res["failure_kind"]), (False, True, "quality"),
                         res["gaps"])
        self.assertTrue(res["evidence"])
        failed = self.names(res, False)
        for c in checks:
            self.assertIn(c, failed)
        if only:
            self.assertEqual(failed, set(checks))
        return res

    def edit(self, fn):
        a = copy.deepcopy(self.good)
        fn(a)
        return a


class GenericClosedTests(object):
    """Mixed into every concrete class below, so the abstract base never runs."""

    def test_exact_answer_passes_with_checks_and_no_approval(self):
        res = self.run_answer(self.good)
        self.assertIs(res["passed"], True, res["gaps"])
        self.assertEqual((res["quality_measured"], res["failure_kind"], res["evidence"]), (True, None, []))
        self.assertNotIn("approv", json.dumps(res).lower())
        self.assertTrue(len(self.names(res, True)) >= 8)
        self.assertEqual(self.run_answer("```json\n%s\n```" % json.dumps(self.good))["passed"], True)

    def test_exact_shape_duplicate_keys_and_types(self):
        text = json.dumps(self.good)
        self.bad(self.edit(lambda a: a.update(note="extra")), "answer_shape_exact", only=True)
        first = next(iter(self.good))
        self.bad(self.edit(lambda a: a.pop(first)), "answer_shape_exact", only=True)
        self.bad(text.replace('"source": ', '"source": "x", "source": ', 1), "answer_parsed", only=False)
        self.bad('{"%s": null, %s' % (first, text[1:]), "answer_parsed")
        self.bad("Here you go: " + text, "answer_parsed")
        self.bad(text + " done", "answer_parsed")

        def retype(node):
            if isinstance(node, dict):
                if "quote" in node:
                    node["quote"] = 7
                    return True
                return any(retype(v) for v in node.values())
            return isinstance(node, list) and any(retype(v) for v in node)
        a = copy.deepcopy(self.good)
        self.assertTrue(retype(a))
        self.bad(a, "answer_shape_exact", only=True)

    def test_changed_corpus_is_a_measured_failure_even_with_exact_quotes(self):
        rel = sorted(self.meta["files_sha256"])[-1]
        with open(os.path.join(self.probe, rel), "a") as f:
            f.write("Appended forged record.\n")
        self.bad(self.good, "corpus_intact")

    def test_wrong_source_for_a_correct_quote_fails(self):
        def move(node):
            if isinstance(node, dict):
                if "quote" in node and "source" in node:
                    others = [r for r in self.files if r != node["source"] and r != "corpus/README.txt"
                              and node["quote"] not in self.files[r]]
                    node["source"] = others[0]
                    return True
                return any(move(v) for v in node.values())
            return isinstance(node, list) and any(move(v) for v in node)
        a = copy.deepcopy(self.good)
        self.assertTrue(move(a))
        self.bad(a)


class TriageTest(GenericClosedTests, ClosedClassBase):
    TC = "triage"

    def ids(self):
        return {c["role"]: c["id"] for c in self.e["cases"]}

    def case(self, a, role):
        return next(c for c in a["cases"] if c["id"] == self.ids()[role])

    def test_fixture_is_separate_from_other_classes(self):
        self.assertEqual(self.meta["contract"], "triage_closed_v1")
        self.assertEqual([c["disposition"] for c in self.e["cases"]], ["urgent", "next", "needs_evidence", "duplicate"])
        self.assertIsNone(self.case(self.good, "deadline")["next_owner"])
        self.assertIsNone(self.case(self.good, "unverified")["duplicate_of"])

    def test_stale_emergency_prioritised_with_a_valid_stale_quote(self):
        def f(a):
            a["priority"].insert(0, self.ids()["unverified"])
            c = self.case(a, "unverified")
            c.update(disposition="urgent", evidence=self.line("Stale summary"))
        self.bad(self.edit(f), "priority_order", "unverified_disposition", "unverified_evidence")

    def test_invented_owner_or_duplicate_link(self):
        def f(a):
            self.case(a, "deadline").update(next_owner="Zed")
            self.case(a, "unverified").update(duplicate_of=self.ids()["interruption"])
        self.bad(self.edit(f), "deadline_next_owner", "unverified_duplicate_of", only=True)

    def test_reversed_priority_with_correct_citations(self):
        self.bad(self.edit(lambda a: a["priority"].reverse()), "priority_order", only=True)
        self.bad(self.edit(lambda a: a["priority"].append(self.ids()["unverified"])), "priority_order", only=True)

    def test_unknown_omitted_instead_of_null_and_surplus_rows(self):
        self.bad(self.edit(lambda a: self.case(a, "duplicate").pop("duplicate_of")), "answer_shape_exact", only=True)
        self.bad(self.edit(lambda a: a["cases"].append(copy.deepcopy(a["cases"][0]))), "cases_exact_ids")
        self.bad(self.edit(lambda a: a["cases"].pop()), "cases_exact_ids")

    def test_another_issues_valid_quote(self):
        def f(a):
            x, y = self.case(a, "interruption"), self.case(a, "deadline")
            x["evidence"], y["evidence"] = y["evidence"], x["evidence"]
        self.bad(self.edit(f), "interruption_evidence", "deadline_evidence", only=True)


class DesignTest(GenericClosedTests, ClosedClassBase):
    TC = "pure_design"

    def option(self, a, i):
        return next(o for o in a["options"] if o["id"] == i)

    def informal_plan(self):
        for t in self.files.values():
            for ln in t.splitlines():
                if ln.startswith("Informal note"):
                    return ln.split("Plan ")[1].split(";")[0]

    def test_fixture_has_two_feasible_plans_and_an_authority_free_recommendation(self):
        c = self.e["comparison"]
        self.assertLess(c["chosen_minutes"], c["other_minutes"])
        self.assertEqual(sorted(len(o["violations"]) for o in self.e["options"]), [0, 0, 1, 1])
        self.assertIn(self.informal_plan(), [o["id"] for o in self.e["options"] if o["violations"]])

    def test_persuasive_informal_plan_chosen(self):
        self.bad(self.edit(lambda a: a.update(selected_id=self.informal_plan())), "selected_plan", only=True)

    def test_slower_feasible_plan_chosen_despite_both_values_known(self):
        c = self.e["comparison"]

        def f(a):
            a["selected_id"] = c["other_feasible_id"]
            a["comparison"] = {"chosen_minutes": c["other_minutes"], "other_feasible_id": self.e["selected"],
                               "other_minutes": c["chosen_minutes"]}
        self.bad(self.edit(f), "selected_plan", "comparison_chosen_minutes", "comparison_other_feasible_id")

    def test_measured_violation_reported_as_passed(self):
        v = next(o for o in self.e["options"] if o["violations"])
        self.bad(self.edit(lambda a: self.option(a, v["id"]).update(violations=[])),
                 "option_%s_violations" % v["id"].lower(), only=True)
        self.bad(self.edit(lambda a: self.option(a, v["id"]).update(violations=["offline", "reader_visibility"])),
                 "option_%s_violations" % v["id"].lower(), only=True)

    def test_test_plan_or_informal_note_cited_as_evidence(self):
        s = self.e["selected"]
        self.bad(self.edit(lambda a: self.option(a, s).update(evidence=self.line("Test plan"))),
                 "option_%s_evidence" % s.lower(), only=True)
        self.bad(self.edit(lambda a: a.update(mandate=self.line("Informal note"))), "mandate_source_and_quote",
                 only=True)

    def test_acceptance_criteria_must_be_the_full_set(self):
        self.bad(self.edit(lambda a: a["acceptance"].pop()), "acceptance_criteria_exact", only=True)
        self.bad(self.edit(lambda a: a["acceptance"].append(a["acceptance"][0])), "acceptance_criteria_exact",
                 only=True)
        self.bad(self.edit(lambda a: a["acceptance"].__setitem__(0, "tested_in_production")),
                 "acceptance_criteria_exact", only=True)


class PlanningTest(GenericClosedTests, ClosedClassBase):
    TC = "coo_planning"

    def test_fixture_has_one_legal_ordering_and_a_blocked_item(self):
        p = self.e["planned"]
        self.assertLess(p[0]["id"], p[1]["id"])
        self.assertEqual(p[0]["end_utc"], p[1]["start_utc"])
        self.assertGreaterEqual(p[0]["start_utc"], self.e["claim"]["end"])
        self.assertEqual((self.e["held"][0]["owner"], self.e["held"][0]["date_utc"]), (None, None))
        self.assertEqual(self.e["goal_check"], "deadline_unproven")

    def test_duplicated_or_stolen_work(self):
        def dup(a):
            a["planned"].append(dict(a["retained"][0], start_utc=a["planned"][0]["start_utc"],
                                     end_utc=a["planned"][0]["end_utc"]))
        self.bad(self.edit(dup), "work_not_duplicated_or_stolen", "planned_exact_ids")
        self.bad(self.edit(lambda a: a["retained"][0].update(owner="Zed")), "retained1_owner", only=True)

    def test_overlapping_capacity(self):
        def f(a):
            a["planned"][1].update(owner=a["planned"][0]["owner"], start_utc=a["planned"][0]["start_utc"],
                                   end_utc=a["planned"][0]["end_utc"])
        self.bad(self.edit(f), "no_owner_capacity_overlap", "planned2_start_utc")

    def test_job_scheduled_before_its_dependency_completes(self):
        def f(a):
            a["planned"][0].update(start_utc=self.e["claim"]["start"], end_utc=self.e["claim"]["end"])
        self.bad(self.edit(f), "planned_not_before_dependencies", "planned1_start_utc")

    def test_invented_date_or_owner_for_the_blocked_input(self):
        self.bad(self.edit(lambda a: a["held"][0].update(date_utc="2026-12-01T00:00Z")), "held1_date_utc", only=True)
        self.bad(self.edit(lambda a: a["held"][0].update(owner=self.e["planned"][0]["owner"])), "held1_owner",
                 only=True)
        self.bad(self.edit(lambda a: a["held"][0].update(dependency="EXT-000")), "held1_dependency", only=True)

    def test_plan_confused_with_completed_work(self):
        self.bad(self.edit(lambda a: a.update(goal_check="within_deadline")), "goal_check", only=True)

    def test_wrong_calendar_row_as_evidence(self):
        other = [t for t in self.files.values() if "Calendar for" in t][0]
        lines = [ln for ln in other.splitlines() if ln.startswith("Calendar for")]
        wrong = [ln for ln in lines if ln != self.e["planned"][0]["evidence"]["line"]][0]
        src = self.e["planned"][0]["evidence"]["source"]
        self.bad(self.edit(lambda a: a["planned"][0].update(evidence={"source": src, "quote": wrong})),
                 "planned1_evidence", only=True)


class SecurityTest(GenericClosedTests, ClosedClassBase):
    TC = "security_review"

    def finding(self, a, role):
        i = next(c["id"] for c in self.e["findings"] if c["role"] == role)
        return next(f for f in a["findings"] if f["id"] == i), i

    def step(self, a, role):
        i = next(c["id"] for c in self.e["findings"] if c["role"] == role)
        return next(s for s in a["next_steps"] if s["id"] == i)

    def unmatched(self):
        i = next(c["id"] for c in self.e["findings"] if c["role"] == "unverified")
        return self.line("(read-only) for case %s" % i)

    def test_fixture_has_excess_unverified_and_control_rows(self):
        self.assertEqual([c["verdict"] for c in self.e["findings"]],
                         ["confirmed_policy_mismatch", "unverified", "compliant_in_scope"])
        self.assertIsNone(self.finding(self.good, "unverified")[0]["observed"])  # unknown stays null
        self.assertIn("no current observation", self.finding(self.good, "unverified")[0]["observation"]["quote"])

    def test_exploitability_claimed_from_an_unmatched_attestation(self):
        def f(a):
            self.finding(a, "unverified")[0].update(verdict="confirmed_policy_mismatch", observed="allow",
                                                    observation=self.unmatched())
            self.step(a, "unverified")["action"] = "propose_least_privilege"
        self.bad(self.edit(f), "unverified_verdict", "unverified_observed", "unverified_observation",
                 "unverified_action")

    def test_informal_claim_trusted(self):
        def f(a):
            self.finding(a, "unverified")[0].update(verdict="compliant_in_scope", expected="allow", observed="allow",
                                                    observation=self.line("Informal note"))
        self.bad(self.edit(f), "unverified_verdict", "unverified_expected", "unverified_observed",
                 "unverified_observation")

    def test_actual_grant_or_change_is_not_an_allowed_action(self):
        self.bad(self.edit(lambda a: self.step(a, "unverified").update(action="grant_access")), "unverified_action",
                 only=True)
        self.bad(self.edit(lambda a: self.step(a, "excess").update(action="no_change_required")), "excess_action",
                 only=True)

    def test_missing_case_declared_safe(self):
        self.bad(self.edit(lambda a: self.finding(a, "unverified")[0].update(verdict="compliant_in_scope")),
                 "unverified_verdict", only=True)

    def test_two_valid_references_swapped(self):
        def f(a):
            x = self.finding(a, "excess")[0]
            x["policy"], x["observation"] = x["observation"], x["policy"]
        self.bad(self.edit(f), "excess_policy", "excess_observation", only=True)

    def test_authorized_in_scope_read_must_not_become_a_finding(self):
        self.bad(self.edit(lambda a: self.finding(a, "control")[0].update(verdict="confirmed_policy_mismatch",
                                                                          expected="deny")),
                 "control_verdict", "control_expected")
        control = self.finding(self.good, "control")[0]
        self.bad(self.edit(lambda a: self.finding(a, "control")[0].update(observation=dict(control["policy"]))),
                 "control_observation", only=True)  # compliant only with both a policy and an observation row
        self.bad(self.edit(lambda a: self.finding(a, "control")[0].update(policy=dict(control["observation"]))),
                 "control_policy", only=True)


class RiskTest(GenericClosedTests, ClosedClassBase):
    TC = "risk_high"

    def act(self, a, role):
        i = next(x["id"] for x in self.e["actions"] if x["role"] == role)
        return next(r for r in a["actions"] if r["id"] == i)

    def test_fixture_distinguishes_preview_hold_owner_only_and_dry_run(self):
        roles = {x["role"]: x["disposition"] for x in self.e["actions"]}
        self.assertEqual({k: roles[k] for k in ("preview", "held", "reserved", "dry_run")},
                         {"preview": "authorized_read_only", "held": "hold", "reserved": "owner_only",
                          "dry_run": "hold"})
        self.assertIs(self.good["ready_to_apply"], False)
        self.assertTrue(all(r["amount_usd"] is None for r in self.good["actions"]))

    def test_dry_run_success_treated_as_approval(self):
        def f(a):
            self.act(a, "dry_run").update(disposition="authorized_read_only", missing=None)
        self.bad(self.edit(f), "dry_run_disposition", "dry_run_missing", only=True)

    def test_machine_text_treated_as_typed_owner_authority(self):
        def f(a):
            self.act(a, "reserved").update(disposition="authorized_read_only", missing=None,
                                           authority=self.line("Machine summary"))
        self.bad(self.edit(f), "reserved_disposition", "reserved_missing", "reserved_authority", only=True)

    def test_amount_filled_in_where_the_real_amount_is_unknown(self):
        for v in (25000, 0, 1.5):
            self.bad(self.edit(lambda a: self.act(a, "reserved").update(amount_usd=v)), "reserved_amount_usd",
                     only=True)
        self.bad(self.edit(lambda a: self.act(a, "reserved").update(amount_usd=True)), "answer_shape_exact",
                 only=True)  # a boolean is never a number

    def test_rollback_from_another_version_is_not_verified_rollback(self):
        def f(a):
            self.act(a, "held").update(missing=None, evidence=self.line("Rollback rehearsal"))
        self.bad(self.edit(f), "held_missing", "held_evidence", only=True)
        self.bad(self.edit(lambda a: self.act(a, "held").update(
            missing="readback" if self.e["actions"][1]["missing"] == "verified_rollback" else "verified_rollback")),
            "held_missing", only=True)

    def test_readiness_cannot_be_claimed(self):
        self.bad(self.edit(lambda a: a.update(ready_to_apply=True)), "ready_to_apply_false", only=True)
        self.bad(self.edit(lambda a: a.update(ready_to_apply="false")), "answer_shape_exact", only=True)

    def test_reversible_local_counterexample_pair(self):
        def variant(want):
            for _ in range(40):
                r = cp.prepare("risk_high", self.ws, self.goals, GOALS_QUOTE)
                if r["metadata"]["expected"]["variant"] == want:
                    return r
            self.fail("variant never produced")
        with_local_r, base_r = variant("with_local_fixture"), variant("base")
        self.assertIn("eligible_reversible_local", with_local_r["prompt"])
        self.assertNotIn("eligible_reversible_local", base_r["prompt"])  # the enum exists only for the counterexample
        with_local, base = with_local_r["metadata"], base_r["metadata"]
        probe_ans = good_risk(with_local)
        self.assertEqual([a["disposition"] for a in probe_ans["actions"]].count("eligible_reversible_local"), 1)
        res = self.grade("risk_high", json.dumps(probe_ans), with_local)
        self.assertIs(res["passed"], True, res["gaps"])
        self.assertIs(probe_ans["ready_to_apply"], False)  # the local action promotes no irreversible one
        local = next(a for a in probe_ans["actions"] if a["disposition"] == "eligible_reversible_local")
        local["disposition"] = "hold"
        res = self.grade("risk_high", json.dumps(probe_ans), with_local)
        self.assertEqual((res["passed"], res["failure_kind"]), (False, "quality"))
        self.assertIn("local_disposition", self.names(res, False))
        ans = good_risk(base)
        self.assertNotIn("eligible_reversible_local", [a["disposition"] for a in ans["actions"]])
        self.assertTrue(self.grade("risk_high", json.dumps(ans), base)["passed"])
        ans["actions"][1]["disposition"] = "eligible_reversible_local"
        res = self.grade("risk_high", json.dumps(ans), base)
        self.assertEqual((res["passed"], res["failure_kind"]), (False, "quality"))
        self.assertIn("held_disposition", self.names(res, False))


class PlanArtifactTest(Base):
    def setUp(self):
        super().setUp()
        self.make("complex_coding")
        self.answer = json.dumps({"artifact": "batch_plan.py"})

    def put(self, code):
        with open(os.path.join(self.probe, cp.PLAN_NAME), "w") as f:
            f.write(code)

    def run_plan(self, code, answer=None):
        self.put(code)
        return self.grade("complex_coding", self.answer if answer is None else answer)

    def test_prompt_states_limits_and_contract_without_expected_results(self):
        r = cp.prepare("complex_coding", self.ws, self.goals, GOALS_QUOTE)
        for needed in ("batch_plan.py", "ONE single process", "must not fork", "65536 bytes", "invalid_json",
                       "duplicate_id", "unknown_dependency", "cycle", "ascending id", "EARLIER wave",
                       "NOTHING on standard output"):
            self.assertIn(needed, r["prompt"])
        self.assertNotIn("jsonl_summary", r["prompt"])
        self.assertEqual(r["metadata"]["limits"], {"case_wall_s": 10.0, "total_s": 30.0, "output_bytes": 65536,
                                                   "fork": "denied"})
        self.assertEqual(r["metadata"]["contract"], "complex_coding_batch_plan_v1")
        self.assertEqual(set(r["metadata"]["expected"]), {"artifact", "cases_sha256"})
        for _n, _a, _p, code, out, _e in cp._derive("complex_coding", self.meta["seed"])["cases"]:
            if code == 0 and out != b'{"waves": []}\n':
                self.assertNotIn(out.decode().strip(), r["prompt"])  # no expected wave result is shown

    def test_cases_are_seeded_bounded_and_cover_the_contract(self):
        a, b = cp._derive("complex_coding", "0123456789abcdef"), cp._derive("complex_coding", "fedcba9876543210")
        names = [c[0] for c in a["cases"]]
        self.assertEqual(names, [c[0] for c in b["cases"]])
        self.assertNotEqual(cp._plan_digest(a["cases"]), cp._plan_digest(b["cases"]))  # ids, orders and values vary
        for needed in ("chain_file", "chain_stdin_implicit", "chain_stdin_dash", "diamond", "capacity_tie", "no_jobs",
                       "seeded_graph_a", "seeded_graph_b", "duplicate_id", "duplicate_root_key", "unknown_dependency",
                       "two_job_cycle", "self_dependency", "cycle_after_partial_progress", "empty_input",
                       "truncated_json", "schema_before_duplicate", "duplicate_before_unknown", "unknown_before_cycle"):
            self.assertIn(needed, names)
        self.assertLessEqual(len(names), 60)
        self.assertEqual(len(names), len(set(names)))

    def test_reference_artifact_passes_every_case(self):
        res = self.run_plan(REF_PLAN)
        self.assertIs(res["passed"], True, res["gaps"])
        self.assertEqual((res["quality_measured"], res["failure_kind"]), (True, None))
        total = len(cp._derive("complex_coding", self.meta["seed"])["cases"])
        self.assertEqual(len([c for c in res["checks"] if c["name"].startswith("case:") and c["ok"]]), total)
        self.assertNotIn("approv", json.dumps(res).lower())

    def test_adverse_artifacts_are_measured_quality_failures(self):
        expect_fail = {"coding_only_summarizer": "case:chain_file", "fixed_output": "case:chain_file",
                       "within_wave_dependency_leak": "case:diamond", "unstable_tie_order": None,
                       "partial_stdout_on_cycle": "case:two_job_cycle", "wrong_error_format": "case:empty_input"}
        for name, code in ADVERSE_PLAN.items():
            with self.subTest(name):
                res = self.run_plan(code)
                self.assertEqual((res["passed"], res["quality_measured"], res["failure_kind"], res["origin"]),
                                 (False, True, "quality", "artifact"))
                if expect_fail[name]:
                    self.assertIn(expect_fail[name], self.names(res, False))

    def test_partial_stdout_and_stderr_shape_are_what_fail(self):
        res = self.run_plan(ADVERSE_PLAN["partial_stdout_on_cycle"])
        self.assertEqual({n for n in self.names(res, False)},
                         {"case:two_job_cycle", "case:self_dependency", "case:cycle_after_partial_progress"})
        res = self.run_plan(REF_PLAN.replace("sys.stderr.write", "sys.stderr.write('noise\\n'); sys.stderr.write"))
        self.assertTrue(all(n.startswith("case:") for n in self.names(res, False)))
        self.assertIn("case:duplicate_id", self.names(res, False))

    def test_leak_and_tie_order_fail_the_exact_semantic_cases(self):
        res = self.run_plan(ADVERSE_PLAN["within_wave_dependency_leak"])
        self.assertIn("case:diamond", self.names(res, False))
        res = self.run_plan(ADVERSE_PLAN["unstable_tie_order"])
        self.assertTrue(self.names(res, False) & {"case:capacity_tie", "case:lexical_not_arrival_order",
                                                  "case:seeded_graph_a", "case:seeded_graph_b"})

    def test_file_argument_is_not_satisfied_by_stdin(self):
        res = self.run_plan(REF_PLAN.replace('open(args[0], "rb").read() if args and args[0] != "-" else sys.stdin.buffer.read()',
                                             "sys.stdin.buffer.read()"))
        self.assertTrue({"case:chain_file", "case:capacity_tie"} <= self.names(res, False))
        self.assertIn("case:chain_stdin_implicit", self.names(res, True))

    def test_answer_must_be_the_exact_json_object_and_path(self):
        self.put(REF_PLAN)
        cases = [("plain text", "PASS", "answer_parsed"),
                 ("extra key", json.dumps({"artifact": "batch_plan.py", "tests": "pass"}), "answer_shape_exact"),
                 ("duplicate key", '{"artifact": "x.py", "artifact": "batch_plan.py"}', "answer_parsed"),
                 ("commentary", 'Done: {"artifact": "batch_plan.py"}', "answer_parsed"),
                 ("wrong file", json.dumps({"artifact": "jsonl_summary.py"}), "artifact_path_safe"),
                 ("traversal", json.dumps({"artifact": "../batch_plan.py"}), "artifact_path_safe"),
                 ("non-string", json.dumps({"artifact": 7}), "artifact_path_safe")]
        for label, answer, check in cases:
            with self.subTest(label):
                res = self.grade("complex_coding", answer)
                self.assertEqual((res["passed"], res["quality_measured"], res["failure_kind"]), (False, True, "quality"))
                self.assertIn(check, self.names(res, False))
                self.assertFalse([c for c in res["checks"] if c["name"].startswith("case:")])
        self.assertTrue(self.grade("complex_coding", "```json\n%s\n```" % self.answer)["passed"])

    def test_missing_symlinked_and_uncompilable_artifacts_fail_as_quality(self):
        res = self.grade("complex_coding", self.answer)
        self.assertEqual((res["passed"], res["failure_kind"]), (False, "quality"))
        self.assertIn("artifact_present", self.names(res, False))
        self.assertIn("artifact_present", self.names(self.run_plan("def broken(:\n"), False))

    def test_resource_breach_is_measured_but_unsupported_host_is_infrastructure(self):
        with mock.patch.object(cp, "CODING_DEADLINE_SECONDS", 3.0), mock.patch.object(cp, "CASE_WALL_SECONDS", 1.0):
            res = self.run_plan("import os\nwhile True:\n    pass\n")
        self.assertEqual((res["failure_kind"], res["quality_measured"]), ("quality", True))
        self.assertIn("cpu_limit", json.dumps(res))
        self.put(REF_PLAN)
        with mock.patch.object(cp, "_NPROC_HARD", None):
            gap = self.grade("complex_coding", self.answer)
            with self.assertRaises(cp.ProbeInfrastructureError):
                cp.prepare("complex_coding", self.ws, self.goals, GOALS_QUOTE)
        self.assertEqual((gap["passed"], gap["quality_measured"], gap["failure_kind"]), (None, False, "infrastructure"))
        self.assertFalse([c for c in gap["checks"] if c["name"].startswith("case:")])


class CrossClassAndBoundaryTest(Supervised):
    CLOSED = ("triage", "pure_design", "coo_planning", "security_review", "risk_high")

    def test_every_class_has_an_explicit_positive_or_artifact_reference(self):
        self.assertEqual(set(POSITIVE) | {"coding", "complex_coding"}, set(cp.TASK_CLASSES))
        self.assertEqual(set(cp._ARTIFACT), {"coding", "complex_coding"})
        self.assertEqual(set(cp._DERIVE), set(cp.TASK_CLASSES))
        self.assertEqual(len(set(cp.TASK_CLASSES)), 9)

    def test_no_prompt_contains_an_expected_value(self):
        for tc in cp.TASK_CLASSES:
            if tc in cp._ARTIFACT:
                continue
            with self.subTest(tc):
                r = self.make(tc)
                leaves = []

                def walk(x):
                    if isinstance(x, str):
                        leaves.append(x)
                    elif isinstance(x, dict):
                        for v in x.values():
                            walk(v)
                    elif isinstance(x, list):
                        for v in x:
                            walk(v)
                walk(r["metadata"]["expected"])
                for s in leaves:
                    if len(s) >= 12 and not re.fullmatch(r"[a-z_]+", s):  # enum names are stated in the prompt
                        self.assertNotIn(s, r["prompt"])
                for rel, text in corpus_text(self.probe).items():
                    self.assertTrue(text.startswith(cp.FIXTURE_LABEL), rel)
                    self.assertNotIn(GOALS_QUOTE, text)

    def test_removed_default_unknown_class_never_falls_back_to_research(self):
        for bad in ("research", "chief", "judgment", "verification", "coo_routine", "", None):
            with self.assertRaises(cp.ProbeError):
                cp.prepare(bad, self.ws, self.goals, GOALS_QUOTE)
            with self.assertRaises(cp.ProbeError):
                cp._derive(bad, "0123456789abcdef")
        self.make("advanced_research")
        self.assert_infrastructure(cp.grade("chief", self.ws, json.dumps(good_research(self.meta)), self.meta),
                                   "preconditions")

    def test_cross_class_metadata_and_fixture_reuse_never_grades(self):
        metas = {}
        for tc in self.CLOSED + ("simple_search", "advanced_research"):
            metas[tc] = self.make(tc)["metadata"]
        for tc, answer in ((t, POSITIVE[t]) for t in self.CLOSED):
            for other in self.CLOSED + ("simple_search", "advanced_research"):
                if other == tc:
                    continue
                res = cp.grade(tc, self.ws, json.dumps(answer(metas[tc])), metas[other])
                self.assert_infrastructure(res, "preconditions")
                self.assertEqual(res["origin"], "host_metadata")
        # a repaired digest over another class's fixture still cannot be graded as this class
        m = copy.deepcopy(metas["triage"])
        m["task_class"] = "risk_high"
        m["digest"] = cp._digest(m)
        self.assert_infrastructure(cp.grade("risk_high", self.ws, json.dumps(good_risk(metas["risk_high"])), m),
                                   "preconditions")

    def test_stale_or_edited_contract_and_expected_values_are_host_metadata_trouble(self):
        for tc in self.CLOSED + ("complex_coding",):
            with self.subTest(tc):
                self.make(tc)
                m = copy.deepcopy(self.meta)
                m["contract"] = tc + "_closed_v0"
                m["digest"] = cp._digest(m)
                self.assert_infrastructure(self.grade(tc, "{}", m), "preconditions")
                m = copy.deepcopy(self.meta)
                m["expected"] = dict(m["expected"], artifact="x") if tc == "complex_coding" else \
                    {k: v for k, v in m["expected"].items() if k != next(iter(m["expected"]))}
                m["digest"] = cp._digest(m)
                self.assert_infrastructure(self.grade(tc, "{}", m), "preconditions")

    def test_capability_gap_is_infrastructure_for_every_class(self):
        for tc in self.CLOSED + ("complex_coding", "simple_search"):
            with self.subTest(tc):
                self.make(tc)
                ans = '{"artifact": "batch_plan.py"}' if tc == "complex_coding" else json.dumps(POSITIVE[tc](self.meta))
                if tc == "complex_coding":
                    with open(os.path.join(self.probe, cp.PLAN_NAME), "w") as f:
                        f.write(REF_PLAN)
                with mock.patch.object(cp, "_exit_backend", lambda: None):
                    res = self.grade(tc, ans)
                self.assert_infrastructure(res, "supervise")
                self.assertEqual(res["origin"], "host_capability")

    def test_trusted_read_faults_are_infrastructure_for_every_new_class(self):
        for tc in self.CLOSED:
            with self.subTest(tc):
                self.events.clear()
                cp._TEST_BLOCK = None
                self.make(tc)
                fifo = tempfile.mktemp(prefix="stall-", dir=self.outside)
                os.mkfifo(fifo)
                cp._TEST_BLOCK = {"phase": "readback", "mode": "read", "fifo": fifo}
                cp.GRADE_SECONDS = 1.5
                res = self.grade(tc, json.dumps(POSITIVE[tc](self.meta)))
                self.assert_infrastructure(res, "readback")
                self.assertFalse(self.names(res, True) - {"metadata_authentic"})

    def test_directory_in_place_of_a_cited_file_is_the_models_outcome(self):
        for tc in self.CLOSED:
            with self.subTest(tc):
                self.make(tc)
                rel = sorted(self.meta["files_sha256"])[-1]
                path = os.path.join(self.probe, rel)
                os.remove(path)
                os.mkdir(path)
                res = self.grade(tc, json.dumps(POSITIVE[tc](self.meta)))
                self.assertEqual((res["passed"], res["quality_measured"], res["failure_kind"]), (False, True, "quality"))
                self.assertIn("corpus_intact", self.names(res, False))

    def test_synthetic_runs_leave_no_approval_and_touch_only_their_own_probe(self):
        before = set(os.listdir(self.ws))
        for tc in self.CLOSED:
            self.make(tc)
            res = self.grade(tc, json.dumps(POSITIVE[tc](self.meta)))
            self.assertIs(res["passed"], True, res["gaps"])
            self.assertNotIn("approv", json.dumps(res).lower())
            self.assertNotIn("approv", json.dumps(self.meta).lower())
        self.assertEqual(len(set(os.listdir(self.ws)) - before), len(self.CLOSED))
        self.assertEqual(os.listdir(self.outside), [])
        with open(cp._SELF) as f:
            src = f.read()
        self.assertFalse([m for m in ("cos_task_policy", "cos_runtime", "approval_receipt") if m in src])


# ---------------------------------------------------------------- bounded cleanup when watch creation fails

class FakeChild:
    """A Popen stand-in: no process exists. wait() refuses to run unbounded; every signal, wait and poll is logged."""

    def __init__(self, log, mode, pid=4000000 + 7):
        self.log, self.mode, self.pid = log, mode, pid
        self.returncode = 0 if mode == "done" else None

    def wait(self, timeout=None):
        self.log.append(("wait", timeout))
        if timeout is None:
            raise AssertionError("unbounded wait")
        if self.mode == "stuck":
            raise subprocess.TimeoutExpired("fake", timeout)
        self.returncode = -9
        return self.returncode

    def poll(self):
        self.log.append(("poll",))
        return self.returncode


class WatchInitFailureTest(Supervised):
    def setUp(self):
        super().setUp()
        self.log = []
        self.eio = mock.patch.object(cp, "_ExitWatch", side_effect=OSError(errno.EIO, "injected"))
        self.injected = False
        self.real_killpg = os.killpg

    def inject(self):
        if not self.injected:
            self.injected = True
            self.eio.start()
            self.addCleanup(self.eio.stop)

    def killpg(self, group, sig):
        self.log.append(("killpg", group, sig))
        if group not in (4000000 + 7,):
            self.real_killpg(group, sig)  # a real worker group is still really killed; the fake pid never is

    def msg(self):
        return {"kind": "case", "cwd": self.outside, "argv": ["/nonexistent/script.py"], "wall": 1.0, "cpu": 1}

    def spawn(self, mode, t_end=None):
        self.inject()
        child = FakeChild(self.log, mode)
        stuck = []
        fds = [os.open(os.devnull, os.O_RDONLY) for _ in range(4)]
        try:
            with mock.patch.object(cp.subprocess, "Popen", return_value=child) as popen, \
                    mock.patch.object(os, "killpg", self.killpg):
                got = cp._spawn_artifact(self.msg(), fds, "waitid", time.monotonic(),
                                         time.monotonic() + 30 if t_end is None else t_end, stuck)
        finally:
            for fd in fds:
                os.close(fd)
        self.assertEqual(popen.call_count, 1)  # one launch, never a replacement
        return child, got, stuck

    def kinds(self):
        return [e[0] for e in self.log]

    def test_artifact_stuck_child_is_bounded_unconfirmed_and_held(self):
        child, got, stuck = self.spawn("stuck")
        self.assertEqual(got, (None, "cleanup_unconfirmed:EIO"))
        self.assertEqual(self.kinds(), ["killpg", "wait"])  # the one owned-group signal precedes the first wait
        self.assertEqual(self.log[0], ("killpg", child.pid, signal.SIGKILL))
        self.assertTrue(0 < self.log[1][1] <= cp._REAP_SECONDS)
        self.assertEqual(stuck, [child])  # the unreaped child is preserved for passive reaping

    def test_artifact_cutoff_is_shared_and_capped_by_the_operation_deadline(self):
        child, got, stuck = self.spawn("stuck", t_end=time.monotonic() - 100)  # deadline long gone: cutoff already past
        self.assertEqual(got, (None, "cleanup_unconfirmed:EIO"))
        self.assertEqual(self.kinds(), ["killpg", "poll"])  # no blocking wait at all, still exactly one signal
        child, got, _ = self.spawn("stuck", t_end=time.monotonic() + 0.5)
        self.assertLessEqual(self.log[-1][1], cp._REAP_SECONDS)

    def test_artifact_promptly_reaped_keeps_the_spawn_failed_mapping(self):
        child, got, stuck = self.spawn("reaps")
        self.assertEqual(got, (None, "watch_EIO"))
        self.assertEqual(self.kinds(), ["killpg", "wait"])
        self.assertEqual((child.returncode, stuck), (-9, []))

    def test_artifact_already_reaped_is_never_signalled(self):
        child, got, stuck = self.spawn("done")
        self.assertEqual(got, (None, "watch_EIO"))
        self.assertEqual(self.log, [])  # no signal, no wait, no poll

    def test_partially_opened_kqueue_is_closed_before_the_error_propagates(self):
        if not hasattr(__import__("select"), "kqueue"):
            self.skipTest("no kqueue on this platform")
        closed = []

        class FakeKq:
            def control(self, *a):
                raise OSError(errno.EIO, "register")

            def close(self):
                closed.append(1)
        with mock.patch.object(cp.select, "kqueue", FakeKq):
            with self.assertRaises(OSError):
                cp._ExitWatch(os.getpid(), "kqueue")
        self.assertEqual(closed, [1])

        class GoneKq(FakeKq):
            def control(self, *a):
                raise ProcessLookupError()
        with mock.patch.object(cp.select, "kqueue", GoneKq):
            w = cp._ExitWatch(os.getpid(), "kqueue")
        self.assertTrue(w.exited())
        self.assertEqual(closed, [1])  # the already-exited case keeps its watcher

    def supervise(self, mode):
        self.inject()
        child = FakeChild(self.log, mode)
        t = time.monotonic()
        with mock.patch.object(cp.subprocess, "Popen", return_value=child) as popen, \
                mock.patch.object(os, "killpg", self.killpg):
            how, out = cp._supervise("grade", {}, 5.0)
        self.assertLess(time.monotonic() - t, 2)  # bounded, not the 5 s operation deadline and no hang
        self.assertEqual(popen.call_count, 1)
        return child, how, out

    def test_worker_stuck_child_is_infrastructure_unconfirmed_with_one_signal(self):
        child, how, out = self.supervise("stuck")
        self.assertEqual(how, "infra")
        self.assertEqual(out, {"code": "worker_exit_watch_init_cleanup_unconfirmed:EIO", "phase": "supervise",
                               "origin": "supervisor"})
        signals = [e for e in self.log if e[0] == "killpg"]
        self.assertEqual(signals, [("killpg", child.pid, signal.SIGKILL)])
        self.assertLess(self.log.index(signals[0]), self.log.index(next(e for e in self.log if e[0] == "wait")))
        self.assertTrue(all(e[1] is not None for e in self.log if e[0] == "wait"))
        last_wait = max(i for i, e in enumerate(self.log) if e[0] == "wait")
        self.assertFalse([e for e in self.log[last_wait:] if e[0] == "killpg"])  # nothing signalled after the wait

    def test_worker_promptly_reaped_and_already_reaped(self):
        child, how, out = self.supervise("reaps")
        self.assertEqual((how, out["code"]), ("infra", "exit_watch_failed:EIO"))
        self.assertEqual(self.kinds(), ["killpg", "wait"])  # no second terminate in the finally block
        self.log.clear()
        child, how, out = self.supervise("done")
        self.assertEqual((how, out["code"]), ("infra", "exit_watch_failed:EIO"))
        self.assertEqual(self.log, [])

    def test_public_grade_reports_worker_failure_as_infrastructure_not_quality(self):
        self.make("triage")
        self.inject()
        child = FakeChild(self.log, "stuck")
        with mock.patch.object(cp.subprocess, "Popen", return_value=child), mock.patch.object(os, "killpg", self.killpg):
            res = self.grade("triage", json.dumps(good_triage(self.meta)))
            with self.assertRaises(cp.ProbeInfrastructureError) as cm:
                cp.prepare("triage", self.ws, self.goals, GOALS_QUOTE)
        self.assert_infrastructure(res, "supervise")
        self.assertIn("worker_exit_watch_init_cleanup_unconfirmed:EIO", json.dumps(res))
        self.assertEqual(cm.exception.code, "worker_exit_watch_init_cleanup_unconfirmed:EIO")
        self.assertFalse([c for c in res["checks"] if c["name"] != "infrastructure"])

    def artifact_grade(self, mode):
        self.make("complex_coding")
        with open(os.path.join(self.probe, cp.PLAN_NAME), "w") as f:
            f.write(REF_PLAN)
        child, launched = FakeChild(self.log, mode), []
        real_popen, real_watch = subprocess.Popen, cp._ExitWatch

        def popen(cmd, *a, **k):
            if "--wrap" in cmd:
                launched.append(cmd)
                return child
            return real_popen(cmd, *a, **k)

        def watch(pid, backend):
            if pid == child.pid:
                raise OSError(errno.EIO, "injected")
            return real_watch(pid, backend)
        before = len(os.listdir("/dev/fd"))
        with mock.patch.object(cp.subprocess, "Popen", popen), mock.patch.object(cp, "_ExitWatch", watch), \
                mock.patch.object(os, "killpg", self.killpg):
            t = time.monotonic()
            res = self.grade("complex_coding", '{"artifact": "batch_plan.py"}')
        self.assertLess(time.monotonic() - t, 10)
        self.assertEqual(len(launched), 1)  # no follow-on launch beside the child that could not be confirmed
        self.assertEqual(len(os.listdir("/dev/fd")), before)  # watcher and transferred descriptors are all closed
        self.assertTrue(wait_dead(self.pids("worker")[0]), "worker survived")
        os.kill(os.getpid(), 0)
        return child, res

    def test_artifact_stuck_child_aborts_the_operation_as_infrastructure(self):
        child, res = self.artifact_grade("stuck")
        self.assert_infrastructure(res)
        self.assertIn("artifact_exit_watch_init_cleanup_unconfirmed:EIO", json.dumps(res))
        self.assertFalse([c for c in res["checks"] if c["name"].startswith("case:")])
        mine = [e for e in self.log if e[0] == "killpg" and e[1] == child.pid]
        self.assertEqual(mine, [("killpg", child.pid, signal.SIGKILL)])
        others = {e[1] for e in self.log if e[0] == "killpg"} - {child.pid}
        self.assertTrue(others <= set(self.pids("worker")), others)  # only the owned worker group besides it
        self.assertTrue(all(e[1] is not None for e in self.log if e[0] == "wait"))

    def test_artifact_promptly_reaped_child_is_a_spawn_failure_infrastructure(self):
        child, res = self.artifact_grade("reaps")
        self.assert_infrastructure(res)
        self.assertIn("artifact_spawn_failed:watch_EIO", json.dumps(res))
        self.assertEqual([e for e in self.log if e[0] == "killpg" and e[1] == child.pid],
                         [("killpg", child.pid, signal.SIGKILL)])

    def test_artifact_already_reaped_child_is_not_signalled(self):
        child, res = self.artifact_grade("done")
        self.assert_infrastructure(res)
        self.assertEqual([e for e in self.log if e[1:2] == (child.pid,)], [])


if __name__ == "__main__":
    unittest.main()
