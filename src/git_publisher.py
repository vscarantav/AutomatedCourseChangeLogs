"""Safe automatic git commit & push for generated reports and parity state.

Stages ONLY explicitly allowlisted generated artifacts (never `.env`, source
code edits, or untracked scratch files) so the automated weekly/term pipeline
can immediately publish reports to GitHub Pages after generation completes.
"""

from __future__ import annotations

import os
import re
import subprocess
from typing import Iterable, List, Optional, Tuple


# Relative path patterns that the automated publisher is allowed to stage.
_ALLOWED_REL_PATTERNS = (
    re.compile(r"^reports/index\.html$"),
    re.compile(r"^reports/parity\.html$"),
    re.compile(r"^reports/report_\d{4}-\d{2}-\d{2}\.html$"),
    re.compile(r"^reports/parity_report_\d{4}-\d{2}-\d{2}\.html$"),
    re.compile(r"^reports/term_report_[^/\\]+\.html$"),
    re.compile(r"^reports/term-institutional\.html$"),
    re.compile(r"^reports/term-instructors\.html$"),
    re.compile(r"^reports/weekly_reports_index\.js$"),
    re.compile(r"^reports/parity_reports_index\.js$"),
    re.compile(r"^reports/term_reports_index\.js$"),
    re.compile(r"^reports/term_instructors_index\.js$"),
    re.compile(r"^data/term_reports/[^/\\]+\.json$"),
    re.compile(r"^data/parity_state\.json$"),
    re.compile(r"^data/parity_history/\d{4}-\d{2}-\d{2}\.json$"),
)


def is_publishable_path(root_dir: str, path: str) -> bool:
    """Return True only when ``path`` resolves inside ``root_dir`` and matches
    the strict generated-report/parity-state allowlist."""
    if not path:
        return False
    abs_root = os.path.abspath(root_dir)
    abs_path = os.path.abspath(path if os.path.isabs(path) else os.path.join(abs_root, path))
    try:
        rel = os.path.relpath(abs_path, abs_root)
    except ValueError:
        return False
    if rel.startswith("..") or os.path.isabs(rel):
        return False
    rel_posix = rel.replace("\\", "/")
    return any(pattern.match(rel_posix) for pattern in _ALLOWED_REL_PATTERNS)


def filter_publishable_paths(root_dir: str, paths: Iterable[str]) -> List[str]:
    """Normalize, deduplicate, and filter candidate paths against the allowlist."""
    abs_root = os.path.abspath(root_dir)
    seen = set()
    approved: List[str] = []
    for raw in paths:
        if not raw:
            continue
        abs_path = os.path.abspath(raw if os.path.isabs(raw) else os.path.join(abs_root, raw))
        if not os.path.isfile(abs_path):
            continue
        if not is_publishable_path(abs_root, abs_path):
            continue
        rel_posix = os.path.relpath(abs_path, abs_root).replace("\\", "/")
        if rel_posix not in seen:
            seen.add(rel_posix)
            approved.append(rel_posix)
    return approved


def _run_git(root_dir: str, args: List[str], timeout: int = 60) -> Tuple[int, str, str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=root_dir,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def publish_reports_to_git(
    root_dir: str,
    paths: Iterable[str],
    commit_message: str,
    *,
    remote: str = "origin",
    branch: Optional[str] = None,
    push: bool = True,
    enabled: Optional[bool] = None,
) -> dict:
    """Stage allowlisted generated files, commit if changed, and push to GitHub.

    Never stages unrelated local edits. Returns a structured status dict and
    never raises on network/git errors so generated local reports remain safe.
    """
    if enabled is None:
        env_val = os.getenv("AUTO_GIT_PUSH", "true").strip().lower()
        enabled = env_val not in {"0", "false", "no", "off"}

    if not enabled:
        return {
            "status": "disabled",
            "staged": [],
            "committed": False,
            "pushed": False,
            "message": "Auto git publish disabled.",
        }

    approved = filter_publishable_paths(root_dir, paths)
    if not approved:
        return {
            "status": "no_files",
            "staged": [],
            "committed": False,
            "pushed": False,
            "message": "No publishable report files found to commit.",
        }

    try:
        rc, inside, err = _run_git(root_dir, ["rev-parse", "--is-inside-work-tree"])
        if rc != 0 or inside.lower() != "true":
            return {
                "status": "not_a_repo",
                "staged": [],
                "committed": False,
                "pushed": False,
                "message": err or "Directory is not a git repository.",
            }

        # Stage ONLY the explicitly approved files
        rc, _, err = _run_git(root_dir, ["add", "--", *approved])
        if rc != 0:
            return {
                "status": "stage_failed",
                "staged": [],
                "committed": False,
                "pushed": False,
                "message": f"git add failed: {err}",
            }

        # Check whether any of the approved files actually have staged changes
        rc_diff, staged_out, _ = _run_git(
            root_dir, ["diff", "--cached", "--name-only", "--", *approved]
        )
        changed_files = [line.strip() for line in staged_out.splitlines() if line.strip()]
        if rc_diff != 0 or not changed_files:
            return {
                "status": "no_changes",
                "staged": approved,
                "committed": False,
                "pushed": False,
                "message": "Published report files are already up to date in git.",
            }

        # Commit ONLY the approved paths (even if user had other files staged earlier)
        rc, commit_out, err = _run_git(
            root_dir, ["commit", "-m", commit_message, "--only", "--", *approved]
        )
        if rc != 0:
            return {
                "status": "commit_failed",
                "staged": changed_files,
                "committed": False,
                "pushed": False,
                "message": f"git commit failed: {err or commit_out}",
            }

        if not push:
            return {
                "status": "committed",
                "staged": changed_files,
                "committed": True,
                "pushed": False,
                "message": f"Committed {len(changed_files)} file(s) locally (push skipped).",
            }

        target_branch = branch
        if not target_branch:
            rc_br, br_out, _ = _run_git(root_dir, ["rev-parse", "--abbrev-ref", "HEAD"])
            target_branch = br_out if (rc_br == 0 and br_out and br_out != "HEAD") else "main"

        # First try a direct push; if remote has newer commits, rebase safely and retry
        rc_push, _, err_push = _run_git(root_dir, ["push", remote, target_branch], timeout=120)
        if rc_push != 0:
            rc_pull, _, err_pull = _run_git(
                root_dir,
                ["pull", "--rebase", "--autostash", remote, target_branch],
                timeout=120,
            )
            if rc_pull != 0:
                return {
                    "status": "push_failed",
                    "staged": changed_files,
                    "committed": True,
                    "pushed": False,
                    "message": f"Committed locally, but git pull --rebase failed: {err_pull or err_push}",
                }
            rc_push, _, err_push = _run_git(root_dir, ["push", remote, target_branch], timeout=120)
            if rc_push != 0:
                return {
                    "status": "push_failed",
                    "staged": changed_files,
                    "committed": True,
                    "pushed": False,
                    "message": f"Committed locally, but git push failed: {err_push}",
                }

        return {
            "status": "pushed",
            "staged": changed_files,
            "committed": True,
            "pushed": True,
            "message": f"Committed and pushed {len(changed_files)} file(s) to {remote}/{target_branch}.",
        }
    except Exception as exc:
        return {
            "status": "error",
            "staged": approved,
            "committed": False,
            "pushed": False,
            "message": f"Git publish error: {exc}",
        }
