import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from block_history import (
    course_url_for_seed_date,
    list_stored_blocks,
    prune_block_history,
    read_block_meta,
    save_course_block_snapshot,
    seed_block_from_weekly_history,
    snapshot_dir_for_block,
)
from differ import generate_diff_data
from html_reporter import generate_term_html_report
from term_report import (
    is_term_report_due,
    load_term_report_data,
    regenerate_term_instructors_report,
    run_term_report,
    term_instructors_report_path,
    term_report_key_from_path,
    term_report_path,
)
from term_schedule import (
    BLOCK_SCHEDULE,
    active_block_for_week1,
    format_block_label,
    normalize_block_id,
    parse_block_id,
    previous_term,
)


def _write_snapshot(directory: Path, page_html: str) -> None:
    wiki = directory / "wiki_content"
    wiki.mkdir(parents=True, exist_ok=True)
    (wiki / "lesson-1.html").write_text(
        f"<html><head><title>Lesson 1</title></head><body>{page_html}</body></html>",
        encoding="utf-8",
    )


class TestTermSchedule(unittest.TestCase):
    def test_schedule_contains_all_18_confirmed_mondays(self):
        self.assertEqual(len(BLOCK_SCHEDULE), 18)
        for block in BLOCK_SCHEDULE:
            self.assertEqual(block.start_date.weekday(), 0, f"{block} must start on Monday")
        self.assertEqual(BLOCK_SCHEDULE[0].start_date, datetime.date(2027, 1, 4))
        self.assertEqual(BLOCK_SCHEDULE[-1].start_date, datetime.date(2029, 10, 29))

    def test_week1_matching_covers_mon_through_sun(self):
        mon = active_block_for_week1(datetime.date(2027, 1, 4))
        wed = active_block_for_week1(datetime.date(2027, 1, 6))
        sun = active_block_for_week1(datetime.date(2027, 1, 10))
        self.assertIsNotNone(mon)
        self.assertEqual(mon.block_id, "2027_Term1")
        self.assertEqual(mon.previous_block_id, "2026_Term6")
        self.assertEqual(wed, mon)
        self.assertEqual(sun, mon)

        # Day before Week 1 and Week 2 Monday must return None
        self.assertIsNone(active_block_for_week1(datetime.date(2027, 1, 3)))
        self.assertIsNone(active_block_for_week1(datetime.date(2027, 1, 11)))

    def test_previous_term_and_parsing(self):
        self.assertEqual(previous_term(2027, 1), (2026, 6))
        self.assertEqual(previous_term(2027, 2), (2027, 1))
        self.assertEqual(parse_block_id("2026 Term 6"), (2026, 6))
        self.assertEqual(parse_block_id("2026 Block 6"), (2026, 6))
        self.assertEqual(normalize_block_id("2026 term 6"), "2026_Term6")
        self.assertEqual(format_block_label("2026_Term6"), "2026 Block 6")


