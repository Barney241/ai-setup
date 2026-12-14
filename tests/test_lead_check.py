import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "skills" / "proof-check" / "scripts" / "lead-check"


def run(*args, cwd=None):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class LeadCheck(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.repo = self.root / "repo"
        self.proof = self.root / "proof"
        self.repo.mkdir()
        self.proof.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.write("skills/a/SKILL.md", "one\n")
        self.write("other.txt", "x\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.write("skills/a/SKILL.md", "two\n")
        self.git("commit", "-qam", "change")
        self.head = self.git("rev-parse", "HEAD")
        self.write_proof()

    def tearDown(self):
        self.temporary.cleanup()

    def git(self, *args):
        return run("git", "-C", str(self.repo), *args)

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def write_proof(self, head=None, ids=("C1",)):
        head = head or self.head
        (self.proof / "request.md").write_text("req\n")
        (self.proof / "qa.md").write_text("qa\n")
        for index, ident in enumerate(ids, 1):
            (self.proof / f"{index:02d}-x.txt").write_text(
                f"claim: {ident} base: {self.base} head: {head}\n$ cmd\nok\n")
        patch = subprocess.run(["git", "-C", str(self.repo), "diff", "--binary", "-M", self.base, head],
                               capture_output=True, check=True).stdout
        (self.proof / "diff.patch").write_bytes(patch)

    def check(self, final=True, owns=("skills/a/",), ids="C1", head="HEAD"):
        head = self.head if head == "HEAD" else head
        command = [str(SCRIPT), "--repo", str(self.repo), "--base", self.base, "--owns", *owns,
                   "--ids", ids, "--proof", str(self.proof)]
        if head:
            command += ["--head", head]
        if final:
            command.append("--final")
        done = subprocess.run(command, capture_output=True, text=True)
        return done.returncode, done.stdout + done.stderr

    def assertFails(self, result, code):
        self.assertEqual(result[0], 1, result[1])
        self.assertIn(code, result[1])

    def test_complete(self):
        code, out = self.check()
        self.assertEqual(code, 0, out)
        self.assertIn("EVIDENCE COMPLETE", out)

    def test_exact_file_scope(self):
        self.assertEqual(self.check(owns=("skills/a/SKILL.md",))[0], 0)

    def test_directory_scope_needs_trailing_slash_and_no_glob(self):
        self.assertEqual(self.check(owns=("skills/*",))[0], 2)
        self.assertFails(self.check(owns=("skills/a",)), "out-of-scope")

    def test_path_escape_in_owns(self):
        self.assertEqual(self.check(owns=("../x/",))[0], 2)
        self.assertEqual(self.check(owns=("/etc/",))[0], 2)

    def test_stale_head_sha(self):
        self.write("skills/a/SKILL.md", "three\n")
        self.git("commit", "-qam", "newer")
        self.assertFails(self.check(head=self.head), "head-stale")

    def test_new_commit_with_old_proof(self):
        self.write("skills/a/SKILL.md", "three\n")
        self.git("commit", "-qam", "newer")
        new = self.git("rev-parse", "HEAD")
        self.assertFails(self.check(head=new), "evidence-stale")

    def test_old_proof_with_patch_mismatch(self):
        self.write("skills/a/SKILL.md", "three\n")
        self.git("commit", "-qam", "newer")
        new = self.git("rev-parse", "HEAD")
        self.write_proof(head=new)
        (self.proof / "diff.patch").write_text("old\n")
        self.assertFails(self.check(head=new), "diff-stale")

    def test_wrong_base(self):
        self.base = "0" * 40
        self.assertFails(self.check(), "base-unknown")

    def test_base_not_ancestor(self):
        self.git("checkout", "-q", "-b", "side", self.base)
        self.write("skills/a/other", "s\n")
        self.git("add", ".")
        self.git("commit", "-qm", "side")
        self.base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        self.assertFails(self.check(), "base-not-ancestor")

    def test_change_outside_scope(self):
        self.write("other.txt", "y\n")
        self.git("commit", "-qam", "out")
        self.head = self.git("rev-parse", "HEAD")
        self.write_proof()
        self.assertFails(self.check(), "out-of-scope other.txt")

    def test_rename_out_of_scope_reports_both_paths(self):
        self.git("mv", "skills/a/SKILL.md", "moved.md")
        self.git("commit", "-qm", "mv")
        self.head = self.git("rev-parse", "HEAD")
        self.write_proof()
        result = self.check()
        self.assertFails(result, "out-of-scope moved.md")

    def test_delete_out_of_scope(self):
        self.git("rm", "-q", "other.txt")
        self.git("commit", "-qm", "rm")
        self.head = self.git("rev-parse", "HEAD")
        self.write_proof()
        self.assertFails(self.check(), "out-of-scope other.txt")

    def test_final_rejects_dirty_and_untracked(self):
        self.write("skills/a/SKILL.md", "dirty\n")
        self.assertFails(self.check(), "dirty-tree")
        self.git("checkout", "--", ".")
        self.write("skills/a/new.txt", "u\n")
        self.assertFails(self.check(), "dirty-tree")

    def test_precommit_allows_dirty_in_scope_and_flags_outside(self):
        self.write("skills/a/SKILL.md", "dirty\n")
        self.write_proof()
        self.assertEqual(self.check(final=False, head=None)[0], 0)
        self.write("stray.txt", "u\n")
        self.assertFails(self.check(final=False, head=None), "out-of-scope stray.txt")

    def test_empty_diff(self):
        self.base = self.head
        self.write_proof()
        self.assertFails(self.check(), "empty-diff")

    def test_missing_evidence_files(self):
        (self.proof / "01-x.txt").unlink()
        self.assertFails(self.check(), "claim-missing C1")
        (self.proof / "qa.md").write_text("")
        self.assertFails(self.check(), "evidence-missing qa.md")

    def test_bogus_and_unknown_ids(self):
        self.assertFails(self.check(ids="C1,C2"), "claim-missing C2")
        self.write_proof(ids=("C9",))
        self.assertFails(self.check(), "claim-unknown C9")

    def test_header_missing_and_no_output(self):
        (self.proof / "01-x.txt").write_text("$ cmd\nok\nmore\n")
        self.assertFails(self.check(), "header-missing")
        (self.proof / "01-x.txt").write_text(f"claim: C1 base: {self.base} head: {self.head}\n$ cmd\n")
        self.assertFails(self.check(), "evidence-empty")

    def test_symlink_escape(self):
        secret = self.root / "secret.txt"
        secret.write_text("claim: C1\n")
        (self.proof / "01-x.txt").unlink()
        os.symlink(secret, self.proof / "01-x.txt")
        self.assertFails(self.check(), "symlink 01-x.txt")

    def commit_move(self, source, destination):
        self.git("mv", source, destination)
        self.git("commit", "-qm", "mv")
        self.head = self.git("rev-parse", "HEAD")
        self.write_proof()
        self.assertIn("R100", self.git("diff", "--name-status", "-M", self.base, self.head))

    def test_pure_rename_source_outside_scope(self):
        self.commit_move("other.txt", "skills/a/other.txt")
        self.assertFails(self.check(), "out-of-scope other.txt")

    def test_pure_rename_destination_outside_scope(self):
        self.write("skills/a/keep.txt", "k\n")
        self.git("add", ".")
        self.git("commit", "-qm", "keep")
        self.base = self.git("rev-parse", "HEAD")
        self.commit_move("skills/a/keep.txt", "moved.txt")
        self.assertFails(self.check(), "out-of-scope moved.txt")

    def test_filename_with_newline(self):
        self.write("odd\nname.txt", "x\n")
        self.git("add", ".")
        self.git("commit", "-qm", "odd")
        self.head = self.git("rev-parse", "HEAD")
        self.write_proof()
        self.assertFails(self.check(), "out-of-scope odd")

    def test_submodule_ignore_all_cannot_hide_gitlink(self):
        sub = self.root / "sub"
        sub.mkdir()
        run("git", "-C", str(sub), "init", "-q", "-b", "main")
        run("git", "-C", str(sub), "-c", "user.email=t@e.c", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "s")
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "vendor")
        self.git("config", "-f", ".gitmodules", "submodule.vendor.ignore", "all")
        self.git("add", ".")
        self.git("commit", "-qm", "sub")
        self.head = self.git("rev-parse", "HEAD")
        self.write_proof()
        self.assertFails(self.check(), "out-of-scope vendor")

    def test_missing_head_in_final(self):
        self.assertFails(self.check(head=None), "head-missing")

    def test_abbreviated_base_rejected(self):
        self.base = self.base[:12]
        self.assertFails(self.check(), "base-unknown")

    def test_missing_patch_and_request(self):
        (self.proof / "diff.patch").unlink()
        self.assertFails(self.check(), "diff-missing")
        (self.proof / "request.md").unlink()
        self.assertFails(self.check(), "evidence-missing request.md")

    def test_claim_for_stale_base(self):
        (self.proof / "01-x.txt").write_text(f"claim: C1 base: {'1' * 40} head: {self.head}\n$ c\nok\n")
        self.assertFails(self.check(), "evidence-stale")

    def test_empty_ids_and_zero_byte_claim(self):
        self.assertEqual(self.check(ids="")[0], 2)
        (self.proof / "01-x.txt").write_text("")
        self.assertFails(self.check(), "header-missing")

    def test_unreadable_request_is_a_failure(self):
        os.chmod(self.proof / "request.md", 0)
        try:
            if os.access(self.proof / "request.md", os.R_OK):
                self.skipTest("running as a user who ignores modes")
            self.assertFails(self.check(), "evidence-missing request.md")
        finally:
            os.chmod(self.proof / "request.md", 0o600)

    def test_replacement_ref_cannot_hide_scope_change(self):
        self.write("other.txt", "y\n")
        self.git("commit", "-qam", "out")
        bad = self.git("rev-parse", "HEAD")
        self.git("replace", bad, self.head)
        self.head = bad
        self.write_proof()
        self.assertFails(self.check(), "out-of-scope other.txt")

    def test_staged_out_of_scope_edit_seen_before_commit(self):
        self.write("other.txt", "y\n")
        self.git("add", "other.txt")
        self.write("other.txt", "x\n")
        self.assertFails(self.check(final=False, head=None), "out-of-scope other.txt")

    def test_precommit_needs_no_proof_folder(self):
        command = [str(SCRIPT), "--repo", str(self.repo), "--base", self.base, "--owns", "skills/a/"]
        done = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("SCOPE OK", done.stdout)

    def test_final_without_ids_is_usage_error(self):
        command = [str(SCRIPT), "--repo", str(self.repo), "--base", self.base, "--owns", "skills/a/", "--final", "--head", self.head]
        self.assertEqual(subprocess.run(command, capture_output=True).returncode, 2)

    def test_corrupt_index_is_a_failure_not_a_pass(self):
        (self.repo / ".git" / "index").write_bytes(b"garbage")
        self.assertFails(self.check(), "git-failed")

    def test_binary_change_needs_binary_patch(self):
        (self.repo / "skills/a/b.bin").write_bytes(bytes(range(256)))
        self.git("add", ".")
        self.git("commit", "-qm", "bin")
        self.head = self.git("rev-parse", "HEAD")
        self.write_proof()
        self.assertEqual(self.check()[0], 0)
        plain = subprocess.run(["git", "-C", str(self.repo), "diff", self.base, self.head], capture_output=True).stdout
        (self.proof / "diff.patch").write_bytes(plain)
        self.assertFails(self.check(), "diff-stale")

    def test_empty_patch_rejected(self):
        (self.proof / "diff.patch").write_bytes(b"")
        self.assertFails(self.check(), "diff-stale")

    def test_symlinked_proof_root(self):
        link = self.root / "link"
        os.symlink(self.proof, link)
        self.proof = link
        self.assertFails(self.check(), "proof-missing")

    def test_fifo_claim_does_not_hang(self):
        (self.proof / "01-x.txt").unlink()
        os.mkfifo(self.proof / "01-x.txt")
        self.assertFails(self.check(), "evidence-unreadable")

    def test_symlinked_diff_patch(self):
        real = self.root / "real.patch"
        real.write_bytes((self.proof / "diff.patch").read_bytes())
        (self.proof / "diff.patch").unlink()
        os.symlink(real, self.proof / "diff.patch")
        self.assertFails(self.check(), "symlink diff.patch")

    def test_symlinked_directory_escape(self):
        os.symlink(self.root, self.proof / "dir")
        self.assertFails(self.check(), "symlink dir")


if __name__ == "__main__":
    unittest.main()
