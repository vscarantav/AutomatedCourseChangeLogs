"""Term Master-vs-Master comparison report runner."""

import datetime
import json
import os
import random
import re
import tempfile
from typing import List, Optional, Tuple

from dotenv import load_dotenv

from block_history import (
    DEFAULT_RETENTION_BLOCKS,
    extract_course_id,
    latest_stored_block,
    prune_block_history,
    read_block_meta,
    save_course_block_snapshot,
    snapshot_dir_for_block,
)
from course_links import available_courses, history_directory
from differ import generate_diff_data
from git_publisher import publish_reports_to_git
from html_reporter import generate_term_html_report
from imscc_handler import extract_imscc
from term_schedule import (
    BLOCK_SCHEDULE,
    TermBlock,
    active_block_for_week1,
    format_block_label,
    normalize_block_id,
)


def week_start_date(day: Optional[datetime.date] = None) -> datetime.date:
    target = day or datetime.date.today()
    return target - datetime.timedelta(days=target.weekday())


def term_report_path(root_dir: str, block_id: str) -> str:
    canonical = normalize_block_id(block_id)
    return os.path.join(root_dir, "reports", f"term_report_{canonical}.html")


def build_term_reports_index(
    root_dir: str,
    *,
    current_filename: Optional[str] = None,
    current_meta: Optional[dict] = None,
) -> List[dict]:
    """
    Build the sidebar index combining scheduled 2027-2029 blocks with any
    generated official term_report_<YYYY>_Term<N>.html files in reports/.
    Sample/preview files are excluded so real reports stay clean.
    """
    reports_dir = os.path.join(root_dir, "reports")
    official_re = re.compile(r"^term_report_(\d{4})_Term([1-6])\.html$")
    existing_official = set()
    if os.path.isdir(reports_dir):
        existing_official = {
            name for name in os.listdir(reports_dir)
            if official_re.match(name)
        }
    if current_filename and official_re.match(current_filename):
        existing_official.add(current_filename)

    scheduled_filenames = set()
    entries: List[dict] = []

    for block in BLOCK_SCHEDULE:
        fname = f"term_report_{block.block_id}.html"
        scheduled_filenames.add(fname)
        entries.append({
            "id": block.block_id,
            "label": f"{block.year} Block {block.term}",
            "year": block.year,
            "term": block.term,
            "filename": fname,
            "available": fname in existing_official,
            "is_sample": False,
        })

    # Also surface any generated YYYY_TermN reports outside BLOCK_SCHEDULE (e.g. 2030+)
    for fname in sorted(existing_official - scheduled_filenames):
        m = official_re.match(fname)
        if m:
            yr, tm = int(m.group(1)), int(m.group(2))
            entries.append({
                "id": f"{yr}_Term{tm}",
                "label": f"{yr} Block {tm}",
                "year": yr,
                "term": tm,
                "filename": fname,
                "available": True,
                "is_sample": False,
            })

    return entries


def write_term_reports_index_js(root_dir: str, entries: List[dict]) -> str:
    """Write reports/term_reports_index.js so all saved term reports share live sidebar links."""
    index_path = os.path.join(root_dir, "reports", "term_reports_index.js")
    payload = "window.TERM_REPORTS_INDEX = " + json.dumps(entries, indent=2) + ";\n"
    _write_text_atomic(index_path, payload)
    return index_path


def is_term_report_due(root_dir: str, day: Optional[datetime.date] = None) -> Optional[TermBlock]:
    """
    Return the active Week 1 TermBlock if today falls within Week 1 of a scheduled
    block and that block's term report does not yet exist; otherwise return None.
    """
    block = active_block_for_week1(day)
    if block is None:
        return None
    if os.path.exists(term_report_path(root_dir, block.block_id)):
        return None
    return block


def _extract_pending_imscc(course_dir: str) -> None:
    if not os.path.isdir(course_dir):
        return
    for name in os.listdir(course_dir):
        if not name.endswith(".imscc"):
            continue
        imscc_path = os.path.join(course_dir, name)
        try:
            extract_imscc(imscc_path, delete_after=True)
        except Exception as exc:
            print(f"Failed to extract {name} in {course_dir}: {exc}")


def _find_latest_weekly_snapshot(
    root_dir: str,
    course: dict,
    *,
    min_date: Optional[str] = None,
) -> Optional[Tuple[str, str]]:
    """Return (snapshot_path, YYYY-MM-DD) for the newest weekly Master export of `course`."""
    history_root = os.path.join(root_dir, "all_course_history")
    course_dir = history_directory(history_root, course)
    if not os.path.isdir(course_dir):
        return None

    _extract_pending_imscc(course_dir)

    extracted = [
        name
        for name in os.listdir(course_dir)
        if name.endswith("_extracted") and os.path.isdir(os.path.join(course_dir, name))
    ]
    extracted.sort(reverse=True)

    for folder in extracted:
        date_str = folder[:10]
        if min_date and date_str < min_date:
            continue
        return os.path.join(course_dir, folder), date_str

    return None


