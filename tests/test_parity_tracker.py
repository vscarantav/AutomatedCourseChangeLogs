import os
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from parity_comparer import compare_snapshots
from parity_tracker import (
    apply_parity_tracking,
    assign_parity_ids,
    default_parity_state,
    load_parity_state,
)


def _sample_course(course_code="COMM150", discrepancies=None, missing_pt=True):
    page_rows = []
    if missing_pt:
        page_rows.append({
            "category": "page",
            "translation_id": f"{course_code}-PG-002",
            "en_title": "Missing Page",
            "pt_title": "",
            "en_url": "https://canvas.example.edu/courses/1/pages/missing",
            "pt_url": "",
            "status": "missing_pt",
            "detail": "Missing in PT",
            "discrepancies": [],
        })
    if discrepancies is not None:
        page_rows.append({
            "category": "page",
            "translation_id": f"{course_code}-PG-001",
            "en_title": "Teaching Notes",
            "pt_title": "Notas de Ensino",
            "en_url": "https://canvas.example.edu/courses/1/pages/notes",
            "pt_url": "https://canvas.example.edu/courses/2/pages/notes",
            "status": "drift" if discrepancies else "aligned",
            "detail": f"{len(discrepancies)} discrepancies" if discrepancies else "Aligned",
            "discrepancies": discrepancies,
        })
    return {
        "course_name": course_code,
        "designer": "Ashley S.",
        "programs": ["Applied Business Management"],
        "en_pt_parity": {
            "en_code": course_code,
            "pt_code": f"{course_code}-PT",
            "matching_mode": "translation_id",
            "stats": {"actionable_findings": len(discrepancies or []) + (1 if missing_pt else 0)},
            "highlights": [],
            "page_rows": page_rows,
            "items_without_translation_id": [
                {
                    "category": "page",
                    "language": "PT",
                    "title": "Sem ID",
                    "url": "https://canvas.example.edu/courses/2/pages/sem-id",
                    "file_id": "sem-id",
                }
            ],
        },
    }


