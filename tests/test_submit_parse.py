"""cos.py submit must accept exactly what the fleet runner runs (fenced front matter) and refuse what it rejects."""
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sp = importlib.util.spec_from_file_location("cos", os.path.join(HERE, "bin", "cos.py"))
cos = importlib.util.module_from_spec(sp)
sp.loader.exec_module(cos)

FENCED = "---\ntype: job\nproject: Fysigo\nclass: multistep\nrepo: fysigo-ios\nreply-to: fleet/coo-reports/jobs/Fysigo.md\npin: MBP-14-M5\n---\nRun the simulator build.\n"


class SubmitParse(unittest.TestCase):
    def write(self, txt):
        f = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False)
        f.write(txt)
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_fenced_job_the_runner_runs_is_accepted(self):
        job = cos.parse_job(self.write(FENCED))
        self.assertEqual(job["project"], "Fysigo")
        self.assertEqual(job["pin"], "MBP-14-M5")
        self.assertEqual(job["brief"], "Run the simulator build.")
        self.assertEqual(cos.validate_job(job), "")
        self.assertEqual(cos.runner_parse_error(self.write(FENCED)), "")

    def test_fenced_empty_brief_is_refused_like_the_runner(self):
        p = self.write(FENCED.replace("Run the simulator build.\n", ""))
        self.assertIn("empty brief", cos.runner_parse_error(p))

    def test_fenced_brief_block_is_accepted(self):
        p = self.write("---\ntype: job\nproject: X\nclass: code\nbrief: |\n  do it\n---\n")
        self.assertEqual(cos.parse_job(p)["brief"], "do it")
        self.assertEqual(cos.runner_parse_error(p), "")

    def test_unfenced_job_still_parses(self):
        job = cos.parse_job(self.write("type: job\nproject: X\nclass: code\n\ndo it\n"))
        self.assertEqual(cos.validate_job(job), "")

    def test_real_done_job_parses(self):
        import glob
        root = os.path.expanduser("~/Library/CloudStorage/Dropbox-Ekstroem")
        for f in glob.glob(os.path.join(root, "*", "GutenOS", "fleet", "inbox", "*", "done", "*.md")):
            if open(f, errors="replace").read(400).startswith("---\n") and "\nproject:" in open(f, errors="replace").read(800):
                self.assertTrue(cos.parse_job(f).get("project"), f)
                return
        self.skipTest("no fenced done job here")


if __name__ == "__main__":
    unittest.main()
