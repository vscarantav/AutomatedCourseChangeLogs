import html as html_lib
import json
import os
import re
from bs4 import BeautifulSoup, NavigableString, Tag
from google import genai
from google.genai import types


MODEL_NAME = "gemini-3.8-flash"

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
You are an expert Localization Quality Assurance (QA) Specialist for BYU-Idaho Canvas courses. Your objective is to compare an original English Canvas page (the "Canon") with its Portuguese translation. You must identify any discrepancies between the two versions and document them in a clear, structured format.

# Context
- The English text is the absolute source of truth.
- The Portuguese text is supposed to be a direct, accurate, and structurally identical translation of the English text.
- Both pages are extracted from Canvas Common Cartridge (.imscc) exports and have been normalized into structured Markdown-like text preserving headings, paragraphs, lists, tables, emphasis, images, embeds, and hyperlinks.
- Ignore expected natural language translation differences (idiomatic Portuguese phrasing, grammar, accents).
- Ignore Canvas-internal export URLs/IDs (such as `$WIKI_REFERENCE$`, `$IMS-CC-FILEBASE$`, internal course/module/page numeric IDs, or Canvas API endpoint paths) when they simply point to the corresponding localized internal page/module/file. DO flag missing links, extra links, or external URLs that point to different destinations.
- Ignore the `TranslationID` tracking line itself.

# Core Instructions
1. Carefully read and compare the English (Canon) text against the Portuguese (Translated) text section by section, paragraph by paragraph, and table row by table row.
2. Evaluate both the textual meaning and the structural flow (headings, bullet lists, tables, links, images, and embeds).
3. Identify any substantive discrepancies where the Portuguese version deviates from the English version.
4. Categorize every identified discrepancy using ONLY the four predefined categories listed below.
5. Do not attempt to fix or rewrite the text; only report the discrepancies.

# Discrepancy Categories
When you find a discrepancy, classify it strictly into one of the following four categories:
* Missing: Content, formatting, links, images, or sections that exist in the English version but are absent in the Portuguese version.
* Extra: Content, formatting, links, images, or sections that exist in the Portuguese version but are nowhere to be found in the English version.
* Different Content: Content that is present in both, but the Portuguese version changes the core meaning, contains a severe mistranslation, has different numbers/dates, leaves large untranslated English blocks unintentionally (unless explicitly bilingual), or features mismatched external hyperlinks/URLs.
* Different Order: Content that is correctly translated but appears in a different sequence or structural placement compared to the English version.

# Output Format
Return ONLY valid JSON matching this exact schema:
{
  "matches_canon": boolean,
  "summary": "string",
  "discrepancies": [
    {
      "location": "Brief description of where the issue is (e.g., 'Paragraph 2', 'List Item 3', 'Header 2', 'Table 1, Row 3')",
      "english": "Original English text or concise snippet for reference (use '[N/A]' if Extra)",
      "portuguese": "Current Portuguese text or concise snippet (use '[N/A]' if Missing)",
      "discrepancy_type": "Missing | Extra | Different Content | Different Order",
      "description": "Brief, clear explanation of exactly what the discrepancy is."
    }
  ]
}
If no discrepancies are found, return `"matches_canon": true`, `"discrepancies": []`, and `"summary": "Comparison complete: The Portuguese translation perfectly matches the English canon."`."""


def _normalize_url_for_qa(href: str) -> str:
    """Simplify internal Canvas IMSCC link placeholders while keeping external URLs intact."""
    url = (href or "").strip()
    if not url:
        return ""
    if "$WIKI_REFERENCE$" in url or "$IMS-CC-FILEBASE$" in url or "$CANVAS_COURSE_REFERENCE$" in url:
        return "[Canvas Internal Link]"
    if re.search(r"/courses/\d+/(?:pages|modules|assignments|quizzes|discussion_topics|files)", url, re.I):
        return "[Canvas Internal Link]"
    return url


def html_to_qa_document(html_content: str, title: str = "") -> str:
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
    for noise in soup.find_all(["script", "style", "head", "meta", "link"]):
        noise.decompose()

    root = soup.body or soup
    lines = []
    if title:
        lines.append(f"Page Title: {html_lib.unescape(title).strip()}")
        lines.append("")

    def _inline_text(node) -> str:
        parts = []
        for child in node.children:
            if isinstance(child, NavigableString):
                parts.append(str(child))
            elif isinstance(child, Tag):
                name = child.name.lower()
                if name == "a":
                    label = _inline_text(child).strip()
                    href = _normalize_url_for_qa(child.get("href", ""))
                    if href and label:
                        parts.append(f"[{label}]({href})")
                    elif label:
                        parts.append(label)
                    elif href:
                        parts.append(f"({href})")
                elif name == "img":
                    alt = (child.get("alt") or "").strip()
                    parts.append(f"[Image: {alt}]" if alt else "[Image]")
                elif name == "iframe":
                    src = (child.get("src") or "").strip()
                    parts.append(f"[Embed: {src}]" if src else "[Embed]")
                elif name == "br":
                    parts.append(" / ")
                else:
                    parts.append(_inline_text(child))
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
                    if isinstance(ch, NavigableString):
                        text_parts.append(str(ch))
                    elif isinstance(ch, Tag):
                        text_parts.append(_inline_text(ch))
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
            src = (node.get("src") or "").strip()
            lines.append(f"[Embed: {src}]" if src else "[Embed]")
        elif name == "img":
            alt = (node.get("alt") or "").strip()
            lines.append(f"[Image: {alt}]" if alt else "[Image]")
        elif name == "a":
            txt = _inline_text(node)
            href = _normalize_url_for_qa(node.get("href", ""))
            if txt or href:
                lines.append(("  " * indent) + f"[{txt}]({href})")
        else:
            for child in node.children:
                _walk(child, indent)

    _walk(root)
    doc = "\n".join(line for line in lines if line is not None).strip()
    return doc[:30000]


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
) -> dict:
    """
    Use Gemini API to compare an English (Canon) Canvas page against its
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

    en_doc = html_to_qa_document(en_html, en_title)
    pt_doc = html_to_qa_document(pt_html, pt_title)

    user_prompt = f"""Compare the following BYU-Idaho Canvas course page pair (TranslationID: {translation_id or 'N/A'}).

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
    """Generate text with the supported Google Gen AI SDK."""
    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=prompt,
    )
    return (response.text or "").strip()

def summarize_change(page_content: str, diff_lines: list, filename: str) -> str:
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
        
        prompt = f"""