class ParityTrackerTests(unittest.TestCase):
    def test_stable_ids_persist_across_weeks_and_fuzzy_rephrasing(self):
        state = default_parity_state()
        c1 = _sample_course(
            discrepancies=[
                {
                    "location": "Header 2",
                    "english": "2026 Block 6 schedule",
                    "portuguese": "[N/A]",
                    "discrepancy_type": "Missing",
                    "description": "The 2026 Block 6 schedule section is absent in PT.",
                }
            ]
        )
        assign_parity_ids(c1["en_pt_parity"], state, report_date="2026-12-21")
        id_missing = c1["en_pt_parity"]["page_rows"][0]["id"]
        id_disc = c1["en_pt_parity"]["page_rows"][1]["discrepancies"][0]["id"]
        id_notid = c1["en_pt_parity"]["items_without_translation_id"][0]["id"]

        self.assertTrue(id_missing.startswith("COMM150-"))
        self.assertTrue(id_disc.startswith("COMM150-"))
        self.assertTrue(id_notid.startswith("COMM150-"))
        self.assertEqual(len({id_missing, id_disc, id_notid}), 3)

        # Week 2: Gemini rephrases description slightly — ID must stay identical
        c2 = _sample_course(
            discrepancies=[
                {
                    "location": "Header 2",
                    "english": "2026 Block 6 schedule",
                    "portuguese": "[N/A]",
                    "discrepancy_type": "Missing",
                    "description": "The 2026 Block 6 schedule section is missing in Portuguese.",
                }
            ]
        )
        assign_parity_ids(c2["en_pt_parity"], state, report_date="2026-12-28")
        self.assertEqual(c2["en_pt_parity"]["page_rows"][0]["id"], id_missing)
        self.assertEqual(c2["en_pt_parity"]["page_rows"][1]["discrepancies"][0]["id"], id_disc)
        self.assertEqual(c2["en_pt_parity"]["items_without_translation_id"][0]["id"], id_notid)

    def test_weekly_fixed_counts_resolved_and_intentional_once_and_ignores_skipped_courses(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Week 1 baseline: COMM150 has 3 open issues (1 missing_pt, 1 drift, 1 no_tid)
            #                  BUS105 has 2 open issues (will be skipped in Week 2)
            w1_comm = _sample_course(
                "COMM150",
                discrepancies=[
                    {
                        "location": "Paragraph 1",
                        "english": "Submit by Friday",
                        "portuguese": "Enviar até quarta",
                        "discrepancy_type": "Different Content",
                        "description": "Due day differs.",
                    },
                    {
                        "location": "Paragraph 2",
                        "english": "Use US dollars",
                        "portuguese": "Use reais",
                        "discrepancy_type": "Different Content",
                        "description": "Currency localized.",
                    },
                ],
                missing_pt=True,
            )
            w1_bus = _sample_course("BUS105", discrepancies=[], missing_pt=True)
            res_w1 = apply_parity_tracking(tmp, [w1_comm, w1_bus], "2026-12-14")
            self.assertFalse(res_w1["fixed_summary"]["has_baseline"])
            self.assertEqual(res_w1["fixed_summary"]["fixed_count"], 0)

            due_id = w1_comm["en_pt_parity"]["page_rows"][1]["discrepancies"][0]["id"]
            currency_id = w1_comm["en_pt_parity"]["page_rows"][1]["discrepancies"][1]["id"]
            missing_id = w1_comm["en_pt_parity"]["page_rows"][0]["id"]

            # Designer marks currency_id as Intentional before Week 2
            state = load_parity_state(tmp)
            state["intentional"][currency_id] = {"id": currency_id, "intentional": True}

            # Week 2:
            # - COMM150 fixed Missing Page in Canvas (missing_pt=False)
            # - COMM150 fixed due_id in Canvas (removed from discrepancies)
            # - COMM150 currency_id is still detected in Canvas, but marked Intentional!
            # - BUS105 is NOT audited this week (replacement week) -> must NOT count as fixed!
            w2_comm = _sample_course(
                "COMM150",
                discrepancies=[
                    {
                        "location": "Paragraph 2",
                        "english": "Use US dollars",
                        "portuguese": "Use reais",
                        "discrepancy_type": "Different Content",
                        "description": "Currency localized.",
                    },
                ],
                missing_pt=False,
            )
            res_w2 = apply_parity_tracking(tmp, [w2_comm], "2026-12-21", state=state)
            fs2 = res_w2["fixed_summary"]
            self.assertTrue(fs2["has_baseline"])
            self.assertEqual(fs2["previous_report_date"], "2026-12-14")
            # Fixed = missing_id (Canvas) + due_id (Canvas) + currency_id (Intentional) = 3
            self.assertEqual(fs2["fixed_count"], 3)
            by_id = {it["id"]: it for it in fs2["fixed_items"]}
            self.assertEqual(set(by_id.keys()), {missing_id, due_id, currency_id})
            self.assertEqual(by_id[missing_id]["resolution"], "resolved")
            self.assertEqual(by_id[due_id]["resolution"], "resolved")
            self.assertEqual(by_id[currency_id]["resolution"], "intentional")
            # And SSR marked currency_id intentional=True on the discrepancy
            self.assertTrue(w2_comm["en_pt_parity"]["page_rows"][0]["discrepancies"][0]["intentional"])

            # Week 3: Nothing changed (currency_id is still intentional) -> must NOT be double-counted!
            w3_comm = _sample_course(
                "COMM150",
                discrepancies=[
                    {
                        "location": "Paragraph 2",
                        "english": "Use US dollars",
                        "portuguese": "Use reais",
                        "discrepancy_type": "Different Content",
                        "description": "Currency localized.",
                    },
                ],
                missing_pt=False,
            )
            res_w3 = apply_parity_tracking(tmp, [w3_comm], "2026-12-28")
            self.assertEqual(res_w3["fixed_summary"]["fixed_count"], 0)

    def test_content_hash_ai_cache_avoids_duplicate_gemini_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            en = os.path.join(tmp, "en")
            pt = os.path.join(tmp, "pt")
            os.makedirs(os.path.join(en, "wiki_content"))
            os.makedirs(os.path.join(pt, "wiki_content"))
            with open(os.path.join(en, "wiki_content", "intro.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Intro</title><body><div id='TranslationID: C101-PG-001'>Hello world</div></body></html>")
            with open(os.path.join(pt, "wiki_content", "intro.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Intro</title><body><div id='TranslationID: C101-PG-001'>Olá</div></body></html>")

            calls = []

            def fake_auditor(**kwargs):
                calls.append(kwargs["en_title"])
                return {
                    "ai_checked": True,
                    "summary": "1 discrepancy",
                    "discrepancies": [{
                        "location": "Body",
                        "english": "Hello world",
                        "portuguese": "Olá",
                        "discrepancy_type": "Missing",
                        "description": "Missing word 'world'.",
                    }],
                }

            state = default_parity_state()
            r1 = compare_snapshots("C101", en, "C101-PT", pt, use_ai=True, ai_auditor=fake_auditor, parity_state=state, report_date="2026-12-21")
            r2 = compare_snapshots("C101", en, "C101-PT", pt, use_ai=True, ai_auditor=fake_auditor, parity_state=state, report_date="2026-12-28")

            # Called only once because content hash matched on second run
            self.assertEqual(len(calls), 1)
            self.assertEqual(r1.page_rows[0]["discrepancies"], r2.page_rows[0]["discrepancies"])

            # Modify PT content -> cache invalidates and Gemini runs again
            with open(os.path.join(pt, "wiki_content", "intro.html"), "w", encoding="utf-8") as f:
                f.write("<html><title>Intro</title><body><div id='TranslationID: C101-PG-001'>Olá mundo</div></body></html>")
            compare_snapshots("C101", en, "C101-PT", pt, use_ai=True, ai_auditor=fake_auditor, parity_state=state, report_date="2027-01-04")
            self.assertEqual(len(calls), 2)

    def test_assign_parity_ids_excludes_missing_and_extra_items_from_no_tid(self):
        state = default_parity_state()
        parity = {
            "en_code": "COMM150",
            "pt_code": "COMM150-PT",
            "matching_mode": "mixed",
            "highlights": [],
            "page_rows": [
                {
                    "category": "page",
                    "translation_id": "",
                    "en_title": "EN Only Page",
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
                {"category": "page", "language": "EN", "title": "EN Only Page", "file_id": "en-only"},
                {"category": "page", "language": "PT", "title": "Leitor imersivo", "file_id": "immersive-reader"},
                {"category": "rubric", "language": "PT", "title": "Rubrica Sem ID", "file_id": "r1"},
            ],
        }
        assign_parity_ids(parity, state, report_date="2026-12-28")
        self.assertEqual(
            [it["title"] for it in parity["items_without_translation_id"]],
            ["Rubrica Sem ID"],
        )
        # Only 3 Discrepancy IDs allocated (1 missing_pt + 1 extra_pt + 1 rubric no_tid)
        self.assertEqual(len(state["entries"]), 3)

    def test_apply_parity_tracking_preserves_actions_and_counts_only_intentional_as_fixed(self):
        with tempfile.TemporaryDirectory() as tmp:
            w1 = _sample_course(
                "COMM150",
                discrepancies=[
                    {
                        "location": "Body",
                        "english": "Text A",
                        "portuguese": "Texto B",
                        "discrepancy_type": "Different Content",
                        "description": "Needs PT fix.",
                    }
                ],
                missing_pt=True,
            )
            apply_parity_tracking(tmp, [w1], "2026-12-14")
            missing_id = w1["en_pt_parity"]["page_rows"][0]["id"]
            drift_id = w1["en_pt_parity"]["page_rows"][1]["discrepancies"][0]["id"]

            # Mark missing_id as Intentional (moves to Intentional Differences -> fixed),
            # and drift_id as "Fix Portuguese to match English" (moves to Actions -> still open!)
            state = load_parity_state(tmp)
            state["actions"][missing_id] = {
                "id": missing_id,
                "action": "Intentional difference, keep as is",
                "intentional": True,
            }
            state["actions"][drift_id] = {
                "id": drift_id,
                "action": "Fix Portuguese to match English",
                "intentional": False,
            }

            w2 = _sample_course(
                "COMM150",
                discrepancies=[
                    {
                        "location": "Body",
                        "english": "Text A",
                        "portuguese": "Texto B",
                        "discrepancy_type": "Different Content",
                        "description": "Needs PT fix.",
                    }
                ],
                missing_pt=True,
            )
            res = apply_parity_tracking(tmp, [w2], "2026-12-21", state=state)
            self.assertEqual(w2["en_pt_parity"]["page_rows"][0]["action"], "Intentional difference, keep as is")
            self.assertTrue(w2["en_pt_parity"]["page_rows"][0]["intentional"])
            self.assertEqual(w2["en_pt_parity"]["page_rows"][1]["discrepancies"][0]["action"], "Fix Portuguese to match English")
            self.assertFalse(w2["en_pt_parity"]["page_rows"][1]["discrepancies"][0]["intentional"])
            # Only missing_id counted as fixed (intentional); drift_id with non-intentional Action stays open
            self.assertEqual(res["fixed_summary"]["fixed_count"], 1)
            self.assertEqual(res["fixed_summary"]["fixed_items"][0]["id"], missing_id)


if __name__ == "__main__":
    unittest.main()
