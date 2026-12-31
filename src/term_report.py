"""Term Master-vs-Master comparison report runner."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import datetime
import hashlib
import json
import os
import random
import re
import tempfile
from typing import Iterable, List, Optional, Tuple

from dotenv import load_dotenv
import requests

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


def term_instructors_report_path(institutional_path: str) -> str:
    """Derive the paired Instructors View HTML path from an Institutional View path."""
    base, ext = os.path.splitext(institutional_path)
    if base.endswith("_instructors"):
        return institutional_path
    return f"{base}_instructors{ext or '.html'}"


def term_report_key_from_path(institutional_path: str) -> str:
    """Return canonical report key (filename stem without .html or _instructors)."""
    stem = os.path.splitext(os.path.basename(institutional_path))[0]
    if stem.endswith("_instructors"):
        stem = stem[: -len("_instructors")]
    return stem


def term_data_path(root_dir: str, report_key: str) -> str:
    """Return repo-local data snapshot path (excluded from GitHub Pages _site/)."""
    safe_key = re.sub(r"[^A-Za-z0-9._-]+", "_", str(report_key or "").strip())
    if not safe_key:
        raise ValueError("report_key must be non-empty.")
    return os.path.join(root_dir, "data", "term_reports", f"{safe_key}.json")


def compute_term_item_id(
    course_code: str,
    category_key: str,
    file_path: str,
    status: str,
    occurrence: int = 0,
) -> str:
    """Return a deterministic short ID for a single change item inside a Term report."""
    norm_path = str(file_path or "").replace("\\", "/").strip()
    raw = f"{course_code}|{category_key}|{norm_path}|{status}"
    if occurrence > 0:
        raw = f"{raw}#{occurrence}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def attach_term_item_ids(courses_data: List[dict]) -> List[dict]:
    """Ensure every change item in `courses_data` carries a stable unique `item_id`."""
    for course in courses_data:
        course_code = str(course.get("course_name") or "Unknown")
        seen: dict = {}
        categories = course.get("categories") or {}
        for cat_key, items in categories.items():
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                if item.get("item_id"):
                    continue
                fp = str(item.get("file_path") or item.get("file_title") or "")
                st = str(item.get("status") or "")
                sig = (cat_key, fp.replace("\\", "/").strip(), st)
                occ = seen.get(sig, 0)
                seen[sig] = occ + 1
                item["item_id"] = compute_term_item_id(
                    course_code, cat_key, fp, st, occurrence=occ
                )
    return courses_data


def build_term_instructors_index(
    root_dir: str,
    *,
    current_filename: Optional[str] = None,
) -> List[dict]:
    """
    Build the Instructors View sidebar index combining scheduled 2027-2029 blocks
    with any generated official term_report_<YYYY>_Term<N>_instructors.html files.
    Contains ONLY Instructors View links (never Institutional View links).
    """
    reports_dir = os.path.join(root_dir, "reports")
    official_re = re.compile(r"^term_report_(\d{4})_Term([1-6])_instructors\.html$")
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
        fname = f"term_report_{block.block_id}_instructors.html"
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


def write_term_instructors_index_js(root_dir: str, entries: List[dict]) -> str:
    """Write reports/term_instructors_index.js for Instructors View reports."""
    index_path = os.path.join(root_dir, "reports", "term_instructors_index.js")
    payload = "window.TERM_INSTRUCTORS_INDEX = " + json.dumps(entries, indent=2) + ";\n"
    _write_text_atomic(index_path, payload)
    return index_path


def _build_redirect_html(target_filename: str, title: str, label: str) -> str:
    safe_target = target_filename.replace('"', "&quot;")
    safe_title = title.replace("<", "&lt;").replace(">", "&gt;")
    safe_label = label.replace("<", "&lt;").replace(">", "&gt;")
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '    <meta charset="UTF-8">\n'
        '    <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        f'    <meta http-equiv="refresh" content="0; url={safe_target}">\n'
        f"    <title>{safe_title}</title>\n"
        f"    <script>window.location.replace({json.dumps(target_filename)});</script>\n"
        "</head>\n"
        '<body style="font-family: -apple-system, BlinkMacSystemFont, \'Segoe UI\', sans-serif; padding: 2rem; color: #102a43;">\n'
        f"    <p>Opening the latest {safe_label}&hellip;</p>\n"
        f'    <p><a href="{safe_target}">Continue to {safe_target}</a></p>\n'
        "</body>\n"
        "</html>\n"
    )


def write_term_redirect_page(
    root_dir: str,
    *,
    view_mode: str,
    target_filename: str,
    block_label: str = "",
) -> str:
    """Write a permanent landing redirect HTML page for Institutional or Instructors view."""
    is_instructors = str(view_mode or "institutional").strip().lower() == "instructors"
    page_name = "term-instructors.html" if is_instructors else "term-institutional.html"
    title = (
        "Course Update Report — Instructors View"
        if is_instructors
        else "Course Update Report — Institutional View"
    )
    suffix = f" ({block_label})" if block_label else ""
    label = f"{title}{suffix}"
    out_path = os.path.join(root_dir, "reports", page_name)
    _write_text_atomic(out_path, _build_redirect_html(target_filename, title, label))
    return out_path


_CATEGORY_TITLES_EN = {
    "manifest": "Modules page",
    "assignments": "Assignments",
    "pages": "Pages",
    "quizzes_banks": "Quizzes & Question Banks",
    "course_settings": "Course Settings",
    "rubrics": "Rubrics",
    "discussions": "Discussions",
    "external_resources": "External Resources",
    "files_media": "Files & Media",
    "other": "Other Files",
}

_CATEGORY_TITLES_PT = {
    "manifest": "Página de Módulos",
    "assignments": "Tarefas",
    "pages": "Páginas",
    "quizzes_banks": "Questionários e Bancos de Questões",
    "course_settings": "Configurações do Curso",
    "rubrics": "Rubricas",
    "discussions": "Discussões",
    "external_resources": "Recursos Externos",
    "files_media": "Arquivos e Mídia",
    "other": "Outros Arquivos",
}


def _fallback_item_summary(item: dict, cat_key: str, *, is_pt: bool) -> str:
    """Build a concise factual summary when an item (e.g. Added/Deleted/binary) lacks an AI summary."""
    title = str(item.get("file_title") or item.get("file_path") or "Item").strip()
    status_low = str(item.get("status") or "Modified").strip().lower()
    cat_label = (_CATEGORY_TITLES_PT if is_pt else _CATEGORY_TITLES_EN).get(cat_key, cat_key)
    if is_pt:
        if status_low.startswith("add"):
            return f"Adicionado em {cat_label}: {title}."
        if status_low.startswith("del"):
            return f"Removido de {cat_label}: {title}."
        return f"Atualizado em {cat_label}: {title}."
    if status_low.startswith("add"):
        return f"Added {title} in {cat_label}."
    if status_low.startswith("del"):
        return f"Removed {title} from {cat_label}."
    return f"Updated {title} in {cat_label}."


def _usable_item_summary(item: dict, cat_key: str, *, is_pt: bool) -> str:
    raw = str(item.get("ai_summary") or "").strip()
    if (
        raw
        and not raw.startswith("AI Summarization disabled")
        and not raw.startswith("AI Summarization failed")
    ):
        return raw
    return _fallback_item_summary(item, cat_key, is_pt=is_pt)


def filter_courses_for_instructors(
    courses_data: List[dict],
    selected_ids: Iterable[str],
) -> List[dict]:
    """
    Return a deep-copied subset of `courses_data` containing ONLY courses and items
    whose `item_id` is in `selected_ids`. Unselected items and courses with zero
    selected items are completely excluded.
    """
    selected_set = {str(x).strip() for x in (selected_ids or []) if str(x).strip()}
    if not selected_set:
        return []

    filtered: List[dict] = []
    for course in courses_data:
        categories = course.get("categories") or {}
        kept_categories = {}
        total_kept = 0
        for cat_key, items in categories.items():
            kept_items = [
                copy.deepcopy(item)
                for item in (items or [])
                if str(item.get("item_id") or "").strip() in selected_set
            ]
            kept_categories[cat_key] = kept_items
            total_kept += len(kept_items)

        if total_kept == 0:
            continue

        new_course = copy.deepcopy(course)
        new_course["categories"] = kept_categories
        new_course["has_changes"] = True
        new_course["category_ai_summaries"] = {}
        new_course["course_ai_summary"] = ""
        new_course["course_ai_impact"] = "N/A"
        filtered.append(new_course)

    return filtered


def regenerate_instructor_summaries(
    filtered_courses: List[dict],
    *,
    use_ai: bool = True,
) -> List[dict]:
    """
    Regenerate category-level and course-level summaries for `filtered_courses`
    using ONLY the items present in each course's filtered categories.
    """
    for course in filtered_courses:
        code = str(course.get("course_name") or "Unknown")
        language = str(course.get("language") or (
            "Portuguese" if code.upper().endswith("-PT") else "English"
        ))
        is_pt = language.lower().startswith("port")
        cat_titles = _CATEGORY_TITLES_PT if is_pt else _CATEGORY_TITLES_EN

        all_summaries: List[str] = []
        cat_ai_summaries = {}

        for cat_key, items in (course.get("categories") or {}).items():
            if not items:
                continue
            item_summaries = [
                _usable_item_summary(item, cat_key, is_pt=is_pt)
                for item in items
            ]
            all_summaries.extend(item_summaries)
            if use_ai:
                if len(item_summaries) == 1:
                    cat_ai_summaries[cat_key] = item_summaries[0]
                else:
                    try:
                        from ai_summarizer import summarize_category_changes
                        cat_ai_summaries[cat_key] = summarize_category_changes(
                            cat_titles.get(cat_key, cat_key),
                            item_summaries,
                            summary_language=language,
                        )
                    except Exception:
                        cat_ai_summaries[cat_key] = " ".join(item_summaries[:3])
            else:
                cat_ai_summaries[cat_key] = " ".join(item_summaries[:3])

        course["category_ai_summaries"] = cat_ai_summaries

        if all_summaries:
            if use_ai:
                try:
                    from ai_summarizer import summarize_course_changes
                    ai_res = summarize_course_changes(
                        all_summaries,
                        summary_language=language,
                        timeframe="term",
                    )
                    course["course_ai_summary"] = ai_res.get("summary", "")
                    course["course_ai_impact"] = ai_res.get("impact", "N/A")
                except Exception:
                    course["course_ai_summary"] = " ".join(all_summaries[:4])
                    course["course_ai_impact"] = "Low"
            else:
                course["course_ai_summary"] = " ".join(all_summaries[:4])
                course["course_ai_impact"] = "Low"

    return filtered_courses


def fetch_selected_ids_from_api(
    api_url: str,
    report_key: str,
    api_token: str = "",
    *,
    timeout: int = 20,
) -> Optional[List[str]]:
    """Fetch saved 'Show to instructors' item IDs from the curation Apps Script Web App."""
    url = str(api_url or "").strip()
    if not url:
        return None
    params = {"action": "get", "report_key": report_key}
    if api_token:
        params["token"] = api_token
    try:
        resp = requests.get(url, params=params, timeout=timeout)
        resp.raise_for_status()
        payload = resp.json()
        if isinstance(payload, dict) and payload.get("ok"):
            ids = payload.get("selected_ids")
            if isinstance(ids, list):
                return [str(x).strip() for x in ids if str(x).strip()]
    except Exception as exc:
        print(f"Warning: could not fetch saved instructor selections from curation API: {exc}")
    return None


def save_term_report_data(
    root_dir: str,
    report_key: str,
    *,
    institutional_filename: str,
    instructors_filename: str,
    report_meta: dict,
    courses_data: List[dict],
    skipped_courses: Optional[List[dict]] = None,
    selected_item_ids: Optional[List[str]] = None,
) -> str:
    """Persist structured Term report data in data/term_reports/<report_key>.json."""
    path = term_data_path(root_dir, report_key)
    payload = {
        "schema_version": 1,
        "report_key": report_key,
        "institutional_filename": institutional_filename,
        "instructors_filename": instructors_filename,
        "report_meta": report_meta,
        "courses_data": courses_data,
        "skipped_courses": list(skipped_courses or []),
        "selected_item_ids": list(selected_item_ids or []),
    }
    _write_text_atomic(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return path


def load_term_report_data(root_dir: str, report_key: str) -> dict:
    """Load persisted structured Term report data from data/term_reports/<report_key>.json."""
    path = term_data_path(root_dir, report_key)
    if not os.path.isfile(path):
        raise FileNotFoundError(
            f"Term report data file not found: {path}. "
            "Re-run the Term report first to generate its structured data snapshot."
        )
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def rerender_term_institutional_report(root_dir: str, report_key: str) -> str:
    """Re-render an Institutional View HTML report from its saved data snapshot without re-diffing."""
    load_dotenv(os.path.join(root_dir, ".env"))
    stored = load_term_report_data(root_dir, report_key)
    courses_data = attach_term_item_ids(stored.get("courses_data") or [])
    report_meta = dict(stored.get("report_meta") or {})
    institutional_filename = str(
        stored.get("institutional_filename") or report_meta.get("filename") or f"{report_key}.html"
    )
    instructors_filename = str(
        stored.get("instructors_filename")
        or os.path.basename(term_instructors_report_path(institutional_filename))
    )
    report_meta["filename"] = institutional_filename
    report_meta["instructors_filename"] = instructors_filename
    report_meta["report_key"] = report_key

    sidebar_entries = build_term_reports_index(
        root_dir,
        current_filename=institutional_filename,
        current_meta=report_meta,
    )
    curation_api_url = os.getenv("TERM_CURATION_API_URL", "").strip()
    curation_api_token = os.getenv("TERM_CURATION_API_TOKEN", "").strip()
    initial_selected_ids = [
        str(x).strip() for x in (stored.get("selected_item_ids") or []) if str(x).strip()
    ]
    html_output = generate_term_html_report(
        courses_data,
        report_meta,
        skipped_courses=stored.get("skipped_courses") or [],
        available_reports=sidebar_entries,
        view_mode="institutional",
        curation_api_url=curation_api_url,
        curation_api_token=curation_api_token,
        initial_selected_ids=initial_selected_ids,
    )
    output_path = os.path.join(root_dir, "reports", institutional_filename)
    _write_text_atomic(output_path, html_output)
    return output_path


def regenerate_term_instructors_report(
    root_dir: str,
    report_key: str,
    *,
    selected_ids: Optional[Iterable[str]] = None,
    selections_file: Optional[str] = None,
    api_url: Optional[str] = None,
    api_token: Optional[str] = None,
    use_ai: bool = True,
    auto_publish: Optional[bool] = False,
) -> str:
    """
    Rebuild ONLY the static Instructors View HTML report for `report_key` using
    strictly the items marked 'Show to instructors', regenerating course and
    category summaries via Gemini. Leaves the Institutional View unchanged.
    """
    load_dotenv(os.path.join(root_dir, ".env"))
    stored = load_term_report_data(root_dir, report_key)

    courses_data = attach_term_item_ids(stored.get("courses_data") or [])
    report_meta = dict(stored.get("report_meta") or {})
    institutional_filename = str(
        stored.get("institutional_filename") or report_meta.get("filename") or f"{report_key}.html"
    )
    instructors_filename = str(
        stored.get("instructors_filename")
        or os.path.basename(term_instructors_report_path(institutional_filename))
    )

    resolved_ids: List[str]
    if selected_ids is not None:
        resolved_ids = [str(x).strip() for x in selected_ids if str(x).strip()]
    elif selections_file:
        with open(selections_file, "r", encoding="utf-8") as fh:
            raw_sel = json.load(fh)
        if isinstance(raw_sel, list):
            resolved_ids = [str(x).strip() for x in raw_sel if str(x).strip()]
        elif isinstance(raw_sel, dict):
            ids_val = raw_sel.get("selected_ids") or raw_sel.get("selected_item_ids") or []
            resolved_ids = [str(x).strip() for x in ids_val if str(x).strip()]
        else:
            resolved_ids = []
    else:
        eff_url = api_url if api_url is not None else os.getenv("TERM_CURATION_API_URL", "")
        eff_tok = api_token if api_token is not None else os.getenv("TERM_CURATION_API_TOKEN", "")
        fetched = fetch_selected_ids_from_api(eff_url, report_key, eff_tok) if eff_url else None
        if fetched is not None:
            resolved_ids = fetched
        else:
            resolved_ids = [
                str(x).strip()
                for x in (stored.get("selected_item_ids") or [])
                if str(x).strip()
            ]

    # Deduplicate preserving order
    deduped_ids = list(dict.fromkeys(resolved_ids))
    filtered_courses = filter_courses_for_instructors(courses_data, deduped_ids)
    if filtered_courses:
        print(
            f"Regenerating Instructors View summaries for {len(filtered_courses)} course(s) "
            f"({len(deduped_ids)} selected item(s))..."
        )
        regenerate_instructor_summaries(filtered_courses, use_ai=use_ai)
    else:
        print(f"No items selected for {report_key}; generating empty Instructors View.")

    instructors_meta = dict(report_meta)
    instructors_meta["filename"] = instructors_filename
    instructors_meta["report_key"] = report_key
    instructors_meta["view_mode"] = "instructors"
    instructors_meta["selected_count"] = sum(
        sum(len(items) for items in (c.get("categories") or {}).values())
        for c in filtered_courses
    )

    instructors_sidebar = build_term_instructors_index(
        root_dir,
        current_filename=instructors_filename,
    )
    instructors_html = generate_term_html_report(
        filtered_courses,
        instructors_meta,
        skipped_courses=[],
        available_reports=instructors_sidebar,
        view_mode="instructors",
    )

    instructors_output_path = os.path.join(root_dir, "reports", instructors_filename)
    _write_text_atomic(instructors_output_path, instructors_html)
    instructors_index_path = write_term_instructors_index_js(root_dir, instructors_sidebar)
    instructors_redirect_path = None
    if not report_meta.get("is_sample"):
        instructors_redirect_path = write_term_redirect_page(
            root_dir,
            view_mode="instructors",
            target_filename=instructors_filename,
            block_label=str(report_meta.get("block_label") or ""),
        )

    # Persist updated selected_item_ids back into data/term_reports/<report_key>.json
    data_path = save_term_report_data(
        root_dir,
        report_key,
        institutional_filename=institutional_filename,
        instructors_filename=instructors_filename,
        report_meta=report_meta,
        courses_data=courses_data,
        skipped_courses=stored.get("skipped_courses") or [],
        selected_item_ids=deduped_ids,
    )
    print(f"Instructors View saved to {instructors_output_path}")

    if auto_publish:
        label = report_meta.get("block_label") or report_key
        publish_files = [instructors_output_path, instructors_index_path, data_path]
        if instructors_redirect_path:
            publish_files.append(instructors_redirect_path)
        pub_result = publish_reports_to_git(
            root_dir,
            publish_files,
            f"Update Instructors View Term report for {label}",
            enabled=True,
        )
        print(f"GitHub Pages publish: {pub_result['message']}")

    return instructors_output_path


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
    comparable_jobs = []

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

        comparable_jobs.append({
            "index": len(comparable_jobs),
            "code": code,
            "language": language,
            "programs": programs,
            "course_url": course_url,
            "prev_snap_dir": str(prev_snap_dir),
            "curr_snap_dir": str(curr_snap_dir),
            "prev_date": prev_meta.get("snapshot_date"),
            "curr_date": curr_snap_date,
        })

    def _run_course_diff(job: dict) -> dict:
        diff_data = generate_diff_data(
            job["prev_snap_dir"],
            job["curr_snap_dir"],
            job["code"],
            update_streak=False,
            summary_language=job["language"],
            summary_timeframe="term",
            ignore_routine_dates=True,
        )
        diff_data["course_url"] = job["course_url"]
        diff_data["language"] = job["language"]
        diff_data["programs"] = job["programs"]
        diff_data["comparison"] = {
            "previous_date": job["prev_date"],
            "current_date": job["curr_date"],
        }
        return diff_data

    total_jobs = len(comparable_jobs)
    max_workers = max(1, min(6, total_jobs))
    if max_workers <= 1:
        for job in comparable_jobs:
            print(
                f"  Comparing {job['code']}: {prev_block_id} ({job['prev_date'] or '?'}) -> {job['curr_date']}",
                flush=True,
            )
            courses_data.append(_run_course_diff(job))
    else:
        ordered_results: List[Optional[dict]] = [None] * total_jobs
        completed_count = 0
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_job = {
                executor.submit(_run_course_diff, job): job
                for job in comparable_jobs
            }
            for future in as_completed(future_to_job):
                job = future_to_job[future]
                ordered_results[job["index"]] = future.result()
                completed_count += 1
                print(
                    f"  [{completed_count}/{total_jobs}] Compared {job['code']}: "
                    f"{prev_block_id} ({job['prev_date'] or '?'}) -> {job['curr_date']}",
                    flush=True,
                )
        courses_data = [item for item in ordered_results if item is not None]

    attach_term_item_ids(courses_data)

    output_filename = os.path.basename(output_path)
    instructors_output_path = term_instructors_report_path(output_path)
    instructors_filename = os.path.basename(instructors_output_path)
    report_key = term_report_key_from_path(output_path)

    curation_api_url = os.getenv("TERM_CURATION_API_URL", "").strip()
    curation_api_token = os.getenv("TERM_CURATION_API_TOKEN", "").strip()

    report_meta = {
        "report_date": today_iso,
        "block_id": current_block_id,
        "block_label": current_block_label,
        "prev_block_id": prev_block_id,
        "prev_block_label": prev_block_label,
        "is_sample": is_sample,
        "filename": output_filename,
        "instructors_filename": instructors_filename,
        "report_key": report_key,
    }
    sidebar_entries = build_term_reports_index(
        root_dir,
        current_filename=output_filename,
        current_meta=report_meta,
    )

    # Preserve any previously saved selections for this report_key (defaults to empty / unchecked)
    initial_selected_ids: List[str] = []
    existing_data_file = term_data_path(root_dir, report_key)
    if os.path.isfile(existing_data_file):
        try:
            with open(existing_data_file, "r", encoding="utf-8") as fh:
                prev_saved = json.load(fh)
            initial_selected_ids = [
                str(x).strip()
                for x in (prev_saved.get("selected_item_ids") or [])
                if str(x).strip()
            ]
        except Exception:
            initial_selected_ids = []

    html_output = generate_term_html_report(
        courses_data,
        report_meta,
        skipped_courses=skipped_courses,
        available_reports=sidebar_entries,
        view_mode="institutional",
        curation_api_url=curation_api_url,
        curation_api_token=curation_api_token,
        initial_selected_ids=initial_selected_ids,
    )
    _write_text_atomic(output_path, html_output)
    term_index_path = write_term_reports_index_js(root_dir, sidebar_entries)
    print(f"\nTerm Institutional View saved to {output_path}")

    # Persist structured report data so GitHub Actions or local CLI can regenerate
    # Instructors View summaries from only the checked items without re-diffing.
    data_snapshot_path = save_term_report_data(
        root_dir,
        report_key,
        institutional_filename=output_filename,
        instructors_filename=instructors_filename,
        report_meta=report_meta,
        courses_data=courses_data,
        skipped_courses=skipped_courses,
        selected_item_ids=initial_selected_ids,
    )

    # Build paired Instructors View (initially empty unless selections already exist)
    instructors_courses = filter_courses_for_instructors(courses_data, initial_selected_ids)
    if instructors_courses:
        regenerate_instructor_summaries(instructors_courses, use_ai=True)
    instructors_meta = dict(report_meta)
    instructors_meta["filename"] = instructors_filename
    instructors_meta["view_mode"] = "instructors"
    instructors_sidebar = build_term_instructors_index(
        root_dir,
        current_filename=instructors_filename,
    )
    instructors_html = generate_term_html_report(
        instructors_courses,
        instructors_meta,
        skipped_courses=[],
        available_reports=instructors_sidebar,
        view_mode="instructors",
    )
    _write_text_atomic(instructors_output_path, instructors_html)
    instructors_index_path = write_term_instructors_index_js(root_dir, instructors_sidebar)
    print(f"Term Instructors View saved to {instructors_output_path}")

    if not is_sample:
        inst_redirect_path = write_term_redirect_page(
            root_dir,
            view_mode="institutional",
            target_filename=output_filename,
            block_label=current_block_label,
        )
        instr_redirect_path = write_term_redirect_page(
            root_dir,
            view_mode="instructors",
            target_filename=instructors_filename,
            block_label=current_block_label,
        )
        pub_result = publish_reports_to_git(
            root_dir,
            [
                output_path,
                instructors_output_path,
                inst_redirect_path,
                instr_redirect_path,
                term_index_path,
                instructors_index_path,
                data_snapshot_path,
            ],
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
