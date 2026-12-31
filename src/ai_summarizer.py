import html as html_lib
import json
import os
import re
from bs4 import BeautifulSoup, NavigableString, Tag
from google import genai
from google.genai import types


MODEL_NAME = "gemini-3.8-flash"

BACKEND_NOISE_MARKER = "[IGNORE_BACKEND_NOISE]"


def is_backend_noise_summary(summary: str) -> bool:
    """Return True when Gemini flagged a diff as irrelevant Canvas backend/export noise."""
    if not summary:
        return False
    return BACKEND_NOISE_MARKER in str(summary).upper()

VALID_DISCREPANCY_TYPES = {
    "missing": "Missing",
    "extra": "Extra",
    "different content": "Different Content",
    "different order": "Different Order",
}

PERFECT_MATCH_MESSAGE = (
    "Comparison complete: The Portuguese translation perfectly matches the English canon."
)

LOCALIZATION_QA_SYSTEM_INSTRUCTION = """# Role and Objective
You are an expert Localization Quality Assurance (QA) Specialist for BYU-Idaho Canvas courses. Your objective is to compare an original English Canvas item (the "Canon") with its Portuguese translation. You must identify any discrepancies between the two versions and document them in a clear, structured format.

# Context
- The English text is the absolute source of truth.
- The Portuguese text is supposed to be a direct, accurate, and structurally identical translation of the English text.
- Both items are extracted from Canvas Common Cartridge (.imscc) exports (Pages, Syllabus, Assignments, Discussions, Quizzes, Question Banks, or Rubrics) and have been normalized into structured text preserving headings, paragraphs, lists, tables, emphasis, images, embeds, questions/answers, rubric criteria/ratings/points, and hyperlinks.
- Ignore expected natural language translation differences (idiomatic Portuguese phrasing, grammar, accents).
- Ignore Canvas-internal export URLs/IDs (such as `$WIKI_REFERENCE$`, `$IMS-CC-FILEBASE$`, internal course/module/page numeric IDs, or Canvas API endpoint paths) when they simply point to the corresponding localized internal page/module/file.
- Portuguese pages are expected to link to localized Portuguese versions of external documents, videos, forms, textbooks, and files (different document IDs, hosts, or URL section anchors like `#h.xxx`). Do NOT flag a discrepancy solely because an external link URL, document ID, host, or anchor differs between English and Portuguese. However, ALWAYS compare the `[Hyperlinks in this item: N]` inventory and every inline `[label](url)` link: if a phrase is a clickable hyperlink in English (e.g., `[Chapter 4 Discussion]([Localized Textbook Link])`) but is plain unlinked text in Portuguese (or the link is absent), you MUST report it as a `Missing` discrepancy (missing hyperlink). Also flag if an `Extra` link was added or the visible link text changes meaning.
- Ignore ALL page footers (including HTML footer blocks, template version stamps like "Template Version: ...", "Updated Last: ...", "Last Updated: ...", copyright notices, and footer metadata).
- On Teaching Notes / Teaching Notes and Outreach / Notas de Ensino / Plano de Aula pages, completely ignore the "Release Notes" / "Notas de versão" section.
- On Teaching Notes / Teaching Notes and Outreach / Notas de Ensino / Plano de Aula pages, the "Course Considerations for Instructor Evaluation" section (heading, introductory text, and table) is intentionally left in English — do NOT flag it for being untranslated; only flag a discrepancy if its actual text or table values differ from the English canon.
- Ignore the `TranslationID` tracking line itself.
- When quoting text in the `english` and `portuguese` fields, quote clean plain text as seen in Canvas — do NOT include raw Markdown symbols like `##` or `|` table pipes.

# Core Instructions
1. Carefully read and compare the English (Canon) text against the Portuguese (Translated) text section by section, paragraph by paragraph, table row by table row (or question by question for Question Banks).
2. Evaluate both the textual meaning and the structural flow (headings, bullet lists, tables, links, images, embeds, and answer choices).
3. Identify any substantive discrepancies where the Portuguese version deviates from the English version.
4. Categorize every identified discrepancy using ONLY the four predefined categories listed below.
5. Do not attempt to fix or rewrite the text; only report the discrepancies.

# Discrepancy Categories
When you find a discrepancy, classify it strictly into one of the following four categories:
* Missing: Content, formatting, links, images, questions, or sections that exist in the English version but are absent in the Portuguese version.
* Extra: Content, formatting, links, images, questions, or sections that exist in the Portuguese version but are nowhere to be found in the English version.
* Different Content: Content that is present in both, but the Portuguese version changes the core meaning, contains a severe mistranslation, has different numbers/dates, or leaves untranslated English blocks unintentionally.
* Different Order: Content that is correctly translated but appears in a different sequence or structural placement compared to the English version.

# Output Format
Return ONLY valid JSON matching this exact schema:
{
  "matches_canon": boolean,
  "summary": "string",
  "discrepancies": [
    {
      "location": "Brief description of where inside the item the issue is (e.g., 'Paragraph 2', 'List Item 3', 'Header 2', 'Question 4')",
      "english": "Original English plain-text snippet for reference (use '[N/A]' if Extra)",
      "portuguese": "Current Portuguese plain-text snippet (use '[N/A]' if Missing)",
      "discrepancy_type": "Missing | Extra | Different Content | Different Order",
      "description": "Brief, clear explanation of exactly what the discrepancy is."
    }
  ]
}
If no discrepancies are found, return `"matches_canon": true`, `"discrepancies": []`, and `"summary": "Comparison complete: The Portuguese translation perfectly matches the English canon."`."""


