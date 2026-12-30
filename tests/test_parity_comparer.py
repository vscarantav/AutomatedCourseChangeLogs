import os
import sys
import tempfile
import unittest
from html import escape
from pathlib import Path


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from parity_comparer import (
    assessment_structure_key,
    classify_assessment_role,
    compare_snapshots,
    enrich_courses_with_en_pt_parity,
    extract_translation_id,
    pair_by_structure,
    parity_report_to_compact,
    ResourceItem,
    ParityFinding,
    ParityReport,
)


class ParityComparerTests(unittest.TestCase):
    def test_week_lesson_roles_align_en_and_pt(self):
        self.assertEqual(
            assessment_structure_key("W03 Exam: Unit 1"),
            assessment_structure_key("S03 Exame: Unidade 1"),
        )
        self.assertEqual(
            classify_assessment_role("Lesson 5 Extra Practice Quiz (Optional)"),
            classify_assessment_role("Lição 5 – Questionário de Prática Extra (Opcional)"),
        )

    def test_pair_by_structure_matches_unique_keys(self):
        en = [
            ResourceItem(
                "quiz",
                "W02 Checkpoint: Budgeting",
                "",
                structure_key=assessment_structure_key("W02 Checkpoint: Budgeting"),
            )
        ]
        pt = [
            ResourceItem(
                "quiz",
                "S02 Checkpoint: Orçamento",
                "",
                structure_key=assessment_structure_key("S02 Checkpoint: Orçamento"),
            )
        ]
        matched, missing, extra = pair_by_structure(en, pt)
        self.assertEqual(len(matched), 1)
        self.assertEqual(missing, [])
        self.assertEqual(extra, [])

    def test_compare_snapshots_flags_missing_pt_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en")
            pt = os.path.join(tmp, "pt")
            os.makedirs(os.path.join(en, "wiki_content"))
            os.makedirs(os.path.join(pt, "wiki_content"))
            with open(
                os.path.join(en, "wiki_content", "course-homepage.html"),
                "w",
                encoding="utf-8",
            ) as f:
                f.write("<html><title>Homepage</title></html>")
            with open(
                os.path.join(en, "wiki_content", "excel-tips-and-tricks.html"),
                "w",
                encoding="utf-8",
            ) as f:
                f.write("<html><title>Excel Tips</title></html>")
            with open(
                os.path.join(pt, "wiki_content", "plano-de-aula.html"),
                "w",
                encoding="utf-8",
            ) as f:
                f.write("<html><title>Plano de Aula</title></html>")

            report = compare_snapshots("MATH108X", en, "MATH108X-PT", pt)
            missing = [
                f
                for f in report.findings
                if f.category == "pages" and f.severity == "high"
            ]
            self.assertEqual(report.stats["pages_matched"], 1)
            self.assertEqual(report.stats["pages_missing_in_pt"], 1)
            self.assertTrue(any("Excel Tips" in f.en_title for f in missing))

    def test_parity_report_to_compact_caps_highlights(self):
        findings = [
            ParityFinding("info", "pages", "A", "A-pt", "matched"),
            ParityFinding("high", "pages", "Missing", "", "missing page"),
            ParityFinding("medium", "quizzes", "Quiz", "Quiz-pt", "draw mismatch"),
            ParityFinding("low", "question_banks", "", "Extra", "extra bank"),
        ]
        report = ParityReport(
            en_code="MATH108X",
            pt_code="MATH108X-PT",
            en_snapshot="2026-09-11_extracted",
            pt_snapshot="2026-09-11_extracted",
            findings=findings,
            stats={
                "actionable_findings": 3,
                "high_findings": 1,
                "medium_findings": 1,
                "low_findings": 1,
            },
        )
        compact = parity_report_to_compact(report, max_highlights=1)
        self.assertEqual(compact["en_code"], "MATH108X")
        self.assertEqual(len(compact["highlights"]), 1)
        self.assertEqual(compact["highlights"][0]["severity"], "high")
        self.assertEqual(compact["highlights_omitted"], 1)

    def test_extract_translation_id_handles_html_and_xml_escaped(self):
        self.assertEqual(
            extract_translation_id("<p>TranslationID: TEST456-PG-001</p>"),
            "TEST456-PG-001",
        )
        self.assertEqual(
            extract_translation_id("&lt;p&gt;TranslationID: TEST456-QZ-008&lt;/p&gt;"),
            "TEST456-QZ-008",
        )
        self.assertEqual(extract_translation_id("<p>No ID here</p>"), "")

    def test_wrapper_ids_pair_with_legacy_pages_quizzes_and_syllabi(self):
        from ai_summarizer import item_content_to_qa_document

        with tempfile.TemporaryDirectory() as tmp:
            en, pt = Path(tmp, "en"), Path(tmp, "pt")
            cases = [
                ("page", "wiki_content/{}.html", "GS170TEST-PG-001"),
                ("quiz", "{}/assessment_meta.xml", "GS170TEST-QZ-004"),
                ("syllabus", "course_settings/syllabus.html", "GS170TEST-SY-001"),
            ]
            for kind, filename, tid in cases:
                with self.subTest(kind=kind):
                    content = "<h2>Directions</h2><ol><li>Read the syllabus.</li></ol>"
                    wrapper = f'<div id="TranslationID: {tid}" class="byui gs170">{content}</div>'
                    for side in (en, pt):
                        body = (
                            f"<p>TranslationID: OLD-{kind}</p>{wrapper}"
                            if side == en else f"{content}<p>TranslationID: {tid}</p>"
                        )
                        raw = (
                            f"<quiz><title>{side.name}</title><description>{escape(body)}</description></quiz>"
                            if kind == "quiz" else f"<html><body>{body}</body></html>"
                        )
                        path = side / filename.format(side.name)
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_text(raw, encoding="utf-8")
                        doc = item_content_to_qa_document(kind, raw)
                        self.assertIn("Read the syllabus.", doc)
                        self.assertNotIn("TranslationID", doc)

            report = compare_snapshots("GS170", str(en), "GS170-PT", str(pt))
            self.assertCountEqual(
                [(row["category"], row["translation_id"], row["status"]) for row in report.page_rows],
                [(kind, tid, "aligned") for kind, _, tid in cases],
            )

    def test_compare_snapshots_matches_pages_by_translation_id_and_detects_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en")
            pt = os.path.join(tmp, "pt")
            os.makedirs(os.path.join(en, "wiki_content"))
            os.makedirs(os.path.join(pt, "wiki_content"))

            # Matched by TranslationID despite completely different filenames & titles
            with open(os.path.join(en, "wiki_content", "teaching-notes.html"), "w", encoding="utf-8") as f:
                f.write(
                    "<html><title>Teaching Notes</title><body>"
                    "<h2>Block 1</h2><h2>Block 2</h2><p>Notes</p>"
                    "<p>TranslationID: TEST456-PG-005</p></body></html>"
                )
            with open(os.path.join(pt, "wiki_content", "notas-de-ensino.html"), "w", encoding="utf-8") as f:
                f.write(
                    "<html><title>Notas de Ensino</title><body>"
                    "<h2>Bloco 1</h2><p>Notas</p>"
                    "<p>TranslationID: TEST456-PG-005</p></body></html>"
                )

            # Aligned page
            with open(os.path.join(en, "wiki_content", "rubrics.html"), "w", encoding="utf-8") as f:
                f.write(
                    "<html><title>Rubrics</title><body>"
                    "<h2>Intro</h2><a href='https://example.com'>Link</a>"
                    "<p>TranslationID: TEST456-PG-003</p></body></html>"
                )
            with open(os.path.join(pt, "wiki_content", "rubricas-pt.html"), "w", encoding="utf-8") as f:
                f.write(
                    "<html><title>Rubricas</title><body>"
                    "<h2>Introdução</h2><a href='https://example.com'>Link</a>"
                    "<p>TranslationID: TEST456-PG-003</p></body></html>"
                )

            # EN page missing in PT
            with open(os.path.join(en, "wiki_content", "syllabus-guide.html"), "w", encoding="utf-8") as f:
                f.write(
                    "<html><title>Syllabus Guide</title><body>"
                    "<p>TranslationID: TEST456-PG-009</p></body></html>"
                )

            report = compare_snapshots("GS170", en, "GS170-PT", pt)
            self.assertEqual(report.matching_mode, "translation_id")
            self.assertEqual(report.stats["pages_matched"], 2)
            self.assertEqual(report.stats["pages_missing_in_pt"], 1)
            self.assertEqual(report.stats["structural_drift_count"], 1)

            drift_findings = [
                f for f in report.findings
                if f.translation_id == "TEST456-PG-005" and f.severity == "medium"
            ]
            self.assertEqual(len(drift_findings), 1)
            self.assertIn("heading count differs", drift_findings[0].message.lower())

            missing_findings = [
                f for f in report.findings
                if f.translation_id == "TEST456-PG-009" and f.severity == "high"
            ]
            self.assertEqual(len(missing_findings), 1)

            rows_by_tid = {r["translation_id"]: r for r in report.page_rows}
            self.assertEqual(rows_by_tid["TEST456-PG-003"]["status"], "aligned")
            self.assertEqual(rows_by_tid["TEST456-PG-005"]["status"], "drift")
            self.assertEqual(rows_by_tid["TEST456-PG-009"]["status"], "missing_pt")

    def test_compare_snapshots_flags_missing_and_duplicate_translation_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en")
            pt = os.path.join(tmp, "pt")
            os.makedirs(os.path.join(en, "wiki_content"))
            os.makedirs(os.path.join(pt, "wiki_content"))

            with open(os.path.join(en, "wiki_content", "p1.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>P1</title><body><p>TranslationID: TEST-PG-001</p></body></html>")
            with open(os.path.join(en, "wiki_content", "p2.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>P2 No ID</title><body><p>Untagged</p></body></html>")
            with open(os.path.join(pt, "wiki_content", "p1-a.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>P1 A</title><body><p>TranslationID: TEST-PG-001</p></body></html>")
            with open(os.path.join(pt, "wiki_content", "p1-b.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>P1 B</title><body><p>TranslationID: TEST-PG-001</p></body></html>")

            report = compare_snapshots("TEST", en, "TEST-PT", pt)
            self.assertEqual(report.matching_mode, "mixed")
            self.assertEqual(report.stats["pages_missing_translation_id"], 1)
            self.assertTrue(
                any("Duplicate TranslationID TEST-PG-001" in f.message for f in report.findings)
            )
            self.assertTrue(
                any("missing a TranslationID" in f.message for f in report.findings)
            )

    def test_enrich_courses_only_includes_pairs_with_translation_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Pair 1: Legacy course without any TranslationIDs -> must be skipped
            os.makedirs(os.path.join(tmp, "LEG100", "2026-11-30_extracted", "wiki_content"))
            os.makedirs(os.path.join(tmp, "LEG100-PT", "2026-11-30_extracted", "wiki_content"))
            with open(os.path.join(tmp, "LEG100", "2026-11-30_extracted", "wiki_content", "home.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Home</title><body><p>Welcome</p></body></html>")
            with open(os.path.join(tmp, "LEG100-PT", "2026-11-30_extracted", "wiki_content", "inicio.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Início</title><body><p>Bem-vindo</p></body></html>")

            # Pair 2: Course WITH TranslationIDs -> must be audited
            os.makedirs(os.path.join(tmp, "TID200", "2026-11-30_extracted", "wiki_content"))
            os.makedirs(os.path.join(tmp, "TID200-PT", "2026-11-30_extracted", "wiki_content"))
            with open(os.path.join(tmp, "TID200", "2026-11-30_extracted", "wiki_content", "home.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Home</title><body><p>TranslationID: TID200-PG-001</p></body></html>")
            with open(os.path.join(tmp, "TID200-PT", "2026-11-30_extracted", "wiki_content", "inicio.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Início</title><body><p>TranslationID: TID200-PG-001</p></body></html>")

            courses_data = [
                {"course_name": "LEG100"},
                {"course_name": "LEG100-PT"},
                {"course_name": "TID200"},
                {"course_name": "TID200-PT"},
            ]
            compared = enrich_courses_with_en_pt_parity(courses_data, tmp, use_ai=False)
            self.assertEqual(compared, 1)
            by_name = {c["course_name"]: c for c in courses_data}
            self.assertNotIn("en_pt_parity", by_name["LEG100"])
            self.assertNotIn("en_pt_parity", by_name["LEG100-PT"])
            self.assertIn("en_pt_parity", by_name["TID200"])
            self.assertEqual(by_name["TID200"]["en_pt_parity"]["matching_mode"], "translation_id")

    def test_compare_snapshots_with_ai_localization_qa_records_discrepancies(self):
        from ai_summarizer import html_to_qa_document, _parse_qa_json_response

        doc = html_to_qa_document(
            "<html><body><h2>Intro</h2><p>Read <a href='https://byui.edu'>BYUI</a>, "
            "<a href='https://docs.google.com/document/d/e/abc/pub#h.123'>Rubrics Doc</a>, "
            "<a href='https://players.brightcove.net/123'>Video</a>, "
            "and <a href='$WIKI_REFERENCE$/pages/g123'>Module</a></p>"
            "<p>Template Version: 8/16/2024 Updated: 4/24/2026</p>"
            "<footer>Copyright BYU-Idaho</footer>"
            "<p>TranslationID: TEST-PG-001</p></body></html>",
            title="Intro Page",
        )
        self.assertIn("## Intro", doc)
        self.assertIn("[BYUI](https://byui.edu)", doc)
        self.assertIn("[Rubrics Doc]([Localized Document Link])", doc)
        self.assertIn("[Video]([Localized Video Link])", doc)
        self.assertIn("[Canvas Internal Link]", doc)
        self.assertNotIn("TranslationID", doc)
        self.assertNotIn("Template Version", doc)
        self.assertNotIn("Copyright BYU-Idaho", doc)

        # Release Notes / Notas de versão must be stripped on Teaching Notes pages
        tn_en = html_to_qa_document(
            "<html><body><details><summary>Release Notes</summary><p>2026 Block 6</p></details>"
            "<h2>Grading</h2><p>Keep this.</p></body></html>",
            title="Teaching Notes and Outreach",
        )
        self.assertNotIn("Release Notes", tn_en)
        self.assertNotIn("2026 Block 6", tn_en)
        self.assertIn("Keep this.", tn_en)

        tn_pt = html_to_qa_document(
            "<html><body><details><summary>Notas de versão</summary><p>Nota extra</p></details>"
            "<h2>Avaliação</h2><p>Manter isto.</p></body></html>",
            title="Notas de Ensino",
        )
        self.assertNotIn("Notas de versão", tn_pt)
        self.assertNotIn("Nota extra", tn_pt)
        self.assertIn("Manter isto.", tn_pt)

        tn_plano = html_to_qa_document(
            "<html><body><details><summary>Notas de versão</summary><p>Nota oculta</p></details>"
            "<h2>Semana 01</h2><p>Conteúdo principal.</p></body></html>",
            title="Plano de Aula e de Contato com Estudantes",
        )
        self.assertNotIn("Notas de versão", tn_plano)
        self.assertNotIn("Nota oculta", tn_plano)
        self.assertIn("Conteúdo principal.", tn_plano)

        # Large pages and QTI banks (>30,000 chars) must not be truncated mid-sentence
        from ai_summarizer import _qti_to_qa_document

        long_html = "<html><body>" + (("<p>" + ("A" * 500) + "</p>") * 75) + "<p>FINAL_SENTINEL</p></body></html>"
        long_doc = html_to_qa_document(long_html, title="Long Page")
        self.assertGreater(len(long_doc), 35000)
        self.assertIn("FINAL_SENTINEL", long_doc)

        qti_items = "".join(
            f"<item><presentation><material><mattext>Question text {i} " + ("X" * 380) + "</mattext></material></presentation></item>"
            for i in range(1, 96)
        )
        long_qti_doc = _qti_to_qa_document(f"<objectbank>{qti_items}</objectbank>", title="Large Bank")
        self.assertGreater(len(long_qti_doc), 35000)
        self.assertIn("Question 95 (question):", long_qti_doc)

        parsed_ok = _parse_qa_json_response('{"matches_canon": true, "discrepancies": []}')
        self.assertTrue(parsed_ok["matches_canon"])
        self.assertIn("perfectly matches the English canon", parsed_ok["summary"])

        def fake_auditor(en_html, pt_html, en_title, pt_title, translation_id):
            if translation_id == "TEST-PG-001":
                return {
                    "ai_checked": True,
                    "matches_canon": False,
                    "summary": "1 localization discrepancy found.",
                    "discrepancies": [
                        {
                            "location": "Paragraph 1",
                            "english": "Welcome to week 3.",
                            "portuguese": "Bem-vindos à semana 4.",
                            "discrepancy_type": "Different Content",
                            "description": "Week number was translated as 4 instead of 3.",
                        }
                    ],
                    "error": "",
                }
            return {
                "ai_checked": True,
                "matches_canon": True,
                "summary": "Comparison complete: The Portuguese translation perfectly matches the English canon.",
                "discrepancies": [],
                "error": "",
            }

        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en")
            pt = os.path.join(tmp, "pt")
            os.makedirs(os.path.join(en, "wiki_content"))
            os.makedirs(os.path.join(pt, "wiki_content"))
            with open(os.path.join(en, "wiki_content", "p1.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Week 3</title><body><p>Welcome to week 3.</p><p>TranslationID: TEST-PG-001</p></body></html>")
            with open(os.path.join(pt, "wiki_content", "p1.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Semana 4</title><body><p>Bem-vindos à semana 4.</p><p>TranslationID: TEST-PG-001</p></body></html>")
            with open(os.path.join(en, "wiki_content", "p2.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Tips</title><body><p>Tips.</p><p>TranslationID: TEST-PG-002</p></body></html>")
            with open(os.path.join(pt, "wiki_content", "p2.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Dicas</title><body><p>Dicas.</p><p>TranslationID: TEST-PG-002</p></body></html>")

            report = compare_snapshots("TEST", en, "TEST-PT", pt, use_ai=True, ai_auditor=fake_auditor)
            self.assertTrue(report.ai_qa_enabled)
            self.assertEqual(report.stats["ai_pages_checked"], 2)
            self.assertEqual(report.stats["ai_discrepancies_total"], 1)
            self.assertEqual(report.stats["high_findings"], 1)
            by_tid = {r["translation_id"]: r for r in report.page_rows}
            self.assertEqual(by_tid["TEST-PG-001"]["status"], "drift")
            self.assertEqual(len(by_tid["TEST-PG-001"]["discrepancies"]), 1)
            self.assertEqual(by_tid["TEST-PG-002"]["status"], "aligned")

    def test_load_question_banks_ignores_unfiled_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en", "non_cc_assessments")
            pt = os.path.join(tmp, "pt", "non_cc_assessments")
            os.makedirs(en)
            os.makedirs(pt)
            with open(os.path.join(en, "bank1.xml.qti"), "w", encoding="utf-8") as f:
                f.write("<objectbank><fieldlabel>bank_title</fieldlabel><fieldentry>Unfiled Questions</fieldentry><item/></objectbank>")
            with open(os.path.join(pt, "bank2.xml.qti"), "w", encoding="utf-8") as f:
                f.write("<objectbank><fieldlabel>bank_title</fieldlabel><fieldentry>Unfiled Questions TranslationID: TEST456-QB-006</fieldentry><item/></objectbank>")
            with open(os.path.join(pt, "bank3.xml.qti"), "w", encoding="utf-8") as f:
                f.write("<objectbank><fieldlabel>bank_title</fieldlabel><fieldentry>Perguntas não arquivadas</fieldentry><item/></objectbank>")

            report = compare_snapshots("TEST", os.path.join(tmp, "en"), "TEST-PT", os.path.join(tmp, "pt"))
            self.assertEqual(report.stats["banks_en"], 0)
            self.assertEqual(report.stats["banks_pt"], 0)
            self.assertEqual(report.stats["actionable_findings"], 0)

    def test_ignores_setup_notes_and_audits_all_translation_id_item_types_with_links(self):
        audited = []

        def fake_auditor(en_html, pt_html, en_title, pt_title, translation_id, item_kind="page"):
            audited.append((item_kind, translation_id))
            return {
                "ai_checked": True,
                "matches_canon": True,
                "summary": "Comparison complete: The Portuguese translation perfectly matches the English canon.",
                "discrepancies": [],
                "error": "",
            }

        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en")
            pt = os.path.join(tmp, "pt")
            os.makedirs(os.path.join(en, "wiki_content"))
            os.makedirs(os.path.join(pt, "wiki_content"))
            os.makedirs(os.path.join(en, "course_settings"))
            os.makedirs(os.path.join(pt, "course_settings"))
            os.makedirs(os.path.join(en, "asg1"))
            os.makedirs(os.path.join(pt, "asg1"))

            # Setup Notes must be ignored
            for side in (en, pt):
                with open(os.path.join(side, "wiki_content", "setup-notes-and-course-settings.html"), "w", encoding="utf-8") as f:
                    f.write("<html><title>-Setup Notes &amp; Course Settings</title><body><p>TranslationID: T-PG-002</p></body></html>")
                with open(os.path.join(side, "wiki_content", "rubrics.html"), "w", encoding="utf-8") as f:
                    f.write("<html><title>Rubrics</title><body><p>TranslationID: T-PG-003</p></body></html>")
                with open(os.path.join(side, "course_settings", "syllabus.html"), "w", encoding="utf-8") as f:
                    f.write("<html><title>Syllabus</title><body><p>TranslationID: T-SY-001</p></body></html>")
                with open(os.path.join(side, "asg1", "assignment_settings.xml"), "w", encoding="utf-8") as f:
                    f.write("<assignment><title>W01 Apply</title></assignment>")
                with open(os.path.join(side, "asg1", "w01-apply.html"), "w", encoding="utf-8") as f:
                    f.write("<html><body><p>Do work</p><p>TranslationID: T-AS-001</p></body></html>")
                with open(os.path.join(side, "g123.xml"), "w", encoding="utf-8") as f:
                    f.write("<topic><title>W01 Share</title><text>&lt;p&gt;Hi&lt;/p&gt;&lt;p&gt;TranslationID: T-DI-001&lt;/p&gt;</text></topic>")

            report = compare_snapshots(
                "GS170",
                en,
                "GS170-PT",
                pt,
                use_ai=True,
                ai_auditor=fake_auditor,
                en_course_url="https://byupw.instructure.com/courses/381",
                pt_course_url="https://byupw.instructure.com/courses/60204",
            )
            self.assertEqual(report.stats["pages_en"], 1)
            self.assertNotIn(("page", "T-PG-002"), audited)
            self.assertIn(("page", "T-PG-003"), audited)
            self.assertIn(("syllabus", "T-SY-001"), audited)
            self.assertIn(("assignment", "T-AS-001"), audited)
            self.assertIn(("discussion", "T-DI-001"), audited)

            rows_by_tid = {r["translation_id"]: r for r in report.page_rows}
            self.assertEqual(rows_by_tid["T-PG-003"]["en_url"], "https://byupw.instructure.com/courses/381/pages/rubrics")
            self.assertEqual(rows_by_tid["T-PG-003"]["pt_url"], "https://byupw.instructure.com/courses/60204/pages/rubrics")
            self.assertEqual(rows_by_tid["T-SY-001"]["en_url"], "https://byupw.instructure.com/courses/381/assignments/syllabus")

            # When both snapshots have distinct context.xml course IDs, each uses its own IMSCC course_id
            with open(os.path.join(en, "course_settings", "context.xml"), "w", encoding="utf-8") as f:
                f.write(
                    "<context_info><course_id>442890</course_id>"
                    "<canvas_domain>byui.instructure.com</canvas_domain></context_info>"
                )
            with open(os.path.join(pt, "course_settings", "context.xml"), "w", encoding="utf-8") as f:
                f.write(
                    "<context_info><course_id>443258</course_id>"
                    "<canvas_domain>byui.instructure.com</canvas_domain></context_info>"
                )
            report_ctx = compare_snapshots(
                "GS170",
                en,
                "GS170-PT",
                pt,
                use_ai=True,
                ai_auditor=fake_auditor,
                en_course_url="https://byupw.instructure.com/courses/381",
                pt_course_url="https://byupw.instructure.com/courses/60204",
            )
            ctx_rows = {r["translation_id"]: r for r in report_ctx.page_rows}
            self.assertEqual(ctx_rows["T-PG-003"]["en_url"], "https://byui.instructure.com/courses/442890/pages/rubrics")
            self.assertEqual(ctx_rows["T-PG-003"]["pt_url"], "https://byui.instructure.com/courses/443258/pages/rubrics")
            self.assertEqual(ctx_rows["T-SY-001"]["en_url"], "https://byui.instructure.com/courses/442890/assignments/syllabus")
            self.assertEqual(ctx_rows["T-SY-001"]["pt_url"], "https://byui.instructure.com/courses/443258/assignments/syllabus")

            # When an offline-translated PT IMSCC still carries the EN context.xml, prefer distinct pt_course_url
            with open(os.path.join(pt, "course_settings", "context.xml"), "w", encoding="utf-8") as f:
                f.write(
                    "<context_info><course_id>442890</course_id>"
                    "<canvas_domain>byui.instructure.com</canvas_domain></context_info>"
                )
            report_copied = compare_snapshots(
                "GS170",
                en,
                "GS170-PT",
                pt,
                use_ai=True,
                ai_auditor=fake_auditor,
                en_course_url="https://byui.instructure.com/courses/442890",
                pt_course_url="https://byui.instructure.com/courses/443258",
            )
            copied_rows = {r["translation_id"]: r for r in report_copied.page_rows}
            self.assertEqual(copied_rows["T-PG-003"]["en_url"], "https://byui.instructure.com/courses/442890/pages/rubrics")
            self.assertEqual(copied_rows["T-PG-003"]["pt_url"], "https://byui.instructure.com/courses/443258/pages/rubrics")

    def test_build_canvas_item_url_appends_edit_for_external_tool_assignments(self):
        from parity_comparer import build_canvas_item_url

        api_map = {
            "assignment": {
                "w07 end of course evaluation": "https://byui.instructure.com/courses/442890/assignments/17845769",
                "w01 apply": "https://byui.instructure.com/courses/442890/assignments/17845755",
            }
        }
        ext_item = ResourceItem("assignment", "W07 End-of-Course Evaluation", "", is_external_tool=True)
        std_item = ResourceItem("assignment", "W01 Apply", "", is_external_tool=False)
        self.assertEqual(
            build_canvas_item_url("https://byui.instructure.com/courses/442890", ext_item, api_map),
            "https://byui.instructure.com/courses/442890/assignments/17845769/edit",
        )
        self.assertEqual(
            build_canvas_item_url("https://byui.instructure.com/courses/442890", std_item, api_map),
            "https://byui.instructure.com/courses/442890/assignments/17845755",
        )

    def test_load_question_banks_ignores_unfiled_questions(self):
        from parity_comparer import load_question_banks

        with tempfile.TemporaryDirectory() as tmp:
            qti_dir = os.path.join(tmp, "non_cc_assessments")
            os.makedirs(qti_dir)
            with open(os.path.join(qti_dir, "g1.xml.qti"), "w", encoding="utf-8") as f:
                f.write("<objectbank><fieldlabel>bank_title</fieldlabel><fieldentry>Unfiled Questions</fieldentry></objectbank>")
            with open(os.path.join(qti_dir, "g2.xml.qti"), "w", encoding="utf-8") as f:
                f.write("<objectbank><fieldlabel>bank_title</fieldlabel><fieldentry>Perguntas não arquivadas</fieldentry></objectbank>")
            with open(os.path.join(qti_dir, "g3.xml.qti"), "w", encoding="utf-8") as f:
                f.write("<objectbank><fieldlabel>bank_title</fieldlabel><fieldentry>Unit 1 Bank TranslationID: TEST-QB-001</fieldentry></objectbank>")

            banks = load_question_banks(tmp)
            self.assertEqual(len(banks), 1)
            self.assertEqual(banks[0].translation_id, "TEST-QB-001")

    def test_load_question_banks_ignores_unfiled_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en")
            pt = os.path.join(tmp, "pt")
            os.makedirs(os.path.join(en, "non_cc_assessments"))
            os.makedirs(os.path.join(pt, "non_cc_assessments"))
            with open(os.path.join(en, "non_cc_assessments", "b1.xml.qti"), "w", encoding="utf-8") as f:
                f.write("<objectbank><qtimetadatafield><fieldlabel>bank_title</fieldlabel><fieldentry>Unfiled Questions</fieldentry></qtimetadatafield><item/></objectbank>")
            with open(os.path.join(pt, "non_cc_assessments", "b2.xml.qti"), "w", encoding="utf-8") as f:
                f.write("<objectbank><qtimetadatafield><fieldlabel>bank_title</fieldlabel><fieldentry>Unfiled Questions TranslationID: TEST-QB-006</fieldentry></qtimetadatafield><item/></objectbank>")
            with open(os.path.join(pt, "non_cc_assessments", "b3.xml.qti"), "w", encoding="utf-8") as f:
                f.write("<objectbank><qtimetadatafield><fieldlabel>bank_title</fieldlabel><fieldentry>Perguntas não arquivadas</fieldentry></qtimetadatafield><item/></objectbank>")

            report = compare_snapshots("GS170", en, "GS170-PT", pt)
            self.assertEqual(report.stats["banks_en"], 0)
            self.assertEqual(report.stats["banks_pt"], 0)
            self.assertEqual(report.stats["actionable_findings"], 0)

    def test_load_question_banks_ignores_unfiled_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en")
            pt = os.path.join(tmp, "pt")
            os.makedirs(os.path.join(en, "non_cc_assessments"))
            os.makedirs(os.path.join(pt, "non_cc_assessments"))

            def write_bank(folder, filename, title):
                with open(os.path.join(folder, "non_cc_assessments", filename), "w", encoding="utf-8") as f:
                    f.write(
                        f"<questestinterop><objectbank><qtimetadata><qtimetadatafield>"
                        f"<fieldlabel>bank_title</fieldlabel><fieldentry>{title}</fieldentry>"
                        f"</qtimetadatafield></qtimetadata><item ident='i1'></item></objectbank></questestinterop>"
                    )

            write_bank(en, "g1.xml.qti", "Unit 1 Bank TranslationID: TEST-QB-001")
            write_bank(en, "g2.xml.qti", "Unfiled Questions")
            write_bank(pt, "g1.xml.qti", "Banco Unidade 1 TranslationID: TEST-QB-001")
            write_bank(pt, "g2.xml.qti", "Unfiled Questions TranslationID: TEST-QB-006")
            write_bank(pt, "g3.xml.qti", "Perguntas não arquivadas")

            report = compare_snapshots("TEST", en, "TEST-PT", pt)
            self.assertEqual(report.stats["banks_en"], 1)
            self.assertEqual(report.stats["banks_pt"], 1)
            self.assertEqual(report.stats["banks_matched"], 1)
            self.assertEqual(report.stats["banks_missing_in_pt"], 0)
            self.assertEqual(report.stats["actionable_findings"], 0)

    def test_rubrics_loaded_normalized_linked_and_audited(self):
        from ai_summarizer import html_to_qa_document, item_content_to_qa_document
        from parity_comparer import build_canvas_item_url, load_rubrics

        # Hyperlink inventory makes removed links explicit
        en_link_doc = html_to_qa_document(
            '<ol><li>Follow <a href="https://books.byui.edu/survey/ch4">Chapter 4 Discussion</a>.</li></ol>',
            title="W04 Discussion",
        )
        pt_nolink_doc = html_to_qa_document(
            "<ol><li>Siga a Discussão do Capítulo 4.</li></ol>",
            title="Discussão da S04",
        )
        self.assertIn("[Hyperlinks in this item: 1]", en_link_doc)
        self.assertIn('[Localized Textbook Link]', en_link_doc)
        self.assertIn("[Hyperlinks in this item: 0]", pt_nolink_doc)

        en_rubric_xml = """<rubrics>
          <rubric identifier="r1">
            <title>W06 Case Study — TranslationID: TEST-RU-007</title>
            <points_possible>50.0</points_possible>
            <criteria>
              <criterion><points>4.0</points><description>Sales Budget</description>
                <ratings><rating><description>Mastery</description><points>4.0</points><long_description>Correct.</long_description></rating></ratings>
              </criterion>
              <criterion><points>46.0</points><description>Other</description><ratings/></criterion>
            </criteria>
          </rubric>
          <rubric identifier="r_untagged"><title>Untagged Rubric</title><points_possible>10.0</points_possible><criteria/></rubric>
        </rubrics>"""
        pt_rubric_xml = """<rubrics>
          <rubric identifier="r1_pt">
            <title>Estudo de Caso da S06 — TranslationID: TEST-RU-007</title>
            <points_possible>46.0</points_possible>
            <criteria>
              <criterion><points>46.0</points><description>Outro</description><ratings/></criterion>
            </criteria>
          </rubric>
        </rubrics>"""

        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en")
            pt = os.path.join(tmp, "pt")
            os.makedirs(os.path.join(en, "course_settings"))
            os.makedirs(os.path.join(pt, "course_settings"))
            with open(os.path.join(en, "course_settings", "rubrics.xml"), "w", encoding="utf-8") as f:
                f.write(en_rubric_xml)
            with open(os.path.join(pt, "course_settings", "rubrics.xml"), "w", encoding="utf-8") as f:
                f.write(pt_rubric_xml)

            en_rubrics = load_rubrics(en)
            self.assertEqual(len(en_rubrics), 1)
            self.assertEqual(en_rubrics[0].title, "W06 Case Study")
            self.assertEqual(en_rubrics[0].translation_id, "TEST-RU-007")
            self.assertEqual(en_rubrics[0].item_count, 2)

            qa_doc = item_content_to_qa_document("rubric", en_rubrics[0].raw_content, en_rubrics[0].title)
            self.assertIn("Total Points Possible: 50.0", qa_doc)
            self.assertIn("Criteria Count: 2", qa_doc)
            self.assertIn("Criterion 1: Sales Budget (4.0 pts)", qa_doc)
            self.assertIn("- Mastery (4.0 pts): Correct.", qa_doc)

            api_map = {"rubric": {"tid:TEST-RU-007": "https://byui.instructure.com/courses/443308/rubrics/3885284"}}
            self.assertEqual(
                build_canvas_item_url("https://byui.instructure.com/courses/443308", en_rubrics[0], api_map),
                "https://byui.instructure.com/courses/443308/rubrics/3885284",
            )

            report = compare_snapshots("ACCTG180", en, "ACCTG180-PT", pt, use_ai=False)
            self.assertEqual(report.stats["rubrics_en"], 1)
            self.assertEqual(report.stats["rubrics_pt"], 1)
            self.assertEqual(report.stats["rubrics_matched"], 1)
            self.assertEqual(report.stats["high_findings"], 1)
            self.assertEqual(report.page_rows[0]["category"], "rubric")
            self.assertEqual(report.page_rows[0]["status"], "drift")
            # Untagged rubric is still captured in items_without_translation_id
            self.assertEqual(len(report.items_without_translation_id), 1)
            self.assertEqual(report.items_without_translation_id[0]["category"], "rubric")
            self.assertEqual(report.items_without_translation_id[0]["language"], "EN")
            self.assertEqual(report.items_without_translation_id[0]["title"], "Untagged Rubric")

    def test_items_without_translation_id_collects_all_canvas_item_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en")
            pt = os.path.join(tmp, "pt")
            for root in (en, pt):
                os.makedirs(os.path.join(root, "wiki_content"))
                os.makedirs(os.path.join(root, "course_settings"))
                os.makedirs(os.path.join(root, "non_cc_assessments"))

            # EN: tagged page + matched untagged page/assignment/quiz + untagged syllabus, discussion, rubric
            with open(os.path.join(en, "wiki_content", "tagged.html"), "w", encoding="utf-8") as f:
                f.write("<html><head><title>Tagged Page</title></head><body><p>TranslationID: TEST-PG-001</p></body></html>")
            with open(os.path.join(en, "wiki_content", "shared-untagged.html"), "w", encoding="utf-8") as f:
                f.write("<html><head><title>Shared Untagged</title></head><body><p>EN</p></body></html>")
            with open(os.path.join(en, "course_settings", "syllabus.html"), "w", encoding="utf-8") as f:
                f.write("<html><head><title>Syllabus</title></head><body><p>No ID here</p></body></html>")
            with open(os.path.join(en, "disc1.xml"), "w", encoding="utf-8") as f:
                f.write("<topic><title>Intro Discussion</title><text>Hello</text></topic>")
            os.makedirs(os.path.join(en, "asg1"))
            with open(os.path.join(en, "asg1", "assignment_settings.xml"), "w", encoding="utf-8") as f:
                f.write("<assignment><title>W01 Checkpoint</title></assignment>")
            os.makedirs(os.path.join(en, "quiz1"))
            with open(os.path.join(en, "quiz1", "assessment_meta.xml"), "w", encoding="utf-8") as f:
                f.write("<quiz><title>W02 Quiz</title><description></description></quiz>")
            with open(os.path.join(en, "course_settings", "rubrics.xml"), "w", encoding="utf-8") as f:
                f.write('<rubrics><rubric identifier="r1"><title>Untagged EN Rubric</title><criteria/></rubric></rubrics>')

            # PT: matched untagged page/assignment/quiz + untagged question bank (not in highlights)
            with open(os.path.join(pt, "wiki_content", "shared-untagged.html"), "w", encoding="utf-8") as f:
                f.write("<html><head><title>Página Sem ID</title></head><body><p>PT</p></body></html>")
            os.makedirs(os.path.join(pt, "asg1"))
            with open(os.path.join(pt, "asg1", "assignment_settings.xml"), "w", encoding="utf-8") as f:
                f.write("<assignment><title>S01 Checkpoint</title></assignment>")
            os.makedirs(os.path.join(pt, "quiz1"))
            with open(os.path.join(pt, "quiz1", "assessment_meta.xml"), "w", encoding="utf-8") as f:
                f.write("<quiz><title>S02 Questionário</title><description></description></quiz>")
            with open(os.path.join(pt, "non_cc_assessments", "bank1.xml.qti"), "w", encoding="utf-8") as f:
                f.write("<questestinterop><objectbank ident='b1'><qtimetadata><qtimetadatafield><fieldlabel>bank_title</fieldlabel><fieldentry>Banco Sem ID</fieldentry></qtimetadatafield></qtimetadata></objectbank></questestinterop>")

            report = compare_snapshots("TEST101", en, "TEST101-PT", pt, use_ai=False)
            compact = parity_report_to_compact(report)
            by_pair = {(i["language"], i["category"], i["title"]) for i in compact["items_without_translation_id"]}
            self.assertEqual(
                by_pair,
                {
                    ("EN", "syllabus", "Syllabus"),
                    ("EN", "page", "Shared Untagged"),
                    ("EN", "assignment", "W01 Checkpoint"),
                    ("EN", "discussion", "Intro Discussion"),
                    ("EN", "quiz", "W02 Quiz"),
                    ("EN", "rubric", "Untagged EN Rubric"),
                    ("PT", "page", "Página Sem ID"),
                    ("PT", "assignment", "S01 Checkpoint"),
                    ("PT", "quiz", "S02 Questionário"),
                    ("PT", "question_bank", "Banco Sem ID"),
                },
            )
            self.assertEqual(compact["stats"]["items_without_translation_id"], 10)

    def test_load_discussions_ignores_topic_meta_and_extracts_wrapper_translation_id(self):
        from parity_comparer import load_discussions

        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en")
            pt = os.path.join(tmp, "pt")
            os.makedirs(en)
            os.makedirs(pt)

            # Real Canvas announcement <topic> with wrapper div TranslationID + companion <topicMeta>
            with open(os.path.join(en, "gf03dfa371.xml"), "w", encoding="utf-8") as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<topic xmlns="http://www.imsglobal.org/xsd/imsccv1p1/imsdt_v1p1">\n'
                    '  <title>Use Your Program Plan to Register For Your Next Class</title>\n'
                    '  <text texttype="text/html">&lt;div id="TranslationID:COMM150-AN-001"&gt;'
                    '&lt;p&gt;Registering for your next class?&lt;/p&gt;&lt;/div&gt;</text>\n'
                    '</topic>\n'
                )
            with open(os.path.join(en, "gf79dccead.xml"), "w", encoding="utf-8") as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<topicMeta identifier="gf79dccead" xmlns="http://canvas.instructure.com/xsd/cccv1p0">\n'
                    '  <topic_id>gf03dfa371</topic_id>\n'
                    '  <title>Use Your Program Plan to Register For Your Next Class</title>\n'
                    '  <type>announcement</type>\n'
                    '</topicMeta>\n'
                )

            loaded = load_discussions(en, include_untagged=True)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].title, "Use Your Program Plan to Register For Your Next Class")
            self.assertEqual(loaded[0].translation_id, "COMM150-AN-001")

            # Missing in PT: must appear ONLY in missing_pt, NEVER in items_without_translation_id
            report = compare_snapshots("COMM150", en, "COMM150-PT", pt, use_ai=False)
            self.assertEqual(
                [(r["category"], r["en_title"], r["translation_id"], r["status"]) for r in report.page_rows],
                [("discussion", "Use Your Program Plan to Register For Your Next Class", "COMM150-AN-001", "missing_pt")],
            )
            self.assertEqual(report.items_without_translation_id, [])

            # When PT has the matching announcement + its own <topicMeta>, pair aligns with zero no-TID items
            with open(os.path.join(pt, "gpt_topic.xml"), "w", encoding="utf-8") as f:
                f.write(
                    '<topic><title>Use seu Plano de Programa</title>'
                    '<text texttype="text/html">&lt;div id="TranslationID:COMM150-AN-001"&gt;&lt;p&gt;Olá&lt;/p&gt;&lt;/div&gt;</text></topic>'
                )
            with open(os.path.join(pt, "gpt_meta.xml"), "w", encoding="utf-8") as f:
                f.write('<topicMeta identifier="gpt_meta"><topic_id>gpt_topic</topic_id><title>Use seu Plano de Programa</title><type>announcement</type></topicMeta>')

            aligned_report = compare_snapshots("COMM150", en, "COMM150-PT", pt, use_ai=False)
            self.assertEqual(
                [(r["category"], r["translation_id"], r["status"]) for r in aligned_report.page_rows],
                [("discussion", "COMM150-AN-001", "aligned")],
            )
            self.assertEqual(aligned_report.items_without_translation_id, [])

    def test_missing_and_extra_in_pt_take_priority_over_without_translation_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en")
            pt = os.path.join(tmp, "pt")
            os.makedirs(os.path.join(en, "wiki_content"))
            os.makedirs(os.path.join(pt, "wiki_content"))

            # Matched tagged page so matching_mode is mixed
            with open(os.path.join(en, "wiki_content", "intro.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Intro</title><body><p>TranslationID: C-PG-001</p></body></html>")
            with open(os.path.join(pt, "wiki_content", "intro-pt.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Introdução</title><body><p>TranslationID: C-PG-001</p></body></html>")

            # Untagged EN page missing in PT -> Missing in PT only
            with open(os.path.join(en, "wiki_content", "only-en.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Only EN Page</title><body><p>EN only</p></body></html>")

            # Untagged PT page extra in PT -> Extra in PT only
            with open(os.path.join(pt, "wiki_content", "only-pt.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Leitor imersivo</title><body><p>PT only</p></body></html>")

            # Matched untagged pages (by slug) -> still reported in Without Translation ID
            with open(os.path.join(en, "wiki_content", "shared.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Shared EN</title><body><p>Shared</p></body></html>")
            with open(os.path.join(pt, "wiki_content", "shared.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Shared PT</title><body><p>Compartilhado</p></body></html>")

            report = compare_snapshots("COMM150", en, "COMM150-PT", pt, use_ai=False)
            compact = parity_report_to_compact(report)

            missing_titles = [r["en_title"] for r in compact["page_rows"] if r["status"] == "missing_pt"]
            extra_titles = [r["pt_title"] for r in compact["page_rows"] if r["status"] == "extra_pt"]
            no_tid_pairs = {(i["language"], i["title"]) for i in compact["items_without_translation_id"]}

            self.assertEqual(missing_titles, ["Only EN Page"])
            self.assertEqual(extra_titles, ["Leitor imersivo"])
            self.assertEqual(no_tid_pairs, {("EN", "Shared EN"), ("PT", "Shared PT")})
            self.assertEqual(compact["stats"]["items_without_translation_id"], 2)

    def test_html_to_qa_document_does_not_turn_br_tags_into_slashes(self):
        from ai_summarizer import html_to_qa_document

        doc = html_to_qa_document(
            "<ol><li>Inclua o seguinte nesta postagem.<br><ol><li>Subitem A</li></ol></li>"
            "<li>Primeira frase.<br>Segunda frase.</li></ol>",
            title="S01 Discussão: Quebra-gelo",
        )
        self.assertIn("1. Inclua o seguinte nesta postagem.", doc)
        self.assertIn("2. Primeira frase. Segunda frase.", doc)
        self.assertNotIn(" /", doc)
        self.assertNotIn("/ ", doc)

    def test_build_canvas_item_url_disambiguates_duplicate_titles_by_translation_id_and_slug(self):
        from parity_comparer import build_canvas_item_url

        api_map = {
            "discussion": {
                "tid:ECON100-DI-001": "https://byupw.instructure.com/courses/24747/discussion_topics/426874",
                "untagged:s01 discussao quebra gelo": "https://byupw.instructure.com/courses/24747/discussion_topics/243799",
                "s01 discussao quebra gelo": "https://byupw.instructure.com/courses/24747/discussion_topics/426874",
            },
            "page": {
                "slug:s01-vocabulario-2": "https://byupw.instructure.com/courses/24747/pages/s01-vocabulario-2",
                "slug:s01-vocabulario": "https://byupw.instructure.com/courses/24747/pages/s01-vocabulario",
                "s01 vocabulario": "https://byupw.instructure.com/courses/24747/pages/s01-vocabulario-2",
            },
        }
        tagged_disc = ResourceItem("discussion", "S01 Discussão: Quebra-gelo", "", translation_id="ECON100-DI-001")
        untagged_disc = ResourceItem("discussion", "S01 Discussão: Quebra-gelo", "", translation_id="")
        tagged_page = ResourceItem("page", "S01 Vocabulário", "", file_id="s01-vocabulario-2", translation_id="ECON100-PG-007")
        untagged_page = ResourceItem("page", "S01 Vocabulário", "", file_id="s01-vocabulario", translation_id="")

        base = "https://byupw.instructure.com/courses/24747"
        self.assertEqual(build_canvas_item_url(base, tagged_disc, api_map), f"{base}/discussion_topics/426874")
        self.assertEqual(build_canvas_item_url(base, untagged_disc, api_map), f"{base}/discussion_topics/243799")
        self.assertEqual(build_canvas_item_url(base, tagged_page, api_map), f"{base}/pages/s01-vocabulario-2")
        self.assertEqual(build_canvas_item_url(base, untagged_page, api_map), f"{base}/pages/s01-vocabulario")


if __name__ == "__main__":
    unittest.main()
