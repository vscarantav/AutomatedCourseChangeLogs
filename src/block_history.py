"""Dedicated block_history/ storage and 2-block retention for Master-vs-Master term reports."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import time
from typing import Dict, Iterable, List, Optional, Tuple

from course_links import history_directory, read_catalog, write_json
from term_schedule import block_sort_key, normalize_block_id


BLOCK_HISTORY_DIR = "block_history"
META_FILENAME = "block_meta.json"
SNAPSHOT_DIRNAME = "snapshot"
DEFAULT_RETENTION_BLOCKS = 2
COURSE_ID_RE = re.compile(r"/courses/([1-9][0-9]*)(?:/|$)")


def extract_course_id(url: Optional[str]) -> Optional[str]:
    """Extract numeric Canvas course ID from a course URL, or None if unavailable."""
    if not url:
        return None
    match = COURSE_ID_RE.search(str(url).strip())
    return match.group(1) if match else None


def block_history_root(root_dir: str) -> Path:
    return Path(root_dir) / BLOCK_HISTORY_DIR


def block_course_dir(root_dir: str, block_name: str, course_code: str) -> Path:
    canonical = normalize_block_id(block_name)
    return block_history_root(root_dir) / canonical / course_code


def read_block_meta(root_dir: str, block_name: str, course_code: str) -> Optional[dict]:
    meta_path = block_course_dir(root_dir, block_name, course_code) / META_FILENAME
    if not meta_path.is_file():
        return None
    try:
        return json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def snapshot_dir_for_block(root_dir: str, block_name: str, course_code: str) -> Optional[Path]:
    snap = block_course_dir(root_dir, block_name, course_code) / SNAPSHOT_DIRNAME
    return snap if snap.is_dir() else None


def list_stored_blocks(root_dir: str) -> List[str]:
    """Return valid canonical block directory names sorted oldest -> newest."""
    base = block_history_root(root_dir)
    if not base.is_dir():
        return []
    blocks = []
    for entry in base.iterdir():
        if entry.is_dir() and block_sort_key(entry.name) is not None:
            blocks.append(entry.name)
    blocks.sort(key=lambda name: block_sort_key(name))
    return blocks


def latest_stored_block(root_dir: str) -> Optional[str]:
    blocks = list_stored_blocks(root_dir)
    return blocks[-1] if blocks else None


def course_url_for_seed_date(course: dict, seed_date: str) -> str:
    """
    Determine which Canvas course URL a historical weekly snapshot on `seed_date`
    belonged to, accounting for later link replacements recorded in `link_history`.
    """
    history = course.get("link_history") or []
    later_changes = []
    for entry in history:
        approved_at = str(entry.get("approved_at") or "")
        approved_day = approved_at[:10]
        if approved_day and approved_day > seed_date and entry.get("previous_url"):
            later_changes.append((approved_at, entry["previous_url"]))
    if later_changes:
        later_changes.sort(key=lambda item: item[0])
        return later_changes[0][1]
    return course.get("course_url") or ""


def _fs_path(path: Path) -> str:
    """Return an OS path string, adding the Windows extended-length prefix when needed."""
    resolved = str(path.resolve())
    if os.name == "nt" and not resolved.startswith("\\\\?\\"):
        if resolved.startswith("\\\\"):
            return "\\\\?\\UNC\\" + resolved[2:]
        return "\\\\?\\" + resolved
    return resolved


def _rmtree_with_retry(target: Path, attempts: int = 5) -> None:
    if not target.exists():
        return
    last_exc = None
    for attempt in range(attempts):
        try:
            shutil.rmtree(_fs_path(target))
            return
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.15 * (attempt + 1))
    if last_exc:
        raise last_exc


def _replace_directory_with_retry(src: Path, dst: Path, attempts: int = 8) -> None:
    """Rename a freshly copied directory with brief retries for Windows AV/indexer locks."""
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    src_s = _fs_path(src)
    dst_s = _fs_path(dst)
    for attempt in range(attempts):
        try:
            os.replace(src_s, dst_s)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.15 * (attempt + 1))


def save_course_block_snapshot(
    root_dir: str,
    block_name: str,
    course: dict,
    source_snapshot_dir: str,
    snapshot_date: str,
    *,
    course_url_override: Optional[str] = None,
    overwrite: bool = False,
) -> Path:
    """Copy an extracted Master snapshot into block_history/<block>/<course>/snapshot."""
    canonical = normalize_block_id(block_name)
    source = Path(source_snapshot_dir)
    if not source.is_dir():
        raise FileNotFoundError(f"Source snapshot directory not found: {source}")

    dest_course_dir = block_course_dir(root_dir, canonical, course["course_code"])
    dest_snap = dest_course_dir / SNAPSHOT_DIRNAME
    meta_path = dest_course_dir / META_FILENAME

    if dest_snap.is_dir() and meta_path.is_file() and not overwrite:
        return dest_snap

    dest_course_dir.mkdir(parents=True, exist_ok=True)
    for leftover in list(dest_course_dir.glob(f".{SNAPSHOT_DIRNAME}_staging_*")) + [dest_course_dir / ".tmp"]:
        if leftover.exists():
            shutil.rmtree(_fs_path(leftover), ignore_errors=True)
    staging = dest_course_dir / ".tmp"

    try:
        shutil.copytree(_fs_path(source), _fs_path(staging))
        if dest_snap.exists():
            _rmtree_with_retry(dest_snap)
        _replace_directory_with_retry(staging, dest_snap)
    finally:
        if staging.exists():
            shutil.rmtree(_fs_path(staging), ignore_errors=True)

    url = course_url_override if course_url_override is not None else (course.get("course_url") or "")
    meta = {
        "course_code": course["course_code"],
        "course_id": extract_course_id(url),
        "course_url": url,
        "language": course.get("language") or "English",
        "snapshot_date": str(snapshot_date)[:10],
        "block": canonical,
        "saved_at": datetime.now(timezone.utc).isoformat(),
    }
    write_json(meta_path, meta)
    return dest_snap


def find_weekly_snapshot_for_date(root_dir: str, course: dict, seed_date: str) -> Optional[Path]:
    """Locate `<seed_date>_extracted` for a course in all_course_history/."""
    history_root = os.path.join(root_dir, "all_course_history")
    snap_name = f"{seed_date}_extracted"
    candidates = [
        Path(history_root) / course["course_code"] / snap_name,
        Path(history_directory(history_root, course)) / snap_name,
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None


def seed_block_from_weekly_history(
    root_dir: str,
    block_name: str,
    seed_date: str,
    courses: Optional[List[dict]] = None,
    *,
    overwrite: bool = False,
) -> Dict[str, List[str]]:
    """
    One-time helper to seed block_history/<block_name>/ from existing
    all_course_history/<course>/<seed_date>_extracted snapshots.
    """
    canonical = normalize_block_id(block_name)
    if courses is None:
        courses = read_catalog(root_dir)["courses"]

    summary: Dict[str, List[str]] = {
        "seeded": [],
        "already_present": [],
        "missing": [],
    }

    for course in courses:
        code = course["course_code"]
        existing = snapshot_dir_for_block(root_dir, canonical, code)
        existing_meta = read_block_meta(root_dir, canonical, code)
        if existing and existing_meta and not overwrite:
            summary["already_present"].append(code)
            continue

        source = find_weekly_snapshot_for_date(root_dir, course, seed_date)
        if not source:
            summary["missing"].append(code)
            continue

        seed_url = course_url_for_seed_date(course, seed_date)
        save_course_block_snapshot(
            root_dir,
            canonical,
            course,
            str(source),
            seed_date,
            course_url_override=seed_url,
            overwrite=overwrite,
        )
        summary["seeded"].append(code)

    return summary


def prune_block_history(
    root_dir: str,
    keep: int = DEFAULT_RETENTION_BLOCKS,
    *,
    protect_blocks: Iterable[str] = (),
) -> List[str]:
    """
    Retain only the `keep` most recent blocks in block_history/ (plus any
    explicitly protected block IDs) and delete older block folders.
    """
    if keep < 1:
        raise ValueError("keep must be at least 1.")

    stored = list_stored_blocks(root_dir)
    if len(stored) <= keep:
        return []

    protected = {normalize_block_id(b) for b in protect_blocks}
    to_keep = set(stored[-keep:]) | protected
    removed = []

    base = block_history_root(root_dir)
    for name in stored:
        if name in to_keep:
            continue
        target = base / name
        _rmtree_with_retry(target)
        removed.append(name)

    return removed