FOOTER_TEXT_RE = re.compile(
    r"^\s*(?:template\s+version|vers[aã]o\s+do\s+modelo|updated\s+last|last\s+updated|"
    r"[uú]ltima\s+atualiza[cç][aã]o|copyright\b|©)",
    re.I,
)

TEACHING_NOTES_TITLE_RE = re.compile(
    r"teaching\s+notes|notas\s+de\s+ensino|plano\s+de\s+aula",
    re.I,
)

MAX_QA_DOC_CHARS = 250000

RELEASE_NOTES_HEADER_RE = re.compile(
    r"^\s*(?:release\s+notes|notas\s+de\s+vers[aã]o)\s*$",
    re.I,
)


def _strip_release_notes_sections(soup: BeautifulSoup) -> None:
    """Remove Release Notes / Notas de versão blocks from Teaching Notes pages."""
    for details in list(soup.find_all("details")):
        summary = details.find("summary")
        if summary and RELEASE_NOTES_HEADER_RE.match(summary.get_text(" ", strip=True)):
            details.decompose()

    # Also handle heading-based Release Notes sections (until next same/higher heading)
    for heading in list(soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"])):
        if not heading.parent:
            continue
        if not RELEASE_NOTES_HEADER_RE.match(heading.get_text(" ", strip=True)):
            continue
        level = int(heading.name[1])
        sibling = heading.find_next_sibling()
        while sibling is not None:
            next_sib = sibling.find_next_sibling()
            if isinstance(sibling, Tag) and sibling.name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
                if int(sibling.name[1]) <= level:
                    break
            sibling.decompose()
            sibling = next_sib
        heading.decompose()


def _normalize_url_for_qa(href: str) -> str:
    """
    Normalize Canvas-internal links and localized external resource URLs
    (documents, videos, forms, textbooks) into typed placeholders so Gemini QA
    checks link presence and visible link text without false positives on
    expected EN vs. PT localized file/video URLs.
    """
    url = (href or "").strip()
    if not url:
        return ""
    if "$WIKI_REFERENCE$" in url or "$IMS-CC-FILEBASE$" in url or "$CANVAS_COURSE_REFERENCE$" in url:
        return "[Canvas Internal Link]"
    if re.search(r"/courses/\d+/(?:pages|modules|assignments|quizzes|discussion_topics|files)", url, re.I):
        return "[Canvas Internal Link]"
    if re.search(r"docs\.google\.com/(?:document|spreadsheets|presentation|forms)|drive\.google\.com|onedrive\.live\.com|sharepoint\.com|\.pdf(?:[?#]|$)", url, re.I):
        return "[Localized Document Link]"
    if re.search(r"kaltura\.com|brightcove\.net|youtube\.com|youtu\.be|vimeo\.com|panopto\.|loom\.com|video\.byui\.edu|media\.byui\.edu", url, re.I):
        return "[Localized Video Link]"
    if re.search(r"forms\.office\.com|customervoice\.microsoft\.com|qualtrics\.com", url, re.I):
        return "[Localized Form Link]"
    if re.search(r"books\.byui\.edu|edtechbooks\.org", url, re.I):
        return "[Localized Textbook Link]"
    return url


def html_to_qa_document(
    html_content: str,
    title: str = "",
    strip_release_notes: bool = False,
) -> str:
    """
    Convert a Canvas IMSCC HTML page into clean, structured text that preserves
    headings, paragraphs, lists, tables, links, images, and iframes while
    stripping Canvas export boilerplate and the TranslationID footer tag.
    """
    if not html_content:
        return f"Page Title: {title}\n(Empty page)" if title else "(Empty page)"

    cleaned = re.sub(
        r"<p[^>]*>\s*TranslationID\s*:.*?</p>",
        "",
        html_content,
        flags=re.I | re.S,
    )
    cleaned = re.sub(
        r"TranslationID\s*:\s*[A-Za-z0-9][A-Za-z0-9\-_]*",
        "",
        cleaned,
        flags=re.I,
    )

    soup = BeautifulSoup(cleaned, "html.parser")
    for noise in soup.find_all(["script", "style", "head", "meta", "link", "footer"]):
        noise.decompose()
    for footer_el in soup.find_all(
        attrs={"class": re.compile(r"\bfooter\b", re.I)}
    ) + soup.find_all(attrs={"id": re.compile(r"\bfooter\b", re.I)}):
        footer_el.decompose()

    if strip_release_notes or TEACHING_NOTES_TITLE_RE.search(title or ""):
        _strip_release_notes_sections(soup)

    root = soup.body or soup
    lines = []
    collected_links = []
    if title:
        clean_title = re.sub(
            r"\s*TranslationID\s*:\s*[A-Za-z0-9][A-Za-z0-9\-_]*",
            "",
            html_lib.unescape(title),
            flags=re.I,
        ).strip()
        lines.append(f"Item Title: {clean_title}")
        lines.append("")

    def _render_inline_child(child) -> str:
        if isinstance(child, NavigableString):
            return str(child)
        if not isinstance(child, Tag):
            return ""
        name = child.name.lower()
        if name == "a":
            label = _inline_text(child).strip()
            href = _normalize_url_for_qa(child.get("href", ""))
            if href:
                collected_links.append((label or "(no text)", href))
            if href and label:
                return f"[{label}]({href})"
            if label:
                return label
            if href:
                return f"({href})"
            return ""
        if name == "img":
            alt = (child.get("alt") or "").strip()
            return f"[Image: {alt}]" if alt else "[Image]"
        if name == "iframe":
            src = _normalize_url_for_qa(child.get("src", ""))
            return f"[Embed: {src}]" if src else "[Embed]"
        if name == "br":
            return " "
        return _inline_text(child)

    def _inline_text(node) -> str:
        parts = [_render_inline_child(child) for child in node.children]
        return re.sub(r"\s+", " ", "".join(parts)).strip()

    def _walk(node, indent: int = 0) -> None:
        if isinstance(node, NavigableString):
            txt = re.sub(r"\s+", " ", str(node)).strip()
            if txt:
                lines.append(("  " * indent) + txt)
            return
        if not isinstance(node, Tag):
            return

        name = node.name.lower()
        if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            level = int(name[1])
            txt = _inline_text(node)
            if txt:
                lines.append(f"{'#' * level} {txt}")
        elif name == "p":
            txt = _inline_text(node)
            if txt:
                lines.append(("  " * indent) + txt)
        elif name in {"ul", "ol"}:
            idx = 1
            for li in node.find_all("li", recursive=False):
                prefix = f"{idx}. " if name == "ol" else "- "
                nested_lists = li.find_all(["ul", "ol"], recursive=False)
                # Extract direct text excluding nested lists
                text_parts = []
                for ch in li.children:
                    if isinstance(ch, Tag) and ch.name.lower() in {"ul", "ol"}:
                        continue
                    text_parts.append(_render_inline_child(ch))
                li_text = re.sub(r"\s+", " ", "".join(text_parts)).strip()
                if li_text:
                    lines.append(("  " * indent) + prefix + li_text)
                for sub in nested_lists:
                    _walk(sub, indent + 1)
                idx += 1
        elif name == "table":
            lines.append("[Table]")
            for row in node.find_all("tr"):
                cells = [
                    _inline_text(cell).replace("|", "/")
                    for cell in row.find_all(["th", "td"], recursive=False)
                ]
                if any(cells):
                    lines.append("| " + " | ".join(cells) + " |")
            lines.append("[/Table]")
        elif name == "iframe":
            src = _normalize_url_for_qa(node.get("src", ""))
            lines.append(f"[Embed: {src}]" if src else "[Embed]")
        elif name == "img":
            alt = (node.get("alt") or "").strip()
            lines.append(f"[Image: {alt}]" if alt else "[Image]")
        elif name == "a":
            txt = _inline_text(node)
            href = _normalize_url_for_qa(node.get("href", ""))
            if href:
                collected_links.append((txt or "(no text)", href))
            if txt or href:
                lines.append(("  " * indent) + f"[{txt}]({href})")
        else:
            for child in node.children:
                _walk(child, indent)

    _walk(root)
    filtered_lines = [
        line for line in lines
        if line is not None and not FOOTER_TEXT_RE.match(line)
    ]
    if title:
        filtered_lines.append("")
        filtered_lines.append(f"[Hyperlinks in this item: {len(collected_links)}]")
        for idx, (lbl, href) in enumerate(collected_links, start=1):
            filtered_lines.append(f'- Link {idx}: "{lbl}" -> {href}')
    doc = "\n".join(filtered_lines).strip()
    return doc[:MAX_QA_DOC_CHARS]


def _qti_to_qa_document(qti_xml: str, title: str = "") -> str:
    """Convert a QTI question bank XML into clean structured text for Gemini QA."""
    clean_title = re.sub(
        r"\s*TranslationID\s*:\s*[A-Za-z0-9][A-Za-z0-9\-_]*",
        "",
        html_lib.unescape(title or ""),
        flags=re.I,
    ).strip()
    lines = [f"Question Bank: {clean_title}" if clean_title else "Question Bank", ""]
    items = list(re.finditer(r"<item\b([^>]*)>(.*?)</item>", qti_xml or "", re.I | re.S))
    if not items:
        return "\n".join(lines).strip()

    for idx, match in enumerate(items, start=1):
        attrs, body = match.group(1), match.group(2)
        qtype_m = re.search(
            r"<fieldlabel>\s*question_type\s*</fieldlabel>\s*<fieldentry>(.*?)</fieldentry>",
            body,
            re.I | re.S,
        )
        qtype = qtype_m.group(1).strip() if qtype_m else "question"

        # Question prompt inside <presentation><material><mattext>
        pres_m = re.search(r"<presentation\b[^>]*>(.*?)</presentation>", body, re.I | re.S)
        pres = pres_m.group(1) if pres_m else body
        prompt_m = re.search(r"<material\b[^>]*>\s*<mattext\b[^>]*>(.*?)</mattext>", pres, re.I | re.S)
        prompt_html = html_lib.unescape(prompt_m.group(1)) if prompt_m else ""
        prompt_text = html_to_qa_document(prompt_html) if prompt_html else "(No question text)"

        # Identify correct choice idents from SCORE=100 conditions
        correct_ids = set()
        for cond in re.finditer(r"<respcondition\b[^>]*>.*?</respcondition>", body, re.I | re.S):
            block = cond.group(0)
            if re.search(r'<setvar[^>]*varname="SCORE"[^>]*>\s*100\s*</setvar>', block, re.I | re.S):
                for val in re.findall(r"<varequal\b[^>]*>(.*?)</varequal>", block, re.I | re.S):
                    correct_ids.add(html_lib.unescape(re.sub(r"<[^>]+>", "", val)).strip())

        lines.append(f"Question {idx} ({qtype}): {prompt_text}")
        for label_m in re.finditer(r"<response_label\b([^>]*)>(.*?)</response_label>", pres, re.I | re.S):
            l_attrs, l_body = label_m.group(1), label_m.group(2)
            ident_m = re.search(r'ident="([^"]+)"', l_attrs, re.I)
            ident = ident_m.group(1).strip() if ident_m else ""
            mat_m = re.search(r"<mattext\b[^>]*>(.*?)</mattext>", l_body, re.I | re.S)
            choice_html = html_lib.unescape(mat_m.group(1)) if mat_m else l_body
            choice_txt = re.sub(r"\s+", " ", BeautifulSoup(choice_html, "html.parser").get_text(" ")).strip()
            mark = " [CORRECT]" if ident and ident in correct_ids else ""
            if choice_txt:
                lines.append(f"  - {choice_txt}{mark}")
        lines.append("")

    return "\n".join(lines).strip()[:MAX_QA_DOC_CHARS]


def _rubric_to_qa_document(rubric_xml: str, title: str = "") -> str:
    """Convert a Canvas course_settings/rubrics.xml <rubric> block into structured QA text."""
    clean_title = re.sub(
        r"\s*[—–-]?\s*TranslationID\s*:\s*[A-Za-z0-9][A-Za-z0-9\-_]*",
        "",
        html_lib.unescape(title or ""),
        flags=re.I,
    ).strip()
    lines = [f"Rubric: {clean_title}" if clean_title else "Rubric"]
    pts_m = re.search(r"<points_possible>(.*?)</points_possible>", rubric_xml or "", re.I | re.S)
    if pts_m:
        lines.append(f"Total Points Possible: {pts_m.group(1).strip()}")
    criteria = list(re.finditer(r"<criterion\b[^>]*>(.*?)</criterion>", rubric_xml or "", re.I | re.S))
    lines.append(f"Criteria Count: {len(criteria)}")
    lines.append("")

    for idx, c_match in enumerate(criteria, start=1):
        c_body = c_match.group(1)
        # Extract criterion-level description/points BEFORE <ratings>
        before_ratings = re.split(r"<ratings\b", c_body, maxsplit=1, flags=re.I)[0]
        desc_m = re.search(r"<description>(.*?)</description>", before_ratings, re.I | re.S)
        long_m = re.search(r"<long_description>(.*?)</long_description>", before_ratings, re.I | re.S)
        c_pts_m = re.search(r"<points>(.*?)</points>", before_ratings, re.I | re.S)
        c_desc = html_lib.unescape(desc_m.group(1).strip()) if desc_m else f"Criterion {idx}"
        c_long = html_lib.unescape(long_m.group(1).strip()) if long_m else ""
        c_pts = c_pts_m.group(1).strip() if c_pts_m else "?"
        lines.append(f"Criterion {idx}: {c_desc} ({c_pts} pts)")
        c_long_clean = re.sub(r"\s+", " ", c_long).strip()
        if c_long_clean:
            lines.append(f"  Long Description: {c_long_clean}")

        for r_match in re.finditer(r"<rating\b[^>]*>(.*?)</rating>", c_body, re.I | re.S):
            r_body = r_match.group(1)
            r_desc_m = re.search(r"<description>(.*?)</description>", r_body, re.I | re.S)
            r_long_m = re.search(r"<long_description>(.*?)</long_description>", r_body, re.I | re.S)
            r_pts_m = re.search(r"<points>(.*?)</points>", r_body, re.I | re.S)
            r_desc = html_lib.unescape(r_desc_m.group(1).strip()) if r_desc_m else ""
            r_long = html_lib.unescape(r_long_m.group(1).strip()) if r_long_m else ""
            r_pts = r_pts_m.group(1).strip() if r_pts_m else "?"
            r_long_clean = re.sub(r"\s+", " ", r_long).strip()
            if r_long_clean:
                lines.append(f"  - {r_desc} ({r_pts} pts): {r_long_clean}")
            else:
                lines.append(f"  - {r_desc} ({r_pts} pts)")
        lines.append("")

    return "\n".join(lines).strip()[:MAX_QA_DOC_CHARS]


def item_content_to_qa_document(
    item_kind: str,
    raw_content: str,
    title: str = "",
    strip_release_notes: bool = False,
) -> str:
    """Normalize any Canvas IMSCC item (page, syllabus, assignment, discussion, quiz, question_bank, rubric)."""
    kind = (item_kind or "page").lower()
    if kind == "discussion":
        match = re.search(r"<text\b[^>]*>(.*?)</text>", raw_content or "", re.I | re.S)
        inner_html = html_lib.unescape(match.group(1)) if match else (raw_content or "")
        return html_to_qa_document(inner_html, title, strip_release_notes=strip_release_notes)
    if kind == "quiz":
        match = re.search(r"<description\b[^>]*>(.*?)</description>", raw_content or "", re.I | re.S)
        inner_html = html_lib.unescape(match.group(1)) if match else (raw_content or "")
        return html_to_qa_document(inner_html, title, strip_release_notes=strip_release_notes)
    if kind == "question_bank":
        return _qti_to_qa_document(raw_content or "", title)
    if kind == "rubric":
        return _rubric_to_qa_document(raw_content or "", title)
    return html_to_qa_document(raw_content or "", title, strip_release_notes=strip_release_notes)


def _normalize_discrepancy_type(raw_type: str) -> str:
    key = re.sub(r"\s+", " ", str(raw_type or "").strip().lower())
    if key in VALID_DISCREPANCY_TYPES:
        return VALID_DISCREPANCY_TYPES[key]
    if "miss" in key:
        return "Missing"
    if "extra" in key or "add" in key:
        return "Extra"
    if "order" in key or "sequen" in key:
        return "Different Order"
    return "Different Content"


def _parse_qa_json_response(raw_text: str) -> dict:
    """Parse and sanitize the structured JSON response from Gemini QA."""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.S)
        if not match:
            raise
        data = json.loads(match.group(0))

    raw_items = data.get("discrepancies") or []
    cleaned_items = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        d_type = _normalize_discrepancy_type(item.get("discrepancy_type") or item.get("type"))
        en_val = str(item.get("english") or "").strip()
        pt_val = str(item.get("portuguese") or "").strip()
        if d_type == "Missing" and not pt_val:
            pt_val = "[N/A]"
        if d_type == "Extra" and not en_val:
            en_val = "[N/A]"
        cleaned_items.append(
            {
                "location": str(item.get("location") or "Page Content").strip(),
                "english": en_val or "[N/A]",
                "portuguese": pt_val or "[N/A]",
                "discrepancy_type": d_type,
                "description": str(item.get("description") or "").strip(),
            }
        )

    matches_canon = len(cleaned_items) == 0
    if matches_canon:
        summary = PERFECT_MATCH_MESSAGE
    else:
        summary = str(data.get("summary") or "").strip()
        if not summary or summary == PERFECT_MATCH_MESSAGE:
            summary = f"{len(cleaned_items)} localization discrepanc{'y' if len(cleaned_items) == 1 else 'ies'} found."

    return {
        "ai_checked": True,
        "matches_canon": matches_canon,
        "summary": summary,
        "discrepancies": cleaned_items,
        "error": "",
    }


