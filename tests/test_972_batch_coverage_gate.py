import os
import tempfile
import unittest

from tests._batch_support import git, make_repo
import coverage_gate as cg

DIFF = """diff --git a/app/a.py b/app/a.py
index 111..222 100644
--- a/app/a.py
+++ b/app/a.py
@@ -3,0 +4,2 @@ def f():
+x = 1
+y = 2
@@ -10 +12 @@ def g():
-old
+new
@@ -20,2 +21,0 @@
-gone1
-gone2
diff --git a/app/processing/db.py b/app/processing/db.py
--- a/app/processing/db.py
+++ b/app/processing/db.py
@@ -0,0 +1 @@
+z = 1
diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -1 +1 @@
-a
+b
diff --git a/app/gone.py b/app/gone.py
--- a/app/gone.py
+++ /dev/null
@@ -1,2 +0,0 @@
-q
-r
"""

COV = {
    "totals": {"percent_covered": 80.04},
    "files": {
        "app/a.py": {"executed_lines": [4, 12], "missing_lines": [5], "excluded_lines": [],
                     "executed_branches": [], "missing_branches": [],
                     "summary": {"percent_covered": 66.66}},
        "app/processing/db.py": {"executed_lines": [], "missing_lines": [1],
                                 "executed_branches": [[1, 2]], "missing_branches": [[1, 3], [9, 10]],
                                 "summary": {"percent_covered": 0.0}},
    },
}


class DiffParseTests(unittest.TestCase):
    def test_added_lines_only_in_app_python(self):
        added = cg.parse_added_lines(DIFF)
        self.assertEqual(added, {"app/a.py": {4, 5, 12}, "app/processing/db.py": {1}})

    def test_pure_deletion_hunk_adds_nothing(self):
        d = "+++ b/app/a.py\n@@ -5,3 +4,0 @@\n-a\n-b\n-c\n"
        self.assertEqual(cg.parse_added_lines(d), {})

    def test_changed_lines_from_real_git_sha_to_sha(self):
        tmp = tempfile.mkdtemp(prefix="b972-")
        base = make_repo(tmp, {"app/m.py": "a = 1\nb = 2\n", "t.py": "z\n"})
        with open(os.path.join(tmp, "app/m.py"), "w") as f:
            f.write("a = 1\nb = 3\nc = 4\n")
        with open(os.path.join(tmp, "t.py"), "w") as f:
            f.write("y\n")
        git(tmp, "commit", "-q", "-am", "two")
        head = git(tmp, "rev-parse", "HEAD")
        with open(os.path.join(tmp, "app/m.py"), "a") as f:
            f.write("dirty = 1\n")
        self.assertEqual(cg.changed_lines(os.path.join(tmp, ".git"), base, head),
                         {"app/m.py": {2, 3}})


class CoverageMathTests(unittest.TestCase):
    def setUp(self):
        self.added = cg.parse_added_lines(DIFF)

    def test_patch_coverage_counts_only_executable_added_lines(self):
        p = cg.patch_coverage(COV, self.added)
        self.assertEqual(p["files"]["app/a.py"], {"hit": 2, "executable": 3, "uncovered": [5], "in_report": True})
        self.assertEqual(p["files"]["app/processing/db.py"]["uncovered"], [1])
        self.assertEqual((p["hit"], p["executable"]), (2, 4))
        self.assertAlmostEqual(p["percent"], 50.0)

    def test_patch_file_absent_from_report_is_flagged(self):
        p = cg.patch_coverage({"files": {}}, {"app/x.py": {1}})
        self.assertFalse(p["files"]["app/x.py"]["in_report"])

    def test_no_changed_lines_is_vacuously_full(self):
        self.assertEqual(cg.patch_coverage(COV, {})["percent"], 100.0)

    def test_critical_branch_counts_branches_originating_on_changed_lines(self):
        added = {"app/processing/db.py": {1}, "app/a.py": {4}}
        c = cg.critical_branch_coverage(COV, added, ["app/services/signalr_client.py", "app/processing/**"])
        self.assertEqual((c["hit"], c["total"]), (1, 2))
        self.assertEqual(c["files"]["app/processing/db.py"]["missing"], [(1, 3)])
        self.assertNotIn("app/a.py", c["files"])
        self.assertFalse(c["vacuous"])

    def test_critical_branch_vacuous_when_no_critical_change(self):
        c = cg.critical_branch_coverage(COV, {"app/a.py": {4}}, ["app/processing/**"])
        self.assertTrue(c["vacuous"])
        self.assertEqual(c["percent"], 100.0)

    def test_is_critical_patterns(self):
        pats = ["app/services/signalr_client.py", "app/processing/**"]
        self.assertTrue(cg.is_critical("app/processing/processors/x.py", pats))
        self.assertTrue(cg.is_critical("app/services/signalr_client.py", pats))
        self.assertFalse(cg.is_critical("app/processing_other/x.py", pats))
        self.assertFalse(cg.is_critical("app/services/other.py", pats))

    def test_project_delta_to_one_decimal(self):
        self.assertEqual(cg.project_delta({"totals": {"percent_covered": 80.04}},
                                          {"totals": {"percent_covered": 80.0}}), 0.0)
        self.assertEqual(cg.project_delta({"totals": {"percent_covered": 79.0}},
                                          {"totals": {"percent_covered": 80.0}}), -1.0)

    def test_branch_keys_present(self):
        self.assertTrue(cg.branch_keys_present(COV))
        self.assertFalse(cg.branch_keys_present({"files": {"a": {"executed_lines": []}}}))
        self.assertFalse(cg.branch_keys_present({"files": {}}))

    def test_baseline_summary(self):
        s = cg.baseline_summary(COV, {"totals": {"percent_covered": 70.0}})
        self.assertEqual((s["project_percent_head"], s["project_percent_baseline"], s["delta"]), (80.0, 70.0, 10.0))
        self.assertEqual(s["files"]["app/a.py"], 66.7)


if __name__ == "__main__":
    unittest.main()
