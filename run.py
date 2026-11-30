import argparse
import datetime
import os
import sys

root_dir = os.path.dirname(os.path.abspath(__file__))

# Add the 'src' and 'scripts' directories to the Python path
src_path = os.path.join(root_dir, 'src')
scripts_path = os.path.join(root_dir, 'scripts')

if src_path not in sys.path:
    sys.path.insert(0, src_path)
if scripts_path not in sys.path:
    sys.path.insert(0, scripts_path)

# pyrefly: ignore [missing-import]
import fetch_exports
# pyrefly: ignore [missing-import]
import main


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


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Run the Canvas Course Change Log pipeline.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force execution even if this week's report already exists."
    )
    args = parser.parse_args()

    # Guard 1: Prevent duplicate execution if this week's report was already completed
    report_date = get_current_week_report_date()
    report_file = os.path.join(root_dir, 'reports', f"report_{report_date}.html")

    if os.path.exists(report_file) and not args.force:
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
        print("Fetching today's Canvas exports...")
        fetch_exports.main()
        print("\nGenerating course change reports...")
        main.main()
    finally:
        if lock_handle:
            try:
                import msvcrt
                lock_handle.seek(0)
                msvcrt.locking(lock_handle.fileno(), msvcrt.LK_UNLCK, 1)
                lock_handle.close()
            except Exception:
                pass