def audit_page_localization_parity(
    en_html: str,
    pt_html: str,
    en_title: str = "",
    pt_title: str = "",
    translation_id: str = "",
    item_kind: str = "page",
) -> dict:
    """
    Use Gemini API to compare an English (Canon) Canvas item against its
    Portuguese translation using the Localization QA Specialist rubric.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return {
            "ai_checked": False,
            "matches_canon": False,
            "summary": "AI Localization QA disabled: GEMINI_API_KEY not found in environment.",
            "discrepancies": [],
            "error": "GEMINI_API_KEY not found",
        }

    is_teaching_notes = bool(
        TEACHING_NOTES_TITLE_RE.search(en_title or "")
        or TEACHING_NOTES_TITLE_RE.search(pt_title or "")
    )
    en_doc = item_content_to_qa_document(
        item_kind, en_html, en_title, strip_release_notes=is_teaching_notes
    )
    pt_doc = item_content_to_qa_document(
        item_kind, pt_html, pt_title, strip_release_notes=is_teaching_notes
    )

    kind_label = (item_kind or "page").replace("_", " ").title()
    user_prompt = f"""Compare the following BYU-Idaho Canvas course {kind_label} pair (TranslationID: {translation_id or 'N/A'}).

=== ENGLISH (CANON) ===
{en_doc}

