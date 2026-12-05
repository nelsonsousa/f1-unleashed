import os
import subprocess
import tempfile
import unittest

from tests._batch_support import git, make_repo
import gitexport


class GitExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="b972-")
        self.src = os.path.join(self.tmp, "src")
        self.sha = make_repo(self.src, {"a.txt": "one\n", "d/b.py": "x = 1\n"})
        self.gd = os.path.join(self.src, ".git")

    def tearDown(self):
        subprocess.run(["rm", "-rf", self.tmp])

    def test_resolve_full_sha_from_short_and_branch(self):
        self.assertEqual(gitexport.resolve_ref(self.gd, self.sha[:7]), self.sha)
        self.assertEqual(gitexport.resolve_ref(self.gd, "main"), self.sha)

    def test_unresolvable_ref_raises_naming_ref(self):
        with self.assertRaises(gitexport.RefError) as cm:
            gitexport.resolve_ref(self.gd, "nope-branch")
        self.assertIn("nope-branch", str(cm.exception))

    def test_option_like_ref_rejected(self):
        with self.assertRaises(gitexport.RefError):
            gitexport.resolve_ref(self.gd, "--output=/tmp/x")

    def test_resolve_returns_sha_not_input(self):
        self.assertEqual(len(gitexport.resolve_ref(self.gd, "main")), 40)

    def test_export_ignores_dirty_working_tree(self):
        with open(os.path.join(self.src, "a.txt"), "w") as f:
            f.write("DIRTY\n")
        with open(os.path.join(self.src, "untracked.txt"), "w") as f:
            f.write("u\n")
        dest = os.path.join(self.tmp, "wt")
        gitexport.export_tree(self.gd, self.sha, dest)
        with open(os.path.join(dest, "a.txt")) as f:
            self.assertEqual(f.read(), "one\n")
        self.assertFalse(os.path.exists(os.path.join(dest, "untracked.txt")))
        res = gitexport.verify_tree_unchanged(gitexport.tree_manifest(self.gd, self.sha), dest)
        self.assertTrue(res["unchanged"], res)

    def test_export_pinned_older_commit_not_head(self):
        with open(os.path.join(self.src, "a.txt"), "w") as f:
            f.write("two\n")
        git(self.src, "commit", "-q", "-am", "second")
        dest = os.path.join(self.tmp, "old")
        gitexport.export_tree(self.gd, self.sha, dest)
        with open(os.path.join(dest, "a.txt")) as f:
            self.assertEqual(f.read(), "one\n")

    def test_worktree_style_git_file_is_resolved_via_common_dir(self):
        wt = os.path.join(self.tmp, "linked")
        git(self.src, "worktree", "add", "-q", wt, "-b", "side")
        common = git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir")
        self.assertEqual(gitexport.resolve_ref(common, "side"), self.sha)

    def test_tamper_detection_reports_modified_missing_extra(self):
        dest = os.path.join(self.tmp, "wt")
        gitexport.export_tree(self.gd, self.sha, dest)
        manifest = gitexport.tree_manifest(self.gd, self.sha)
        with open(os.path.join(dest, "a.txt"), "w") as f:
            f.write("changed\n")
        os.remove(os.path.join(dest, "d", "b.py"))
        with open(os.path.join(dest, "new.txt"), "w") as f:
            f.write("n")
        res = gitexport.verify_tree_unchanged(manifest, dest)
        self.assertFalse(res["unchanged"])
        self.assertEqual(res["modified"], ["a.txt"])
        self.assertEqual(res["missing"], [os.path.join("d", "b.py")])
        self.assertEqual(res["extra"], ["new.txt"])

    def test_tree_hash_matches_git(self):
        self.assertEqual(gitexport.tree_hash(self.gd, self.sha), git(self.src, "rev-parse", "HEAD^{tree}"))

    def test_dirty_file_count_zero_for_export(self):
        dest = os.path.join(self.tmp, "wt")
        gitexport.export_tree(self.gd, self.sha, dest)
        self.assertEqual(gitexport.dirty_file_count(dest), 0)


if __name__ == "__main__":
    unittest.main()
