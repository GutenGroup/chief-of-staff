"""Cold local installs: no other provider's installation or checkout is required."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

REPO = Path(__file__).resolve().parents[1]


class NeutralInstallTest(unittest.TestCase):
    def test_custom_xdg_paths_remain_resolved_in_clean_scheduler_environment(self):
        custom=self.home/'custom-config'
        installing=dict(self.env,XDG_CONFIG_HOME=str(custom))
        self.run_cmd(sys.executable,REPO/'bin/cos_install.py','--surface','codex','--yes',env=installing)
        config=custom/'chief-of-staff/config.yaml'
        scheduled=dict(self.env,COS_CONFIG=str(config))
        observed=self.inspect(scheduled)
        self.assertEqual(observed['runtime'],str(custom/'chief-of-staff/runtime'))
        self.assertEqual(observed['state'],str(custom/'chief-of-staff/state/codex'))
        self.assertEqual(observed['coordination'],str(custom/'chief-of-staff/coordination'))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.env = dict(os.environ, HOME=str(self.home), COS_NO_LAUNCHD="1", COS_NO_KNOWLEDGE_TEST="1",
                        PYTHONDONTWRITEBYTECODE="1")
        for key in ("COS_CONFIG", "COS_DATA_ROOT", "COS_OVERLAY", "COS_SURFACE", "XDG_CONFIG_HOME", "CODEX_HOME"):
            self.env.pop(key, None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cmd(self, *args, rc=0, env=None):
        p = subprocess.run([str(a) for a in args], env=env or self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, rc, p.stdout + p.stderr)
        return p.stdout

    def inspect(self, env=None):
        code = ("import json,sys;sys.path.insert(0,sys.argv[1]);import cosconfig as C;"
                "print(json.dumps({'config':C.config_path(),'primary':C.PRIMARY_SURFACE,'enabled':C.ENABLED_SURFACES,"
                "'surface':C.SURFACE,'state':C.STATE,'root':C.ROOT,'runtime':C.RUNTIME,'coordination':C.COORDINATION}))")
        return json.loads(self.run_cmd(sys.executable, "-S", "-c", code, REPO / "bin", env=env))

    def test_known_legacy_launcher_moves_to_new_runtime_but_custom_launcher_is_preserved(self):
        cache=self.home/'.claude/plugins/cache/chief-of-staff/chief-of-staff/1.7.0'
        (cache/'.claude-plugin').mkdir(parents=True);(cache/'bin').mkdir()
        (cache/'.claude-plugin/plugin.json').write_text('{"name":"chief-of-staff","version":"1.7.0"}')
        (cache/'bin/cos.py').write_text('# old installed entrypoint\n')
        legacy=self.home/'.claude/chief-of-staff';legacy.symlink_to(cache)
        command=self.home/'.local/bin/cos';command.parent.mkdir(parents=True);command.symlink_to(legacy/'bin/cos.py')
        self.run_cmd(sys.executable,REPO/'bin/cos_install.py','--surface','claude','--yes')
        runtime=self.home/'.config/chief-of-staff/runtime'
        self.assertEqual(command.resolve(),(runtime/'bin/cos.py').resolve())
        self.assertEqual(legacy.resolve(),runtime.resolve())
        self.assertTrue((cache/'bin/cos.py').is_file())
        command.unlink();command.write_text('# owner custom launcher\n')
        self.run_cmd(sys.executable,REPO/'bin/cos_install.py','--surface','claude','--yes')
        self.assertFalse(command.is_symlink())
        self.assertEqual(command.read_text(),'# owner custom launcher\n')

    def test_custom_symlinks_and_directories_are_preserved_and_effective_path_reported(self):
        custom = self.home/'custom/cos.py'
        custom.parent.mkdir();custom.write_text('# owner command\n')
        command = self.home/'.local/bin/cos';command.parent.mkdir(parents=True);command.symlink_to(custom)
        legacy = self.home/'.claude/chief-of-staff';legacy.mkdir(parents=True)
        (legacy/'owner.txt').write_text('keep')
        output = self.run_cmd(sys.executable,REPO/'bin/cos_install.py','--surface','claude','--yes')
        self.assertEqual(command.resolve(),custom.resolve())
        self.assertEqual((legacy/'owner.txt').read_text(),'keep')
        self.assertIn('"status": "preserved_custom"', output)
        self.assertIn(str(custom.resolve()),output)

    def test_direct_cache_launcher_migrates_and_unmanaged_checkout_does_not(self):
        cache = self.home/'.claude/plugins/cache/market/chief-of-staff/1.7.0'
        (cache/'.claude-plugin').mkdir(parents=True);(cache/'bin').mkdir()
        (cache/'.claude-plugin/plugin.json').write_text('{"name":"chief-of-staff","version":"1.7.0"}')
        old = cache/'bin/cos.py';old.write_text('# old bytes\n')
        command = self.home/'.local/bin/cos';command.parent.mkdir(parents=True);command.symlink_to(old)
        output=self.run_cmd(sys.executable,REPO/'bin/cos_install.py','--surface','codex','--yes')
        self.assertEqual(command.resolve(),(self.home/'.config/chief-of-staff/runtime/bin/cos.py').resolve())
        self.assertEqual(old.read_text(),'# old bytes\n')
        self.assertIn('migrated_managed_legacy',output)
        command.unlink()
        outside=self.home/'checkout';shutil.copytree(cache,outside);command.symlink_to(outside/'bin/cos.py')
        self.run_cmd(sys.executable,REPO/'bin/cos_install.py','--surface','codex','--yes')
        self.assertEqual(command.resolve(),(outside/'bin/cos.py').resolve())

    def test_custom_self_and_cyclic_symlinks_are_preserved(self):
        command=self.home/'.local/bin/cos';command.parent.mkdir(parents=True)
        command.symlink_to(command)
        legacy=self.home/'.claude/chief-of-staff';legacy.parent.mkdir(parents=True)
        other=self.home/'.claude/custom-cycle';legacy.symlink_to(other);other.symlink_to(legacy)
        before=[os.readlink(p) for p in (command,legacy,other)]
        output=self.run_cmd(sys.executable,REPO/'bin/cos_install.py','--surface','claude','--yes')
        self.assertEqual([os.readlink(p) for p in (command,legacy,other)],before)
        self.assertIn('"status": "preserved_custom"',output)
        self.assertIn('"effectivePath": null',output)

    def test_config_precedence_explicit_neutral_legacy(self):
        legacy = self.home / ".claude/cos-config.yaml"
        legacy.parent.mkdir()
        legacy.write_text('owner_name: "Legacy"\ndata_root: ~/legacy\n')
        old = self.inspect()
        self.assertEqual(old["config"], str(legacy))
        self.assertEqual(old["state"], str(self.home / ".claude/needs-input"))
        neutral = self.home / ".config/chief-of-staff/config.yaml"
        neutral.parent.mkdir(parents=True)
        neutral.write_text("data_root: ~/neutral\nprimary_surface: codex\nenabled_surfaces: [codex]\n")
        self.assertEqual(self.inspect()["primary"], "codex")
        explicit = self.home / "explicit.yaml"
        explicit.write_text("data_root: ~/explicit\n")
        env = dict(self.env, COS_CONFIG=str(explicit))
        self.assertEqual(self.inspect(env)["config"], str(explicit))
        self.assertEqual(self.inspect(env)["root"], str(self.home / "explicit"))

    def test_four_cold_provider_modes_and_idempotent_shared_records(self):
        modes = [("claude", "claude"), ("codex", "codex"),
                 ("claude", "claude,codex"), ("codex", "claude,codex")]
        for primary, enabled in modes:
            with self.subTest(primary=primary, enabled=enabled), tempfile.TemporaryDirectory() as home:
                env = dict(self.env, HOME=home)
                command = [REPO / "install.sh", "--surface", primary, "--primary-surface", primary,
                           "--enabled-surfaces", enabled, "--yes", "--owner", "Alex", "--projects", "Acme"]
                self.run_cmd(*command, env=env)
                cfg = Path(home) / ".config/chief-of-staff/config.yaml"
                before = cfg.read_bytes()
                state = self.inspect(env)
                self.assertEqual(state["primary"], primary)
                self.assertEqual(state["enabled"], enabled.split(","))
                runtime = Path(state["runtime"])
                self.assertTrue((runtime / "bin/cos.py").is_file())
                self.assertTrue((runtime / "docs/CODEX.md").is_file())
                charter = Path(home) / "ChiefOfStaff/Context/Acme/COO_CHARTER.md"
                self.assertTrue(charter.is_file())
                charter.write_text(charter.read_text() + "\nOwner's existing edit\n")
                self.run_cmd(*command, env=env)
                self.assertEqual(before, cfg.read_bytes())
                self.assertIn("Owner's existing edit", charter.read_text())
                self.assertFalse((Path(home) / ".codex/config.toml").exists())
                self.assertFalse((Path(home) / ".claude/settings.json").exists())
                if primary == "codex" and enabled == "codex":
                    self.assertFalse((Path(home) / ".claude").exists())

    def test_legacy_migration_preserves_original_and_shared_root(self):
        legacy = self.home / ".claude/cos-config.yaml"
        legacy.parent.mkdir()
        text = '# Keep my comments\nowner_name: "Owner"\ndata_root: ~/shared-records\nprojects: [Acme]\ncustom_value: 7\n'
        legacy.write_text(text)
        self.run_cmd(REPO / "install.sh", "--surface", "codex", "--yes")
        self.assertEqual(legacy.read_text(), text)
        state = self.inspect()
        self.assertEqual(state["primary"], "claude")
        self.assertEqual(state["enabled"], ["claude", "codex"])
        self.assertEqual(state["root"], str(self.home / "shared-records"))
        self.assertIn("custom_value: 7", Path(state["config"]).read_text())
        self.assertIn('overlay_dir: "~/.claude/cos-overlay"', Path(state["config"]).read_text())
        self.assertEqual(self.inspect(dict(self.env, COS_SURFACE="claude"))["state"], str(self.home / ".claude/needs-input"))
        self.assertEqual(self.inspect(dict(self.env, COS_SURFACE="codex"))["state"], str(self.home / ".config/chief-of-staff/state/codex"))

    def test_bundled_package_installs_without_source_checkout_or_claude(self):
        # Build the distributable, then copy it outside the repository before install.
        self.run_cmd(sys.executable, REPO / ".github/scripts/build_editions.py")
        archive = next((REPO / "chatgpt/dist").glob("*.zip"))
        extracted = self.home / "downloaded-plugin"
        with zipfile.ZipFile(archive) as z:
            z.extractall(extracted)
        self.assertTrue((extracted / "runtime/bin/cos_install.py").exists())
        self.run_cmd(sys.executable, extracted / "runtime/bin/cos_install.py", "--surface", "codex", "--yes")
        shutil.rmtree(extracted)
        runtime = self.home / ".config/chief-of-staff/runtime"
        self.assertIn("Chief of Staff", self.run_cmd(sys.executable, runtime / "bin/cos.py", "list-coos"))
        skill_check = ("import sys,os;sys.path.insert(0,sys.argv[1]);import cos_codex;"
                       "p=cos_codex.role_skill_file('chief-of-staff');assert os.path.isfile(p);print(p)")
        self.assertIn(str(runtime), self.run_cmd(sys.executable, "-c", skill_check, runtime / "bin"))
        self.assertFalse((self.home / ".claude").exists())

    def test_failed_runtime_install_keeps_existing_configuration_precedence(self):
        legacy = self.home / ".claude/cos-config.yaml"
        legacy.parent.mkdir()
        original = 'data_root: ~/legacy-brain\nprojects: [Acme]\n'
        legacy.write_text(original)
        neutral = self.home / ".config/chief-of-staff"
        (neutral / "runtime").mkdir(parents=True)
        (neutral / "runtime/not-ours.txt").write_text("Keep this directory")
        self.run_cmd(REPO / "install.sh", "--surface", "codex", "--yes", rc=2)
        self.assertFalse((neutral / "config.yaml").exists())
        self.assertEqual(self.inspect()["config"], str(legacy))
        self.assertEqual(legacy.read_text(), original)
        current = 'data_root: ~/neutral-brain\nprimary_surface: claude\nenabled_surfaces: [claude]\n'
        (neutral / "config.yaml").write_text(current)
        self.run_cmd(REPO / "install.sh", "--surface", "codex", "--yes", rc=2)
        self.assertEqual((neutral / "config.yaml").read_text(), current)

    def test_adding_surface_preserves_valid_indentless_yaml_lists_and_comments(self):
        config = self.home / ".config/chief-of-staff/config.yaml"
        config.parent.mkdir(parents=True)
        config.write_text('data_root: ~/records\nprimary_surface: claude\nenabled_surfaces:\n- claude\n'
                          '# My comment survives\nprojects:\n- Acme\ncustom_value: keep\n')
        self.run_cmd(REPO / "install.sh", "--surface", "codex", "--yes")
        parsed = self.inspect()
        self.assertEqual(parsed["enabled"], ["claude", "codex"])
        self.assertIn("# My comment survives", config.read_text())
        self.assertIn("projects:\n- Acme\ncustom_value: keep", config.read_text())

    def test_python_only_config_parser_preserves_quoted_hash_paths(self):
        root = self.home / "brain #1"
        self.run_cmd(REPO / "install.sh", "--surface", "codex", "--yes", "--owner", "Alex #1", "--data-root", root)
        self.assertEqual(self.inspect()["root"], str(root))


if __name__ == "__main__":
    unittest.main()