=== PORTUGUESE (TRANSLATED) ===
{pt_doc}
"""

    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=MODEL_NAME,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=LOCALIZATION_QA_SYSTEM_INSTRUCTION,
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )
        return _parse_qa_json_response(response.text or "")
    except Exception as exc:
        return {
            "ai_checked": False,
            "matches_canon": False,
            "summary": f"AI Localization QA failed: {exc}",
            "discrepancies": [],
            "error": str(exc),
        }


def _generate_content(api_key: str, prompt: str) -> str:
    """Generate text with the supported Google Gen AI SDK, retrying transient rate limits."""
    import time

    client = genai.Client(api_key=api_key)
    backoffs = (2, 5, 10)
    last_exc = None
    for attempt in range(len(backoffs) + 1):
        try:
            response = client.models.generate_content(
                model=MODEL_NAME,
                contents=prompt,
            )
            return (response.text or "").strip()
        except Exception as exc:
            last_exc = exc
            msg = str(exc).lower()
            is_retryable = any(
                tok in msg for tok in ("429", "503", "resource_exhausted", "unavailable", "rate", "quota", "timeout")
            )
            if not is_retryable or attempt >= len(backoffs):
                raise
            time.sleep(backoffs[attempt])
    raise last_exc

def _summary_language_instruction(summary_language: str) -> str:
    """Return an explicit output-language instruction when Portuguese summaries are requested."""
    lang = str(summary_language or "English").strip().lower()
    if lang.startswith("port"):
        return (
            " Write the summary text in natural, professional Brazilian Portuguese (pt-BR). "
            "Use impersonal/passive voice or clear noun phrasing (e.g., 'Foi adicionado...', "
            "'O questionário foi publicado...', 'Atualização em...'), never subjectless 3rd-person "
            "past verbs like 'Adicionou', 'Reordenou', or 'Atualizou'."
        )
    return ""


def summarize_change(
    page_content: str,
    diff_lines: list,
    filename: str,
    summary_language: str = "English",
) -> str:
    """
    Uses Gemini API to summarize the change given the page context and the diff.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return "AI Summarization disabled: GEMINI_API_KEY not found in environment."
        
    try:
        # We limit page content to avoid massive token usage for huge files
        content_snippet = page_content[:15000] if page_content else "No content available."
        diff_text = "\n".join(diff_lines)
        lang_instruction = _summary_language_instruction(summary_language)
        
        prompt = f"""
You are an expert Course Designer and Canvas LMS administrator. 
Analyze the following file change in a Canvas course.

File: {filename}

Context (Full Page Text Snippet):
{content_snippet}

Diff (Changes):
{diff_text}

First, decide whether the diff is **purely** automatic Canvas LMS backend/export/system noise or `TranslationID` tracking metadata with **zero** visible or functional effect for instructors or students—for example: internal IDs/UUIDs/hashes/migration_ids/export_ids, `TranslationID` tracking tags/lines/attributes/wrappers (such as `TranslationID: ...`, `<div id="TranslationID:...">`, or `[COURSE-FI-NNN]` file TranslationID renames), `data-api-endpoint`/`data-api-returntype` attributes, timezone-edited metadata stamps, Canvas default boolean or schema flags, internal resource reordering, empty XML attribute normalization, whitespace-only or HTML attribute-order changes with identical rendered output, or internal QTI/LTI/Canvas export metadata.
If it is **exclusively** irrelevant Canvas backend noise or `TranslationID` metadata, reply with ONLY the exact token `{BACKEND_NOISE_MARKER}` (in English, with no extra words, punctuation, or explanation).
Do NOT return `{BACKEND_NOISE_MARKER}` if there is ANY real change to visible text, wording, typo fixes, links, images, files, points, rubrics, grading weights, module item order, publish/unpublish status, quiz questions/answers, or course settings—summarize ONLY those real changes and never mention `TranslationID`s.

Otherwise, write a direct summary stating only what changed—preferably 1 short sentence (around 20 words or fewer), expanding slightly only if needed to include all important changes. Start directly with the action or item (e.g., "Added the Instructor Dashboard link to Course Resources.", "The order of items in Week 3 was changed.", or "Extended the Week 3 assignment due date by two days."). If items were reordered or moved on the Modules page, name the specific week/module affected. Use plain Canvas terms (modules, pages, assignments, quizzes, external links)—never mention UUIDs, HTML/XML/QTI tags, manifest files ("manifest"/"manifesto"), system metadata, or add filler commentary about impact.{lang_instruction}
"""
        return _generate_content(api_key, prompt)
    except Exception as e:
        return f"AI Summarization failed: {e}"

