import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "bin" / "ai-setup-shots.py"


def tiny_png(pixel):
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raw = b"\x00" + bytes(pixel)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def run_without_backend(*arguments):
    return subprocess.run([sys.executable, "-I", "-S", str(SCRIPT), *arguments], capture_output=True, text=True)


class NoBackendTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.out = self.root / "proof"

    def manifest(self):
        return json.loads((self.out / "manifest.json").read_text())

    def test_unavailable_backend_keeps_originals_and_exits_3(self):
        shot = self.root / "home.png"
        shot.write_bytes(tiny_png((1, 2, 3)))
        result = run_without_backend("add", str(self.out), str(shot))
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        manifest = self.manifest()
        self.assertEqual(manifest["status"], "insufficient")
        self.assertIsNone(manifest["backend"])
        entry = manifest["images"][0]
        self.assertEqual(entry["reason"], "backend-unavailable")
        self.assertEqual((self.out / entry["orig"]).read_bytes(), shot.read_bytes())
        self.assertEqual(list((self.out / "preview").iterdir()), [])
        self.assertIn("INSUFFICIENT", result.stdout)

    def test_originals_are_private_copies_never_links(self):
        shot = self.root / "home.png"
        shot.write_bytes(tiny_png((1, 2, 3)))
        run_without_backend("add", str(self.out), str(shot))
        copy = self.out / self.manifest()["images"][0]["orig"]
        self.assertEqual(stat.S_IMODE(copy.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.out / "orig").stat().st_mode), 0o700)
        self.assertNotEqual(copy.stat().st_ino, shot.stat().st_ino)
        shot.write_bytes(b"changed afterwards")
        self.assertEqual(copy.read_bytes(), tiny_png((1, 2, 3)))

    def test_same_name_different_content_never_overwrites(self):
        first, second = self.root / "a" / "home.png", self.root / "b" / "home.png"
        first.parent.mkdir()
        second.parent.mkdir()
        first.write_bytes(tiny_png((1, 2, 3)))
        second.write_bytes(tiny_png((9, 9, 9)))
        run_without_backend("add", str(self.out), str(first), str(second), str(first))
        origs = {entry["orig"] for entry in self.manifest()["images"]}
        self.assertEqual(len(origs), 2)
        contents = {(self.out / orig).read_bytes() for orig in origs}
        self.assertEqual(contents, {first.read_bytes(), second.read_bytes()})

    def test_traversal_labels_stay_inside_the_proof_folder(self):
        shot = self.root / "home.png"
        shot.write_bytes(tiny_png((1, 2, 3)))
        run_without_backend("add", str(self.out), f"../../evil/..={shot}")
        self.assertFalse((self.root.parent / "evil").exists())
        for path in self.out.rglob("*"):
            self.assertTrue(path.resolve().is_relative_to(self.out.resolve()))

    def test_missing_file_is_insufficient_not_a_pass(self):
        result = run_without_backend("add", str(self.out), str(self.root / "nope.png"))
        self.assertEqual(result.returncode, 3)
        self.assertEqual(self.manifest()["images"][0]["status"], "missing")

    def test_manifest_and_output_leak_no_local_paths(self):
        shot = self.root / "home.png"
        shot.write_bytes(tiny_png((1, 2, 3)))
        result = run_without_backend("add", str(self.out), str(shot))
        text = (self.out / "manifest.json").read_text()
        self.assertNotIn(str(self.root), text)
        self.assertNotIn(str(self.root), result.stdout.replace(str(self.out / "manifest.json"), ""))

    def test_corrupt_manifest_fails_closed_and_is_left_untouched(self):
        self.out.mkdir()
        (self.out / "manifest.json").write_text("{not json")
        shot = self.root / "home.png"
        shot.write_bytes(tiny_png((1, 2, 3)))
        result = run_without_backend("add", str(self.out), str(shot))
        self.assertEqual(result.returncode, 3)
        self.assertEqual((self.out / "manifest.json").read_text(), "{not json")
        self.assertEqual(list((self.out / "orig").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
