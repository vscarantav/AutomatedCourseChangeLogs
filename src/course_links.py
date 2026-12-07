"""Canvas master-course discovery and the local replacement review queue."""

import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import requests

from canvas_exporter import CANVAS_API_URL, get_course, search_account_courses


def read_catalog(root):
    return json.loads((Path(root) / "data/courses.json").read_text(encoding="utf-8"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    output = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8")
    temporary = Path(output.name)
    try:
        with output:
            json.dump(value, output, indent=2, ensure_ascii=False)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def course_id_from_link(url):
    origin = urlsplit(CANVAS_API_URL)
    link = urlsplit((url or "").strip())
    match = re.fullmatch(r"/courses/([1-9][0-9]*)(?:/.*)?", link.path)
    if (link.scheme != "https" or link.netloc.lower() != origin.netloc.lower()
            or not match):
        raise ValueError(f"Paste a course URL from https://{origin.netloc}/courses/.")
    return match[1]


def course_url(course):
    return f"{CANVAS_API_URL.rstrip('/')}/courses/{int(course['id'])}"


def exclusion(course):
    name = (course.get("name") or "").replace("_", " ")
    code = (course.get("course_code") or "").replace("_", " ")
    if re.search(r"\barchived\b", f"{name} {code}", re.I):
        return "Archived"
    if re.search(r"\bdev\b", name, re.I):
        return "Dev"
    return ""


def canvas_code(course):
    identifier = course.get("sis_course_id") or course.get("course_code") or ""
    return identifier.split(".")[0].strip()


def lookup_code(row):
    return row.get("canvas_lookup_code") or row["course_code"]


def replacement_error(row, course, *, manual=False):
    reason = exclusion(course)
    if reason:
        return f"Canvas marks this course {reason}."
    if (course.get("term") or {}).get("name", "").strip().casefold() != "master courses":
        return "Canvas must identify the term as Master Courses."
    name = course.get("name") or ""
    if not all(re.search(rf"\b{re.escape(word)}\b", name, re.I)
               for word in (row["language"], "Master")):
        return f"The course name must identify a {row['language']} master."
    # SIS IDs begin with the exact roster code, including the -PT suffix.
    identifier = canvas_code(course)
    if not identifier:
        return "Canvas did not return a course identifier."
    if not manual and identifier.casefold() != lookup_code(row).casefold():
        return f"The Canvas identifier must match {lookup_code(row)}."
    return ""


def find_candidates(row, issue):
    courses = search_account_courses(issue["account"], lookup_code(row))
    return [course for course in courses if not replacement_error(row, course)]


def queue_path(root):
    return Path(root) / "reports/course_link_reviews.json"


def read_queue(root):
    path = queue_path(root)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def pending_issue(queue, row):
    issue = queue.get(row["course_code"])
    if issue and issue["url"] == row.get("course_url"):
        return issue


def available_courses(root):
    queue = read_queue(root)
    return [row for row in read_catalog(root)["courses"] if not pending_issue(queue, row)]


def history_directory(history_root, row):
    directory = Path(history_root) / row["course_code"]
    if row.get("link_history"):
        course_id = course_id_from_link(row['course_url'])
        directory = directory / f"canvas-{course_id}-r{len(row['link_history'])}"
    return str(directory)


def replacement_week(row, day):
    monday = day - timedelta(days=day.weekday())
    return any(change["report_week"] == monday.isoformat() for change in row.get("link_history", []))


def inspect_link(row):
    if not row.get("course_url"):
        return {"reason": "No saved URL", "account": "self"}
    try:
        course_id = course_id_from_link(row.get("course_url"))
    except ValueError:
        return {"reason": "Invalid stored URL", "account": "self"}
    try:
        course = get_course(course_id)
    except requests.HTTPError as exc:
        if exc.response is None or exc.response.status_code != 404:
            raise
        return {"reason": "Canvas could not find the stored course", "account": "self"}
    reason = exclusion(course)
    if reason:
        return {"reason": reason, "account": course.get("root_account_id") or "self"}


def scan_courses(root, rows, *, preview=False, selected_only=False):
    """Persist findings before the independent review window opens."""
    previous = read_queue(root)
    queue = {}
    available = []
    for row in rows:
        code = row["course_code"]
        try:
            issue = inspect_link(row)
        except (requests.RequestException, ValueError) as exc:
            print(f"{code}: Canvas lookup failed; skipping this run. {exc}")
            issue = pending_issue(previous, row)
            if not issue:
                continue
        if not issue:
            available.append(row)
            if preview:
                print(f"{code}: current link is eligible.")
            continue
        queue[code] = {**issue, "url": row.get("course_url")}
        print(f"{code}: {issue['reason']}. Link review required.")
        if preview:
            try:
                candidates = find_candidates(row, issue)
                for course in candidates:
                    print(f"  {course['name']}  {course_url(course)}")
                if not candidates:
                    print("  No eligible replacement found.")
            except (requests.RequestException, ValueError) as exc:
                print(f"  Canvas search failed: {exc}")
    if not preview:
        save_scan(root, rows, queue, selected_only)
    return available, queue


def save_scan(root, rows, queue, selected_only):
    # Serialize only the local commit. A manual lookup must never hold the
    # weekly job's execution lock while waiting on Canvas or on the user.
    path = queue_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        current = read_queue(root)
        selected = {row["course_code"] for row in rows}
        saved = {code: issue for code, issue in current.items() if selected_only and code not in selected}
        saved.update(queue)
        if saved != current:
            write_json(path, saved)


def approve_link(root, row, url, *, manual=False):
    """Revalidate against Canvas and the latest roster before committing."""
    course = get_course(course_id_from_link(url))
    error = replacement_error(row, course, manual=manual)
    if error:
        raise ValueError(error)
    catalog = read_catalog(root)
    current = next((c for c in catalog["courses"] if c["course_code"] == row["course_code"]), None)
    if not current or current.get("course_url") != row.get("course_url"):
        raise ValueError("The saved link changed. Reopen the review to see the current entry.")
    if not pending_issue(read_queue(root), current):
        raise ValueError("This course no longer needs review.")
    new_url = course_url(course)
    if current.get("course_url") == new_url:
        raise ValueError("This is the existing link. Choose a replacement.")
    now = datetime.now(timezone.utc)
    day = now.astimezone().date()
    current.setdefault("link_history", []).append({
        "previous_url": current.get("course_url"), "new_url": new_url,
        "approved_at": now.isoformat(), "report_week": (day - timedelta(days=day.weekday())).isoformat(),
    })
    if canvas_code(course).casefold() != lookup_code(current).casefold():
        current["canvas_lookup_code"] = canvas_code(course)
    current["course_url"] = new_url
    write_json(Path(root) / "data/courses.json", catalog)
