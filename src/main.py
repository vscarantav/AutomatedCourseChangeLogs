import os
import re
import datetime
import tempfile
from config_loader import load_config
from course_links import available_courses, history_directory, replacement_week
from imscc_handler import extract_imscc
from differ import generate_diff_data
from content_attributor import attribute_course_changes
from page_attributor import course_id_from_url
from html_reporter import (
    build_parity_reports_index,
    build_weekly_reports_index,
    generate_html_report,
    generate_parity_html_report,
    write_parity_index_html,
    write_parity_reports_index_js,
    write_reports_index_html,
    write_weekly_reports_index_js,
)
from emailer import send_report
from git_publisher import publish_reports_to_git
from link_auditor import find_inaccessible_google_exports
from parity_comparer import enrich_courses_with_en_pt_parity
from parity_tracker import apply_parity_tracking, load_parity_state


def snapshot_date_from_directory(directory_name):
    suffix = "_extracted"
    if directory_name.endswith(suffix):
        return directory_name[:-len(suffix)]
    return directory_name


def get_designer_recipient(designer_email):
    """Resolve a designer's inbox. Returns None so callers skip rather than
    fall back to another address when the roster has no usable email."""
    if not designer_email:
        return None
    return str(designer_email).strip() or None


def week_start_date(day=None):
    """Monday of the given day's ISO week (the saved weekly report identity)."""
    day = day or datetime.date.today()
    return day - datetime.timedelta(days=day.weekday())


