import hashlib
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
        # The words this file must not carry are held only as sha256 digests of their lowercase forms
        # (length -> digests), so this test file itself holds no private word. Every window of the text
        # with a listed length is hashed and compared.
        banned = {
            5: {"5b93266f1ec1ddaaa525c59583ef12d81d23d9ff3d01dbf5cb78935b7bab2516"},
            6: {"bd3dae5fb91f88a4f0978222dfd58f59a124257cb081486387cbae9df11fb879",
                "c4d9b3c0734b6e734135006f88149e2dd9e243ee3c61a9494ef852580d74fe96"},
            8: {"a82735c49342a1a2f2ed245667ad8e7a5c24f8535126e8770edae3c8683429e4"},
            10: {"1cc1c70c03d3fa98125ac304150c6b2ab44b1a308f55aab9e46e6de9f92ae871"},
        }
        t = " ".join(read(REF).lower().split())
        for n, digests in banned.items():
            for i in range(len(t) - n + 1):
                self.assertNotIn(hashlib.sha256(t[i:i + n].encode()).hexdigest(), digests,
                                 "private word at offset %d" % i)
        # generic shapes that must never appear in a public reference
        self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", t), "e-mail address")
        self.assertIsNone(re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", t), "uuid / session id")
        self.assertIsNone(re.search(r"/users/[a-z0-9_.-]+/", t), "home-directory path")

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