You are an expert Course Designer and Canvas LMS administrator. 
Analyze the following file change in a Canvas course.

File: {filename}

Context (Full Page Text Snippet):
{content_snippet}

Diff (Changes):
{diff_text}

Provide a very short, direct, and explanatory 1-2 sentence human-readable summary of what changed from the perspective of a teacher or student. Focus only on the substantive change (e.g., "The due date was extended by two days" or "A new paragraph about grading policies was added"). Do not mention UUIDs, HTML tags, or system metadata. Be extremely direct and avoid all conversational filler.
"""
        return _generate_content(api_key, prompt)
    except Exception as e:
        return f"AI Summarization failed: {e}"

def summarize_course_changes(file_summaries: list) -> dict:
    """
    Uses Gemini API to generate a high-level course summary and impact ranking from a list of file changes.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return {"summary": "AI Summarization disabled: GEMINI_API_KEY not found in environment.", "impact": "N/A"}
        
    if not file_summaries:
        return {"summary": "No AI summaries available to aggregate.", "impact": "N/A"}
        
    try:
        summaries_text = "\n".join([f"- {s}" for s in file_summaries if s and not s.startswith("AI Summarization disabled") and not s.startswith("AI Summarization failed")])
        if not summaries_text.strip():
            return {"summary": "No substantive changes were able to be summarized by the AI.", "impact": "Low"}
            
        prompt = f"""
You are an expert Course Designer and Canvas LMS administrator. 
Analyze the following list of individual file changes that occurred in a single Canvas course this week.

Individual Changes:
{summaries_text}

Provide two things:
1. A concise, holistic 2-4 sentence summary of the overarching changes made to the course this week. Focus on the impact to the student experience and the significance of the changes to the Course Designer.
2. An 'Impact Ranking' which must be EXACTLY one of the following words: Low, Medium, High. Determine this by evaluating how significant the changes are for course maintenance and the student's daily life.

Special guidance: It is normal for Course Designers to update dates on every assignment when a new term starts. If most or all assignment changes are date updates (due dates, availability, unlock/lock dates, or similar calendar shifts) across the course, include a short explanation that this is probably due to the beginning of a new semester. Do not treat that pattern as unusual or alarming.

Format your response exactly like this:
Impact: [Low/Medium/High]
Summary: [Your 2-4 sentence summary]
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


def summarize_category_changes(category_title: str, file_summaries: list) -> str:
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
        if s and not s.startswith("AI Summarization disabled") and not s.startswith("AI Summarization failed")
    ]
    if not usable:
        return ""

    if len(usable) == 1:
        return usable[0]

    try:
        summaries_text = "\n".join([f"- {s}" for s in usable])

        prompt = f"""
You are an expert Course Designer and Canvas LMS administrator.
Analyze these individual file changes within the "{category_title}" category of a Canvas course.

Individual Changes:
{summaries_text}

Provide a very short, direct 1-3 sentence summary of what changed overall in this category.
Focus on the pattern and student/teacher impact. Do not list every file.
Special guidance: If most or all changes are assignment date updates (due dates, availability, unlock/lock dates), briefly note this is probably due to the beginning of a new semester.
Be extremely direct and avoid conversational filler.
"""
        return _generate_content(api_key, prompt)
    except Exception as e:
        return f"AI Summarization failed: {e}"
