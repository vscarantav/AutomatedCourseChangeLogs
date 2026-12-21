import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import ai_summarizer
from differ import generate_diff_data


def _write(base_dir: str, rel_path: str, content: str | bytes) -> str:
    full_path = os.path.join(base_dir, rel_path)
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    if isinstance(content, bytes):
        with open(full_path, "wb") as handle:
            handle.write(content)
    else:
        with open(full_path, "w", encoding="utf-8") as handle:
            handle.write(content)
    return full_path


class TranslationIdIgnoreTests(unittest.TestCase):
    def _run_diff(self, old_dir: str, new_dir: str, course_code: str = "ACCTG180") -> dict:
        with patch.object(ai_summarizer, "summarize_change", return_value="Substantive change."), \
             patch.object(ai_summarizer, "summarize_category_changes", return_value="Category summary."), \
             patch.object(
                 ai_summarizer,
                 "summarize_course_changes",
                 return_value={"summary": "Course summary.", "impact": "Low"},
             ):
            return generate_diff_data(old_dir, new_dir, course_code, update_streak=False)

    def test_ignores_html_paragraph_and_wrapper_div_translation_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = os.path.join(tmp, "old")
            new_dir = os.path.join(tmp, "new")

            # Assignment HTML with appended <p>TranslationID: ...</p>
            _write(
                old_dir,
                "g11111111111111111111111111111111/w04-case-study.html",
                "<html><head><title>W04 Case Study</title></head><body><div class='byui'><p>Complete the case study.</p></div></body></html>",
            )
            _write(
                new_dir,
                "g11111111111111111111111111111111/w04-case-study.html",
                "<html><head><title>W04 Case Study</title></head><body><div class='byui'><p>Complete the case study.</p></div><p>TranslationID: ACCTG180-AS-004</p></body></html>",
            )

            # Wiki page wrapped in <div id="TranslationID:...">
            _write(
                old_dir,
                "wiki_content/centrally-managed-graders.html",
                "<html><head><title>Centrally-Managed Graders</title></head><body><h2>Graders</h2><p>Contact graders here.</p></body></html>",
            )
            _write(
                new_dir,
                "wiki_content/centrally-managed-graders.html",
                "<html><head><title>Centrally-Managed Graders</title></head><body><div id=\"TranslationID:ACCTG180-PG-004\"><h2>Graders</h2><p>Contact graders here.</p></div></body></html>",
            )

            # Syllabus with id="TranslationID:..." added to existing div
            _write(
                old_dir,
                "course_settings/syllabus.html",
                "<html><head><title>Syllabus</title></head><body><div class=\"byui oct\"><p>Welcome!</p></div></body></html>",
            )
            _write(
                new_dir,
                "course_settings/syllabus.html",
                "<html><head><title>Syllabus</title></head><body><div id=\"TranslationID:ACCTG180-SY-001\" class=\"byui oct\"><p>Welcome!</p></div></body></html>",
            )

            result = self._run_diff(old_dir, new_dir)
            self.assertFalse(result["has_changes"], result["categories"])

    def test_ignores_xml_quiz_rubric_qbank_and_announcement_translation_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = os.path.join(tmp, "old")
            new_dir = os.path.join(tmp, "new")

            # Quiz 1: id="TranslationID:..." added to existing escaped <div> + Canvas API attrs
            _write(
                old_dir,
                "g0087a37d191e52d207cc78ed32a4461c/assessment_meta.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<quiz identifier="g0087a37d191e52d207cc78ed32a4461c">
  <title>W02 Quiz</title>
  <description>&lt;div class="byui acctg180"&gt;
&lt;p&gt;Read &lt;a href="$CANVAS_OBJECT_REFERENCE$/quizzes/g1" data-published="true"&gt;instructions&lt;/a&gt;.&lt;/p&gt;
&lt;/div&gt;</description>
</quiz>""",
            )
            _write(
                new_dir,
                "g0087a37d191e52d207cc78ed32a4461c/assessment_meta.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<quiz identifier="g0087a37d191e52d207cc78ed32a4461c">
  <title>W02 Quiz</title>
  <description>&lt;div id="TranslationID:ACCTG180-QZ-005" class="byui acctg180"&gt;
&lt;p&gt;Read &lt;a href="$CANVAS_OBJECT_REFERENCE$/quizzes/g1" data-published="true" data-api-endpoint="https://byupw.instructure.com/api/v1/courses/21537/quizzes/247058" data-api-returntype="Quiz"&gt;instructions&lt;/a&gt;.&lt;/p&gt;
&lt;/div&gt;</description>
</quiz>""",
            )

            # Quiz 2: bare multi-line wrapper &lt;div id="TranslationID:..."&gt;...&lt;/div&gt;
            _write(
                old_dir,
                "g84863859b278f15c0e74eabdc79621b3/assessment_meta.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<quiz identifier="g84863859b278f15c0e74eabdc79621b3">
  <title>W01 Overview Quiz</title>
  <description>&lt;h2&gt;Overview&lt;/h2&gt;
&lt;ol&gt;
&lt;li&gt;First item&lt;/li&gt;
&lt;/ol&gt;</description>
</quiz>""",
            )
            _write(
                new_dir,
                "g84863859b278f15c0e74eabdc79621b3/assessment_meta.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<quiz identifier="g84863859b278f15c0e74eabdc79621b3">
  <title>W01 Overview Quiz</title>
  <description>&lt;div id="TranslationID:ACCTG180-QZ-004"&gt;&lt;h2&gt;Overview&lt;/h2&gt;
&lt;ol&gt;
&lt;li&gt;First item&lt;/li&gt;
&lt;/ol&gt;&lt;/div&gt;</description>
</quiz>""",
            )

            # Rubrics title suffix
            _write(
                old_dir,
                "course_settings/rubrics.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<rubrics><rubric identifier="r1"><title>W03 Case Study</title><points_possible>50.0</points_possible></rubric></rubrics>""",
            )
            _write(
                new_dir,
                "course_settings/rubrics.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<rubrics><rubric identifier="r1"><title>W03 Case Study — TranslationID: ACCTG180-RU-004</title><points_possible>50.0</points_possible></rubric></rubrics>""",
            )

            # Question bank title suffix
            _write(
                old_dir,
                "non_cc_assessments/g04cbcee6ff2f847ac79c119a20726424.xml.qti",
                """<questestinterop><objectbank ident="g04"><qtimetadata><qtimetadatafield><fieldlabel>bank_title</fieldlabel><fieldentry>QB: ACCTG 180 W01.4</fieldentry></qtimetadatafield></qtimetadata></objectbank></questestinterop>""",
            )
            _write(
                new_dir,
                "non_cc_assessments/g04cbcee6ff2f847ac79c119a20726424.xml.qti",
                """<questestinterop><objectbank ident="g04"><qtimetadata><qtimetadatafield><fieldlabel>bank_title</fieldlabel><fieldentry>QB: ACCTG 180 W01.4 TranslationID: ACCTG180-QB-004</fieldentry></qtimetadatafield></qtimetadata></objectbank></questestinterop>""",
            )

            # Announcement XML with escaped <p>TranslationID: ...</p> + image file tag + data-api attrs
            _write(
                old_dir,
                "g8ecad3791fbf81e0ace03df05e895c69.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<topic><title>Welcome</title><text texttype="text/html">&lt;p&gt;&lt;img src="$IMS-CC-FILEBASE$/Uploaded%20Media/attention1.jpg" alt="attention1.jpg" loading="lazy"&gt;&lt;/p&gt;</text></topic>""",
            )
            _write(
                new_dir,
                "g8ecad3791fbf81e0ace03df05e895c69.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<topic><title>Welcome</title><text texttype="text/html">&lt;p&gt;&lt;img src="$IMS-CC-FILEBASE$/Uploaded%20Media/attention1%20[ACCTG180-FI-002].jpg" alt="attention1.jpg" data-api-endpoint="https://byupw.instructure.com/api/v1/courses/21537/files/2956353" data-api-returntype="File" loading="lazy"&gt;&lt;/p&gt;&lt;p&gt;TranslationID: ACCTG180-AN-001&lt;/p&gt;</text></topic>""",
            )

            result = self._run_diff(old_dir, new_dir)
            self.assertFalse(result["has_changes"], result["categories"])

    def test_ignores_file_translation_id_renames_manifest_and_files_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = os.path.join(tmp, "old")
            new_dir = os.path.join(tmp, "new")

            # Identical file renamed with [ACCTG180-FI-001]
            _write(old_dir, "web_resources/Study Guides/Guide.pdf", b"%PDF-1.4 same bytes")
            _write(new_dir, "web_resources/Study Guides/Guide [ACCTG180-FI-001].pdf", b"%PDF-1.4 same bytes")

            # Hidden file also renamed with [ACCTG180-FI-002]
            _write(old_dir, "web_resources/Uploaded Media/logo.png", b"PNG-BYTES")
            _write(new_dir, "web_resources/Uploaded Media/logo [ACCTG180-FI-002].png", b"PNG-BYTES")

            # imsmanifest.xml reflecting the renamed hrefs
            _write(
                old_dir,
                "imsmanifest.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<manifest xmlns="http://www.imsglobal.org/xsd/imsccv1p1/imscp_v1p1">
  <resources>
    <resource type="webcontent" identifier="gfile1" href="web_resources/Study Guides/Guide.pdf">
      <file href="web_resources/Study Guides/Guide.pdf"/>
    </resource>
    <resource type="webcontent" identifier="gfile2" href="web_resources/Uploaded Media/logo.png">
      <file href="web_resources/Uploaded Media/logo.png"/>
    </resource>
  </resources>
</manifest>""",
            )
            _write(
                new_dir,
                "imsmanifest.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<manifest xmlns="http://www.imsglobal.org/xsd/imsccv1p1/imscp_v1p1">
  <resources>
    <resource type="webcontent" identifier="gfile1" href="web_resources/Study Guides/Guide [ACCTG180-FI-001].pdf">
      <file href="web_resources/Study Guides/Guide [ACCTG180-FI-001].pdf"/>
    </resource>
    <resource type="webcontent" identifier="gfile2" href="web_resources/Uploaded Media/logo [ACCTG180-FI-002].png">
      <file href="web_resources/Uploaded Media/logo [ACCTG180-FI-002].png"/>
    </resource>
  </resources>
</manifest>""",
            )

            # files_meta.xml: gfile1 wasn't listed before; gfile2 gained <display_name>
            _write(
                old_dir,
                "course_settings/files_meta.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<fileMeta>
  <files>
    <file identifier="gfile2">
      <hidden>true</hidden>
      <category>uncategorized</category>
    </file>
  </files>
</fileMeta>""",
            )
            _write(
                new_dir,
                "course_settings/files_meta.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<fileMeta>
  <files>
    <file identifier="gfile1">
      <display_name>Guide [ACCTG180-FI-001].pdf</display_name>
      <category>uncategorized</category>
    </file>
    <file identifier="gfile2">
      <hidden>true</hidden>
      <display_name>logo [ACCTG180-FI-002].png</display_name>
      <category>uncategorized</category>
    </file>
  </files>
</fileMeta>""",
            )

            # QTI image URL updated with %20[ACCTG180-FI-002]
            _write(
                old_dir,
                "g7d572763ac12ca0cdf0b08822554b147/assessment_qti.xml",
                """<questestinterop><assessment title="W01 Quiz"><mattext>&lt;img src="$IMS-CC-FILEBASE$/Uploaded%20Media/logo.png" alt="logo"&gt;</mattext></assessment></questestinterop>""",
            )
            _write(
                new_dir,
                "g7d572763ac12ca0cdf0b08822554b147/assessment_qti.xml",
                """<questestinterop><assessment title="W01 Quiz"><mattext>&lt;img src="$IMS-CC-FILEBASE$/Uploaded%20Media/logo%20[ACCTG180-FI-002].png" alt="logo"&gt;</mattext></assessment></questestinterop>""",
            )

            result = self._run_diff(old_dir, new_dir)
            self.assertFalse(result["has_changes"], result["categories"])

    def test_preserves_real_content_changes_alongside_translation_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = os.path.join(tmp, "old")
            new_dir = os.path.join(tmp, "new")

            # 1) Page has BOTH a real wording update AND a new TranslationID
            _write(
                old_dir,
                "wiki_content/overview.html",
                "<html><head><title>Course Overview</title></head><body><p>Submit assignments on Friday.</p></body></html>",
            )
            _write(
                new_dir,
                "wiki_content/overview.html",
                "<html><head><title>Course Overview</title></head><body><div id=\"TranslationID:TEST-PG-001\"><p>Submit assignments on Saturday.</p></div><p>TranslationID: TEST-PG-001</p></body></html>",
            )

            # 2) Rubric has BOTH a points change AND a TranslationID title suffix
            _write(
                old_dir,
                "course_settings/rubrics.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<rubrics><rubric identifier="r1"><title>W03 Case Study</title><points_possible>10.0</points_possible></rubric></rubrics>""",
            )
            _write(
                new_dir,
                "course_settings/rubrics.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<rubrics><rubric identifier="r1"><title>W03 Case Study — TranslationID: TEST-RU-001</title><points_possible>20.0</points_possible></rubric></rubrics>""",
            )

            # 3) File renamed with [TEST-FI-001] AND its binary content actually changed
            _write(old_dir, "web_resources/Study Guides/Guide.pdf", b"%PDF-1.4 old version")
            _write(new_dir, "web_resources/Study Guides/Guide [TEST-FI-001].pdf", b"%PDF-1.4 updated version")

            # 4) files_meta.xml has a real hidden flag change alongside a TranslationID display_name
            _write(
                old_dir,
                "course_settings/files_meta.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<fileMeta><files><file identifier="gfile1"><hidden>false</hidden><category>uncategorized</category></file></files></fileMeta>""",
            )
            _write(
                new_dir,
                "course_settings/files_meta.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
<fileMeta><files><file identifier="gfile1"><hidden>true</hidden><display_name>Guide [TEST-FI-001].pdf</display_name><category>uncategorized</category></file></files></fileMeta>""",
            )

            result = self._run_diff(old_dir, new_dir, course_code="TEST")
            self.assertTrue(result["has_changes"])

            # Page change reported, without TranslationID appearing in diff_lines
            self.assertEqual(len(result["categories"]["pages"]), 1)
            page_diff = "\n".join(result["categories"]["pages"][0]["diff_lines"])
            self.assertIn("Saturday", page_diff)
            self.assertNotIn("TranslationID", page_diff)

            # Rubric change reported with Grading Rule label and no TranslationID in diff
            self.assertEqual(len(result["categories"]["rubrics"]), 1)
            rubric_item = result["categories"]["rubrics"][0]
            self.assertIn("Grading Rule", rubric_item["labels"])
            self.assertNotIn("TranslationID", "\n".join(rubric_item["diff_lines"]))

            # File content change reported once as Modified (not Added + Deleted)
            files_items = result["categories"]["files_media"]
            self.assertEqual(len(files_items), 1)
            self.assertTrue(files_items[0]["status"].startswith("Modified"))

            # files_meta real hidden change preserved
            settings_items = result["categories"]["course_settings"]
            self.assertEqual(len(settings_items), 1)
            self.assertIn("<hidden>true</hidden>", "\n".join(settings_items[0]["diff_lines"]))

    def test_ai_summarizer_prompt_mentions_ignoring_translation_ids(self):
        captured = {}

        def fake_generate(_api_key, prompt):
            captured["prompt"] = prompt
            return ai_summarizer.BACKEND_NOISE_MARKER

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
             patch.object(ai_summarizer, "_generate_content", side_effect=fake_generate):
            out = ai_summarizer.summarize_change("ctx", ["+TranslationID: TEST-PG-001"], "page.html")

        self.assertTrue(ai_summarizer.is_backend_noise_summary(out))
        self.assertIn("TranslationID", captured["prompt"])


if __name__ == "__main__":
    unittest.main()