class TestBlockHistoryAndDiffer(unittest.TestCase):
    def test_seed_preserves_pre_replacement_course_id(self):
        course = {
            "course_code": "GS170",
            "language": "English",
            "course_url": "https://byupw.instructure.com/courses/31868",
            "link_history": [
                {
                    "previous_url": "https://byupw.instructure.com/courses/381",
                    "new_url": "https://byupw.instructure.com/courses/31868",
                    "approved_at": "2026-12-07T17:48:00+00:00",
                    "report_week": "2026-12-07",
                }
            ],
        }
        self.assertEqual(
            course_url_for_seed_date(course, "2026-11-02"),
            "https://byupw.instructure.com/courses/381",
        )
        self.assertEqual(
            course_url_for_seed_date(course, "2026-12-14"),
            "https://byupw.instructure.com/courses/31868",
        )

    def test_seed_and_prune_keeps_two_newest_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            catalog = {
                "courses": [
                    {
                        "course_code": "BUS105",
                        "language": "English",
                        "course_url": "https://byupw.instructure.com/courses/309",
                    }
                ]
            }
            (root / "data" / "courses.json").write_text(json.dumps(catalog), encoding="utf-8")
            snap_src = root / "all_course_history" / "BUS105" / "2026-11-02_extracted"
            _write_snapshot(snap_src, "<p>Initial content</p>")

            result = seed_block_from_weekly_history(tmp, "2026_Term6", "2026-11-02")
            self.assertEqual(result["seeded"], ["BUS105"])
            meta = read_block_meta(tmp, "2026_Term6", "BUS105")
            self.assertEqual(meta["course_id"], "309")
            self.assertEqual(meta["snapshot_date"], "2026-11-02")

            # Add two newer blocks and prune with keep=2
            save_course_block_snapshot(tmp, "2027_Term1", catalog["courses"][0], str(snap_src), "2027-01-04")
            save_course_block_snapshot(tmp, "2027_Term2", catalog["courses"][0], str(snap_src), "2027-03-01")
            removed = prune_block_history(tmp, keep=2)
            self.assertEqual(removed, ["2026_Term6"])
            self.assertEqual(list_stored_blocks(tmp), ["2027_Term1", "2027_Term2"])

    def test_generate_diff_data_update_streak_false_does_not_touch_state_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_snap = root / "old_extracted"
            new_snap = root / "course" / "2027-01-04_extracted"
            _write_snapshot(old_snap, "<p>Same text</p>")
            _write_snapshot(new_snap, "<p>Same text</p>")

            state_file = root / "course" / "state.json"
            state_file.write_text(
                json.dumps({"zero_changes_streak": 4, "last_current_snapshot": "2026-12-28_extracted"}),
                encoding="utf-8",
            )

            data = generate_diff_data(str(old_snap), str(new_snap), "BUS105", update_streak=False)
            self.assertFalse(data["has_changes"])
            self.assertEqual(data["zero_changes_streak"], 0)

            after = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(after["zero_changes_streak"], 4)
            self.assertEqual(after["last_current_snapshot"], "2026-12-28_extracted")

    def test_canvas_default_schema_ignored_everywhere_and_routine_dates_ignored_for_term_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_snap = root / "old"
            new_snap = root / "new"
            (old_snap / "g11111111111111111111111111111111").mkdir(parents=True)
            (new_snap / "g11111111111111111111111111111111").mkdir(parents=True)
            (old_snap / "course_settings").mkdir(parents=True)
            (new_snap / "course_settings").mkdir(parents=True)

            # 1) Only Canvas default-false schema additions -> ignored in BOTH weekly & term
            (old_snap / "course_settings" / "rubrics.xml").write_text(
                "<rubrics>\n<rubric>\n<title>R1</title>\n</rubric>\n</rubrics>\n",
                encoding="utf-8",
            )
            (new_snap / "course_settings" / "rubrics.xml").write_text(
                "<rubrics>\n<rubric>\n<title>R1</title>\n<hide_points>false</hide_points>\n</rubric>\n</rubrics>\n",
                encoding="utf-8",
            )
            (old_snap / "g11111111111111111111111111111111" / "assignment_settings.xml").write_text(
                "<assignment>\n<title>A1</title>\n<due_at>2026-11-01T23:59:59</due_at>\n<available>true</available>\n</assignment>\n",
                encoding="utf-8",
            )
            (new_snap / "g11111111111111111111111111111111" / "assignment_settings.xml").write_text(
                "<assignment>\n<title>A1</title>\n<due_at>2027-01-15T23:59:59</due_at>\n<available>false</available>\n<rubric_self_assessment_enabled>false</rubric_self_assessment_enabled>\n</assignment>\n",
                encoding="utf-8",
            )

            with patch("ai_summarizer.summarize_change", return_value="Date changed."), \
                 patch("ai_summarizer.summarize_category_changes", return_value="Dates."), \
                 patch("ai_summarizer.summarize_course_changes", return_value={"summary": "Dates.", "impact": "Low"}):
                # Weekly: ignores hide_points=false (rubrics.xml unchanged), keeps due_at/available
                weekly = generate_diff_data(str(old_snap), str(new_snap), "BUS105", update_streak=False)
                self.assertEqual(weekly["categories"]["rubrics"], [])
                self.assertEqual(len(weekly["categories"]["assignments"]), 1)

                # Term: ignores BOTH Canvas defaults AND routine due_at/available shifts
                term = generate_diff_data(
                    str(old_snap),
                    str(new_snap),
                    "BUS105",
                    update_streak=False,
                    ignore_routine_dates=True,
                )
                self.assertFalse(term["has_changes"])
                self.assertEqual(term["categories"]["assignments"], [])
                self.assertEqual(term["categories"]["rubrics"], [])

            # 2) Real toggle to true IS still detected
            (new_snap / "course_settings" / "rubrics.xml").write_text(
                "<rubrics>\n<rubric>\n<title>R1</title>\n<hide_points>true</hide_points>\n</rubric>\n</rubrics>\n",
                encoding="utf-8",
            )
            with patch("ai_summarizer.summarize_change", return_value="Hide points enabled."), \
                 patch("ai_summarizer.summarize_category_changes", return_value="Rubric updated."), \
                 patch("ai_summarizer.summarize_course_changes", return_value={"summary": "Rubric.", "impact": "Low"}):
                term_real = generate_diff_data(
                    str(old_snap),
                    str(new_snap),
                    "BUS105",
                    update_streak=False,
                    ignore_routine_dates=True,
                )
                self.assertTrue(term_real["has_changes"])
                self.assertEqual(len(term_real["categories"]["rubrics"]), 1)

    def test_external_url_addition_consolidates_three_files_into_external_resources(self):
        from html_reporter import generate_html_report

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_snap = root / "old"
            new_snap = root / "new"
            (old_snap / "course_settings").mkdir(parents=True)
            (new_snap / "course_settings").mkdir(parents=True)

            old_manifest = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<manifest xmlns="http://www.imsglobal.org/xsd/imsccv1p1/imscp_v1p1">\n'
                '  <organizations><organization identifier="org_1"><item identifier="LearningModules">\n'
                '    <item identifier="mod_1"><title>Instructor Resources</title>\n'
                '      <item identifier="item_existing" identifierref="res_existing"><title>Guide</title></item>\n'
                '    </item>\n'
                '  </item></organization></organizations>\n'
                '  <resources>\n'
                '    <resource identifier="res_existing" type="webcontent"><file href="wiki_content/guide.html"/></resource>\n'
                '  </resources>\n'
                '</manifest>\n'
            )
            new_manifest = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<manifest xmlns="http://www.imsglobal.org/xsd/imsccv1p1/imscp_v1p1">\n'
                '  <organizations><organization identifier="org_1"><item identifier="LearningModules">\n'
                '    <item identifier="mod_1"><title>Instructor Resources</title>\n'
                '      <item identifier="item_ext_1" identifierref="res_ext_1"><title>Instructor Dashboard</title></item>\n'
                '      <item identifier="item_existing" identifierref="res_existing"><title>Guide</title></item>\n'
                '    </item>\n'
                '  </item></organization></organizations>\n'
                '  <resources>\n'
                '    <resource identifier="res_existing" type="webcontent"><file href="wiki_content/guide.html"/></resource>\n'
                '    <resource identifier="res_ext_1" type="imswl_xmlv1p1"><file href="res_ext_1.xml"/></resource>\n'
                '  </resources>\n'
                '</manifest>\n'
            )
            old_mod = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<modules><module identifier="mod_1"><title>Instructor Resources</title><items>\n'
                '  <item identifier="item_existing"><title>Guide</title><position>1</position><workflow_state>unpublished</workflow_state></item>\n'
                '</items></module></modules>\n'
            )
            new_mod = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<modules><module identifier="mod_1"><title>Instructor Resources</title><items>\n'
                '  <item identifier="item_ext_1"><content_type>ExternalUrl</content_type><workflow_state>unpublished</workflow_state><title>Instructor Dashboard</title><url>https://example.edu/dashboard</url><position>1</position></item>\n'
                '  <item identifier="item_existing"><title>Guide</title><position>2</position><workflow_state>unpublished</workflow_state></item>\n'
                '</items></module></modules>\n'
            )
            weblink = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<webLink xmlns="http://www.imsglobal.org/xsd/imsccv1p1/imswl_v1p1">\n'
                '  <title>Instructor Dashboard</title>\n'
                '  <url href="https://example.edu/dashboard"/>\n'
                '</webLink>\n'
            )

            (old_snap / "imsmanifest.xml").write_text(old_manifest, encoding="utf-8")
            (new_snap / "imsmanifest.xml").write_text(new_manifest, encoding="utf-8")
            (old_snap / "course_settings" / "module_meta.xml").write_text(old_mod, encoding="utf-8")
            (new_snap / "course_settings" / "module_meta.xml").write_text(new_mod, encoding="utf-8")
            (new_snap / "res_ext_1.xml").write_text(weblink, encoding="utf-8")

            with patch("ai_summarizer.summarize_change", return_value="Added Instructor Dashboard external link."), \
                 patch("ai_summarizer.summarize_category_changes", return_value="Added external link."), \
                 patch("ai_summarizer.summarize_course_changes", return_value={"summary": "Added dashboard link.", "impact": "Low"}):
                diff = generate_diff_data(str(old_snap), str(new_snap), "BUS117", update_streak=False)

            # 3 Canvas files collapse into 1 External Resources item!
            self.assertTrue(diff["has_changes"])
            self.assertEqual(len(diff["categories"]["external_resources"]), 1)
            self.assertEqual(diff["categories"]["manifest"], [])
            self.assertEqual(diff["categories"]["course_settings"], [])
            self.assertEqual(diff["categories"]["other"], [])
            ext_item = diff["categories"]["external_resources"][0]
            self.assertEqual(ext_item["file_title"], "Instructor Dashboard")
            self.assertEqual(ext_item["status"], "Added")
            self.assertTrue(any("https://example.edu/dashboard" in l for l in ext_item["diff_lines"]))

            # Both weekly and block HTML reports render the new External Resources category
            diff["designer"] = "Designer A"
            diff["language"] = "English"
            weekly_html = generate_html_report("2026-12-07", [diff])
            block_html = generate_term_html_report([diff], {"report_date": "2026-12-07", "block_id": "2027_Term1"})
            self.assertIn("External Resources (1 change)", block_html)
            self.assertIn("External Resources (1 changes)", weekly_html)

            # Verify Portuguese course items render localized UI labels
            pt_diff = dict(diff)
            pt_diff["course_name"] = "BUS117-PT"
            pt_diff["language"] = "Portuguese"
            pt_diff["comparison"] = {"previous_date": "2026-11-02", "current_date": "2026-12-07"}
            pt_block_html = generate_term_html_report([pt_diff], {"report_date": "2026-12-07", "block_id": "2027_Term1"})
            self.assertIn("Versões do curso comparadas:", pt_block_html)
            self.assertIn("Recursos Externos (1 alteração)", pt_block_html)
            self.assertIn(">Adicionado<", pt_block_html)
            self.assertIn(">Recurso Externo<", pt_block_html)
            self.assertIn("<strong>Resumo de IA:</strong>", pt_block_html)
            # Single-item category keeps the per-file AI summary (inside diff-views-container) and omits the top duplicate
            pt_cat_html = pt_block_html.split('data-category="external_resources"', 1)[1].split('</div></div>', 1)[0]
            self.assertEqual(pt_cat_html.count("class='ai-summary'"), 1)
            self.assertLess(pt_cat_html.index("class='diff-views-container'"), pt_cat_html.index("class='ai-summary'"))
            self.assertIn("Impacto: Baixo", pt_block_html)

            # Unrelated edit in module_meta.xml alongside external URL is still preserved!
            new_mod_with_edit = new_mod.replace(
                "<title>Guide</title><position>2</position><workflow_state>unpublished</workflow_state>",
                "<title>Guide</title><position>2</position><workflow_state>published</workflow_state>",
            )
            (new_snap / "course_settings" / "module_meta.xml").write_text(new_mod_with_edit, encoding="utf-8")
            with patch("ai_summarizer.summarize_change", return_value="Updated."), \
                 patch("ai_summarizer.summarize_category_changes", return_value="Updated."), \
                 patch("ai_summarizer.summarize_course_changes", return_value={"summary": "Updated.", "impact": "Low"}):
                diff2 = generate_diff_data(str(old_snap), str(new_snap), "BUS117", update_streak=False)

            self.assertEqual(len(diff2["categories"]["external_resources"]), 1)
            self.assertEqual(len(diff2["categories"]["course_settings"]), 1)
            self.assertEqual(diff2["categories"]["manifest"], [])

    def test_qti_titles_dedup_non_cc_quiz_and_ignore_lti_export_id_uuid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_snap = root / "old"
            new_snap = root / "new"
            qid = "gfc304d0d48efb532aa6b822cfe0e6930"
            bid = "g5edd56fae45eefefb2e85edc3687206b"
            unfiled_en_id = "gaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            unfiled_pt_id = "gbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
            for snap, q_text, b_text, export_uuid in (
                (old_snap, "Old question", "Old bank prompt", "11111111-1111-1111-1111-111111111111"),
                (new_snap, "Updated longer question text", "Updated longer bank prompt text", "22222222-2222-2222-2222-222222222222"),
            ):
                (snap / qid).mkdir(parents=True)
                (snap / "non_cc_assessments").mkdir(parents=True)
                (snap / "external_content").mkdir(parents=True)

                qti_xml = (
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<questestinterop>\n'
                    f'  <assessment ident="{qid}" title="S01 - Questionário: Expectativas do Curso">\n'
                    f'    <item><presentation><material><mattext>{q_text}</mattext></material></presentation></item>\n'
                    '  </assessment>\n'
                    '</questestinterop>\n'
                )
                def _bank(ident, title):
                    return (
                        '<?xml version="1.0" encoding="UTF-8"?>\n'
                        '<questestinterop>\n'
                        f'  <objectbank ident="{ident}">\n'
                        '    <qtimetadata><qtimetadatafield><fieldlabel>bank_title</fieldlabel>'
                        f'<fieldentry>{title}</fieldentry></qtimetadatafield></qtimetadata>\n'
                        f'    <item><presentation><material><mattext>{b_text}</mattext></material></presentation></item>\n'
                        '  </objectbank>\n'
                        '</questestinterop>\n'
                    )
                (snap / qid / "assessment_qti.xml").write_text(qti_xml, encoding="utf-8")
                (snap / "non_cc_assessments" / f"{qid}.xml.qti").write_text(qti_xml, encoding="utf-8")
                (snap / "non_cc_assessments" / f"{bid}.xml.qti").write_text(_bank(bid, "Banco Semana 1"), encoding="utf-8")
                (snap / "non_cc_assessments" / f"{unfiled_en_id}.xml.qti").write_text(_bank(unfiled_en_id, "Unfiled Questions"), encoding="utf-8")
                (snap / "non_cc_assessments" / f"{unfiled_pt_id}.xml.qti").write_text(_bank(unfiled_pt_id, "Perguntas não arquivadas"), encoding="utf-8")
                (snap / "external_content" / "lti_231.json").write_text(
                    f'{{"assignments":[],"export_id":"{export_uuid}"}}\n',
                    encoding="utf-8",
                )

            with patch("ai_summarizer.summarize_change", return_value="Atualizado."), \
                 patch("ai_summarizer.summarize_category_changes", return_value="Resumo."), \
                 patch("ai_summarizer.summarize_course_changes", return_value={"summary": "Curso.", "impact": "Low"}):
                diff_weekly = generate_diff_data(str(old_snap), str(new_snap), "CSE110-PT", update_streak=False)
                diff_block = generate_diff_data(str(old_snap), str(new_snap), "CSE110-PT", update_streak=False, ignore_routine_dates=True)

            # Duplicate non_cc_assessments/<qid>.xml.qti + Unfiled Questions (EN & PT) suppressed in BOTH weekly & block!
            for diff in (diff_weekly, diff_block):
                quiz_titles = sorted(item["file_title"] for item in diff["categories"]["quizzes_banks"])
                self.assertEqual(
                    quiz_titles,
                    ["Banco Semana 1", "S01 - Questionário: Expectativas do Curso"],
                )
                self.assertEqual(diff["categories"]["other"], [])

    def test_manifest_resource_order_shuffle_is_ignored_while_module_order_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_snap = root / "old"
            new_snap = root / "new"
            old_snap.mkdir()
            new_snap.mkdir()

            m_old = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<manifest xmlns="http://www.imsglobal.org/xsd/imsccv1p1/imscp_v1p1">\n'
                '  <organizations><organization identifier="org_1"><item identifier="LearningModules">\n'
                '    <item identifier="mod_1"><title>Week 1</title>\n'
                '      <item identifier="i1" identifierref="r1"><title>Page 1</title></item>\n'
                '      <item identifier="i2" identifierref="r2"><title>Page 2</title></item>\n'
                '    </item>\n'
                '  </item></organization></organizations>\n'
                '  <resources>\n'
                '    <resource identifier="r1" type="webcontent"><file href="wiki_content/p1.html"/></resource>\n'
                '    <resource identifier="r2" type="webcontent"><file href="wiki_content/p2.html"/></resource>\n'
                '  </resources>\n'
                '</manifest>\n'
            )
            # Only <resources> order shuffled -> must produce zero diff!
            m_shuffled = m_old.replace(
                '    <resource identifier="r1" type="webcontent"><file href="wiki_content/p1.html"/></resource>\n'
                '    <resource identifier="r2" type="webcontent"><file href="wiki_content/p2.html"/></resource>',
                '    <resource identifier="r2" type="webcontent"><file href="wiki_content/p2.html"/></resource>\n'
                '    <resource identifier="r1" type="webcontent"><file href="wiki_content/p1.html"/></resource>',
            )
            (old_snap / "imsmanifest.xml").write_text(m_old, encoding="utf-8")
            (new_snap / "imsmanifest.xml").write_text(m_shuffled, encoding="utf-8")

            diff_shuffled = generate_diff_data(str(old_snap), str(new_snap), "CSE110-PT", update_streak=False)
            self.assertFalse(diff_shuffled["has_changes"])
            self.assertEqual(diff_shuffled["categories"]["manifest"], [])

            # Reordering actual module items in <organizations> MUST still be detected!
            m_reordered_mod = m_old.replace(
                '      <item identifier="i1" identifierref="r1"><title>Page 1</title></item>\n'
                '      <item identifier="i2" identifierref="r2"><title>Page 2</title></item>',
                '      <item identifier="i2" identifierref="r2"><title>Page 2</title></item>\n'
                '      <item identifier="i1" identifierref="r1"><title>Page 1</title></item>',
            )
            (new_snap / "imsmanifest.xml").write_text(m_reordered_mod, encoding="utf-8")
            with patch("ai_summarizer.summarize_change", return_value="Reordered module items."), \
                 patch("ai_summarizer.summarize_category_changes", return_value="Reordered."), \
                 patch("ai_summarizer.summarize_course_changes", return_value={"summary": "Reordered.", "impact": "Low"}):
                diff_real = generate_diff_data(str(old_snap), str(new_snap), "CSE110-PT", update_streak=False)
            self.assertTrue(diff_real["has_changes"])
            self.assertEqual(len(diff_real["categories"]["manifest"]), 1)

    def test_added_deleted_hash_folders_and_course_settings_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_snap = root / "old"
            new_snap = root / "new"
            (old_snap / "course_settings").mkdir(parents=True)
            (new_snap / "course_settings").mkdir(parents=True)

            # 1) Added assignment folder (g<32hex>/) -> assignments with real title (not 'other')
            asgn_dir = new_snap / "g2c9736721a3842a76e976b93c9aa0720"
            asgn_dir.mkdir()
            (asgn_dir / "assignment_settings.xml").write_text(
                "<assignment><title>S07 End of Course Evaluation</title></assignment>",
                encoding="utf-8",
            )
            (asgn_dir / "eval.html").write_text("<html><body>Eval</body></html>", encoding="utf-8")

            # 2) Deleted quiz folder (g<32hex>/) -> quizzes_banks with real title (not 'other')
            quiz_dir = old_snap / "g353a6c5371d03c5aa60ba5ba58ac0184"
            quiz_dir.mkdir()
            (quiz_dir / "assessment_meta.xml").write_text(
                "<quiz><title>W01 Course Content Quiz</title></quiz>",
                encoding="utf-8",
            )
            (quiz_dir / "assessment_qti.xml").write_text(
                '<questestinterop><assessment ident="g353a6c5371d03c5aa60ba5ba58ac0184" title="W01 Course Content Quiz"></assessment></questestinterop>',
                encoding="utf-8",
            )

            # 3) Added lti_resource_links folder -> deduplicated external_resources with <blti:title>
            lti_dir = new_snap / "lti_resource_links"
            lti_dir.mkdir()
            for idx in (1, 2):
                (lti_dir / f"g{idx:032x}.xml").write_text(
                    '<cartridge_basiclti_link xmlns:blti="http://www.imsglobal.org/xsd/imsbasiclti_v1p0">'
                    '<blti:title>Mobius LTI 1.3</blti:title></cartridge_basiclti_link>',
                    encoding="utf-8",
                )

            # 4) course_settings/module_meta.xml with ONLY namespaced unlock_at + trailing title space + new_tab false + time_zone_edited -> ignored in term mode
            (old_snap / "course_settings" / "module_meta.xml").write_text(
                "<modules>\n<ns0:module>\n<ns0:title>Course Resources (Do NOT Publish)</ns0:title>\n"
                "<ns0:unlock_at>2026-10-31T00:00:00</ns0:unlock_at>\n"
                "<ns0:title>W01 Quiz: Syllabus </ns0:title>\n"
                "<ns0:new_tab />\n"
                "<time_zone_edited>Mountain Time (US &amp; Canada)</time_zone_edited>\n"
                "</ns0:module>\n</modules>\n",
                encoding="utf-8",
            )
            (new_snap / "course_settings" / "module_meta.xml").write_text(
                "<modules>\n<ns0:module>\n<ns0:title>Course Resources (Do NOT Publish)</ns0:title>\n"
                "<ns0:unlock_at>2027-01-09T00:00:00</ns0:unlock_at>\n"
                "<ns0:title>W01 Quiz: Syllabus</ns0:title>\n"
                "<ns0:new_tab>false</ns0:new_tab>\n"
                "<time_zone_edited>UTC</time_zone_edited>\n"
                "</ns0:module>\n</modules>\n",
                encoding="utf-8",
            )

            # 5) course_settings/assignment_groups.xml real change -> friendly title 'Assignment Groups & Weights'
            (old_snap / "course_settings" / "assignment_groups.xml").write_text(
                "<assignmentGroups>\n<assignmentGroup><title>Learning Activities</title><group_weight>50.0</group_weight></assignmentGroup>\n</assignmentGroups>\n",
                encoding="utf-8",
            )
            (new_snap / "course_settings" / "assignment_groups.xml").write_text(
                "<assignmentGroups>\n<assignmentGroup><title>Learning Activities</title><group_weight>40.0</group_weight></assignmentGroup>\n"
                "<assignmentGroup><title>Coding Challenges</title><group_weight>15.0</group_weight></assignmentGroup>\n</assignmentGroups>\n",
                encoding="utf-8",
            )

            with patch("ai_summarizer.summarize_change", return_value="Updated weights."), \
                 patch("ai_summarizer.summarize_category_changes", return_value="Updated."), \
                 patch("ai_summarizer.summarize_course_changes", return_value=("Updated.", "Medium")):
                diff = generate_diff_data(
                    str(old_snap),
                    str(new_snap),
                    "CSE300",
                    update_streak=False,
                    ignore_routine_dates=True,
                )

            self.assertEqual(diff["categories"]["other"], [])
            self.assertEqual(
                [(i["status"], i["file_title"]) for i in diff["categories"]["assignments"]],
                [("Added", "S07 End of Course Evaluation")],
            )
            self.assertEqual(
                [(i["status"], i["file_title"]) for i in diff["categories"]["quizzes_banks"]],
                [("Deleted", "W01 Course Content Quiz")],
            )
            self.assertEqual(
                [(i["status"], i["file_title"]) for i in diff["categories"]["external_resources"]],
                [("Added", "Mobius LTI 1.3")],
            )
            # module_meta.xml noise was filtered; assignment_groups.xml has friendly title
            self.assertEqual(
                [i["file_title"] for i in diff["categories"]["course_settings"]],
                ["Assignment Groups & Weights"],
            )

    def test_ai_backend_noise_marker_drops_item_and_hides_unchanged_course(self):
        from ai_summarizer import BACKEND_NOISE_MARKER, is_backend_noise_summary

        self.assertTrue(is_backend_noise_summary(BACKEND_NOISE_MARKER))
        self.assertTrue(is_backend_noise_summary("  [ignore_backend_noise]  "))
        self.assertFalse(is_backend_noise_summary("Updated Week 1 quiz instructions."))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_snap = root / "old"
            new_snap = root / "new"
            (old_snap / "wiki_content").mkdir(parents=True)
            (new_snap / "wiki_content").mkdir(parents=True)

            # Single file whose diff Gemini flags as Canvas backend noise -> course has no changes
            (old_snap / "wiki_content" / "meta.xml").write_text(
                "<meta>\n<canvas_internal_flag>alpha</canvas_internal_flag>\n</meta>\n",
                encoding="utf-8",
            )
            (new_snap / "wiki_content" / "meta.xml").write_text(
                "<meta>\n<canvas_internal_flag>beta-longer</canvas_internal_flag>\n</meta>\n",
                encoding="utf-8",
            )

            with patch("ai_summarizer.summarize_change", return_value=BACKEND_NOISE_MARKER), \
                 patch("ai_summarizer.summarize_category_changes") as mock_cat, \
                 patch("ai_summarizer.summarize_course_changes") as mock_course:
                diff_only_noise = generate_diff_data(
                    str(old_snap), str(new_snap), "BUS105", update_streak=False
                )

            self.assertFalse(diff_only_noise["has_changes"])
            self.assertEqual(diff_only_noise["categories"]["pages"], [])
            mock_cat.assert_not_called()
            mock_course.assert_not_called()

            # Add a real page edit alongside the backend-noise file -> only the real edit survives
            (old_snap / "wiki_content" / "real.html").write_text(
                "<html><head><title>Week 1 Overview</title></head><body><p>Old instructions.</p></body></html>",
                encoding="utf-8",
            )
            (new_snap / "wiki_content" / "real.html").write_text(
                "<html><head><title>Week 1 Overview</title></head><body><p>Updated instructions with rubric details.</p></body></html>",
                encoding="utf-8",
            )

            def fake_summarize(_content, _diff, fname, summary_language="English"):
                if fname == "meta.xml":
                    return BACKEND_NOISE_MARKER
                return "Updated Week 1 Overview instructions."

            with patch("ai_summarizer.summarize_change", side_effect=fake_summarize), \
                 patch("ai_summarizer.summarize_category_changes", return_value="Updated Week 1 Overview instructions."), \
                 patch("ai_summarizer.summarize_course_changes", return_value={"summary": "Updated Week 1 Overview.", "impact": "Low"}):
                diff_mixed = generate_diff_data(
                    str(old_snap), str(new_snap), "BUS105", update_streak=False
                )

            self.assertTrue(diff_mixed["has_changes"])
            self.assertEqual(
                [i["file_title"] for i in diff_mixed["categories"]["pages"]],
                ["Week 1 Overview"],
            )