def summarize_course_changes(
    file_summaries: list,
    summary_language: str = "English",
    timeframe: str = "week",
) -> dict:
    """
    Uses Gemini API to generate a high-level course summary and impact ranking from a list of file changes.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return {"summary": "AI Summarization disabled: GEMINI_API_KEY not found in environment.", "impact": "N/A"}
        
    if not file_summaries:
        return {"summary": "No AI summaries available to aggregate.", "impact": "N/A"}
        
    try:
        summaries_text = "\n".join([
            f"- {s}" for s in file_summaries
            if s
            and not is_backend_noise_summary(s)
            and not s.startswith("AI Summarization disabled")
            and not s.startswith("AI Summarization failed")
        ])
        if not summaries_text.strip():
            return {"summary": "No substantive changes were able to be summarized by the AI.", "impact": "Low"}

        lang_instruction = _summary_language_instruction(summary_language)
        if lang_instruction:
            lang_instruction += " Keep the 'Impact:' and 'Summary:' field labels and the Impact value (Low, Medium, or High) in English."

        is_block = str(timeframe or "week").strip().lower() in {"term", "block"}
        period_phrase = "this block" if is_block else "this week"
        timeframe_rule = (
            " Refer to the timeframe as 'this block' (or 'neste bloco' in Portuguese), never 'this week', 'this term', or 'neste termo'."
            if is_block
            else ""
        )
        new_period_word = "block" if is_block else "semester"
            
        prompt = f"""
