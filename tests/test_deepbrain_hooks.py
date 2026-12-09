import json
import os
import subprocess
from pathlib import Path

from deepbrain_base import DeepBrainTestCase

import dblib
import deepbrain_prompt_search as prompt_search
import deepbrain_session_end as session_end
import deepbrain_session_start as session_start


class TestHooks(DeepBrainTestCase):
    def setUp(self):
        super().setUp()
        self.run_setup(company=["Acme Co"], hooks=True, claude_md=True)

    def _run_hook_subprocess(self, event_name, stdin_data=None, cwd="/"):
        hooks_path = dblib.plugin_root() / "hooks" / "hooks.json"
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
        event_value = data["hooks"][event_name]
        self.assertIsInstance(event_value, list, msg=f"{event_name} must be a list")
        self.assertTrue(event_value, msg=f"{event_name} is empty")
        self.assertIn("hooks", event_value[0], msg=f"{event_name} item missing hooks")
        hook_def = None
        for item in event_value:
            for h in item.get("hooks", []):
                if any("deepbrain_" in str(x) for x in h.get("args", [])):
                    hook_def = h
        self.assertIsNotNone(hook_def, msg=f"{event_name} has no Deep Brain hook")
        self.assertEqual(hook_def.get("type"), "command")
        self.assertIn("command", hook_def)
        self.assertIn("args", hook_def)
        self.assertIsInstance(hook_def["args"], list)
        cmd = [hook_def["command"]] + [
            arg.replace("${CLAUDE_PLUGIN_ROOT}", str(dblib.plugin_root()))
            for arg in hook_def["args"]
        ]
        env = os.environ.copy()
        env["CLAUDE_PLUGIN_ROOT"] = str(dblib.plugin_root())
        return subprocess.run(
            cmd,
            input=stdin_data,
            capture_output=True,
            text=True,
            cwd=cwd,
            env=env,
            timeout=hook_def.get("timeout", 10),
        )

    def test_hooks_json_schema(self):
        hooks_path = dblib.plugin_root() / "hooks" / "hooks.json"
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
        self.assertIn("hooks", data)
        for event_name, event_value in data["hooks"].items():
            self.assertIsInstance(
                event_value, list, msg=f"{event_name} must be a list"
            )
            for item in event_value:
                self.assertIn("hooks", item, msg=f"{event_name} item missing hooks")
                self.assertIsInstance(item["hooks"], list)
                for hook in item["hooks"]:
                    self.assertIn("type", hook)
                    self.assertIn("command", hook)
                    self.assertIn("args", hook)
                    self.assertIsInstance(hook["args"], list)

    def test_session_start_lists_start_here_and_rules(self):
        out, code = self.run_main(session_start)
        self.assertEqual(code, 0)
        self.assertIn("START_HERE:", out)
        self.assertIn("RULES:", out)
        self.assertIn("Write rule:", out)
        self.assertIn("Read rule:", out)
        self.assertIn("Share rule:", out)

    def test_session_start_refreshes_symlink(self):
        dblib.plugin_symlink().unlink()
        self.assertFalse(dblib.plugin_symlink().exists())
        self.run_main(session_start)
        self.assertTrue(dblib.plugin_symlink().is_symlink())

    def test_session_start_without_start_here(self):
        root = Path(dblib.default_brain_root())
        for area in (root / "Personal", root / "Acme Co"):
            (area / "START_HERE.md").unlink()

        out, code = self.run_main(session_start)
        self.assertEqual(code, 0)
        self.assertNotIn("START_HERE:", out)

    def test_prompt_hook_output(self):
        root = Path(dblib.default_brain_root())
        dec = root / "Personal" / "DECISIONS.md"
        fm, body = dblib.read_frontmatter(dec)
        dblib.write_frontmatter(
            dec,
            fm,
            "- 2024-01-15: Approved the roadmap. Why: strategy.\n" + body,
        )

        stdin = json.dumps({"prompt": "What was the roadmap decision?"})
        out, code = self.run_main(prompt_search, stdin)
        self.assertEqual(code, 0)
        self.assertIn("Approved the roadmap", out)

    def test_prompt_hook_skips_short_prompt(self):
        stdin = json.dumps({"prompt": "hi"})
        out, code = self.run_main(prompt_search, stdin)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "")

    def test_session_end_stages_when_six_user_turns(self):
        root = Path(dblib.default_brain_root())
        transcript = self.tmpdir / "transcript.jsonl"
        lines = []
        for i in range(6):
            lines.append(json.dumps({"role": "user", "content": f"msg {i}"}))
            lines.append(json.dumps({"role": "assistant", "content": f"reply {i}"}))
        transcript.write_text("\n".join(lines), encoding="utf-8")

        stdin = json.dumps({"transcript_path": str(transcript), "session_id": "abc12345xyz"})
        self.run_main(session_end, stdin)

        inbox = root / "Personal" / "Inbox"
        matches = list(inbox.glob("session-*.md"))
        self.assertEqual(len(matches), 1)
        content = matches[0].read_text(encoding="utf-8")
        self.assertIn("msg 0", content)
        self.assertIn("reply 0", content)

    def test_session_end_does_not_stage_below_six_turns(self):
        root = Path(dblib.default_brain_root())
        transcript = self.tmpdir / "transcript.jsonl"
        lines = []
        for i in range(5):
            lines.append(json.dumps({"role": "user", "content": f"msg {i}"}))
            lines.append(json.dumps({"role": "assistant", "content": f"reply {i}"}))
        transcript.write_text("\n".join(lines), encoding="utf-8")

        stdin = json.dumps({"transcript_path": str(transcript), "session_id": "abc123"})
        self.run_main(session_end, stdin)

        matches = list((root / "Personal" / "Inbox").glob("session-*.md"))
        self.assertEqual(len(matches), 0)

    def test_session_end_goes_to_personal_not_company(self):
        root = Path(dblib.default_brain_root())
        transcript = self.tmpdir / "transcript.jsonl"
        lines = [json.dumps({"role": "user", "content": "hello"}) for _ in range(6)]
        transcript.write_text("\n".join(lines), encoding="utf-8")

        stdin = json.dumps({"transcript_path": str(transcript), "session_id": "x"})
        self.run_main(session_end, stdin)

        self.assertTrue(list((root / "Personal" / "Inbox").glob("session-*.md")))
        self.assertFalse(list((root / "Acme Co" / "Inbox").glob("session-*.md")))

    def test_hooks_exit_zero_on_garbage_stdin(self):
        for module in (prompt_search, session_end):
            out, code = self.run_main(module, "this is not valid json {{{")
            self.assertEqual(code, 0, msg=f"{module.__name__} failed to fail open")

        out, code = self.run_main(session_start)
        self.assertEqual(code, 0)

    def test_session_start_hook_subprocess(self):
        result = self._run_hook_subprocess("SessionStart", cwd="/")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Write rule:", result.stdout)
        self.assertEqual(result.stdout.count("START_HERE:"), 2)

    def test_prompt_search_hook_subprocess(self):
        root = Path(dblib.default_brain_root())
        dec = root / "Personal" / "DECISIONS.md"
        fm, body = dblib.read_frontmatter(dec)
        dblib.write_frontmatter(
            dec,
            fm,
            "- 2024-01-15: Approved the roadmap. Why: strategy.\n" + body,
        )
        stdin = json.dumps({"prompt": "What was the roadmap decision?"})
        result = self._run_hook_subprocess("UserPromptSubmit", stdin_data=stdin, cwd="/")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Approved the roadmap", result.stdout)

    def test_session_end_hook_subprocess(self):
        root = Path(dblib.default_brain_root())
        transcript = self.tmpdir / "transcript.jsonl"
        lines = []
        for i in range(6):
            lines.append(json.dumps({"role": "user", "content": f"msg {i}"}))
            lines.append(json.dumps({"role": "assistant", "content": f"reply {i}"}))
        transcript.write_text("\n".join(lines), encoding="utf-8")
        stdin = json.dumps({"transcript_path": str(transcript), "session_id": "abc12345xyz"})
        result = self._run_hook_subprocess("SessionEnd", stdin_data=stdin, cwd="/")
        self.assertEqual(result.returncode, 0)
        matches = list((root / "Personal" / "Inbox").glob("session-*.md"))
        self.assertEqual(len(matches), 1)
        content = matches[0].read_text(encoding="utf-8")
        self.assertIn("msg 0", content)
        self.assertIn("reply 0", content)

    def test_session_start_inert_without_config(self):
        dblib.config_path().unlink()
        out, code = self.run_main(session_start)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "")

    def test_session_start_inert_with_hooks_false(self):
        self.run_setup(company=["Acme Co"], hooks=False, claude_md=False)
        out, code = self.run_main(session_start)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "")

    def test_prompt_search_inert_without_config(self):
        dblib.config_path().unlink()
        stdin = json.dumps({"prompt": "What was the roadmap decision?"})
        out, code = self.run_main(prompt_search, stdin)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "")

    def test_prompt_search_inert_with_hooks_false(self):
        self.run_setup(company=["Acme Co"], hooks=False, claude_md=False)
        stdin = json.dumps({"prompt": "What was the roadmap decision?"})
        out, code = self.run_main(prompt_search, stdin)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "")

    def test_session_end_inert_without_config(self):
        dblib.config_path().unlink()
        transcript = self.tmpdir / "transcript.jsonl"
        lines = [json.dumps({"role": "user", "content": "x"}) for _ in range(6)]
        transcript.write_text("\n".join(lines), encoding="utf-8")
        stdin = json.dumps({"transcript_path": str(transcript), "session_id": "x"})
        self.run_main(session_end, stdin)
        self.assertEqual(
            len(list((Path(dblib.default_brain_root()) / "Personal" / "Inbox").glob("session-*.md"))),
            0,
        )

    def test_session_end_inert_with_hooks_false(self):
        self.run_setup(company=["Acme Co"], hooks=False, claude_md=False)
        transcript = self.tmpdir / "transcript.jsonl"
        lines = [json.dumps({"role": "user", "content": "x"}) for _ in range(6)]
        transcript.write_text("\n".join(lines), encoding="utf-8")
        stdin = json.dumps({"transcript_path": str(transcript), "session_id": "x"})
        self.run_main(session_end, stdin)
        self.assertEqual(
            len(list((Path(dblib.default_brain_root()) / "Personal" / "Inbox").glob("session-*.md"))),
            0,
        )
