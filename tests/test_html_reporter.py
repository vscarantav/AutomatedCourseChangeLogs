import os
import sys
import unittest


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from html_reporter import (
    generate_html_report,
    generate_parity_html_report,
    generate_standalone_parity_html_report,
)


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
        weekly_report = generate_html_report("2026-09-08", [course])
        weekly_body = weekly_report.split("<body>", 1)[1]
        self.assertIn(">Summary</button>", weekly_body)
        self.assertIn(">Detailed Changes</button>", weekly_body)
        self.assertNotIn("Language Parity Audit", weekly_body)
        self.assertNotIn('id="parity-tab"', weekly_body)
        self.assertNotIn("Excel Tips", weekly_body)

        report = generate_parity_html_report("2026-09-08", [course])
        self.assertNotIn(">Language Parity Audit</button>", report)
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
        report = generate_parity_html_report("2026-09-08", [course])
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
        report = generate_parity_html_report("2026-11-30", [course])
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
        # Different Content section badge shows total discrepancies (2), not item count (1)
        diff_section = parity_section.split('class="parity-section-group parity-section-diff"', 1)[1]
        self.assertIn('<span class="parity-section-count">2</span>', diff_section.split("</summary>", 1)[0])
        self.assertIn('<details class="parity-aligned-section">', parity_section)
        aligned_summary = parity_section.split('<details class="parity-aligned-section">', 1)[1].split("</summary>", 1)[0]
        self.assertNotIn("parity-section-count", aligned_summary)
        # Verify section ordering: Missing in Portuguese -> Extra in Portuguese -> Different Content -> Aligned
        pos_missing = parity_section.find("Missing in Portuguese")
        pos_extra = parity_section.find("Extra in Portuguese")
        pos_diff = parity_section.find("Different Content")
        pos_aligned = parity_section.find('class="parity-aligned-section"')
        self.assertTrue(pos_missing < pos_extra < pos_diff < pos_aligned)
        self.assertNotIn("parity-stats-strip", parity_section)
        self.assertNotIn("class=\"parity-block\"", parity_section)

    def test_parity_different_content_badge_shows_total_gaps_not_item_count(self):
        parity = {
            "en_code": "COMM150",
            "pt_code": "COMM150-PT",
            "matching_mode": "mixed",
            "ai_qa_enabled": True,
            "stats": {"actionable_findings": 8, "high_findings": 6, "medium_findings": 2},
            "highlights": [],
            "page_rows": [
                {
                    "category": "syllabus",
                    "translation_id": "COMM150-SY-001",
                    "en_title": "Syllabus",
                    "pt_title": "Syllabus",
                    "status": "drift",
                    "detail": "3 discrepancies",
                    "discrepancies": [
                        {"location": "Sec 1", "english": "A", "portuguese": "B", "discrepancy_type": "Different Content", "description": "Diff 1"},
                        {"location": "Sec 2", "english": "C", "portuguese": "[N/A]", "discrepancy_type": "Missing", "description": "Diff 2"},
                        {"location": "Sec 3", "english": "D", "portuguese": "E", "discrepancy_type": "Extra", "description": "Diff 3"},
                    ],
                },
                {
                    "category": "page",
                    "translation_id": "COMM150-PG-001",
                    "en_title": "Page 1",
                    "pt_title": "Página 1",
                    "status": "drift",
                    "detail": "2 discrepancies",
                    "discrepancies": [
                        {"location": "Para 1", "english": "X", "portuguese": "Y", "discrepancy_type": "Different Content", "description": "Diff 4"},
                        {"location": "Para 2", "english": "Z", "portuguese": "[N/A]", "discrepancy_type": "Missing", "description": "Diff 5"},
                    ],
                },
                {
                    "category": "rubric",
                    "translation_id": "COMM150-RU-001",
                    "en_title": "Rubric 1",
                    "pt_title": "Rubrica 1",
                    "status": "drift",
                    "detail": "Criteria count differs (EN 4 vs PT 3).",
                    "discrepancies": [],
                },
                {
                    "category": "page",
                    "translation_id": "COMM150-PG-002",
                    "en_title": "Missing Page",
                    "pt_title": "",
                    "status": "missing_pt",
                    "detail": "Missing in PT",
                    "discrepancies": [],
                },
            ],
            "items_without_translation_id": [
                {"category": "page", "language": "PT", "title": "Sem ID", "url": ""},
            ],
        }
        report = generate_standalone_parity_html_report("2026-12-28", parity)

        def section_count(section_cls):
            part = report.split(f'class="parity-section-group {section_cls}"', 1)[1]
            summary = part.split("</summary>", 1)[0]
            return summary.split('<span class="parity-section-count">', 1)[1].split("</span>", 1)[0]

        # 3 + 2 + 1 (non-AI drift fallback) = 6 total gaps across 3 items
        self.assertEqual(section_count("parity-section-diff"), "6")
        self.assertEqual(section_count("parity-section-missing"), "1")
        self.assertEqual(section_count("parity-section-extra"), "0")
        self.assertEqual(section_count("parity-section-no-tid"), "1")
        # Course header badge matches the exact sum of the four issue sections: 1 + 0 + 6 + 1 = 8
        self.assertIn('<span class="parity-badge parity-high">8 gaps</span>', report)
        self.assertIn('data-parity-gaps="8"', report)

        # Even if stats.actionable_findings differs (e.g. 99), header badge matches displayed section sum
        parity["stats"]["actionable_findings"] = 99
        course = make_course(None, "COMM150", has_changes=False)
        course["en_pt_parity"] = parity
        aligned_course = make_course(None, "BUS105", has_changes=False)
        aligned_course["en_pt_parity"] = {
            "en_code": "BUS105",
            "pt_code": "BUS105-PT",
            "matching_mode": "translation_id",
            "stats": {"actionable_findings": 0, "high_findings": 0},
            "highlights": [],
            "page_rows": [
                {
                    "category": "page",
                    "translation_id": "BUS105-PG-001",
                    "en_title": "Home",
                    "pt_title": "Início",
                    "status": "aligned",
                    "detail": "Aligned",
                    "discrepancies": [],
                }
            ],
            "items_without_translation_id": [],
        }
        parity_page = generate_parity_html_report("2026-12-28", [course, aligned_course])
        parity_tab = parity_page.split('id="parity-tab"', 1)[1]
        self.assertIn('<span class="parity-badge parity-high">8 gaps</span>', parity_tab)
        self.assertIn('data-parity-gaps="8"', parity_tab)
        # Dedicated parity page shows parity nav metrics directly
        self.assertIn('id="nav-stats-parity"', parity_page)
        self.assertIn('<strong id="metric-parity-unmatched-courses">1</strong><span>Courses with Unmatched Items</span>', parity_page)
        self.assertIn('<strong id="metric-parity-total-gaps">8</strong><span>Total Gaps Across Languages</span>', parity_page)
        # Standalone parity report also shows the same nav stats
        self.assertIn('<strong id="metric-parity-unmatched-courses">1</strong><span>Courses with Unmatched Items</span>', report)
        self.assertIn('<strong id="metric-parity-total-gaps">8</strong><span>Total Gaps Across Languages</span>', report)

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

        # Multi-course standalone report renders a card for each course and program filter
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
                {"parity": parity, "designer": "Ashley S.", "programs": ["Applied Business Management"]},
                {"parity": bus_parity, "designer": "Ashley S.", "programs": ["Applied Business Management", "Applied Health"]},
            ],
        )
        combined_body = combined.split("<body>", 1)[1]
        self.assertIn('<span class="course-name">ACCTG180</span>', combined_body)
        self.assertIn('<span class="course-name">BUS105</span>', combined_body)
        self.assertIn("As of December 18, 2026", combined_body)
        self.assertIn('id="programFilter"', combined_body)
        self.assertIn('<option value="all">Select Program</option>', combined_body)
        self.assertIn('<option value="Applied Business Management">Applied Business Management</option>', combined_body)
        self.assertIn('<option value="Applied Health">Applied Health</option>', combined_body)
        self.assertNotIn('<option value="Software Development">', combined_body)
        self.assertIn('data-programs="Applied Business Management"', combined_body)
        self.assertIn('data-programs="Applied Business Management|Applied Health"', combined_body)
        self.assertIn("function filterParityProgram()", combined)

    def test_language_parity_tab_includes_program_filter_and_merges_pair_programs(self):
        bus_en = make_course(None, "BUS105", has_changes=False)
        bus_en["designer"] = "Ashley S."
        bus_en["programs"] = ["Applied Business Management"]
        bus_en["en_pt_parity"] = {
            "en_code": "BUS105",
            "pt_code": "BUS105-PT",
            "matching_mode": "mixed",
            "stats": {"actionable_findings": 1, "high_findings": 1},
            "highlights": [],
            "page_rows": [],
        }
        bus_pt = make_course(None, "BUS105-PT", has_changes=False)
        bus_pt["designer"] = "Ashley S."
        bus_pt["programs"] = ["Applied Business Management", "Applied Health"]
        bus_pt["en_pt_parity"] = bus_en["en_pt_parity"]

        cse_en = make_course(None, "CSE110", has_changes=False)
        cse_en["designer"] = "Jen H."
        cse_en["programs"] = ["Software Development"]
        cse_en["en_pt_parity"] = {
            "en_code": "CSE110",
            "pt_code": "CSE110-PT",
            "matching_mode": "translation_id",
            "stats": {"actionable_findings": 0, "high_findings": 0},
            "highlights": [],
            "page_rows": [],
        }

        report = generate_parity_html_report("2026-12-21", [bus_en, bus_pt, cse_en])
        self.assertIn('id="parityProgramFilter"', report)
        self.assertIn('id="designerFilter"', report)
        self.assertIn('<option value="all">Select Program</option>', report)
        self.assertIn('<option value="all">Select Designer</option>', report)
        # Canonical ordering: Applied Business Management -> Software Development -> Applied Health
        abm_pos = report.index('<option value="Applied Business Management">')
        sd_pos = report.index('<option value="Software Development">')
        ah_pos = report.index('<option value="Applied Health">')
        self.assertTrue(abm_pos < sd_pos < ah_pos)
        self.assertNotIn('<option value="Graphic Design">', report)
        parity_section = report.split('id="parity-tab"')[1]
        self.assertIn('data-programs="Applied Business Management|Applied Health"', parity_section)
        self.assertIn('data-programs="Software Development"', parity_section)
        self.assertIn("function filterParityCards(designerOverride)", report)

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

    def test_parity_ids_intentional_differences_fixed_modal_and_excel_export(self):
        import tempfile
        from html_reporter import (
            build_parity_reports_index,
            write_parity_index_html,
            write_parity_reports_index_js,
            write_reports_index_html,
        )

        course = make_course(None, "COMM150", has_changes=False)
        course["programs"] = ["Applied Business Management"]
        course["en_pt_parity"] = {
            "en_code": "COMM150",
            "pt_code": "COMM150-PT",
            "matching_mode": "translation_id",
            "stats": {"actionable_findings": 3, "high_findings": 2},
            "highlights": [],
            "page_rows": [
                {
                    "id": "COMM150-001",
                    "category": "page",
                    "translation_id": "COMM150-PG-001",
                    "en_title": "Missing Page",
                    "pt_title": "",
                    "status": "missing_pt",
                    "detail": "Missing in PT",
                    "discrepancies": [],
                },
                {
                    "category": "page",
                    "translation_id": "COMM150-PG-002",
                    "en_title": "Syllabus Notes",
                    "pt_title": "Notas do Plano",
                    "en_url": "https://canvas.example.edu/courses/1/pages/notes",
                    "pt_url": "https://canvas.example.edu/courses/2/pages/notes",
                    "status": "drift",
                    "detail": "2 discrepancies",
                    "discrepancies": [
                        {
                            "id": "COMM150-002",
                            "location": "Header 1",
                            "english": "Open discrepancy",
                            "portuguese": "Diferença aberta",
                            "discrepancy_type": "Different Content",
                            "description": "Needs translation update.",
                            "intentional": False,
                        },
                        {
                            "id": "COMM150-003",
                            "location": "Header 2",
                            "english": "US phone number",
                            "portuguese": "Telefone do Brasil",
                            "discrepancy_type": "Different Content",
                            "description": "Localized phone number.",
                            "intentional": True,
                        },
                    ],
                },
            ],
            "items_without_translation_id": [],
        }

        fixed_summary = {
            "has_baseline": True,
            "previous_report_date": "2026-12-21",
            "report_date": "2026-12-28",
            "fixed_count": 2,
            "fixed_items": [
                {
                    "id": "COMM150-003",
                    "course": "COMM150",
                    "page_title": "Syllabus Notes",
                    "change_fixed": "Header 2: Localized phone number.",
                    "resolution": "intentional",
                    "designers": ["Test Designer"],
                    "programs": ["Applied Business Management"],
                },
                {
                    "id": "COMM150-009",
                    "course": "COMM150",
                    "page_title": "Week 1 Overview",
                    "change_fixed": "Missing in Portuguese resolved",
                    "resolution": "resolved",
                    "designers": ["Test Designer"],
                    "programs": ["Applied Business Management"],
                },
            ],
        }

        report = generate_parity_html_report(
            "2026-12-28",
            [course],
            parity_fixed_summary=fixed_summary,
            parity_api_url="https://script.google.com/macros/s/test/exec",
        )
        parity_tab = report.split('id="parity-tab"', 1)[1]

        # Discrepancy IDs stored under the hood (data-disc-id), NOT rendered visibly as badges/columns
        self.assertIn("data-disc-id='COMM150-001'", parity_tab)
        self.assertIn("data-disc-id='COMM150-002'", parity_tab)
        self.assertIn("data-disc-id='COMM150-003'", parity_tab)
        self.assertNotIn("class='parity-disc-id'", parity_tab)
        self.assertNotIn("<th>ID</th>", parity_tab)

        # Intentional Differences section exists and contains COMM150-003 (count=1) with Action dropdown selected,
        # while Different Content contains only COMM150-002 (count=1), so total open gaps = 2 (1 missing + 1 open drift)
        self.assertIn('class="parity-section-group parity-section-actions"', parity_tab)
        self.assertIn('class="parity-section-group parity-section-intentional"', parity_tab)
        int_sec = parity_tab.split('class="parity-section-group parity-section-intentional"', 1)[1].split("</details>", 1)[0]
        self.assertIn('<span class="parity-section-count">1</span>', int_sec)
        self.assertIn("COMM150-003", int_sec)
        self.assertIn("<th>Action</th>", int_sec)
        self.assertIn("<option value='Intentional difference, keep as is' selected>", int_sec)

        diff_sec = parity_tab.split('class="parity-section-group parity-section-diff"', 1)[1].split("parity-section-no-tid", 1)[0]
        self.assertIn('<span class="parity-section-count">1</span>', diff_sec)
        self.assertIn("COMM150-002", diff_sec)
        self.assertNotIn("COMM150-003", diff_sec)
        self.assertIn("<th>Action</th>", diff_sec)
        self.assertNotIn("<th>Intentional</th>", diff_sec)

        # Missing in Portuguese has Action dropdown with Missing-in-PT options (and no legacy checkbox)
        missing_sec = parity_tab.split('class="parity-section-group parity-section-missing"', 1)[1].split("parity-section-extra", 1)[0]
        self.assertNotIn("parity-intentional-cb", missing_sec)
        self.assertIn("parity-action-select", missing_sec)
        self.assertIn("Add to Portuguese", missing_sec)
        self.assertIn("Remove from English", missing_sec)
        self.assertIn("Intentional difference, keep as is", missing_sec)

        # Course header badge shows 2 active gaps (excluding intentional item) and has Export Actions to Excel button
        self.assertIn('data-parity-gaps="2"', parity_tab)
        self.assertIn("exportParityCourseExcel(event, &quot;COMM150&quot;)", parity_tab)
        self.assertIn(">Export Actions to Excel</button>", parity_tab)

        # Course-level Congratulations banner and minimalistic modal
        self.assertIn("Congratulations! This week this course had", parity_tab)
        self.assertIn('data-course-fixed-banner="COMM150"', parity_tab)
        self.assertIn('openParityFixedModal(event, &quot;COMM150&quot;)', parity_tab)
        self.assertIn('id="parity-fixed-modal"', parity_tab)
        self.assertIn("<th>Page</th>", parity_tab)
        self.assertIn("<th>Change Fixed</th>", parity_tab)

        # reports/index.html & reports/parity.html redirect helpers + parity sidebar index
        with tempfile.TemporaryDirectory() as tmp:
            idx_html_path = write_reports_index_html(
                tmp,
                [{"filename": "report_2026-12-28.html", "full_date": "Dec 28, 2026"}],
            )
            with open(idx_html_path, "r", encoding="utf-8") as fh:
                idx_content = fh.read()
            self.assertIn('url=report_2026-12-28.html', idx_content)
            self.assertIn('window.location.replace("report_2026-12-28.html")', idx_content)

            os.makedirs(os.path.join(tmp, "reports"), exist_ok=True)
            with open(os.path.join(tmp, "reports", "report_2026-12-21.html"), "w", encoding="utf-8") as fh:
                fh.write('<div id="parity-tab"><div class="accordion parity-course-card"></div></div>')
            with open(os.path.join(tmp, "reports", "report_2026-12-14.html"), "w", encoding="utf-8") as fh:
                fh.write('<div id="parity-tab"><div id="parity-empty-state"></div></div>')
            p_entries = build_parity_reports_index(tmp, current_date="2026-12-28")
            self.assertEqual(
                [(e["filename"], e["has_sidebar"]) for e in p_entries],
                [
                    ("parity_report_2026-12-28.html", True),
                    ("report_2026-12-21.html", False),
                ],
            )
            p_js = write_parity_reports_index_js(tmp, p_entries)
            self.assertTrue(os.path.isfile(p_js))
            p_html = write_parity_index_html(tmp, p_entries)
            with open(p_html, "r", encoding="utf-8") as fh:
                p_content = fh.read()
            self.assertIn('url=parity_report_2026-12-28.html', p_content)
            self.assertIn('window.location.replace("parity_report_2026-12-28.html")', p_content)

    def test_parity_report_prioritizes_missing_and_extra_over_without_translation_id(self):
        parity = {
            "en_code": "COMM150",
            "pt_code": "COMM150-PT",
            "matching_mode": "mixed",
            "ai_qa_enabled": True,
            "stats": {"actionable_findings": 3, "high_findings": 1, "medium_findings": 2},
            "highlights": [
                {
                    "severity": "medium",
                    "category": "assignments",
                    "translation_id": "",
                    "en_title": "",
                    "pt_title": "S07x Avaliação Extra",
                    "message": "PT assignment has no EN counterpart.",
                },
            ],
            "page_rows": [
                {
                    "category": "discussion",
                    "translation_id": "COMM150-AN-001",
                    "en_title": "Use Your Program Plan to Register For Your Next Class",
                    "pt_title": "",
                    "status": "missing_pt",
                    "detail": "Missing in PT",
                    "discrepancies": [],
                },
                {
                    "category": "page",
                    "translation_id": "",
                    "en_title": "",
                    "pt_title": "Leitor imersivo",
                    "status": "extra_pt",
                    "detail": "No EN counterpart",
                    "discrepancies": [],
                },
            ],
            "items_without_translation_id": [
                {"category": "discussion", "language": "EN", "title": "Use Your Program Plan to Register For Your Next Class", "url": ""},
                {"category": "page", "language": "PT", "title": "Leitor imersivo", "url": ""},
                {"category": "assignment", "language": "PT", "title": "S07x Avaliação Extra", "url": ""},
                {"category": "rubric", "language": "PT", "title": "Rubrica Sem ID", "url": ""},
            ],
        }
        report = generate_standalone_parity_html_report("2026-12-28", parity)

        def section_count(section_cls):
            part = report.split(f'class="parity-section-group {section_cls}"', 1)[1]
            summary = part.split("</summary>", 1)[0]
            return summary.split('<span class="parity-section-count">', 1)[1].split("</span>", 1)[0]

        # 1 missing + 2 extra (page + highlight assignment) + 1 remaining no_tid rubric = 4 gaps
        self.assertEqual(section_count("parity-section-missing"), "1")
        self.assertEqual(section_count("parity-section-extra"), "2")
        self.assertEqual(section_count("parity-section-no-tid"), "1")
        self.assertIn('data-parity-gaps="4"', report)

        no_tid_section = report.split('class="parity-section-group parity-section-no-tid"', 1)[1].split("</details>", 1)[0]
        self.assertIn("Rubrica Sem ID", no_tid_section)
        self.assertNotIn("Leitor imersivo", no_tid_section)
        self.assertNotIn("S07x Avaliação Extra", no_tid_section)
        self.assertNotIn("Use Your Program Plan to Register For Your Next Class", no_tid_section)
        # Without Translation ID must NOT have Action dropdown options
        self.assertNotIn("parity-action-select", no_tid_section)

    def test_parity_action_dropdown_options_routing_and_excel_actions_tab(self):
        course = make_course(None, "COMM150", has_changes=False)
        course["en_pt_parity"] = {
            "en_code": "COMM150",
            "pt_code": "COMM150-PT",
            "matching_mode": "mixed",
            "stats": {"actionable_findings": 7, "high_findings": 3},
            "highlights": [],
            "page_rows": [
                {
                    "id": "COMM150-001",
                    "category": "page",
                    "en_title": "Open Missing EN Page",
                    "pt_title": "",
                    "status": "missing_pt",
                    "detail": "Missing in PT",
                    "discrepancies": [],
                },
                {
                    "id": "COMM150-002",
                    "category": "page",
                    "en_title": "Actioned Missing EN Page",
                    "pt_title": "",
                    "status": "missing_pt",
                    "detail": "Missing in PT",
                    "action": "Add to Portuguese",
                    "discrepancies": [],
                },
                {
                    "id": "COMM150-003",
                    "category": "quiz",
                    "en_title": "Intentional Missing EN Quiz",
                    "pt_title": "",
                    "status": "missing_pt",
                    "detail": "Missing in PT",
                    "action": "Intentional difference, keep as is",
                    "discrepancies": [],
                },
                {
                    "id": "COMM150-004",
                    "category": "page",
                    "en_title": "",
                    "pt_title": "Open Extra PT Page",
                    "status": "extra_pt",
                    "detail": "Extra in PT",
                    "discrepancies": [],
                },
                {
                    "id": "COMM150-005",
                    "category": "page",
                    "en_title": "",
                    "pt_title": "Actioned Extra PT Page",
                    "status": "extra_pt",
                    "detail": "Extra in PT",
                    "action": "Remove from Portuguese",
                    "discrepancies": [],
                },
                {
                    "id": "COMM150-006",
                    "category": "page",
                    "en_title": "",
                    "pt_title": "Intentional Extra PT Page",
                    "status": "extra_pt",
                    "detail": "Extra in PT",
                    "action": "Intentional difference, keep as is",
                    "discrepancies": [],
                },
                {
                    "category": "page",
                    "translation_id": "COMM150-PG-010",
                    "en_title": "Overview",
                    "pt_title": "Visão Geral",
                    "status": "drift",
                    "detail": "2 discrepancies",
                    "discrepancies": [
                        {
                            "id": "COMM150-007",
                            "location": "Body",
                            "english": "Open text",
                            "portuguese": "Texto aberto",
                            "discrepancy_type": "Different Content",
                            "description": "Differs.",
                            "action": "",
                        },
                        {
                            "id": "COMM150-008",
                            "location": "Footer",
                            "english": "Update me",
                            "portuguese": "Atualize",
                            "discrepancy_type": "Different Content",
                            "description": "Fix EN.",
                            "action": "Fix English to match Portuguese",
                        },
                    ],
                },
            ],
            "items_without_translation_id": [
                {"id": "COMM150-009", "category": "rubric", "language": "PT", "title": "Rubrica Sem ID", "url": ""},
            ],
        }

        report = generate_parity_html_report("2026-12-28", [course])
        parity_tab = report.split('id="parity-tab"', 1)[1]

        def section_html(cls_name, next_cls):
            return parity_tab.split(f'class="parity-section-group {cls_name}"', 1)[1].split(next_cls, 1)[0]

        missing_sec = section_html("parity-section-missing", "parity-section-extra")
        extra_sec = section_html("parity-section-extra", "parity-section-diff")
        diff_sec = section_html("parity-section-diff", "parity-section-no-tid")
        no_tid_sec = section_html("parity-section-no-tid", "parity-section-actions")
        actions_sec = section_html("parity-section-actions", "parity-section-intentional")
        int_sec = section_html("parity-section-intentional", "</details>")

        # Open counts: 1 missing, 1 extra, 1 diff, 1 no_tid; routed: 3 Actions, 2 Intentional
        self.assertIn('<span class="parity-section-count">1</span>', missing_sec)
        self.assertIn("Open Missing EN Page", missing_sec)
        self.assertIn("Add to Portuguese", missing_sec)
        self.assertIn("Remove from English", missing_sec)
        self.assertIn("Intentional difference, keep as is", missing_sec)
        self.assertIn("<option value='Other'>Other</option>", missing_sec)

        self.assertIn('<span class="parity-section-count">1</span>', extra_sec)
        self.assertIn("Open Extra PT Page", extra_sec)
        self.assertIn("Add to English", extra_sec)
        self.assertIn("Remove from Portuguese", extra_sec)
        self.assertIn("Intentional difference, keep as is", extra_sec)
        self.assertIn("<option value='Other'>Other</option>", extra_sec)

        self.assertIn('<span class="parity-section-count">1</span>', diff_sec)
        self.assertIn("COMM150-007", diff_sec)
        self.assertIn("Intentional difference, keep as is", diff_sec)
        self.assertIn("Fix Portuguese to match English", diff_sec)
        self.assertIn("Fix English to match Portuguese", diff_sec)
        self.assertIn("<option value='Other'>Other</option>", diff_sec)

        # Without Translation ID has no Action dropdown
        self.assertIn('<span class="parity-section-count">1</span>', no_tid_sec)
        self.assertNotIn("parity-action-select", no_tid_sec)

        # Actions section receives all 3 non-intentional selections
        self.assertIn('<span class="parity-section-count">3</span>', actions_sec)
        self.assertIn("Actioned Missing EN Page", actions_sec)
        self.assertIn("Actioned Extra PT Page", actions_sec)
        self.assertIn("COMM150-008", actions_sec)
        self.assertIn("<option value='Add to Portuguese' selected>", actions_sec)
        self.assertIn("<option value='Remove from Portuguese' selected>", actions_sec)
        self.assertIn("<option value='Fix English to match Portuguese' selected>", actions_sec)

        # Intentional Differences receives intentional items from Missing in PT & Extra in PT too
        self.assertIn('<span class="parity-section-count">2</span>', int_sec)
        self.assertIn("Intentional Missing EN Quiz", int_sec)
        self.assertIn("Intentional Extra PT Page", int_sec)

        # Total gaps = 1 missing + 1 extra + 1 diff + 1 no_tid + 3 actions = 7 (2 intentional excluded)
        self.assertIn('data-parity-gaps="7"', parity_tab)

        # Excel exporter exports only the green Actions tab with the exact 7 columns and linked titles
        excel_fn = report.split("function exportParityCourseExcel", 1)[1].split("window.setParityAction", 1)[0]
        self.assertIn("name: 'Actions',\n                tabColor: 'FF16A34A'", excel_fn)
        self.assertIn("'Action', 'Description', 'Discrepancy Type'", excel_fn)
        self.assertIn("'English Title', 'Portuguese Title'", excel_fn)
        self.assertIn("'English (Canon)', 'Portuguese (Translated)'", excel_fn)
        self.assertIn("{ text: d.en_title || '', url: d.en_url || '' }", excel_fn)
        self.assertIn("{ text: d.pt_title || '', url: d.pt_url || '' }", excel_fn)
        self.assertNotIn("'Source Section'", excel_fn)
        self.assertNotIn("'EN URL'", excel_fn)
        self.assertNotIn("'PT URL'", excel_fn)
        self.assertNotIn("name: 'Missing in Portuguese'", excel_fn)
        self.assertNotIn("name: 'Extra in Portuguese'", excel_fn)
        self.assertNotIn("name: 'Different Content'", excel_fn)
        self.assertNotIn("name: 'Intentional Differences'", excel_fn)
        self.assertNotIn("name: 'Without Translation ID'", excel_fn)
        self.assertNotIn("name: 'Aligned'", excel_fn)
        self.assertIn("window.setParityAction = setParityAction;", report)
        self.assertIn("window.onParityActionChange = onParityActionChange;", report)
        self.assertIn("window.saveParityOtherAction = saveParityOtherAction;", report)
        self.assertIn("Save Decision", report)

        # Saved "Other: <instructions>" routes to Actions with Other selected and Instructions displayed
        course["en_pt_parity"]["page_rows"][0]["action"] = "Other: Update link to 2027 handbook"
        report_other = generate_parity_html_report("2026-12-28", [course])
        other_actions_sec = report_other.split('class="parity-section-group parity-section-actions"', 1)[1].split("parity-section-intentional", 1)[0]
        self.assertIn("<option value='Other' selected>Other</option>", other_actions_sec)
        self.assertIn("Update link to 2027 handbook", other_actions_sec)
        self.assertIn("parity-other-saved", other_actions_sec)


if __name__ == "__main__":
    unittest.main()
