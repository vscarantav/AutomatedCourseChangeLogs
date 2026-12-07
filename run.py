import argparse
import datetime
import os
import subprocess
import sys

root_dir = os.path.dirname(os.path.abspath(__file__))

# Add the 'src' and 'scripts' directories to the Python path
src_path = os.path.join(root_dir, 'src')
scripts_path = os.path.join(root_dir, 'scripts')

if src_path not in sys.path:
    sys.path.insert(0, src_path)
if scripts_path not in sys.path:
    sys.path.insert(0, scripts_path)

from course_links import available_courses, pending_issue, read_catalog, read_queue, scan_courses


def acquire_process_lock(lock_file_path):
    """
    Acquires an exclusive OS-level file lock using msvcrt (Windows).
    Ensures that only one process can run the pipeline at a time.
    """
    os.makedirs(os.path.dirname(lock_file_path), exist_ok=True)
    try:
        import msvcrt
        lock_file = open(lock_file_path, 'a+')
        lock_file.seek(0)
        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        return lock_file
    except (OSError, IOError, ImportError):
        return None


def get_current_week_report_date():
    today = datetime.date.today()
    monday = today - datetime.timedelta(days=today.weekday())
    return monday.strftime("%Y-%m-%d")


def open_pending_review():
    queue = read_queue(root_dir)
    if not queue or not any(pending_issue(queue, c) for c in read_catalog(root_dir)["courses"]):
        return
    try:
        subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "--review-links"],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        print(f"Review is pending. Reopen with py -3 run.py --review-links. {exc}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Run the Canvas Course Change Log pipeline.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force execution even if this week's report already exists."
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--review-links", nargs="*", metavar="CODE",
                       help="Reopen pending reviews, or check and review selected courses without starting exports.")
    modes.add_argument("--preview-links", nargs="*", metavar="CODE",
                       help="Preview Canvas link checks for the roster or selected course codes.")
    args = parser.parse_args()

    if args.preview_links is not None or args.review_links is not None:
        rows = read_catalog(root_dir)["courses"]
        codes = {code.casefold() for code in (args.preview_links or args.review_links or [])}
        if codes:
            rows = [row for row in rows if row["course_code"].casefold() in codes]
            if len(rows) != len(codes):
                parser.error("One or more course codes were not found in the roster.")
        if args.preview_links is not None:
            scan_courses(root_dir, rows, preview=True)
            sys.exit(0)

        lock = acquire_process_lock(os.path.join(root_dir, "reports", ".link-review.lock"))
        if lock is not None:
            with lock:
                if codes:
                    scan_courses(root_dir, rows, selected_only=True)
                from course_link_dialog import review_pending
                review_pending(root_dir, rows)
        else:
            print("A Canvas link review window is already open.")
        sys.exit(0)

    # Guard 1: Prevent duplicate execution if this week's report was already completed
    report_date = get_current_week_report_date()
    report_file = os.path.join(root_dir, 'reports', f"report_{report_date}.html")

    if os.path.exists(report_file) and not args.force:
        open_pending_review()
        print(f"Weekly report for {report_date} already exists at:\n  {report_file}")
        print("Skipping execution to avoid duplicate processing and duplicate emails.")
        print("To force a re-run, run: python run.py --force")
        sys.exit(0)

    # Guard 2: Exclusive process lock to ensure another instance is not currently executing
    lock_path = os.path.join(root_dir, 'reports', '.run.lock')
    lock_handle = acquire_process_lock(lock_path)
    if lock_handle is None:
        print("Another instance of the Course Change Log Automator is currently running.")
        print("Exiting to prevent concurrent duplicate execution.")
        sys.exit(0)

    try:
        import fetch_exports
        import main
        courses, pending = scan_courses(root_dir, read_catalog(root_dir)["courses"])
        if pending:
            open_pending_review()
        print("Fetching today's Canvas exports...")
        fetch_exports.main(courses)
        # Reviews can finish during the other downloads. Capture those baselines
        # without ever waiting for an open (or dismissed) dialog.
        if pending:
            replacements = []
            for row in read_catalog(root_dir)["courses"]:
                issue = pending.get(row["course_code"])
                history = row.get("link_history")
                if (issue and history and history[-1]["previous_url"] == issue["url"]
                        and row["course_url"] != issue["url"]):
                    replacements.append(row)
            if replacements:
                fetch_exports.main(replacements)
                courses.extend(replacements)
        print("\nGenerating course change reports...")
        current = {row["course_code"]: row["course_url"] for row in available_courses(root_dir)}
        main.main([row for row in courses if current.get(row["course_code"]) == row["course_url"]])
    finally:
        if lock_handle:
            try:
                import msvcrt
                lock_handle.seek(0)
                msvcrt.locking(lock_handle.fileno(), msvcrt.LK_UNLCK, 1)
                lock_handle.close()
            except Exception:
                pass

