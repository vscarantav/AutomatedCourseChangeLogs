import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from requests import ConnectionError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import course_links as links
import main as reports


def master(course_id=42, code="BUS115", name="Applied Spreadsheets (English Master)"):
    return {"id": course_id, "sis_course_id": f"{code}.WWB.2", "course_code": code,
            "name": name, "term": {"name": "Master Courses"}, "workflow_state": "unpublished"}


class CourseLinkTests(unittest.TestCase):
    def setUp(self):
        settings = patch.object(links, "CANVAS_API_URL", "https://canvas.example")
        settings.start()
        self.addCleanup(settings.stop)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.row = {"course_code": "BUS115", "language": "English",
                    "course_url": "https://canvas.example/courses/348", "course_designer": "A"}
        self.other = dict(self.row, course_code="ART125", course_url="https://canvas.example/courses/3")
        links.write_json(self.root / "data/courses.json", {"courses": [self.row, self.other]})

    def queue_review(self):
        with patch.object(links, "get_course", side_effect=[master(name="Archived BUS115"), master(3, "ART125")]):
            available, pending = links.scan_courses(self.root, [self.row, self.other])
        self.assertEqual(available, [self.other])
        self.assertEqual(set(pending), {"BUS115"})

    def test_eligibility_uses_name_term_and_exact_identifier(self):
        pt = dict(self.row, course_code="MATH108X-PT", language="Portuguese")
        good = master(11, "MATH108X-PT", "Matemática (Portuguese Master)")
        dev = dict(good, name="Matemática (Portuguese Dev)")
        archived = dict(good, course_code="ARCHIVED_MATH108X")
        wrong_language = dict(good, name="Math (English Master)")
        wrong_term = dict(good, term={"name": "Teaching"})
        wrong_code = dict(good, sis_course_id="MATH108X.WWB.1")
        with patch.object(links, "search_account_courses", return_value=[
            dev, archived, wrong_language, wrong_term, wrong_code, good,
        ]):
            self.assertEqual(links.find_candidates(pt, {"account": 1}), [good])
        self.assertFalse(links.exclusion(master(name="Child Development (English Master)")))
        self.assertTrue(links.replacement_error(pt, dev, manual=True))

    def test_pending_survives_close_lookup_error_and_preview(self):
        self.queue_review()
        with patch.object(links, "get_course", side_effect=ConnectionError("offline")):
            links.scan_courses(self.root, [self.row, self.other])
        with patch.object(links, "get_course", return_value=master()):
            links.scan_courses(self.root, [self.row], preview=True)
        self.assertEqual(links.available_courses(self.root), [self.other])
        self.assertEqual(links.read_catalog(self.root)["courses"][0], self.row)

    def test_manual_recode_requires_confirmation_and_starts_separate_history(self):
        self.queue_review()
        new = master(code="BUS215")
        url = links.course_url(new)
        with patch.object(links, "get_course", return_value=new):
            with self.assertRaisesRegex(ValueError, "BUS115"):
                links.approve_link(self.root, self.row, url)
            links.approve_link(self.root, self.row, url + "/modules", manual=True)
            with self.assertRaisesRegex(ValueError, "saved link changed"):
                links.approve_link(self.root, self.row, url, manual=True)
        updated, other = links.available_courses(self.root)
        self.assertEqual(other, self.other)
        self.assertEqual(updated["course_url"], url)
        self.assertEqual(links.lookup_code(updated), "BUS215")
        self.assertEqual(updated["link_history"][0]["previous_url"], self.row["course_url"])
        self.assertNotEqual(links.history_directory(self.root, self.row),
                            links.history_directory(self.root, updated))
        self.assertTrue(links.replacement_week(updated, date.today()))
        self.assertFalse(links.replacement_week(updated, date.today() + timedelta(days=7)))

    def test_report_skips_update_week_even_with_two_new_snapshots(self):
        self.queue_review()
        with patch.object(links, "get_course", return_value=master()):
            links.approve_link(self.root, self.row, links.course_url(master()))
        updated = links.available_courses(self.root)[0]
        history = self.root / "all_course_history"
        old = Path(links.history_directory(history, self.row))
        new = Path(links.history_directory(history, updated))
        for name in ("2026-01-01_extracted", "2026-01-08_extracted"):
            (old / name).mkdir(parents=True)
            (new / name).mkdir(parents=True)
        with (patch.object(reports, "__file__", str(self.root / "src/main.py")),
              patch.object(reports, "load_config", return_value={}),
              patch.object(reports, "generate_diff_data", return_value={}) as diff,
              patch.object(reports, "enrich_courses_with_en_pt_parity", return_value=0) as parity,
              patch.object(reports, "generate_html_report", return_value="report") as render,
              patch.object(reports, "attribute_course_changes", return_value={"items_checked": 0}),
              patch.object(reports, "find_inaccessible_google_exports", return_value=[])):
            reports.main([updated])
            diff.assert_not_called()
            self.assertEqual(render.call_args.args[1], [])
            self.assertNotIn("BUS115", parity.call_args.kwargs["history_paths"])
            with patch.object(reports, "week_start_date", return_value=date.today() + timedelta(days=7)):
                reports.main([updated])
            self.assertEqual([Path(p).parent for p in diff.call_args.args[:2]], [new, new])

    def test_targeted_review_preserves_pending_courses_outside_selection(self):
        self.queue_review()
        with patch.object(links, "get_course", return_value=master(3, "ART125", "Art (English Dev)")):
            links.scan_courses(self.root, [self.other], selected_only=True)
        self.assertEqual(set(links.read_queue(self.root)), {"BUS115", "ART125"})

    def test_foreign_url_rejected_before_canvas_request(self):
        with patch.object(links, "get_course") as get_course:
            with self.assertRaises(ValueError):
                links.approve_link(self.root, self.row, "https://somewhere.example/courses/42")
            get_course.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows desktop review")
    def test_review_window_copy_no_paste_yes_and_close(self):
        import tkinter as tk
        from tkinter import ttk
        import course_link_dialog as dialog

        def lookup(view, operation, success, failure):
            try:
                result = operation()
            except Exception as error:
                failure(str(error))
            else:
                success(result)

        def button(parent, label):
            for child in parent.winfo_children():
                if isinstance(child, ttk.Button) and child.cget("text") == label:
                    return child
                found = button(child, label)
                if found is not None:
                    return found

        self.queue_review()
        review = (self.row, links.read_queue(self.root)["BUS115"])
        correct = master(67, "BUS215")
        with (patch.object(dialog.ReviewWindow, "lookup", lookup),
              patch.object(dialog, "find_candidates", return_value=[master(), master(43)]),
              patch.object(dialog, "get_course", return_value=correct),
              patch.object(links, "get_course", return_value=correct)):
            window = tk.Tk()
            window.withdraw()
            view = dialog.ReviewWindow(window, self.root, [review])
            with (patch.object(window, "clipboard_clear"),
                  patch.object(window, "clipboard_append") as copy):
                button(view.frame, "Copy URL").invoke()
                copy.assert_called_once_with(links.course_url(master()))
            window.destroy()
            self.assertEqual(links.available_courses(self.root), [self.other])

            window = tk.Tk()
            window.withdraw()
            view = dialog.ReviewWindow(window, self.root, [review])
            button(view.frame, "No").invoke()
            entry = next(w for w in view.frame.winfo_children() if isinstance(w, ttk.Entry))
            entry.insert(0, links.course_url(correct))
            button(view.frame, "Check URL").invoke()
            self.assertEqual(links.available_courses(self.root), [self.other])
            button(view.frame, "Yes").invoke()
            self.assertEqual(links.available_courses(self.root)[0]["course_url"], links.course_url(correct))