def _select_sample_courses(
    root_dir: str,
    courses: List[dict],
    prev_block_id: str,
    sample_size: int,
    *,
    sample_seed: Optional[int] = None,
) -> List[dict]:
    """Randomly sample courses, preferring ones with a matching previous-block baseline."""
    matching_pool = []
    fallback_pool = []
    for course in courses:
        code = course["course_code"]
        prev_snap = snapshot_dir_for_block(root_dir, prev_block_id, code)
        prev_meta = read_block_meta(root_dir, prev_block_id, code) or {}
        curr_id = extract_course_id(course.get("course_url"))
        prev_id = prev_meta.get("course_id")
        if prev_snap and (not prev_id or not curr_id or prev_id == curr_id):
            matching_pool.append(course)
        else:
            fallback_pool.append(course)

    rng = random.Random(sample_seed)
    pool = matching_pool if len(matching_pool) >= sample_size else matching_pool + fallback_pool
    k = min(sample_size, len(pool))
    return rng.sample(pool, k)


def _write_text_atomic(output_path: str, content: str) -> None:
    output_dir = os.path.dirname(output_path)
    os.makedirs(output_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=output_dir, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, output_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def run_term_report(
    root_dir: str,
    *,
    block: Optional[TermBlock] = None,
    prev_block: Optional[str] = None,
    courses: Optional[List[dict]] = None,
    sample_size: Optional[int] = None,
    sample_seed: Optional[int] = None,
    fetch_missing_masters: bool = True,
    force: bool = False,
    day: Optional[datetime.date] = None,
    keep_blocks: int = DEFAULT_RETENTION_BLOCKS,
    fetcher=None,
    auto_publish: Optional[bool] = None,
) -> Optional[str]:
    """
    Generate a standalone Term Master-vs-Master HTML report saved to reports/.

    - Scheduled full runs archive the current week's Master snapshots into
      block_history/<block_id>/, compare against block_history/<prev_block_id>/,
      and prune block_history/ to retain only the `keep_blocks` most recent blocks.
    - Sample or subset runs compare against `prev_block` without writing to or
      pruning block_history/, and write to a separate `_sample` report filename.
    """
    today = day or datetime.date.today()
    load_dotenv(os.path.join(root_dir, ".env"))
    today_iso = today.isoformat()
    week_monday_iso = week_start_date(today).isoformat()

    is_sample = bool(sample_size)
    is_subset = courses is not None

    if block is None and not is_sample and not is_subset and not prev_block:
        block = active_block_for_week1(today)

    is_scheduled_full = bool(block is not None and not is_sample and not is_subset)

    if is_scheduled_full:
        assert block is not None
        current_block_id = block.block_id
        current_block_label = block.display_label
        prev_block_id = normalize_block_id(prev_block) if prev_block else block.previous_block_id
        prev_block_label = format_block_label(prev_block_id)
        output_path = term_report_path(root_dir, current_block_id)
        if os.path.exists(output_path) and not force:
            print(f"Term report for {current_block_label} already exists at:\n  {output_path}")
            return None
        save_to_block_history = True
        prune_after = True
    else:
        prev_block_id = normalize_block_id(prev_block) if prev_block else latest_stored_block(root_dir)
        if not prev_block_id:
            raise RuntimeError(
                "No previous block found in block_history/. Seed a baseline block first "
                "(e.g., py -3 run.py --seed-block 2026_Term6 --from-date 2026-11-02)."
            )
        prev_block_label = format_block_label(prev_block_id)
        if block is not None:
            current_block_id = block.block_id
            current_block_label = block.display_label
        else:
            current_block_id = f"Current_{today_iso}"
            current_block_label = f"Current Masters ({today_iso})"
        suffix = "sample_" if is_sample else "manual_"
        output_path = os.path.join(
            root_dir,
            "reports",
            f"term_report_{prev_block_id}_vs_current_{suffix}{today_iso}.html",
        )
        save_to_block_history = False
        prune_after = False

    selected_courses = list(courses) if courses is not None else available_courses(root_dir)
    if not selected_courses:
        print("No active courses available for the term report.")
        return None

    if sample_size:
        selected_courses = _select_sample_courses(
            root_dir,
            selected_courses,
            prev_block_id,
            sample_size,
            sample_seed=sample_seed,
        )
        sampled_codes = ", ".join(c["course_code"] for c in selected_courses)
        print(f"Randomly selected {len(selected_courses)} course(s): {sampled_codes}")

    # Reuse this week's freshly exported Master snapshots when present; fetch only missing ones.
    missing_master_courses = []
    for course in selected_courses:
        snap = _find_latest_weekly_snapshot(root_dir, course, min_date=week_monday_iso)
        if snap is None:
            missing_master_courses.append(course)

    if missing_master_courses and fetch_missing_masters:
        print(f"Fetching fresh Master exports for {len(missing_master_courses)} course(s)...")
        if fetcher is not None:
            fetcher(missing_master_courses)
        else:
            import fetch_exports
            fetch_exports.main(missing_master_courses)

    print(
        f"Generating Term Master-vs-Master report ({prev_block_label} -> {current_block_label}) "
        f"for {len(selected_courses)} course(s)..."
    )

    courses_data = []
    skipped_courses = []

    for course in selected_courses:
        code = course["course_code"]
        language = course.get("language") or ("Portuguese" if code.upper().endswith("-PT") else "English")
        programs = list(course.get("programs") or [])
        course_url = course.get("course_url") or ""
        curr_course_id = extract_course_id(course_url)

        snap_info = _find_latest_weekly_snapshot(root_dir, course, min_date=week_monday_iso)
        if snap_info is None:
            snap_info = _find_latest_weekly_snapshot(root_dir, course)

        if snap_info is None:
            skipped_courses.append({
                "course_code": code,
                "language": language,
                "programs": programs,
                "reason": "No current Master snapshot available.",
            })
            continue

        curr_snap_dir, curr_snap_date = snap_info

        if save_to_block_history:
            save_course_block_snapshot(
                root_dir,
                current_block_id,
                course,
                curr_snap_dir,
                curr_snap_date,
            )

        prev_snap_dir = snapshot_dir_for_block(root_dir, prev_block_id, code)
        prev_meta = read_block_meta(root_dir, prev_block_id, code) or {}

        if prev_snap_dir is None:
            skipped_courses.append({
                "course_code": code,
                "language": language,
                "programs": programs,
                "reason": (
                    f"No {prev_block_label} baseline found"
                    + ("; current Master saved for next block." if save_to_block_history else ".")
                ),
            })
            continue

        prev_course_id = prev_meta.get("course_id")
        if prev_course_id and curr_course_id and str(prev_course_id) != str(curr_course_id):
            skipped_courses.append({
                "course_code": code,
                "language": language,
                "programs": programs,
                "reason": (
                    f"Master course link changed since {prev_block_label} "
                    f"(Canvas ID {prev_course_id} -> {curr_course_id}); recorded as new baseline."
                ),
            })
            continue

        print(f"  Comparing {code}: {prev_block_id} ({prev_meta.get('snapshot_date') or '?'}) -> {curr_snap_date}")
        diff_data = generate_diff_data(
            str(prev_snap_dir),
            str(curr_snap_dir),
            code,
            update_streak=False,
            summary_language=language,
            summary_timeframe="term",
            ignore_routine_dates=True,
        )
        diff_data["course_url"] = course_url
        diff_data["language"] = language
        diff_data["programs"] = programs
        diff_data["comparison"] = {
            "previous_date": prev_meta.get("snapshot_date"),
            "current_date": curr_snap_date,
        }
        courses_data.append(diff_data)

    output_filename = os.path.basename(output_path)
    report_meta = {
        "report_date": today_iso,
        "block_id": current_block_id,
        "block_label": current_block_label,
        "prev_block_id": prev_block_id,
        "prev_block_label": prev_block_label,
        "is_sample": is_sample,
        "filename": output_filename,
    }
    sidebar_entries = build_term_reports_index(
        root_dir,
        current_filename=output_filename,
        current_meta=report_meta,
    )
    html_output = generate_term_html_report(
        courses_data,
        report_meta,
        skipped_courses=skipped_courses,
        available_reports=sidebar_entries,
    )
    _write_text_atomic(output_path, html_output)
    term_index_path = write_term_reports_index_js(root_dir, sidebar_entries)
    print(f"\nTerm report saved to {output_path}")

    if not is_sample:
        pub_result = publish_reports_to_git(
            root_dir,
            [output_path, term_index_path],
            f"Publish Term report for {current_block_label}",
            enabled=auto_publish,
        )
        print(f"GitHub Pages publish: {pub_result['message']}")

    if prune_after:
        removed = prune_block_history(
            root_dir,
            keep=keep_blocks,
            protect_blocks=(current_block_id,),
        )
        if removed:
            print(f"Pruned old block_history folder(s): {', '.join(removed)}")

    return output_path