class TestTermReportPipelineAndHtml(unittest.TestCase):
    def test_scheduled_run_skips_replaced_master_prunes_and_sets_idempotency(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            catalog = {
                "courses": [
                    {
                        "course_code": "BUS105",
                        "language": "English",
                        "programs": ["Applied Business Management", "Applied Health"],
                        "course_designer": "Designer A",
                        "course_url": "https://byupw.instructure.com/courses/309",
                    },
                    {
                        "course_code": "BUS105-PT",
                        "language": "Portuguese",
                        "course_designer": "Designer B",
                        "course_url": "https://byupw.instructure.com/courses/409",
                    },
                    {
                        "course_code": "GS170",
                        "language": "English",
                        "course_designer": "Designer A",
                        "course_url": "https://byupw.instructure.com/courses/31868",
                        "link_history": [
                            {
                                "previous_url": "https://byupw.instructure.com/courses/381",
                                "new_url": "https://byupw.instructure.com/courses/31868",
                                "approved_at": "2026-12-07T17:48:00+00:00",
                                "report_week": "2026-12-07",
                            }
                        ],
                    },
                ]
            }
            (root / "data" / "courses.json").write_text(json.dumps(catalog), encoding="utf-8")

            # Seed an older block (2026_Term5) + previous block (2026_Term6)
            old_bus = root / "all_course_history" / "BUS105" / "2026-11-02_extracted"
            old_bus_pt = root / "all_course_history" / "BUS105-PT" / "2026-11-02_extracted"
            old_gs = root / "all_course_history" / "GS170" / "2026-11-02_extracted"
            _write_snapshot(old_bus, "<p>Old English syllabus details</p>")
            _write_snapshot(old_bus_pt, "<p>Conteudo antigo</p>")
            _write_snapshot(old_gs, "<p>Archived GS170</p>")

            seed_block_from_weekly_history(tmp, "2026_Term5", "2026-11-02")
            seed_block_from_weekly_history(tmp, "2026_Term6", "2026-11-02")

            # Current Week 1 (2027-01-04) Master snapshots
            new_bus = root / "all_course_history" / "BUS105" / "2027-01-04_extracted"
            new_bus_pt = root / "all_course_history" / "BUS105-PT" / "2027-01-04_extracted"
            new_gs = root / "all_course_history" / "GS170" / "canvas-31868-r1" / "2027-01-04_extracted"
            _write_snapshot(new_bus, "<p>Updated English syllabus details with new rubric</p>")
            _write_snapshot(new_bus_pt, "<p>Conteudo antigo</p>")
            _write_snapshot(new_gs, "<p>Brand new GS170 Master</p>")

            run_day = datetime.date(2027, 1, 5)  # Tuesday of Week 1 (missed Monday!)
            due = is_term_report_due(tmp, day=run_day)
            self.assertIsNotNone(due)
            self.assertEqual(due.block_id, "2027_Term1")

            with patch("ai_summarizer.summarize_change", return_value="Updated lesson text."), \
                 patch("ai_summarizer.summarize_category_changes", return_value="Page updates."), \
                 patch("ai_summarizer.summarize_course_changes", return_value={"summary": "Syllabus updated.", "impact": "Medium"}):
                out_path = run_term_report(
                    tmp,
                    block=due,
                    fetch_missing_masters=False,
                    day=run_day,
                )

            self.assertEqual(out_path, term_report_path(tmp, "2027_Term1"))
            self.assertTrue(os.path.isfile(out_path))
            # Now idempotent: no longer due on later logins that week
            self.assertIsNone(is_term_report_due(tmp, day=datetime.date(2027, 1, 6)))

            # 2-block retention: 2026_Term5 pruned, 2026_Term6 and 2027_Term1 retained
            self.assertEqual(list_stored_blocks(tmp), ["2026_Term6", "2027_Term1"])
            self.assertIsNotNone(snapshot_dir_for_block(tmp, "2027_Term1", "GS170"))

            html_text = Path(out_path).read_text(encoding="utf-8")
            body_html = html_text.split("<body>", 1)[1]
            # Included controls & data
            self.assertIn('id="programFilter"', body_html)
            self.assertLess(body_html.index('id="programFilter"'), body_html.index('id="courseFilterInput"'))
            self.assertIn("Applied Business Management", body_html)
            self.assertIn("Applied Health", body_html)
            self.assertIn('data-programs="Applied Business Management|Applied Health"', body_html)
            self.assertIn("Selecionar Programa", html_text)
            self.assertIn('id="courseFilterInput"', body_html)
            self.assertIn('id="courseFilterList"', body_html)
            self.assertIn("setLanguageFilter('English'", body_html)
            self.assertIn("setLanguageFilter('Portuguese'", body_html)
            # Sidebar below top banner with 2027 Block options + live index script
            self.assertIn('class="term-sidebar"', body_html)
            self.assertLess(body_html.index('</header>'), body_html.index('class="term-sidebar"'))
            sidebar_nav = body_html.split('<nav id="term-sidebar-nav"', 1)[1].split('</nav>', 1)[0]
            self.assertIn("2027 Block 1", sidebar_nav)
            self.assertIn("2027 Block 2", sidebar_nav)
            self.assertNotIn("2028 Block 1", sidebar_nav)
            self.assertNotIn("2029 Block 1", sidebar_nav)
            self.assertNotIn("Upcoming", sidebar_nav)
            self.assertNotIn("Preview", sidebar_nav)
            self.assertNotIn("Select a block to view", body_html)
            self.assertIn('src="term_reports_index.js"', body_html)
            self.assertTrue((root / "reports" / "term_reports_index.js").is_file())
            self.assertIn("BUS105", body_html)
            self.assertIn("BUS105-PT", body_html)
            # GS170 replaced Master -> silently skipped (not shown in report, baseline still saved)
            self.assertNotIn("GS170", body_html)
            self.assertNotIn("term-skipped-section", body_html)
            self.assertNotIn("Master course link changed since 2026 Block 6", body_html)
            self.assertNotIn("comparison-heading-subtitle", body_html)
            self.assertIn("Course Update Report", body_html)
            self.assertIn("Reports History", body_html)
            self.assertIn('<h2 id="ui-changes-heading" class="course-changes-heading">Course Changes</h2>', body_html)
            self.assertIn("Compared Course snapshots:", body_html)
            self.assertIn("Versões do curso comparadas:", body_html)
            self.assertIn("Nenhuma alteração significativa de conteúdo detectada entre os blocos.", body_html)
            self.assertIn("Relatório de Atualizações de Cursos", html_text)
            # Omitted weekly-only elements
            self.assertNotIn('id="designerFilter"', body_html)
            self.assertNotIn("Designer A", body_html)
            self.assertNotIn('id="parity-tab"', body_html)
            self.assertNotIn("Language Parity Audit", body_html)
            self.assertNotIn('id="link-issues-header"', body_html)
            self.assertNotIn("Maintenance Recommendation", body_html)
            self.assertNotIn("attribution-known", body_html)

    def test_sample_run_does_not_mutate_or_prune_block_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            catalog = {
                "courses": [
                    {
                        "course_code": f"C{i}",
                        "language": "English",
                        "course_url": f"https://byupw.instructure.com/courses/{100 + i}",
                    }
                    for i in range(1, 5)
                ]
            }
            (root / "data" / "courses.json").write_text(json.dumps(catalog), encoding="utf-8")
            for i in range(1, 5):
                old_s = root / "all_course_history" / f"C{i}" / "2026-11-02_extracted"
                new_s = root / "all_course_history" / f"C{i}" / "2026-12-07_extracted"
                _write_snapshot(old_s, f"<p>Old {i}</p>")
                _write_snapshot(new_s, f"<p>New {i}</p>")

            seed_block_from_weekly_history(tmp, "2026_Term4", "2026-11-02")
            seed_block_from_weekly_history(tmp, "2026_Term5", "2026-11-02")
            seed_block_from_weekly_history(tmp, "2026_Term6", "2026-11-02")

            with patch("ai_summarizer.summarize_change", return_value="Changed."), \
                 patch("ai_summarizer.summarize_category_changes", return_value="Category."), \
                 patch("ai_summarizer.summarize_course_changes", return_value={"summary": "Summary.", "impact": "Low"}):
                out_path = run_term_report(
                    tmp,
                    prev_block="2026_Term6",
                    sample_size=2,
                    sample_seed=42,
                    fetch_missing_masters=False,
                    day=datetime.date(2026, 12, 7),
                )

            self.assertIn("_sample_", os.path.basename(out_path))
            # Sample run must NOT prune block_history
            self.assertEqual(list_stored_blocks(tmp), ["2026_Term4", "2026_Term5", "2026_Term6"])
            html_text = Path(out_path).read_text(encoding="utf-8")
            self.assertIn("Course Update Report", html_text)
            self.assertNotIn("Sample Test Run", html_text)
            self.assertIn('id="term-sidebar-panel"', html_text)

    def test_portuguese_courses_request_portuguese_ai_summaries(self):
        import ai_summarizer

        captured_prompts = []

        def fake_gen(api_key, prompt):
            captured_prompts.append(prompt)
            if "Impact:" in prompt:
                return "Impact: Low\nSummary: O texto da aula foi atualizado."
            return "O texto da aula foi atualizado."

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
             patch.object(ai_summarizer, "_generate_content", side_effect=fake_gen):
            s1 = ai_summarizer.summarize_change("Texto", ["-a", "+b"], "lesson.html", summary_language="Portuguese")
            s2 = ai_summarizer.summarize_category_changes("Pages", [s1, "Outra mudança."], summary_language="Portuguese")
            s3 = ai_summarizer.summarize_course_changes([s1, s2], summary_language="Portuguese", timeframe="term")

        self.assertEqual(len(captured_prompts), 3)
        for prompt in captured_prompts:
            self.assertIn("Brazilian Portuguese", prompt)
            self.assertIn("impersonal/passive voice", prompt)
            self.assertIn("manifest", prompt.lower())
        self.assertIn("this block", captured_prompts[2])
        self.assertIn("neste bloco", captured_prompts[2])
        self.assertNotIn("this week.", captured_prompts[2])
        self.assertEqual(s3["impact"], "Low")
        self.assertEqual(s3["summary"], "O texto da aula foi atualizado.")

        # Verify term_report passes Portuguese for -PT courses and English for EN courses
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            catalog = {
                "courses": [
                    {
                        "course_code": "BUS105",
                        "language": "English",
                        "course_url": "https://byupw.instructure.com/courses/309",
                    },
                    {
                        "course_code": "BUS105-PT",
                        "language": "Portuguese",
                        "course_url": "https://byupw.instructure.com/courses/409",
                    },
                ]
            }
            (root / "data" / "courses.json").write_text(json.dumps(catalog), encoding="utf-8")
            for code in ("BUS105", "BUS105-PT"):
                _write_snapshot(root / "all_course_history" / code / "2026-11-02_extracted", "<p>Old content</p>")
                _write_snapshot(root / "all_course_history" / code / "2026-12-07_extracted", "<p>Updated longer content</p>")
            seed_block_from_weekly_history(tmp, "2026_Term6", "2026-11-02")

            langs_seen = []

            def track_change(page_content, diff_lines, filename, summary_language="English"):
                langs_seen.append(summary_language)
                return "Resumo" if summary_language == "Portuguese" else "Summary"

            with patch("ai_summarizer.summarize_change", side_effect=track_change), \
                 patch("ai_summarizer.summarize_category_changes", return_value="Cat"), \
                 patch("ai_summarizer.summarize_course_changes", return_value={"summary": "Course", "impact": "Low"}):
                run_term_report(
                    tmp,
                    prev_block="2026_Term6",
                    courses=catalog["courses"],
                    fetch_missing_masters=False,
                    day=datetime.date(2026, 12, 7),
                )

            self.assertEqual(sorted(langs_seen), ["English", "Portuguese"])

    def test_institutional_and_instructors_split_and_regeneration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            catalog = {
                "courses": [
                    {
                        "course_code": "BUS105",
                        "language": "English",
                        "programs": ["Applied Business Management"],
                        "course_url": "https://byupw.instructure.com/courses/309",
                    },
                    {
                        "course_code": "BUS105-PT",
                        "language": "Portuguese",
                        "programs": ["Applied Business Management"],
                        "course_url": "https://byupw.instructure.com/courses/409",
                    },
                ]
            }
            (root / "data" / "courses.json").write_text(json.dumps(catalog), encoding="utf-8")

            # BUS105 has 2 changed pages + 1 added page; BUS105-PT has 1 changed page
            old_en = root / "all_course_history" / "BUS105" / "2026-11-02_extracted"
            new_en = root / "all_course_history" / "BUS105" / "2027-01-04_extracted"
            _write_snapshot(old_en, "<p>Old Lesson 1</p>")
            (old_en / "wiki_content" / "lesson-2.html").write_text(
                "<html><head><title>Lesson 2</title></head><body><p>Old Lesson 2</p></body></html>",
                encoding="utf-8",
            )
            _write_snapshot(new_en, "<p>Updated Lesson 1 for instructors</p>")
            (new_en / "wiki_content" / "lesson-2.html").write_text(
                "<html><head><title>Lesson 2</title></head><body><p>Internal typo fix Lesson 2</p></body></html>",
                encoding="utf-8",
            )
            (new_en / "wiki_content" / "lesson-3.html").write_text(
                "<html><head><title>Lesson 3 New</title></head><body><p>Brand new page</p></body></html>",
                encoding="utf-8",
            )

            old_pt = root / "all_course_history" / "BUS105-PT" / "2026-11-02_extracted"
            new_pt = root / "all_course_history" / "BUS105-PT" / "2027-01-04_extracted"
            _write_snapshot(old_pt, "<p>Texto antigo</p>")
            _write_snapshot(new_pt, "<p>Texto atualizado apenas interno</p>")

            seed_block_from_weekly_history(tmp, "2026_Term6", "2026-11-02")

            def fake_file_summary(_content, _diff, fname, summary_language="English"):
                if fname == "lesson-1.html":
                    return "Updated Lesson 1 grading rubric."
                if fname == "lesson-2.html":
                    return "Minor internal edit in Lesson 2."
                return "Atualização interna."

            due = active_block_for_week1(datetime.date(2027, 1, 5))
            with patch("ai_summarizer.summarize_change", side_effect=fake_file_summary), \
                 patch("ai_summarizer.summarize_category_changes", return_value="Full institutional page updates."), \
                 patch("ai_summarizer.summarize_course_changes", return_value={"summary": "Full institutional course summary.", "impact": "High"}):
                inst_path = run_term_report(
                    tmp,
                    block=due,
                    fetch_missing_masters=False,
                    day=datetime.date(2027, 1, 5),
                    auto_publish=False,
                )

            instr_path = term_instructors_report_path(inst_path)
            report_key = term_report_key_from_path(inst_path)

            self.assertTrue(os.path.isfile(inst_path))
            self.assertTrue(os.path.isfile(instr_path))
            self.assertTrue((root / "reports" / "term_reports_index.js").is_file())
            self.assertTrue((root / "reports" / "term_instructors_index.js").is_file())
            self.assertTrue((root / "data" / "term_reports" / f"{report_key}.json").is_file())

            # 1) Institutional View checks
            inst_html_before = Path(inst_path).read_text(encoding="utf-8")
            self.assertIn("Institutional View", inst_html_before)
            self.assertIn("Show to instructors", inst_html_before)
            self.assertIn("Regenerate Summaries", inst_html_before)
            self.assertIn('id="term-regenerate-btn"', inst_html_before)
            self.assertIn("term_report_2027_Term1_instructors.html", inst_html_before)
            self.assertIn('src="term_reports_index.js"', inst_html_before)
            self.assertIn("Full institutional course summary.", inst_html_before)
            # Checkboxes default to unchecked
            self.assertNotIn('class="term-instructor-checkbox" checked', inst_html_before)
            self.assertIn('<span id="term-selected-count" class="term-regen-count">0</span>', inst_html_before)

            # 2) Initial Instructors View is empty (opt-in) and completely isolated
            instr_html_initial = Path(instr_path).read_text(encoding="utf-8")
            self.assertIn("Instructors View", instr_html_initial)
            self.assertIn("No course updates have been selected for the Instructors View yet.", instr_html_initial)
            self.assertIn('src="term_instructors_index.js"', instr_html_initial)
            self.assertNotIn("Show to instructors", instr_html_initial)
            self.assertNotIn("Regenerate Summaries", instr_html_initial)
            self.assertNotIn('src="term_reports_index.js"', instr_html_initial)
            self.assertNotIn("term_report_2027_Term1.html", instr_html_initial)
            self.assertNotIn("Lesson 1", instr_html_initial)
            self.assertNotIn("BUS105", instr_html_initial)

            # 3) Select ONLY Lesson 1 (modified) and Lesson 3 New (added, no AI summary) in BUS105
            stored = load_term_report_data(tmp, report_key)
            bus_course = next(c for c in stored["courses_data"] if c["course_name"] == "BUS105")
            page_items = bus_course["categories"]["pages"]
            selected_ids = [
                it["item_id"]
                for it in page_items
                if it["file_title"] in {"Lesson 1", "Lesson 3 New"}
            ]
            self.assertEqual(len(selected_ids), 2)

            captured_course_inputs = []

            def fake_regen_course(summaries, summary_language="English", timeframe="term"):
                captured_course_inputs.append((list(summaries), summary_language, timeframe))
                return {
                    "summary": "Regenerated instructor summary: Lesson 1 rubric updated and Lesson 3 added.",
                    "impact": "Medium",
                }

            with patch("ai_summarizer.summarize_category_changes", return_value="Selected page updates for instructors."), \
                 patch("ai_summarizer.summarize_course_changes", side_effect=fake_regen_course):
                rebuilt_path = regenerate_term_instructors_report(
                    tmp,
                    report_key,
                    selected_ids=selected_ids,
                    use_ai=True,
                    auto_publish=False,
                )

            self.assertEqual(rebuilt_path, instr_path)
            # Only the 2 selected items (including fallback summary for Added item) went to Gemini!
            self.assertEqual(len(captured_course_inputs), 1)
            sent_summaries, sent_lang, sent_tf = captured_course_inputs[0]
            self.assertEqual(sent_lang, "English")
            self.assertEqual(sent_tf, "term")
            self.assertIn("Updated Lesson 1 grading rubric.", sent_summaries)
            self.assertTrue(any("Lesson 3 New" in s for s in sent_summaries))
            self.assertFalse(any("Lesson 2" in s for s in sent_summaries))

            # Instructors View now contains ONLY BUS105 + Lesson 1 + Lesson 3 New + regenerated summary
            instr_html_after = Path(instr_path).read_text(encoding="utf-8")
            self.assertIn("BUS105", instr_html_after)
            self.assertIn("Lesson 1", instr_html_after)
            self.assertIn("Lesson 3 New", instr_html_after)
            self.assertIn("Regenerated instructor summary: Lesson 1 rubric updated and Lesson 3 added.", instr_html_after)
            self.assertNotIn("Lesson 2", instr_html_after)
            self.assertNotIn("BUS105-PT", instr_html_after)
            self.assertNotIn("Full institutional course summary.", instr_html_after)
            self.assertNotIn("Show to instructors", instr_html_after)
            self.assertNotIn("Regenerate Summaries", instr_html_after)

            # Institutional View remains completely unchanged (keeps full institutional summary!)
            self.assertEqual(Path(inst_path).read_text(encoding="utf-8"), inst_html_before)


if __name__ == "__main__":
    unittest.main()
