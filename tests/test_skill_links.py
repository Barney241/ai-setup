import os
import re
import tempfile
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "skills"
LINK = re.compile(r"\]\(([^)\s]+)\)")
BUNDLED_DIRS = ("references", "scripts", "lang", "agents")
BUNDLED = re.compile(r"`((?:%s)/[\w./-]+)`" % "|".join(BUNDLED_DIRS))


def local_targets(text):
    for target in LINK.findall(text):
        if not re.match(r"[a-z]+:|#", target):
            yield target.split("#")[0]
    yield from BUNDLED.findall(text)


class SkillLinksTest(unittest.TestCase):
    def check_root(self, root):
        broken = []
        for skill in sorted(root.iterdir()):
            doc = skill / "SKILL.md"
            if not doc.is_file():
                continue
            for target in local_targets(doc.read_text()):
                if not (skill / target).exists():
                    broken.append(f"{skill.name}: {target}")
        self.assertEqual(broken, [])

    def test_links_resolve_in_checkout(self):
        self.check_root(SKILLS)

    def test_links_resolve_from_installed_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            for skill in SKILLS.iterdir():
                if skill.is_dir():
                    os.symlink(skill, Path(tmp) / skill.name)
            self.check_root(Path(tmp))


if __name__ == "__main__":
    unittest.main()
