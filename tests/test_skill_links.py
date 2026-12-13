import os
import re
import tempfile
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "skills"
FENCE = re.compile(r"^```.*?^```", re.S | re.M)
LINK = re.compile(r"\]\(\s*(<[^>]+>|[^)\s]+)(?:\s+[\"'(][^)]*)?\)")
BUNDLED_DIRS = ("references", "scripts", "lang", "agents")
BUNDLED = re.compile(r"`(?:\./)?((?:%s)/[\w./-]+)(?:`|\s[^`]*`)" %"|".join(BUNDLED_DIRS))


def local_targets(text):
    prose = FENCE.sub("", text)
    for target in LINK.findall(prose):
        target = target.strip("<>")
        if not re.match(r"[a-z]+:|#", target):
            yield target.split("#")[0]
    yield from BUNDLED.findall(prose)


class SkillLinksTest(unittest.TestCase):
    def check_root(self, root):
        broken = []
        for skill in sorted(root.iterdir()):
            doc = skill / "SKILL.md"
            if not doc.is_file():
                continue
            for target in local_targets(doc.read_text()):
                path = skill / target
                needs_file = path.suffix in (".md", ".py", ".sh")
                inside = path.resolve().is_relative_to(skill.resolve())
                if not (inside and (path.is_file() if needs_file else path.exists())):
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