def main(courses=None, auto_publish=None):
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    config = load_config(root_dir)
    
    if courses is None:
        courses = available_courses(root_dir)
    history_dir = os.path.join(root_dir, "all_course_history")
    
    report_week = week_start_date()
    report_date = report_week.isoformat()
    print(f"Starting Automated Course Change Logs for week of {report_date}")
    
    if not courses:
        print("No courses found in JSON.")
        return
        
    courses_data = []
    
    history_paths = {c["course_code"]: history_directory(history_dir, c) for c in courses
                     if not replacement_week(c, report_week)}
    for course in courses:
        course_code = course.get("course_code")
        print(f"\nProcessing Course: {course_code}")
        
        course_dir = history_directory(history_dir, course)
        
        if not os.path.exists(course_dir):
            print(f"No history found for {course_code}. Run fetch scripts first.")
            continue
            
        # First, find any new .imscc files and extract them (this will auto-delete them)
        imscc_files = [f for f in os.listdir(course_dir) if f.endswith('.imscc')]
        for imscc in imscc_files:
            imscc_path = os.path.join(course_dir, imscc)
            try:
                extract_imscc(imscc_path)
            except Exception as e:
                print(f"Failed to extract {imscc}: {e}")
                
        # Now find all extracted directories
        if course_code not in history_paths:
            print(f"Skipping {course_code} in the report for its replacement week.")
            continue
        extracted_dirs = [d for d in os.listdir(course_dir) if d.endswith('_extracted') and os.path.isdir(os.path.join(course_dir, d))]
        extracted_dirs.sort(
            key=lambda d: ((re.search(r"\d{4}-\d{2}-\d{2}", d) or None) and re.search(r"\d{4}-\d{2}-\d{2}", d).group(0) or "", d),
            reverse=True,
        ) # Newest first by YYYY-MM-DD date
        
        if len(extracted_dirs) < 2:
            print(f"Not enough history for {course_code} to run a diff (needs at least 2 exports).")
            continue
            
        current_extract_dir = os.path.join(course_dir, extracted_dirs[0])
        previous_extract_dir = os.path.join(course_dir, extracted_dirs[1])
        
        print(f"Comparing {extracted_dirs[1]} -> {extracted_dirs[0]}")
        
        course_data = generate_diff_data(previous_extract_dir, current_extract_dir, course_code)
        course_data["comparison_period"] = {
            "previous_date": snapshot_date_from_directory(extracted_dirs[1]),
            "current_date": snapshot_date_from_directory(extracted_dirs[0]),
        }
        course_data["course_url"] = course.get("course_url", "")
        canvas_course_id = course_id_from_url(course.get("course_url"))
        try:
            attribution_stats = attribute_course_changes(
                course_data,
                canvas_course_id,
                previous_extract_dir,
                current_extract_dir,
            )
            if attribution_stats["items_checked"]:
                print(
                    "Content attribution: "
                    f"{attribution_stats['items_attributed']}/"
                    f"{attribution_stats['items_checked']} changes attributed."
                )
        except Exception as e:
            print(f"Content attribution failed for {course_code}: {e}")

        try:
            link_issues = find_inaccessible_google_exports(current_extract_dir)
            course_data["inaccessible_google_exports"] = link_issues
            if link_issues:
                print(
                    f"Inaccessible Google export links: {len(link_issues)} "
                    "flagged for Course Designers."
                )
        except Exception as e:
            print(f"Google link audit failed for {course_code}: {e}")
            course_data["inaccessible_google_exports"] = []

        course_data["designer"] = course.get("course_designer", "Unknown")
        course_data["programs"] = list(course.get("programs") or [])
        courses_data.append(course_data)

    print("\nRunning EN/PT language parity audit (English is canon)...")
    parity_state = load_parity_state(root_dir)
    try:
        pairs = enrich_courses_with_en_pt_parity(
            courses_data,
            history_dir,
            history_paths=history_paths,
            parity_state=parity_state,
            report_date=report_date,
        )
        print(f"EN/PT parity compared {pairs} course pair(s).")
    except Exception as e:
        print(f"EN/PT parity enrichment failed: {e}")

    parity_api_url = config.get("parity_intentional_api_url", "")
    parity_api_token = config.get("parity_intentional_api_token", "")
    tracking_result = apply_parity_tracking(
        root_dir,
        courses_data,
        report_date,
        state=parity_state,
        api_url=parity_api_url,
        api_token=parity_api_token,
    )
    parity_fixed_summary = tracking_result.get("fixed_summary")
        
    weekly_entries = build_weekly_reports_index(root_dir, current_date=report_date)
    full_report_html = generate_html_report(
        report_date,
        courses_data,
        default_designer="all",
        available_reports=weekly_entries,
    )

    parity_entries = build_parity_reports_index(root_dir, current_date=report_date)
    parity_report_html = generate_parity_html_report(
        report_date,
        courses_data,
        default_designer="all",
        available_reports=parity_entries,
        parity_fixed_summary=parity_fixed_summary,
        parity_api_url=parity_api_url,
        parity_api_token=parity_api_token,
    )
    
    reports_dir = os.path.join(root_dir, 'reports')
    os.makedirs(reports_dir, exist_ok=True)
    # Page 1: Weekly Course Changes Report (Summary + Detailed Changes)
    master_report_path = os.path.join(reports_dir, f"report_{report_date}.html")
    with open(master_report_path, 'w', encoding='utf-8') as f:
        f.write(full_report_html)
    weekly_index_js_path = write_weekly_reports_index_js(root_dir, weekly_entries)
    reports_index_html_path = write_reports_index_html(root_dir, weekly_entries)

    # Page 2: Dedicated Language Parity Audit Report
    parity_report_path = os.path.join(reports_dir, f"parity_report_{report_date}.html")
    with open(parity_report_path, 'w', encoding='utf-8') as f:
        f.write(parity_report_html)
    parity_index_js_path = write_parity_reports_index_js(root_dir, parity_entries)
    parity_index_html_path = write_parity_index_html(root_dir, parity_entries)
        
    print(f"\nWeekly report saved to {master_report_path}")
    print(f"Language Parity report saved to {parity_report_path}")

    should_publish = config.get("auto_git_push", True) if auto_publish is None else bool(auto_publish)
    publish_paths = [
        master_report_path,
        weekly_index_js_path,
        reports_index_html_path,
        parity_report_path,
        parity_index_js_path,
        parity_index_html_path,
        tracking_result.get("state_path"),
        tracking_result.get("snapshot_path"),
    ]
    pub_result = publish_reports_to_git(
        root_dir,
        [p for p in publish_paths if p],
        f"Publish weekly and parity reports for {report_date}",
        enabled=should_publish,
    )
    print(f"GitHub Pages publish: {pub_result['message']}")
    
    # Send personalized emails to each designer (temp files only; not saved to reports/)
    unique_designers = {}
    for c in courses:
        name = c.get("course_designer")
        email = c.get("designer_email")
        if name and email and name not in unique_designers:
            unique_designers[name] = email
            
    for designer_name, designer_email in unique_designers.items():
        print(f"\nGenerating personalized report for {designer_name}...")
        designer_html = generate_html_report(
            report_date,
            courses_data,
            default_designer=designer_name,
            parity_fixed_summary=parity_fixed_summary,
            parity_api_url=parity_api_url,
            parity_api_token=parity_api_token,
        )
        
        recipient = get_designer_recipient(designer_email)
        if not recipient:
            print(f"No email on file for {designer_name}. Skipping.")
            continue

        safe_name = designer_name.replace(' ', '_').replace('.', '')
        with tempfile.TemporaryDirectory() as tmp_dir:
            designer_report_path = os.path.join(
                tmp_dir, f"report_{report_date}_{safe_name}.html"
            )
            with open(designer_report_path, 'w', encoding='utf-8') as f:
                f.write(designer_html)

            print(f"Sending email to {designer_name} <{recipient}>...")
            send_report(
                f"Canvas Course Changes - {report_date}",
                designer_html,
                designer_report_path,
                config,
                recipient_email=recipient,
                designer_name=designer_name,
            )
        
    print("\nDone.")

if __name__ == "__main__":
    main()
