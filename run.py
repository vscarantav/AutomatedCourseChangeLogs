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


SKIPPED_SCHEDULED_TERM_BLOCKS = frozenset({"2027_Term1"})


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
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="Generate reports without automatically committing and pushing to GitHub."
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--review-links", nargs="*", metavar="CODE",
                       help="Reopen pending reviews, or check and review selected courses without starting exports.")
    modes.add_argument("--preview-links", nargs="*", metavar="CODE",
                       help="Preview Canvas link checks for the roster or selected course codes.")
    modes.add_argument("--term-report", action="store_true",
                       help="Generate a standalone Term Master-vs-Master comparison report.")
    modes.add_argument("--term-report-if-due", action="store_true",
                       help="Run the Term report only if today is in Week 1 of a scheduled block and not yet generated.")
    modes.add_argument("--seed-block", metavar="BLOCK",
                       help="Seed block_history/<BLOCK>/ (e.g. 2026_Term6) from existing weekly snapshots.")
    modes.add_argument("--regenerate-term-instructors", metavar="REPORT_KEY",
                       help="Regenerate the Instructors View Term report and summaries from selected items.")
    parser.add_argument("--selections-file", metavar="PATH",
                        help="Optional JSON file containing selected_ids for --regenerate-term-instructors.")
    parser.add_argument("--block", metavar="BLOCK",
                        help="Official scheduled block ID to generate for --term-report (e.g. 2027_Term1).")
    parser.add_argument("--prev-block", metavar="BLOCK",
                        help="Previous block ID in block_history/ to compare against (e.g. 2026_Term6).")
    parser.add_argument("--sample", type=int, metavar="N",
                        help="Randomly sample N eligible courses for --term-report testing.")
    parser.add_argument("--courses", nargs="+", metavar="CODE",
                        help="Restrict --term-report to specific course codes.")
    parser.add_argument("--from-date", metavar="YYYY-MM-DD",
                        help="Weekly snapshot date in all_course_history/ to copy when using --seed-block.")
    args = parser.parse_args()

    if args.term_report_if_due:
        from term_schedule import active_block_for_week1
        due_block = active_block_for_week1()
        if due_block is None:
            sys.exit(0)
        if due_block.block_id in SKIPPED_SCHEDULED_TERM_BLOCKS and not args.force:
            sys.exit(0)
        due_report = os.path.join(root_dir, "reports", f"term_report_{due_block.block_id}.html")
        if os.path.exists(due_report) and not args.force:
            sys.exit(0)
        term_lock = acquire_process_lock(os.path.join(root_dir, "reports", ".term-run.lock"))
        if term_lock is None:
            print("Another Term report instance is currently running.")
            sys.exit(0)
        try:
            from term_report import run_term_report
            run_term_report(
                root_dir,
                block=due_block,
                force=args.force,
                auto_publish=(False if args.no_push else None),
            )
        finally:
            try:
                import msvcrt
                term_lock.seek(0)
                msvcrt.locking(term_lock.fileno(), msvcrt.LK_UNLCK, 1)
                term_lock.close()
            except Exception:
                pass
        sys.exit(0)

    if args.seed_block:
        if not args.from_date:
            parser.error("--seed-block requires --from-date YYYY-MM-DD.")
        from block_history import seed_block_from_weekly_history
        result = seed_block_from_weekly_history(
            root_dir, args.seed_block, args.from_date, overwrite=args.force
        )
        print(
            f"Seeded {args.seed_block} from {args.from_date}: "
            f"{len(result['seeded'])} copied, {len(result['already_present'])} already present, "
            f"{len(result['missing'])} missing."
        )
        sys.exit(0)

    if args.regenerate_term_instructors:
        term_lock = acquire_process_lock(os.path.join(root_dir, "reports", ".term-run.lock"))
        if term_lock is None:
            print("Another Term report instance is currently running.")
            sys.exit(0)
        try:
            from term_report import regenerate_term_instructors_report
            regenerate_term_instructors_report(
                root_dir,
                args.regenerate_term_instructors,
                selections_file=args.selections_file,
                auto_publish=(False if args.no_push else True),
            )
        finally:
            try:
                import msvcrt
                term_lock.seek(0)
                msvcrt.locking(term_lock.fileno(), msvcrt.LK_UNLCK, 1)
                term_lock.close()
            except Exception:
                pass
        sys.exit(0)

    if args.term_report:
        selected_rows = None
        if args.courses:
            all_rows = read_catalog(root_dir)["courses"]
            wanted = {c.casefold() for c in args.courses}
            selected_rows = [r for r in all_rows if r["course_code"].casefold() in wanted]
            if len(selected_rows) != len(wanted):
                parser.error("One or more --courses codes were not found in the roster.")
        term_lock = acquire_process_lock(os.path.join(root_dir, "reports", ".term-run.lock"))
        if term_lock is None:
            print("Another Term report instance is currently running.")
            sys.exit(0)
        try:
            from term_report import run_term_report
            target_block = None
            if args.block:
                from term_schedule import get_block, parse_block_id
                yr, tm = parse_block_id(args.block)
                target_block = get_block(yr, tm)
                if target_block is None:
                    parser.error(f"Block '{args.block}' is not in the scheduled 2027-2029 block calendar.")
            run_term_report(
                root_dir,
                block=target_block,
                prev_block=args.prev_block,
                courses=selected_rows,
                sample_size=args.sample,
                force=args.force,
                auto_publish=(False if args.no_push else None),
            )
        finally:
            try:
                import msvcrt
                term_lock.seek(0)
                msvcrt.locking(term_lock.fileno(), msvcrt.LK_UNLCK, 1)
                term_lock.close()
            except Exception:
                pass
        sys.exit(0)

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
        print(f"Weekly report for {report_date} already exists at:\n  {report_file}")
        print("Skipping execution to avoid duplicate processing and duplicate emails.")
        print("To force a re-run, run: python run.py --force")
        from term_report import is_term_report_due, run_term_report
        due_block = is_term_report_due(root_dir)
        if due_block is not None and due_block.block_id not in SKIPPED_SCHEDULED_TERM_BLOCKS:
            term_lock = acquire_process_lock(os.path.join(root_dir, "reports", ".term-run.lock"))
            if term_lock is not None:
                try:
                    run_term_report(
                        root_dir,
                        block=due_block,
                        auto_publish=(False if args.no_push else None),
                    )
                finally:
                    try:
                        import msvcrt
                        term_lock.seek(0)
                        msvcrt.locking(term_lock.fileno(), msvcrt.LK_UNLCK, 1)
                        term_lock.close()
                    except Exception:
                        pass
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
        main.main(
            [row for row in courses if current.get(row["course_code"]) == row["course_url"]],
            auto_publish=(False if args.no_push else None),
        )
        from term_report import is_term_report_due, run_term_report
        due_block = is_term_report_due(root_dir)
        if due_block is not None and due_block.block_id not in SKIPPED_SCHEDULED_TERM_BLOCKS:
            print(f"\nWeek 1 of {due_block.display_label} detected; generating Term Master-vs-Master report...")
            term_lock = acquire_process_lock(os.path.join(root_dir, "reports", ".term-run.lock"))
            if term_lock is not None:
                try:
                    run_term_report(
                        root_dir,
                        block=due_block,
                        auto_publish=(False if args.no_push else None),
                    )
                finally:
                    try:
                        import msvcrt
                        term_lock.seek(0)
                        msvcrt.locking(term_lock.fileno(), msvcrt.LK_UNLCK, 1)
                        term_lock.close()
                    except Exception:
                        pass
    finally:
        if lock_handle:
            try:
                import msvcrt
                lock_handle.seek(0)
                msvcrt.locking(lock_handle.fileno(), msvcrt.LK_UNLCK, 1)
                lock_handle.close()
            except Exception:
                pass