You are an expert Course Designer and Canvas LMS administrator. 
Analyze the following list of individual file changes that occurred in a single Canvas course {period_phrase}.

Individual Changes:
{summaries_text}

Provide two things:
1. A brief, direct summary stating only the concrete changes made {period_phrase}—preferably 1-2 short sentences (around 35 words or fewer), expanding slightly only when there are many substantive changes so no important update is omitted. Start directly with what changed using plain Canvas terms (never mention internal export/manifest files, XML, or QTI)—avoid filler phrases like "Updates were strictly administrative", "Overall, these changes...", or commentary about having "no impact on the student experience".{timeframe_rule}{lang_instruction}
2. An 'Impact Ranking' which must be EXACTLY one of the following words: Low, Medium, High, based on how much the changes affect coursework, grading, or navigation.

Special guidance: If most or all assignment changes are routine due/availability date shifts, briefly note this is likely due to the start of a new {new_period_word}.

Format your response exactly like this:
Impact: [Low/Medium/High]
Summary: [Your 1-2 sentence direct summary]
"""
        text = _generate_content(api_key, prompt)
        
        impact = "Medium"
        summary = text
        
        import re
        impact_match = re.search(r'Impact:\s*(Low|Medium|High)', text, re.IGNORECASE)
        if impact_match:
            impact = impact_match.group(1).capitalize()
            
        summary_match = re.search(r'Summary:\s*(.*)', text, re.IGNORECASE | re.DOTALL)
        if summary_match:
            summary = summary_match.group(1).strip()
            
        return {"summary": summary, "impact": impact}
    except Exception as e:
        return {"summary": f"Course AI Summarization failed: {e}", "impact": "N/A"}


def summarize_category_changes(
    category_title: str,
    file_summaries: list,
    summary_language: str = "English",
) -> str:
    """
    Uses Gemini API to generate a short category-level summary from file change summaries.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return "AI Summarization disabled: GEMINI_API_KEY not found in environment."

    if not file_summaries:
        return ""

    usable = [
        s for s in file_summaries
        if s
        and not is_backend_noise_summary(s)
        and not s.startswith("AI Summarization disabled")
        and not s.startswith("AI Summarization failed")
    ]
    if not usable:
        return ""

    if len(usable) == 1:
        return usable[0]

    try:
        summaries_text = "\n".join([f"- {s}" for s in usable])
        lang_instruction = _summary_language_instruction(summary_language)

        prompt = f"""
You are an expert Course Designer and Canvas LMS administrator.
Analyze these individual file changes within the "{category_title}" category of a Canvas course.

Individual Changes:
{summaries_text}

Write a short, direct summary of what changed overall in this category—preferably 1 sentence (around 25 words or fewer), expanding slightly only if needed so important changes are not omitted. Start directly with the concrete changes using plain Canvas terms—never mention internal export/manifest files, XML, or QTI, and avoid filler, file-by-file listing, or commentary about student/teacher impact.
If most or all changes are routine assignment date shifts, briefly note it is likely due to a new block/semester.{lang_instruction}
"""
        return _generate_content(api_key, prompt)
    except Exception as e:
        return f"AI Summarization failed: {e}"
