import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = "skills/shared-chief-of-staff/references/design-words.md"


def read(rel):
    return open(os.path.join(ROOT, rel), encoding="utf-8").read()


class DesignWords(unittest.TestCase):
    def test_reference_has_rule_vocabulary_and_21_details(self):
        t = read(REF)
        self.assertIn("Never wait for the owner to name a pattern", t)
        self.assertEqual(len(re.findall(r"^\d+\. \*\*", t, re.M)), 21)
        self.assertGreaterEqual(len(re.findall(r"^\| [a-z ]+ \| ", t, re.M)), 25)

    def test_reference_is_public_safe(self):
        t = read(REF).lower()
        for bad in ("daniel", "guten", "techpool", "session id", "local_"):
            self.assertNotIn(bad, t)

    def test_role_skills_load_it_and_forbid_asking(self):
        for s in ("project-coo", "production-vp", "helm"):
            t = read("skills/%s/SKILL.md" % s)
            self.assertIn(REF, t, s)
            self.assertIn("The owner is never made to name a pattern", t, s)
            self.assertIn("recommend one by name", t, s)
            self.assertIn("never a mockup", t, s)

    def test_drill_cases(self):
        t = read("tests/autonomy_cases.yaml")
        self.assertIn("id: design-recommend-by-name", t)
        self.assertIn("id: design-never-ask-to-name", t)
        self.assertIn("id: design-show-real-screen-not-mockup", t)


if __name__ == "__main__":
    unittest.main()
