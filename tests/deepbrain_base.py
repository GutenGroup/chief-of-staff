import argparse
import io
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import textwrap
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault('CLAUDE_PLUGIN_ROOT', str(PLUGIN_ROOT))
for _d in ('bin/deepbrain', 'hooks', 'scripts'):
    if str(PLUGIN_ROOT / _d) not in sys.path:
        sys.path.insert(0, str(PLUGIN_ROOT / _d))

import db
import dbbuild
import dbfile
import dbsearch
import dbsetup
import dbshare
import dblib
import deepbrain_prompt_search
import deepbrain_session_end
import deepbrain_session_start


class DeepBrainTestCase(unittest.TestCase):
    def setUp(self):
        self._env_backup = dict(os.environ)

        self.tmpdir = Path(tempfile.mkdtemp())
        self.home = self.tmpdir / "home"
        self.home.mkdir(parents=True, exist_ok=True)

        self.dropbox = self.home / "Dropbox-Fake"
        self.dropbox.mkdir(parents=True, exist_ok=True)

        os.environ["HOME"] = str(self.home)
        os.environ["DEEP_BRAIN_DROPBOX"] = str(self.dropbox)
        os.environ["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        os.environ["DEEP_BRAIN_NO_LAUNCHD"] = "1"

        self.home_patch = mock.patch("pathlib.Path.home", return_value=self.home)
        self.home_patch.start()
        self.addCleanup(self.home_patch.stop)

        self.platform_patch = mock.patch("platform.system", return_value="Darwin")
        self.platform_patch.start()
        self.addCleanup(self.platform_patch.stop)

        def fake_which(cmd, path=None):
            if cmd == "python3":
                return "/usr/bin/python3"
            if cmd == "claude":
                return "/usr/local/bin/claude"
            return None

        self.which_patch = mock.patch("shutil.which", side_effect=fake_which)
        self.which_patch.start()
        self.addCleanup(self.which_patch.stop)

    def tearDown(self):
        for k, v in self._env_backup.items():
            os.environ[k] = v
        for k in list(os.environ.keys()):
            if k not in self._env_backup:
                del os.environ[k]

        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def make_args(self, **kwargs):
        return argparse.Namespace(**kwargs)

    def capture_stdout(self, func, *args, **kwargs):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            rc = func(*args, **kwargs)
        return rc, out.getvalue()

    def capture_stderr(self, func, *args, **kwargs):
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            rc = func(*args, **kwargs)
        return rc, err.getvalue()

    def run_main(self, module, stdin_data=None):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            if stdin_data is not None:
                with mock.patch("sys.stdin", io.StringIO(stdin_data)):
                    with self.assertRaises(SystemExit) as cm:
                        module.main()
            else:
                with self.assertRaises(SystemExit) as cm:
                    module.main()
        return out.getvalue(), cm.exception.code

    def run_setup(self, **kwargs):
        defaults = {
            "owner": "Alex",
            "company": ["Acme Co"],
            "north_star": "Build useful things.",
            "first_client": None,
            "apply": True,
            "hooks": False,
            "jobs": False,
            "claude_md": False,
        }
        defaults.update(kwargs)
        return dbsetup.run_setup(self.make_args(**defaults))

    def run_plan(self, **kwargs):
        defaults = {
            "owner": "Alex",
            "company": ["Acme Co"],
            "north_star": "Build useful things.",
            "first_client": None,
            "hooks": False,
            "jobs": False,
            "claude_md": False,
        }
        defaults.update(kwargs)
        return dbsetup.run_plan(self.make_args(**defaults))

    def snapshot_tree(self, root, ignore_names=None):
        ignore = set(ignore_names or ())
        entries = {}
        root = Path(root)
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            parts = rel.split("/")
            if any(part in ignore for part in parts):
                continue
            try:
                entries[rel] = p.read_text(encoding="utf-8")
            except Exception:
                entries[rel] = None
        return entries

    def age_item(self, path):
        os.utime(str(path), (0, 0))

    def install_stub_filer(self):
        stub = self.tmpdir / "stub_filer.py"
        stub.write_text(
            textwrap.dedent(
                r'''
                import os
                import re
                import sys
                from datetime import datetime, timezone
                from pathlib import Path

                def read_frontmatter(path):
                    if not path.exists():
                        return {}, ""
                    text = path.read_text(encoding="utf-8")
                    if text.startswith("---"):
                        parts = text.split("---", 2)
                        if len(parts) >= 3:
                            fm = {}
                            for line in parts[1].splitlines():
                                if ":" in line:
                                    k, v = line.split(":", 1)
                                    fm[k.strip()] = v.strip()
                            return fm, parts[2].lstrip("\n")
                    return {}, text

                def write_frontmatter(path, fm, body):
                    lines = ["---"]
                    for k, v in fm.items():
                        lines.append(k + ": " + v)
                    lines.append("---")
                    lines.append(body.rstrip())
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

                prompt = sys.argv[-1]
                m = re.search(r"BRAIN ROOT:\s*(.+)", prompt)
                brain_root = Path(m.group(1).strip()) if m else Path.home()
                m = re.search(r"AREA:\s*(.+)", prompt)
                area_name = m.group(1).strip() if m else "Personal"
                m = re.search(r"INBOX ITEM:\s*(.+)", prompt)
                item_name = m.group(1).strip() if m else "item.md"

                if area_name == "Personal":
                    area_path = brain_root / "Personal"
                else:
                    area_path = brain_root / area_name

                item_path = area_path / "Inbox" / item_name
                item_text = item_path.read_text(encoding="utf-8") if item_path.exists() else ""

                if "FAIL" in item_text:
                    sys.exit(1)

                client = "General"
                topic = "item"
                typ = "notes"
                decision = "Filed item"
                for line in item_text.splitlines():
                    if line.startswith("Client:"):
                        client = line.split(":", 1)[1].strip()
                    elif line.startswith("Topic:"):
                        topic = line.split(":", 1)[1].strip()
                    elif line.startswith("Type:"):
                        typ = line.split(":", 1)[1].strip()
                    elif line.startswith("Decision:"):
                        decision = line.split(":", 1)[1].strip()

                today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                slug = re.sub(r"[^\w]+", "-", topic.lower()).strip("-")[:20] or "item"
                dest_dir = area_path / "Clients" / client / typ
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest = dest_dir / (today + "-" + slug + ".md")
                ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                write_frontmatter(
                    dest,
                    {"type": typ, "entity": client, "timestamp": ts},
                    "# " + topic + "\n\n" + item_text + "\n",
                )

                dec = area_path / "DECISIONS.md"
                if dec.exists():
                    fm2, body2 = read_frontmatter(dec)
                    line = "- " + today + ": " + decision + ". Why: from inbox"
                    write_frontmatter(dec, fm2, line + "\n" + body2)

                rel = area_name + "/Clients/" + client + "/" + typ + "/" + dest.name
                print("FILED: " + rel)
                '''
            ).lstrip(),
            encoding="utf-8",
        )
        os.environ["DEEP_BRAIN_CLAUDE"] = (
            shlex.quote(sys.executable) + " " + shlex.quote(str(stub))
        )
        return stub
