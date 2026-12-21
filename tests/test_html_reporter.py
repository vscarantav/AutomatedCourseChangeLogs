import os
import sys
import unittest


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from html_reporter import generate_html_report, generate_standalone_parity_html_report


def make_course(course_url, course_name="TEST101", impact=None, has_changes=False):
    course = {
        "course_name": course_name,
        "designer": "Test Designer",
        "has_changes": has_changes,
        "is_new": False,
        "zero_changes_streak": 0,
        "categories": {},
        "course_url": course_url,
        "comparison_period": {
            "previous_date": "2026-09-01",
            "current_date": "2026-09-08",
        },
    }
    if impact:
        course["course_ai_impact"] = impact
        course["course_ai_summary"] = f"{course_name} summary"
    return course


class HtmlReporterTests(unittest.TestCase):
    def test_course_report_uses_approved_visual_shell_and_live_course_link(self):
        course = make_course("https://canvas.example.edu/courses/123")
        course["has_changes"] = True
        course["course_ai_summary"] = "A page changed."
        course["course_ai_impact"] = "Low"
        course["categories"] = {
            "pages": [{
                "file_path": "wiki_content/example.html",
                "file_title": "Example",
                "status": "Modified",
                "labels": ["Content Change"],
                "diff_lines": ["-Old", "+New"],
            }]
        }
        course["category_ai_summaries"] = {
            "pages": "A page had a content update."
        }
        report = generate_html_report(
            "2026-09-08",
            [course],
        )

        comparison_text = "Compared Snapshots from Sep 8, 2026 with Sep 1, 2026"
        course_link = "href='https://canvas.example.edu/courses/123'"
        self.assertEqual(report.count(comparison_text), 1)
        self.assertNotIn("Compared today's Canvas version", report)
        self.assertEqual(report.count(course_link), 2)
        self.assertIn("title='Open live course in Canvas'", report)
        self.assertIn("target='_blank'", report)
        self.assertIn('<header class="audit-hero">', report)
        self.assertIn('datetime="2026-09-08">September 8, 2026</time>', report)
        self.assertIn("Weekly Course Changes Report", report)
        self.assertIn(">Summary</button>", report)
        self.assertIn(">Detailed Changes</button>", report)
        self.assertIn('<option value="all">Select Designer</option>', report)
        self.assertIn('src="data:image/png;base64,', report)
        self.assertIn("--audit-navy: #102a43", report)
        self.assertNotIn("fonts.googleapis.com", report)
        self.assertIn("&#9660;", report)
        self.assertIn("icon.textContent = '\\u25BC';", report)
        self.assertIn("icon.textContent = '\\u25B2';", report)
        self.assertNotIn("â–", report)
        self.assertIn("Impact: Low", report)
        self.assertEqual(report.count("Impact: Low"), 2)
        self.assertIn("1 change", report)
        self.assertIn("A page had a content update.", report)
        self.assertNotIn("Raw Logs by Category", report)
        self.assertNotIn("logs-category", report)

    def test_report_flags_inaccessible_google_export_links(self):
        course = make_course(None, "LINK101", has_changes=False)
        course["inaccessible_google_exports"] = [{
            "url": "https://docs.google.com/document/d/abc/export?format=docx",
            "relative_path": "wiki_content/page.html",
            "display_title": "InformaÃƒÂ§ÃƒÂµes sobre Direitos Autorais",
            "issue": "Responda \u00c3\u00a0s perguntas.",
        }]
        report = generate_html_report("2026-09-08", [course])
        self.assertIn("Google Export Link Issues", report)
        self.assertIn("export?format=docx", report)
        self.assertIn("1 Google export link", report)
        self.assertIn("Student Access Issue", report)
        self.assertIn("Informações sobre Direitos Autorais", report)
        self.assertIn("Responda às perguntas.", report)
        self.assertNotIn("InformaÃ§Ãµes", report)
        self.assertNotIn("InformaÃƒÂ§ÃƒÂµes", report)
        self.assertNotIn("wiki_content/page.html", report)
        self.assertNotIn('id="metric-link-issues"', report)
        self.assertNotIn('id="metric-parity-gaps"', report)
        # Counts are recalculated for the selected designer by filterDesigner().
        self.assertIn("id='metric-link-issue-count'", report)
        self.assertIn("id='metric-link-issue-courses'", report)
        self.assertIn('data-link-count="1"', report)

    def test_report_includes_language_parity_audit_tab(self):
        course = make_course(None, "MATH108X", has_changes=False)
        course["en_pt_parity"] = {
            "en_code": "MATH108X",
            "pt_code": "MATH108X-PT",
            "en_snapshot": "2026-09-11_extracted",
            "pt_snapshot": "2026-09-11_extracted",
            "matching_mode": "translation_id",
            "stats": {
                "actionable_findings": 3,
                "high_findings": 2,
                "medium_findings": 1,
                "low_findings": 0,
                "pages_en": 2,
                "pages_pt": 1,
                "pages_matched": 1,
                "pages_missing_in_pt": 1,
                "quizzes_en": 1,
                "quizzes_matched": 1,
                "quizzes_missing_in_pt": 0,
                "assignments_en": 1,
                "assignments_matched": 1,
                "assignments_missing_in_pt": 0,
                "banks_en": 2,
                "banks_matched": 0,
                "banks_missing_in_pt": 2,
            },
            "highlights": [{
                "severity": "high",
                "category": "pages",
                "translation_id": "MATH108X-PG-002",
                "en_title": "Excel Tips",
                "pt_title": "",
                "message": "EN page is missing in PT.",
            }],
            "highlights_omitted": 2,
            "page_rows": [
                {
                    "translation_id": "MATH108X-PG-002",
                    "en_title": "Excel Tips",
                    "pt_title": "",
                    "status": "missing_pt",
                    "detail": "Missing in PT (TranslationID: MATH108X-PG-002)",
                    "en_headings": 2,
                    "pt_headings": 0,
                    "en_links": 1,
                    "pt_links": 0,
                    "en_words": 100,
                    "pt_words": 0,
                },
                {
                    "translation_id": "MATH108X-PG-001",
                    "en_title": "Course Homepage",
                    "pt_title": "Página Inicial",
                    "status": "aligned",
                    "detail": "Aligned",
                    "en_headings": 2,
                    "pt_headings": 2,
                    "en_links": 4,
                    "pt_links": 4,
                    "en_words": 40,
                    "pt_words": 45,
                },
            ],
        }
        report = generate_html_report("2026-09-08", [course])
        self.assertIn(">Language Parity Audit</button>", report)
        self.assertIn("switchTab('parity-tab', this)", report)
        self.assertIn('id="parity-tab"', report)
        parity_section = report.split('id="parity-tab"')[1]
        self.assertIn('<span class="course-name">MATH108X</span>', parity_section)
        self.assertNotIn("MATH108X &rarr; MATH108X-PT", parity_section)
        self.assertNotIn("(Test Designer)", parity_section)
        self.assertNotIn("View in Detailed Changes", parity_section)
        self.assertIn("As of September 8, 2026", parity_section)
        self.assertNotIn("English (EN) is canonical", parity_section)
        self.assertNotIn("parity-summary-grid", parity_section)
        self.assertNotIn('id="metric-parity-pairs"', parity_section)
        self.assertNotIn('id="metric-parity-aligned"', parity_section)
        self.assertIn("Excel Tips", parity_section)
        self.assertIn("Missing in Portuguese", parity_section)
        self.assertIn("Extra in Portuguese", parity_section)
        self.assertIn("Different Content", parity_section)
        self.assertIn('<details class="parity-aligned-section">', parity_section)
        self.assertNotIn('<details class="parity-aligned-section" open>', parity_section)
        # Ensure parity details do not bleed into Detailed Changes tab
        logs_section = report.split('id="logs-course"')[1].split('id="parity-tab"')[0]
        self.assertNotIn("EN/PT Parity", logs_section)
        self.assertNotIn("Excel Tips", logs_section)

    def test_report_excludes_legacy_non_translation_id_parity_courses(self):
        course = make_course(None, "LEGACY101", has_changes=False)
        course["en_pt_parity"] = {
            "en_code": "LEGACY101",
            "pt_code": "LEGACY101-PT",
            "matching_mode": "legacy_heuristic",
            "stats": {"actionable_findings": 5, "high_findings": 5},
            "highlights": [{
                "severity": "high",
                "category": "pages",
                "en_title": "Legacy Page",
                "pt_title": "",
                "message": "Missing.",
            }],
        }
        report = generate_html_report("2026-09-08", [course])
        parity_section = report.split('id="parity-tab"')[1]
        self.assertNotIn('<span class="course-name">LEGACY101</span>', parity_section)
        self.assertIn("No EN/PT course pairs with TranslationIDs", parity_section)

    def test_report_renders_gemini_localization_qa_table(self):
        course = make_course(None, "GS170", has_changes=False)
        course["en_pt_parity"] = {
            "en_code": "GS170",
            "pt_code": "GS170-PT",
            "en_snapshot": "2026-11-30_extracted",
            "pt_snapshot": "2026-11-30_extracted",
            "matching_mode": "translation_id",
            "ai_qa_enabled": True,
            "stats": {
                "actionable_findings": 1,
                "high_findings": 1,
                "medium_findings": 0,
                "low_findings": 0,
                "pages_en": 2,
                "pages_pt": 2,
                "pages_matched": 2,
                "pages_missing_in_pt": 0,
                "ai_pages_checked": 2,
                "ai_discrepancies_total": 1,
            },
            "highlights": [],
            "highlights_omitted": 0,
            "page_rows": [
                {
                    "category": "page",
                    "translation_id": "TEST456-PG-005",
                    "en_title": "Teaching Notes",
                    "pt_title": "Notas de Ensino",
                    "en_url": "https://byupw.instructure.com/courses/381/pages/teaching-notes",
                    "pt_url": "https://byupw.instructure.com/courses/60204/pages/teaching-notes",
                    "status": "drift",
                    "detail": "1 localization discrepancy found.",
                    "ai_checked": True,
                    "discrepancies": [
                        {
                            "location": "Header 2",
                            "english": "2026 Block 6",
                            "portuguese": "[N/A]",
                            "discrepancy_type": "Missing",
                            "description": "The 2026 Block 6 section is absent in PT.",
                        },
                        {
                            "location": "Header 3",
                            "english": "2026 Block 5",
                            "portuguese": "[N/A]",
                            "discrepancy_type": "Missing",
                            "description": "The 2026 Block 5 section is absent in PT.",
                        },
                    ],
                },
                {
                    "translation_id": "TEST456-PG-003",
                    "en_title": "Rubrics Basics",
                    "pt_title": "Conceitos Básicos sobre Rubricas",
                    "status": "aligned",
                    "detail": "Comparison complete: The Portuguese translation perfectly matches the English canon.",
                    "ai_checked": True,
                    "discrepancies": [],
                },
            ],
        }
        report = generate_html_report("2026-11-30", [course])
        parity_section = report.split('id="parity-tab"')[1]
        self.assertNotIn("Gemini QA", parity_section)
        self.assertNotIn("parity-mode-badge", parity_section)
        self.assertNotIn("parity-tid-chip", parity_section)
        self.assertNotIn("TEST456-PG-005", parity_section)
        self.assertNotIn('<details class="parity-page-qa-item" open>', parity_section)
        self.assertIn('<details class="parity-page-qa-item">', parity_section)
        self.assertIn("<th>Location</th>", parity_section)
        self.assertIn("https://byupw.instructure.com/courses/381/pages/teaching-notes", parity_section)
        self.assertIn("https://byupw.instructure.com/courses/60204/pages/teaching-notes", parity_section)
        self.assertIn("class='parity-location-merged' rowspan='2'", parity_section)
        self.assertIn("<span class='parity-lang-tag'>EN</span>", parity_section)
        self.assertIn("<span class='parity-lang-tag parity-lang-pt'>PT</span>", parity_section)
        self.assertIn("English (Canon)", parity_section)
        self.assertIn("Portuguese (Translated)", parity_section)
        self.assertIn("Discrepancy Type", parity_section)
        self.assertIn("2026 Block 6", parity_section)
        self.assertIn("parity-disc-missing", parity_section)
        self.assertIn("Comparison complete: The Portuguese translation perfectly matches the English canon.", parity_section)
        self.assertIn("As of November 30, 2026", parity_section)
        self.assertNotIn("parity-summary-grid", parity_section)
        self.assertIn("Missing in Portuguese", parity_section)
        self.assertIn("Extra in Portuguese", parity_section)
        self.assertIn("Different Content", parity_section)
        self.assertIn('<details class="parity-aligned-section">', parity_section)
        # Verify section ordering: Missing in Portuguese -> Extra in Portuguese -> Different Content -> Aligned
        pos_missing = parity_section.find("Missing in Portuguese")
        pos_extra = parity_section.find("Extra in Portuguese")
        pos_diff = parity_section.find("Different Content")
        pos_aligned = parity_section.find('class="parity-aligned-section"')
        self.assertTrue(pos_missing < pos_extra < pos_diff < pos_aligned)
        self.assertNotIn("parity-stats-strip", parity_section)
        self.assertNotIn("class=\"parity-block\"", parity_section)

    def test_standalone_parity_report_groups_all_canvas_item_types_and_removes_metric_cards(self):
        parity = {
            "en_code": "ACCTG180",
            "pt_code": "ACCTG180-PT",
            "matching_mode": "mixed",
            "ai_qa_enabled": True,
            "stats": {"actionable_findings": 3, "high_findings": 1, "medium_findings": 2},
            "highlights": [
                {
                    "severity": "medium",
                    "category": "quizzes",
                    "translation_id": "",
                    "en_title": "",
                    "pt_title": "Questionário Extra",
                    "message": "PT quiz/assessment has no EN match.",
                },
            ],
            "page_rows": [
                {
                    "category": "discussion",
                    "translation_id": "ACCTG180-DI-001",
                    "en_title": "Welcome Discussion",
                    "pt_title": "",
                    "status": "missing_pt",
                    "detail": "Missing in PT",
                },
                {
                    "category": "page",
                    "translation_id": "",
                    "en_title": "",
                    "pt_title": "S01 Vocabulário",
                    "status": "extra_pt",
                    "detail": "PT page has no EN counterpart.",
                },
                {
                    "category": "rubric",
                    "translation_id": "ACCTG180-RU-001",
                    "en_title": "Case Study Rubric",
                    "pt_title": "Rubrica Estudo de Caso",
                    "status": "drift",
                    "detail": "1 discrepancy",
                    "discrepancies": [{
                        "location": "Criterion 1",
                        "english": "10 pts",
                        "portuguese": "5 pts",
                        "discrepancy_type": "Different Content",
                        "description": "Point values differ.",
                    }],
                },
                {
                    "category": "assignment",
                    "translation_id": "ACCTG180-AS-001",
                    "en_title": "W01 Assignment",
                    "pt_title": "S01 Tarefa",
                    "status": "aligned",
                    "detail": "Aligned",
                    "discrepancies": [],
                },
            ],
            "items_without_translation_id": [
                {
                    "category": "syllabus",
                    "language": "EN",
                    "title": "Course Syllabus",
                    "url": "https://byupw.instructure.com/courses/21537/assignments/syllabus",
                },
                {
                    "category": "question_bank",
                    "language": "PT",
                    "title": "Banco Extra Sem ID",
                    "url": "https://byupw.instructure.com/courses/41304/question_banks",
                },
            ],
        }
        report = generate_standalone_parity_html_report(
            "2026-12-18",
            parity,
            designer="Ashley S.",
            en_url="https://byupw.instructure.com/courses/21537",
            pt_url="https://byupw.instructure.com/courses/41304",
        )
        body = report.split("<body>", 1)[1]
        self.assertIn("As of December 18, 2026", body)
        self.assertNotIn("English (EN) is canonical", body)
        self.assertNotIn("Mixed ID / Fallback", body)
        self.assertNotIn("parity-summary-grid", body)
        self.assertNotIn("Matched Items AI-Audited", body)
        self.assertIn("Welcome Discussion", body)
        self.assertIn("Questionário Extra", body)
        self.assertIn("S01 Vocabulário", body)
        self.assertIn("Case Study Rubric", body)
        self.assertIn("W01 Assignment", body)
        self.assertIn("Course Syllabus", body)
        self.assertIn("Banco Extra Sem ID", body)
        self.assertIn("<span class='parity-cat-chip'>Discussion</span>", body)
        self.assertIn("<span class='parity-cat-chip'>Quiz</span>", body)
        self.assertIn("<span class='parity-cat-chip'>Rubric</span>", body)
        self.assertIn("<span class='parity-cat-chip'>Assignment</span>", body)
        self.assertIn("<span class='parity-cat-chip'>Syllabus</span>", body)
        self.assertIn("<span class='parity-cat-chip'>Question Bank</span>", body)
        self.assertIn('<details class="parity-section-group parity-section-missing">', body)
        self.assertIn('<details class="parity-section-group parity-section-extra">', body)
        self.assertIn('<details class="parity-section-group parity-section-diff">', body)
        self.assertIn('<details class="parity-section-group parity-section-no-tid">', body)
        self.assertIn("Without Translation ID", body)
        self.assertIn('<span class="course-name">ACCTG180</span>', body)
        self.assertNotIn("ACCTG180 &rarr; ACCTG180-PT", body)
        self.assertIn('<details class="parity-aligned-section">', body)

        # Multi-course standalone report renders a card for each course
        bus_parity = {
            "en_code": "BUS105",
            "pt_code": "BUS105-PT",
            "matching_mode": "mixed",
            "ai_qa_enabled": True,
            "stats": {"actionable_findings": 0, "high_findings": 0, "medium_findings": 0},
            "highlights": [],
            "page_rows": [],
            "items_without_translation_id": [],
        }
        combined = generate_standalone_parity_html_report(
            "2026-12-18",
            [
                {"parity": parity, "designer": "Ashley S."},
                {"parity": bus_parity, "designer": "Ashley S."},
            ],
        )
        combined_body = combined.split("<body>", 1)[1]
        self.assertIn('<span class="course-name">ACCTG180</span>', combined_body)
        self.assertIn('<span class="course-name">BUS105</span>', combined_body)
        self.assertIn("As of December 18, 2026", combined_body)

    def test_raw_logs_by_course_sorts_by_impact(self):
        courses = [
            make_course(None, "LOW101", impact="Low", has_changes=True),
            make_course(None, "NONE101", has_changes=False),
            make_course(None, "HIGH101", impact="High", has_changes=True),
            make_course(None, "MED101", impact="Medium", has_changes=True),
        ]
        for course in courses:
            if course["has_changes"]:
                course["categories"] = {
                    "pages": [{
                        "file_path": "wiki_content/example.html",
                        "file_title": "Example",
                        "status": "Modified",
                        "labels": ["Content Change"],
                        "diff_lines": ["-Old", "+New"],
                    }]
                }

        report = generate_html_report("2026-09-08", courses)
        logs_section = report.split('id="logs-course"')[1]
        high_pos = logs_section.find("HIGH101")
        med_pos = logs_section.find("MED101")
        low_pos = logs_section.find("LOW101")
        none_pos = logs_section.find("NONE101")

        self.assertTrue(high_pos < med_pos < low_pos < none_pos)

    def test_non_http_course_url_is_not_rendered_as_a_link(self):
        report = generate_html_report(
            "2026-09-08",
            [make_course("javascript:alert('unsafe')")],
        )

        self.assertNotIn("javascript:", report)
        self.assertIn("<span class='course-name'>TEST101</span>", report)

    def test_weekly_sidebar_groups_by_year_month_week_and_excludes_templates(self):
        import tempfile
        from html_reporter import build_weekly_reports_index, write_weekly_reports_index_js

        with tempfile.TemporaryDirectory() as tmp:
            reports_dir = os.path.join(tmp, "reports")
            os.makedirs(reports_dir)
            for fname in (
                "report_2026-11-23.html",
                "report_2026-11-30.html",
                "report_2026-12-07.html",
                "report_2026-11-16_visual_template.html",
                "Test 11-18.html",
                "term_report_2027_Term1.html",
            ):
                content = (
                    '<html><body><nav id="weekly-sidebar-nav"></nav></body></html>'
                    if fname == "report_2026-11-30.html"
                    else "<html><body>legacy report</body></html>"
                )
                with open(os.path.join(reports_dir, fname), "w", encoding="utf-8") as fh:
                    fh.write(content)

            entries = build_weekly_reports_index(tmp, current_date="2026-12-07")
            self.assertEqual(
                [(e["filename"], e["has_sidebar"]) for e in entries],
                [
                    ("report_2026-12-07.html", True),
                    ("report_2026-11-30.html", True),
                    ("report_2026-11-23.html", False),
                ],
            )
            idx_path = write_weekly_reports_index_js(tmp, entries)
            self.assertTrue(os.path.isfile(idx_path))

            report = generate_html_report(
                "2026-12-07",
                [make_course("https://canvas.example.edu/courses/123")],
                available_reports=entries,
            )
            body = report.split("<body>", 1)[1]
            self.assertIn('class="weekly-sidebar"', body)
            self.assertIn("Reports History", body)
            self.assertIn("2026", body)
            self.assertIn("December", body)
            self.assertIn("November", body)
            self.assertIn(">Dec 7<", body)
            self.assertNotIn("Week of Dec 7", body)
            # Modern report with sidebar opens in same tab; legacy report opens in new tab
            self.assertIn('href="report_2026-11-30.html"><span', body)
            self.assertIn('href="report_2026-11-23.html" target="_blank" rel="noopener noreferrer"', body)
            self.assertNotIn("visual_template", body)
            self.assertNotIn("Test 11-18", body)
            self.assertIn('src="weekly_reports_index.js"', body)


if __name__ == "__main__":
    unittest.main()
