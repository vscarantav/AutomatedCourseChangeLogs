import os
import subprocess
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from git_publisher import (
    filter_publishable_paths,
    is_publishable_path,
    publish_reports_to_git,
)


class GitPublisherTests(unittest.TestCase):
    def test_allowlist_permits_only_reports_and_parity_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(is_publishable_path(tmp, "reports/report_2026-12-28.html"))
            self.assertTrue(is_publishable_path(tmp, "reports/index.html"))
            self.assertTrue(is_publishable_path(tmp, "reports/weekly_reports_index.js"))
            self.assertTrue(is_publishable_path(tmp, "reports/parity.html"))
            self.assertTrue(is_publishable_path(tmp, "reports/parity_report_2026-12-28.html"))
            self.assertTrue(is_publishable_path(tmp, "reports/parity_reports_index.js"))
            self.assertTrue(is_publishable_path(tmp, "reports/term_report_2027_Term1.html"))
            self.assertTrue(is_publishable_path(tmp, "reports/term_report_2027_Term1_instructors.html"))
            self.assertTrue(is_publishable_path(tmp, "reports/term-institutional.html"))
            self.assertTrue(is_publishable_path(tmp, "reports/term-instructors.html"))
            self.assertTrue(is_publishable_path(tmp, "reports/term_reports_index.js"))
            self.assertTrue(is_publishable_path(tmp, "reports/term_instructors_index.js"))
            self.assertTrue(is_publishable_path(tmp, "data/term_reports/term_report_2027_Term1.json"))
            self.assertTrue(is_publishable_path(tmp, "data/parity_state.json"))
            self.assertTrue(is_publishable_path(tmp, "data/parity_history/2026-12-28.json"))

            self.assertFalse(is_publishable_path(tmp, ".env"))
            self.assertFalse(is_publishable_path(tmp, "src/main.py"))
            self.assertFalse(is_publishable_path(tmp, "reports/.run.lock"))
            self.assertFalse(is_publishable_path(tmp, "reports/report_2026-12-28.aspx"))
            self.assertFalse(is_publishable_path(tmp, "../outside.html"))

    def test_publish_commits_only_allowlisted_files_and_leaves_unrelated_edits_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init"], cwd=tmp, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp, check=True)

            os.makedirs(os.path.join(tmp, "reports"), exist_ok=True)
            os.makedirs(os.path.join(tmp, "src"), exist_ok=True)
            report_path = os.path.join(tmp, "reports", "report_2026-12-28.html")
            index_path = os.path.join(tmp, "reports", "index.html")
            env_path = os.path.join(tmp, ".env")
            code_path = os.path.join(tmp, "src", "main.py")

            with open(report_path, "w", encoding="utf-8") as f:
                f.write("<html>report</html>")
            with open(index_path, "w", encoding="utf-8") as f:
                f.write("<html>index</html>")
            with open(env_path, "w", encoding="utf-8") as f:
                f.write("SECRET=123\n")
            with open(code_path, "w", encoding="utf-8") as f:
                f.write("print('work in progress')\n")

            approved = filter_publishable_paths(tmp, [report_path, index_path, env_path, code_path])
            self.assertEqual(approved, ["reports/report_2026-12-28.html", "reports/index.html"])

            res = publish_reports_to_git(
                tmp,
                [report_path, index_path, env_path, code_path],
                "Publish weekly report for 2026-12-28",
                push=False,
                enabled=True,
            )
            self.assertTrue(res["committed"])
            self.assertFalse(res["pushed"])
            self.assertEqual(set(res["staged"]), {"reports/report_2026-12-28.html", "reports/index.html"})

            committed = subprocess.run(
                ["git", "show", "--name-only", "--pretty=format:"],
                cwd=tmp,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.splitlines()
            committed_set = {c.strip() for c in committed if c.strip()}
            self.assertEqual(committed_set, {"reports/report_2026-12-28.html", "reports/index.html"})
            self.assertNotIn(".env", committed_set)
            self.assertNotIn("src/main.py", committed_set)


if __name__ == "__main__":
    unittest.main()
