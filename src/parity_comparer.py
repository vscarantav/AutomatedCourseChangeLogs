"""
EN (canon) vs PT course parity comparison.

English is authoritative. Portuguese should mirror EN pages, quizzes,
assignments, discussions, syllabus, and assessment question coverage.
Items are matched primarily by their shared TranslationID when present,
falling back to normalized titles / structural keys for legacy courses
that do not yet include TranslationIDs.
"""

from __future__ import annotations

import html as html_lib
import os
import re
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Optional

from bs4 import BeautifulSoup


WEEK_RE = re.compile(r"\b(?:W|S)(\d{1,2})\b", re.I)
LESSON_RE = re.compile(r"\b(?:Lesson|Li[cç][aã]o|L)[\s\-]*(\d{1,2})\b", re.I)
UNIT_RE = re.compile(r"\b(?:Unit|Unidade)\s*(\d{1,2})\b", re.I)
QNUM_RE = re.compile(r"\bQ\s*(\d{1,3})\b", re.I)
TRANSLATION_ID_RE = re.compile(
    r"TranslationID\s*:\s*([A-Za-z0-9][A-Za-z0-9\-_]*)",
    re.I,
)

# Shared EN/PT page slug pairs observed in MATH108X (legacy fallback when
# TranslationIDs are not yet present in a course pair).
KNOWN_PAGE_PAIRS = {
    "setup-notes-and-course-settings": "setup-notes-and-course-settings",
    "w01-vocabulary": "s01-vocabulario",
    "w02-vocabulary": "s02-vocabulario",
    "w03-vocabulary": "s03-vocabulario",
    "w04-vocabulary": "s04-vocabulario",
    "w05-vocabulary": "s05-vocabulario",
    "w06-vocabulary": "s06-vocabulario",
    "installing-microsoft-excel": "instalar-microsoft-excel",
    "attention-messaging-instructors-and-graders": "atencao-mensagens-para-instrutores-e-avaliadores",
    "teaching-notes": "teaching-notes-and-outreach",
    "course-homepage": "plano-de-aula",
}


def strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def normalize_text(text: str) -> str:
    text = strip_accents(html_lib.unescape(text or ""))
    text = text.lower()
    text = re.sub(r"[_\-/]+", " ", text)
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def slug_from_filename(filename: str) -> str:
    return os.path.splitext(os.path.basename(filename))[0]


def extract_translation_id(text: str) -> str:
    """Extract the canonical TranslationID from HTML or XML content."""
    if not text:
        return ""
    unescaped = html_lib.unescape(text)
    match = TRANSLATION_ID_RE.search(unescaped)
    return match.group(1).strip() if match else ""


def _body_translation_id(content: str) -> str:
    """Prefer the ID on a Canvas content div over a legacy text marker."""
    if "translationid" in content.lower():
        soup = BeautifulSoup(content, "html.parser")
        for wrapper in (soup.body or soup).find_all("div", id=True):
            match = TRANSLATION_ID_RE.fullmatch(wrapper["id"].strip())
            if match:
                return match.group(1)
    return extract_translation_id(content)


def extract_html_structure(content: str) -> dict:
    """Extract language-agnostic structural metrics from an HTML document."""
    if not content:
        return {
            "heading_count": 0,
            "link_count": 0,
            "image_count": 0,
            "iframe_count": 0,
            "table_count": 0,
            "word_count": 0,
        }
    body_match = re.search(r"<body[^>]*>(.*?)</body>", content, re.I | re.S)
    body = body_match.group(1) if body_match else content
    body_no_tid = re.sub(
        r"<p[^>]*>\s*TranslationID\s*:.*?</p>",
        " ",
        body,
        flags=re.I | re.S,
    )
    body_no_tid = TRANSLATION_ID_RE.sub(" ", body_no_tid)
    body_no_script = re.sub(
        r"<(?:script|style)\b[^>]*>.*?</(?:script|style)>",
        " ",
        body_no_tid,
        flags=re.I | re.S,
    )
    visible_text = html_lib.unescape(re.sub(r"<[^>]+>", " ", body_no_script))
    words = visible_text.split()
    return {
        "heading_count": len(re.findall(r"<h[1-6]\b", body_no_tid, re.I)),
        "link_count": len(re.findall(r"<a\b[^>]*\bhref\s*=", body_no_tid, re.I)),
        "image_count": len(re.findall(r"<img\b", body_no_tid, re.I)),
        "iframe_count": len(re.findall(r"<iframe\b", body_no_tid, re.I)),
        "table_count": len(re.findall(r"<table\b", body_no_tid, re.I)),
        "word_count": len(words),
    }


def extract_html_title_from_text(content: str, fallback: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", content or "", re.I | re.S)
    if match and match.group(1).strip():
        return html_lib.unescape(re.sub(r"\s+", " ", match.group(1)).strip())
    return fallback


def extract_html_title(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="ignore") as handle:
            content = handle.read(20000)
    except OSError:
        return slug_from_filename(path)
    return extract_html_title_from_text(content, slug_from_filename(path))


def classify_assessment_role(title: str) -> str:
    n = normalize_text(title)
    if "final exam review" in n or "revisao para o exame final" in n or "revisao do exame final" in n:
        return "final_exam_review"
    if "final exam" in n or "exame final" in n:
        return "final_exam"
    if "extra practice" in n or "pratica extra" in n or "questionario de pratica extra" in n:
        return "extra_practice"
    if "honesty" in n or "honestidade" in n:
        return "honesty"
    if "plagiarism" in n or "plagio" in n:
        return "plagiarism_ai"
    if "syllabus" in n or "conteudo do curso" in n:
        return "syllabus"
    if "whatsapp participation" in n or "participacao no whatsapp" in n:
        return "whatsapp_participation"
    if "whatsapp" in n:
        return "whatsapp_quiz"
    if "checkpoint" in n:
        return "checkpoint"
    if "exam" in n or "exame" in n:
        return "exam"
    if "review" in n or "revisao" in n:
        return "review"
    if "lesson" in n or "licao" in n:
        return "lesson"
    if "quiz" in n or "questionario" in n:
        return "quiz"
    return "other"


def assessment_structure_key(title: str) -> tuple:
    week = WEEK_RE.search(title)
    lesson = LESSON_RE.search(title)
    unit = UNIT_RE.search(title)
    role = classify_assessment_role(title)
    return (
        role,
        int(week.group(1)) if week else None,
        int(lesson.group(1)) if lesson else None,
        int(unit.group(1)) if unit else None,
    )


def bank_structure_key(title: str) -> tuple:
    n = normalize_text(title)
    qnum = QNUM_RE.search(title)
    lesson = LESSON_RE.search(title)
    unit = UNIT_RE.search(title)
    role = "other"
    if "final exam review" in n or ("revisao" in n and "final" in n):
        role = "final_exam_review"
    elif "final exam" in n or "exame final" in n:
        role = "final_exam"
    elif "unit" in n or "unidade" in n:
        role = "unit_exam"
    elif lesson or re.match(r"^l\d+", n):
        role = "lesson_skill"
    return (
        role,
        int(lesson.group(1)) if lesson else None,
        int(unit.group(1)) if unit else None,
        int(qnum.group(1)) if qnum else None,
        tuple(sorted(set(re.findall(r"[a-z]{4,}|\d+(?:\.\d+)?", n)))[:12]),
    )


def numeric_fingerprint(text: str) -> tuple:
    """Language-agnostic numeric/formula tokens useful for math Q&A matching."""
    nums = re.findall(r"-?\d+(?:\.\d+)?", text or "")
    filtered = [n for n in nums if n not in {"0", "1", "-1"}]
    return tuple(sorted(filtered)[:40])


def _normalize_answer_token(value: str) -> str:
    text = html_lib.unescape(value or "").strip()
    text = strip_accents(text).lower()
    text = re.sub(r"\s+", " ", text)
    return text


def extract_answer_keys(qti_text: str) -> tuple:
    """
    Extract language-agnostic correct-answer signatures from QTI items.

    For each question item we keep:
      (question_type, frozenset of correct answer tokens)

    Tokens come from scoring conditions (varequal / numeric ranges) and from
    multiple-choice labels marked correct. This is the 'deeper' check beyond
    title pairing: EN and PT may word questions differently, but correct
    answers (18.7, choice id, formula result) should still match.
    """
    keys = []
    for item_match in re.finditer(r"<item\b[^>]*>.*?</item>", qti_text or "", re.I | re.S):
        item = item_match.group(0)
        qtype_match = re.search(
            r"<fieldlabel>\s*question_type\s*</fieldlabel>\s*<fieldentry>(.*?)</fieldentry>",
            item,
            re.I | re.S,
        )
        qtype = (qtype_match.group(1).strip() if qtype_match else "unknown").lower()

        answers = set()
        # Prefer conditions that award full credit.
        for cond in re.finditer(
            r"<respcondition\b[^>]*>.*?</respcondition>", item, re.I | re.S
        ):
            block = cond.group(0)
            if not re.search(
                r'<setvar[^>]*varname="SCORE"[^>]*>\s*100\s*</setvar>',
                block,
                re.I | re.S,
            ):
                continue
            for value in re.findall(r"<varequal\b[^>]*>(.*?)</varequal>", block, re.I | re.S):
                token = _normalize_answer_token(re.sub(r"<[^>]+>", "", value))
                if token:
                    answers.add(f"eq:{token}")
            gte = re.findall(r"<vargte\b[^>]*>(.*?)</vargte>", block, re.I | re.S)
            lte = re.findall(r"<varlte\b[^>]*>(.*?)</varlte>", block, re.I | re.S)
            for low, high in zip(gte, lte):
                answers.add(
                    f"range:{_normalize_answer_token(low)}..{_normalize_answer_token(high)}"
                )

        # Multiple choice / answers: labels with explicit correct metadata.
        for label in re.finditer(
            r"<response_label\b([^>]*)>(.*?)</response_label>", item, re.I | re.S
        ):
            attrs = label.group(1)
            body = label.group(2)
            ident_match = re.search(r'ident="([^"]+)"', attrs, re.I)
            if re.search(r'correct="yes"|rarea="ellipse"', attrs, re.I):
                token = ident_match.group(1) if ident_match else _normalize_answer_token(body)
                if token:
                    answers.add(f"choice:{_normalize_answer_token(token)}")

        if not answers:
            # Fallback: any varequal in the item (some QTI variants omit SCORE=100).
            for value in re.findall(r"<varequal\b[^>]*>(.*?)</varequal>", item, re.I | re.S):
                token = _normalize_answer_token(re.sub(r"<[^>]+>", "", value))
                if token:
                    answers.add(f"eq:{token}")

        if answers:
            keys.append((qtype, frozenset(answers)))

    return tuple(keys)


def answer_keys_compatible(en_keys: tuple, pt_keys: tuple) -> tuple:
    """
    Return (ok, detail).

    When PT consolidates multiple EN single-question banks, EN keys should
    appear as a subset of PT keys. When counts match, require equal multisets.
    """
    if not en_keys and not pt_keys:
        return True, "No extractable answer keys on either side."
    if not en_keys:
        return False, "EN bank has no extractable answer keys."
    if not pt_keys:
        return False, "PT bank has no extractable answer keys."

    en_set = set(en_keys)
    pt_set = set(pt_keys)
    if en_set == pt_set:
        return True, "Answer keys match."
    if en_set.issubset(pt_set):
        return True, "EN answer keys found inside PT bank (possible consolidation)."
    missing = en_set - pt_set
    return (
        False,
        f"{len(missing)} EN answer key(s) not found in PT "
        f"(EN {len(en_keys)} item key(s), PT {len(pt_keys)} item key(s)).",
    )


@dataclass
class ResourceItem:
    kind: str
    title: str
    path: str
    file_id: str = ""
    item_count: int = 0
    question_types: list = field(default_factory=list)
    sourcebank_refs: list = field(default_factory=list)
    fingerprint: tuple = field(default_factory=tuple)
    answer_keys: tuple = field(default_factory=tuple)
    structure_key: tuple = field(default_factory=tuple)
    translation_id: str = ""
    structure_metrics: dict = field(default_factory=dict)
    content_path: str = ""
    is_external_tool: bool = False
    raw_content: str = ""


@dataclass
class ParityFinding:
    severity: str  # high | medium | low | info
    category: str
    en_title: str
    pt_title: str
    message: str
    translation_id: str = ""


@dataclass
class ParityReport:
    en_code: str
    pt_code: str
    en_snapshot: str
    pt_snapshot: str
    findings: list
    stats: dict
    page_rows: list = field(default_factory=list)
    items_without_translation_id: list = field(default_factory=list)
    matching_mode: str = "legacy_heuristic"
    ai_qa_enabled: bool = False


def latest_extracted_dir(course_dir: str) -> Optional[str]:
    if not os.path.isdir(course_dir):
        return None
    extracted = [
        d
        for d in os.listdir(course_dir)
        if d.endswith("_extracted") and os.path.isdir(os.path.join(course_dir, d))
    ]
    if not extracted:
        return None
    extracted.sort(
        key=lambda d: ((m := re.search(r"\d{4}-\d{2}-\d{2}", d)) and m.group(0) or "", d),
        reverse=True,
    )
    return os.path.join(course_dir, extracted[0])


def load_pages(snapshot_dir: str) -> list:
    wiki = os.path.join(snapshot_dir, "wiki_content")
    items = []
    if not os.path.isdir(wiki):
        return items
    for name in sorted(os.listdir(wiki)):
        if not name.endswith(".html"):
            continue
        path = os.path.join(wiki, name)
        try:
            with open(path, encoding="utf-8", errors="ignore") as handle:
                content = handle.read()
        except OSError:
            content = ""
        title = extract_html_title_from_text(content, slug_from_filename(name))
        slug = slug_from_filename(name)
        norm_title = normalize_text(title)
        if slug == "setup-notes-and-course-settings" or (
            "setup notes" in norm_title and "course settings" in norm_title
        ):
            continue
        tid = _body_translation_id(content)
        metrics = extract_html_structure(content)
        items.append(
            ResourceItem(
                kind="page",
                title=title,
                path=path,
                file_id=slug,
                structure_key=(slug,),
                translation_id=tid,
                structure_metrics=metrics,
                content_path=path,
            )
        )
    return items


def load_syllabus(snapshot_dir: str, include_untagged: bool = False) -> list:
    syllabus_path = os.path.join(snapshot_dir, "course_settings", "syllabus.html")
    if not os.path.isfile(syllabus_path):
        return []
    try:
        with open(syllabus_path, encoding="utf-8", errors="ignore") as handle:
            content = handle.read()
    except OSError:
        return []
    tid = _body_translation_id(content)
    if not tid and not include_untagged:
        return []
    title = extract_html_title_from_text(content, "Syllabus")
    return [
        ResourceItem(
            kind="syllabus",
            title=title,
            path=syllabus_path,
            file_id="syllabus",
            structure_key=("syllabus",),
            translation_id=tid,
            structure_metrics=extract_html_structure(content),
        )
    ]


def load_discussions(snapshot_dir: str, include_untagged: bool = False) -> list:
    items = []
    if not os.path.isdir(snapshot_dir):
        return items
    for name in sorted(os.listdir(snapshot_dir)):
        if not name.endswith(".xml") or name == "imsmanifest.xml":
            continue
        path = os.path.join(snapshot_dir, name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8", errors="ignore") as handle:
                text = handle.read()
        except OSError:
            continue
        # Match actual <topic> discussion/announcement XMLs only — ignore
        # Canvas companion <topicMeta> metadata sidecars, which carry no body
        # HTML or TranslationID.
        if not re.search(r"<topic(?:\s|>)", text, re.I):
            continue
        text_m = re.search(r"<text\b[^>]*>(.*?)</text>", text, re.I | re.S)
        inner_html = html_lib.unescape(text_m.group(1)) if text_m else ""
        tid = _body_translation_id(inner_html) or extract_translation_id(text)
        if not tid and not include_untagged:
            continue
        title_match = re.search(r"<title>(.*?)</title>", text, re.I | re.S)
        title = html_lib.unescape(title_match.group(1).strip()) if title_match else slug_from_filename(name)
        items.append(
            ResourceItem(
                kind="discussion",
                title=title,
                path=path,
                file_id=slug_from_filename(name),
                structure_key=assessment_structure_key(title),
                translation_id=tid,
                structure_metrics=extract_html_structure(inner_html) if inner_html else {},
            )
        )
    return items


def load_quizzes(snapshot_dir: str) -> list:
    items = []
    if not os.path.isdir(snapshot_dir):
        return items
    for name in sorted(os.listdir(snapshot_dir)):
        meta = os.path.join(snapshot_dir, name, "assessment_meta.xml")
        if not os.path.isfile(meta):
            continue
        with open(meta, encoding="utf-8", errors="ignore") as handle:
            text = handle.read()
        match = re.search(r"<title>(.*?)</title>", text, re.I | re.S)
        title = html_lib.unescape(match.group(1).strip()) if match else name
        desc_m = re.search(r"<description\b[^>]*>(.*?)</description>", text, re.I | re.S)
        desc_html = html_lib.unescape(desc_m.group(1)) if desc_m else ""
        tid = _body_translation_id(desc_html) or extract_translation_id(text)
        qti_path = os.path.join(snapshot_dir, "non_cc_assessments", f"{name}.xml.qti")
        refs = []
        if os.path.isfile(qti_path):
            with open(qti_path, encoding="utf-8", errors="ignore") as handle:
                qti = handle.read()
            refs = re.findall(r"<sourcebank_ref>(.*?)</sourcebank_ref>", qti)
            if not tid:
                tid = extract_translation_id(qti)
        items.append(
            ResourceItem(
                kind="quiz",
                title=title,
                path=meta,
                file_id=name,
                sourcebank_refs=refs,
                structure_key=assessment_structure_key(title),
                translation_id=tid,
                structure_metrics=extract_html_structure(desc_html) if desc_html else {},
            )
        )
    return items


def load_assignments(snapshot_dir: str) -> list:
    items = []
    if not os.path.isdir(snapshot_dir):
        return items
    for name in sorted(os.listdir(snapshot_dir)):
        item_dir = os.path.join(snapshot_dir, name)
        settings = os.path.join(item_dir, "assignment_settings.xml")
        if not os.path.isfile(settings):
            continue
        with open(settings, encoding="utf-8", errors="ignore") as handle:
            text = handle.read()
        match = re.search(r"<title>(.*?)</title>", text, re.I | re.S)
        title = html_lib.unescape(match.group(1).strip()) if match else name
        if "do not publish" in title.lower() or "quality assurance" in title.lower():
            continue
        tid = extract_translation_id(text)
        metrics = {}
        html_content_path = settings
        # Canvas IMSCC exports store assignment body HTML alongside assignment_settings.xml
        if os.path.isdir(item_dir):
            for child in sorted(os.listdir(item_dir)):
                if child.endswith(".html"):
                    html_path = os.path.join(item_dir, child)
                    try:
                        with open(html_path, encoding="utf-8", errors="ignore") as h_file:
                            html_content = h_file.read()
                    except OSError:
                        continue
                    html_content_path = html_path
                    body_tid = _body_translation_id(html_content)
                    if body_tid:
                        tid = body_tid
                    if not metrics:
                        metrics = extract_html_structure(html_content)
                    break
        is_external_tool = bool(
            re.search(r"<submission_types>[^<]*external_tool[^<]*</submission_types>", text, re.I)
        )
        items.append(
            ResourceItem(
                kind="assignment",
                title=title,
                path=settings,
                file_id=name,
                structure_key=assessment_structure_key(title),
                translation_id=tid,
                structure_metrics=metrics,
                content_path=html_content_path,
                is_external_tool=is_external_tool,
            )
        )
    return items


def load_question_banks(snapshot_dir: str) -> list:
    folder = os.path.join(snapshot_dir, "non_cc_assessments")
    items = []
    if not os.path.isdir(folder):
        return items
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".xml.qti"):
            continue
        path = os.path.join(folder, name)
        with open(path, encoding="utf-8", errors="ignore") as handle:
            text = handle.read()
        if "<objectbank" not in text:
            continue
        title_match = re.search(
            r"bank_title</fieldlabel>\s*<fieldentry>(.*?)</fieldentry>",
            text,
            re.I | re.S,
        )
        title = html_lib.unescape(title_match.group(1).strip()) if title_match else name
        norm_title = normalize_text(title)
        if (
            "unfiled questions" in norm_title
            or "perguntas nao arquivadas" in norm_title
            or "questoes nao arquivadas" in norm_title
        ):
            continue
        tid = extract_translation_id(text)
        clean_title = TRANSLATION_ID_RE.sub("", title).strip() or title
        qtypes = [
            q.strip()
            for q in re.findall(
                r"<fieldlabel>\s*question_type\s*</fieldlabel>\s*<fieldentry>(.*?)</fieldentry>",
                text,
                re.I | re.S,
            )
        ]
        item_count = len(re.findall(r"<item[\s>]", text))
        file_id = name.replace(".xml.qti", "")
        items.append(
            ResourceItem(
                kind="question_bank",
                title=clean_title,
                path=path,
                file_id=file_id,
                item_count=item_count,
                question_types=qtypes,
                fingerprint=numeric_fingerprint(text),
                answer_keys=extract_answer_keys(text),
                structure_key=bank_structure_key(clean_title),
                translation_id=tid,
                content_path=path,
            )
        )
    return items


def load_rubrics(snapshot_dir: str, include_untagged: bool = False) -> list:
    """Load Canvas Rubrics from course_settings/rubrics.xml (tagged only by default)."""
    items = []
    rubrics_path = os.path.join(snapshot_dir, "course_settings", "rubrics.xml")
    if not os.path.isfile(rubrics_path):
        return items
    try:
        with open(rubrics_path, encoding="utf-8", errors="ignore") as handle:
            text = handle.read()
    except OSError:
        return items

    for match in re.finditer(r"<rubric\b([^>]*)>(.*?)</rubric>", text, re.I | re.S):
        attrs, body = match.group(1), match.group(2)
        full_block = match.group(0)
        tid = extract_translation_id(body)
        if not tid and not include_untagged:
            continue
        id_m = re.search(r'identifier="([^"]+)"', attrs, re.I)
        file_id = id_m.group(1).strip() if id_m else ""
        title_m = re.search(r"<title>(.*?)</title>", body, re.I | re.S)
        raw_title = html_lib.unescape(title_m.group(1).strip()) if title_m else (file_id or "Rubric")
        clean_title = re.sub(
            r"\s*[—–-]?\s*TranslationID\s*:\s*[A-Za-z0-9][A-Za-z0-9\-_]*",
            "",
            raw_title,
            flags=re.I,
        ).strip() or raw_title
        pts_m = re.search(r"<points_possible>(.*?)</points_possible>", body, re.I | re.S)
        points_possible = pts_m.group(1).strip() if pts_m else ""
        criteria_count = len(re.findall(r"<criterion\b", body, re.I))
        items.append(
            ResourceItem(
                kind="rubric",
                title=clean_title,
                path=rubrics_path,
                file_id=file_id,
                item_count=criteria_count,
                structure_key=assessment_structure_key(clean_title),
                translation_id=tid,
                structure_metrics={
                    "criteria_count": criteria_count,
                    "points_possible": points_possible,
                },
                raw_content=full_block,
            )
        )
    return items


def pair_by_translation_id(en_items: list, pt_items: list) -> dict:
    """
    Deterministic primary pairing using canonical TranslationID.

    Returns a dictionary containing:
      - matched: list of (en_item, pt_item) pairs matched by TranslationID
      - missing_en: EN items that have a TranslationID absent from PT
      - extra_pt: PT items that have a TranslationID absent from EN
      - en_without_tid: EN items lacking a TranslationID
      - pt_without_tid: PT items lacking a TranslationID
      - duplicate_en: dict[tid -> list[ResourceItem]] for duplicate EN IDs
      - duplicate_pt: dict[tid -> list[ResourceItem]] for duplicate PT IDs
    """
    en_by_tid = defaultdict(list)
    pt_by_tid = defaultdict(list)
    en_without_tid = []
    pt_without_tid = []

    for item in en_items:
        if item.translation_id:
            en_by_tid[item.translation_id].append(item)
        else:
            en_without_tid.append(item)

    for item in pt_items:
        if item.translation_id:
            pt_by_tid[item.translation_id].append(item)
        else:
            pt_without_tid.append(item)

    duplicate_en = {tid: grp for tid, grp in en_by_tid.items() if len(grp) > 1}
    duplicate_pt = {tid: grp for tid, grp in pt_by_tid.items() if len(grp) > 1}

    matched = []
    missing_en = []
    extra_pt = []

    for tid, en_grp in en_by_tid.items():
        pt_grp = pt_by_tid.get(tid, [])
        pair_count = min(len(en_grp), len(pt_grp))
        for idx in range(pair_count):
            matched.append((en_grp[idx], pt_grp[idx]))
        if len(en_grp) > pair_count:
            missing_en.extend(en_grp[pair_count:])

    for tid, pt_grp in pt_by_tid.items():
        en_grp = en_by_tid.get(tid, [])
        if len(pt_grp) > len(en_grp):
            extra_pt.extend(pt_grp[len(en_grp):])

    return {
        "matched": matched,
        "missing_en": missing_en,
        "extra_pt": extra_pt,
        "en_without_tid": en_without_tid,
        "pt_without_tid": pt_without_tid,
        "duplicate_en": duplicate_en,
        "duplicate_pt": duplicate_pt,
    }


def pair_by_structure(en_items: list, pt_items: list) -> tuple:
    """Greedy 1:1 pairing by TranslationID first, then structure_key fallback."""
    tid_res = pair_by_translation_id(en_items, pt_items)
    matched = list(tid_res["matched"])
    unmatched_en = list(tid_res["missing_en"])
    unmatched_pt = list(tid_res["extra_pt"])

    rem_en = tid_res["en_without_tid"]
    rem_pt = tid_res["pt_without_tid"]

    pt_by_key = defaultdict(list)
    for item in rem_pt:
        pt_by_key[item.structure_key].append(item)

    used_pt = set()

    for en in rem_en:
        candidates = [
            p for p in pt_by_key.get(en.structure_key, []) if id(p) not in used_pt
        ]
        if len(candidates) == 1:
            matched.append((en, candidates[0]))
            used_pt.add(id(candidates[0]))
        elif len(candidates) > 1:
            en_tokens = set(normalize_text(en.title).split())
            best = max(
                candidates,
                key=lambda p: len(en_tokens & set(normalize_text(p.title).split())),
            )
            matched.append((en, best))
            used_pt.add(id(best))
        else:
            unmatched_en.append(en)

    unmatched_pt.extend(p for p in rem_pt if id(p) not in used_pt)
    return matched, unmatched_en, unmatched_pt


def pair_pages(en_pages: list, pt_pages: list) -> tuple:
    """
    Pair EN and PT pages primarily by TranslationID, falling back to
    KNOWN_PAGE_PAIRS / identical filename slugs for pages without IDs.
    """
    tid_res = pair_by_translation_id(en_pages, pt_pages)
    matched = list(tid_res["matched"])
    unmatched_en = list(tid_res["missing_en"])
    unmatched_pt = list(tid_res["extra_pt"])

    rem_en = tid_res["en_without_tid"]
    rem_pt = tid_res["pt_without_tid"]

    pt_by_slug = {p.file_id: p for p in rem_pt}
    used = set()

    for en in rem_en:
        pt_slug = KNOWN_PAGE_PAIRS.get(en.file_id)
        if pt_slug and pt_slug in pt_by_slug and pt_slug not in used:
            matched.append((en, pt_by_slug[pt_slug]))
            used.add(pt_slug)
            continue
        if en.file_id in pt_by_slug and en.file_id not in used:
            matched.append((en, pt_by_slug[en.file_id]))
            used.add(en.file_id)
            continue
        unmatched_en.append(en)

    unmatched_pt.extend(p for p in rem_pt if p.file_id not in used)
    return matched, unmatched_en, unmatched_pt


def pair_question_banks(en_banks: list, pt_banks: list) -> tuple:
    """
    Match question banks by TranslationID first, then by structure key
    (role/lesson/unit/Q#), then by numeric fingerprint.
    """
    tid_res = pair_by_translation_id(en_banks, pt_banks)
    matched = list(tid_res["matched"])
    missing_with_tid = list(tid_res["missing_en"])
    extra_with_tid = list(tid_res["extra_pt"])

    struct_matched, unmatched_en, unmatched_pt = pair_by_structure(
        tid_res["en_without_tid"], tid_res["pt_without_tid"]
    )
    matched.extend(struct_matched)

    still_unmatched_en = list(missing_with_tid)
    pt_pool = list(unmatched_pt)
    for en in unmatched_en:
        if not en.fingerprint:
            still_unmatched_en.append(en)
            continue
        best = None
        best_score = 0
        for pt in pt_pool:
            if not pt.fingerprint:
                continue
            shared = len(set(en.fingerprint) & set(pt.fingerprint))
            type_ok = (
                not en.question_types
                or not pt.question_types
                or bool(set(en.question_types) & set(pt.question_types))
            )
            if type_ok and shared > best_score and shared >= 3:
                best_score = shared
                best = pt
        if best is not None:
            matched.append((en, best))
            pt_pool.remove(best)
        else:
            still_unmatched_en.append(en)

    return matched, still_unmatched_en, extra_with_tid + pt_pool


def _bank_consolidation_note(en_code: str) -> str:
    """Courses known to consolidate EN single-question banks into fewer PT banks."""
    if en_code.upper() in {"MATH108X"}:
        return (
            f" For {en_code}, EN uses many single-question banks while PT "
            "consolidates them — confirm the question/answer exists inside "
            "a consolidated PT bank or quiz."
        )
    return ""


def _check_html_structural_drift(en: ResourceItem, pt: ResourceItem, category: str) -> list:
    """Compare language-agnostic HTML structure between a matched EN/PT pair."""
    en_m = en.structure_metrics or {}
    pt_m = pt.structure_metrics or {}
    if not en_m or not pt_m:
        return []

    tid = en.translation_id or pt.translation_id
    drift_findings = []

    en_iframes = int(en_m.get("iframe_count", 0))
    pt_iframes = int(pt_m.get("iframe_count", 0))
    if en_iframes != pt_iframes:
        drift_findings.append(
            ParityFinding(
                "high",
                category,
                en.title,
                pt.title,
                f"Embedded media/iframe count differs (EN {en_iframes} vs PT {pt_iframes}).",
                translation_id=tid,
            )
        )

    en_headings = int(en_m.get("heading_count", 0))
    pt_headings = int(pt_m.get("heading_count", 0))
    if en_headings != pt_headings:
        drift_findings.append(
            ParityFinding(
                "medium",
                category,
                en.title,
                pt.title,
                f"Section heading count differs (EN {en_headings} vs PT {pt_headings}). Check for missing or extra sections.",
                translation_id=tid,
            )
        )

    en_links = int(en_m.get("link_count", 0))
    pt_links = int(pt_m.get("link_count", 0))
    if en_links != pt_links:
        drift_findings.append(
            ParityFinding(
                "medium",
                category,
                en.title,
                pt.title,
                f"Link count differs (EN {en_links} vs PT {pt_links}).",
                translation_id=tid,
            )
        )

    en_tables = int(en_m.get("table_count", 0))
    pt_tables = int(pt_m.get("table_count", 0))
    if en_tables != pt_tables:
        drift_findings.append(
            ParityFinding(
                "medium",
                category,
                en.title,
                pt.title,
                f"Table count differs (EN {en_tables} vs PT {pt_tables}).",
                translation_id=tid,
            )
        )

    en_imgs = int(en_m.get("image_count", 0))
    pt_imgs = int(pt_m.get("image_count", 0))
    if en_imgs != pt_imgs:
        drift_findings.append(
            ParityFinding(
                "low",
                category,
                en.title,
                pt.title,
                f"Image count differs (EN {en_imgs} vs PT {pt_imgs}).",
                translation_id=tid,
            )
        )

    return drift_findings


def _emit_duplicate_id_findings(findings: list, category: str, tid_res: dict) -> None:
    for tid, group in tid_res["duplicate_en"].items():
        titles = ", ".join(item.title for item in group[:3])
        findings.append(
            ParityFinding(
                "medium",
                category,
                titles,
                "",
                f"Duplicate TranslationID {tid} found on {len(group)} EN items.",
                translation_id=tid,
            )
        )
    for tid, group in tid_res["duplicate_pt"].items():
        titles = ", ".join(item.title for item in group[:3])
        findings.append(
            ParityFinding(
                "medium",
                category,
                "",
                titles,
                f"Duplicate TranslationID {tid} found on {len(group)} PT items.",
                translation_id=tid,
            )
        )


def _read_text_file(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="ignore") as handle:
            return handle.read()
    except OSError:
        return ""


def _discrepancy_severity(discrepancy_type: str) -> str:
    if discrepancy_type in {"Missing", "Different Content"}:
        return "high"
    return "medium"


def extract_course_url_from_snapshot(snapshot_dir: str) -> str:
    """
    Extract the authoritative Canvas course URL (https://<domain>/courses/<id>)
    from course_settings/context.xml inside an extracted IMSCC snapshot.
    """
    if not snapshot_dir:
        return ""
    context_path = os.path.join(snapshot_dir, "course_settings", "context.xml")
    if not os.path.isfile(context_path):
        return ""
    try:
        with open(context_path, encoding="utf-8", errors="ignore") as handle:
            text = handle.read()
    except OSError:
        return ""
    cid_m = re.search(r"<course_id>\s*(\d+)\s*</course_id>", text, re.I)
    dom_m = re.search(r"<canvas_domain>\s*([^<\s]+)\s*</canvas_domain>", text, re.I)
    if not cid_m or not dom_m:
        return ""
    domain = dom_m.group(1).strip().rstrip("/")
    if not domain.startswith(("http://", "https://")):
        domain = f"https://{domain}"
    return f"{domain}/courses/{cid_m.group(1).strip()}"


def _fetch_canvas_item_urls(course_url: str) -> dict:
    """
    Fetch exact Canvas html_url mappings for assignments, discussions, and quizzes
    in a single course when CANVAS_API_KEY is available. Returns {} on any error.
    """
    base_url = (course_url or "").strip().rstrip("/")
    if not base_url.startswith(("http://", "https://")):
        return {}
    api_key = os.getenv("CANVAS_API_KEY")
    if not api_key:
        return {}
    match = re.match(r"^(https?://[^/]+)/courses/(\d+)", base_url, re.I)
    if not match:
        return {}
    host, course_id = match.group(1), match.group(2)

    try:
        import requests
    except ImportError:
        return {}

    headers = {"Authorization": f"Bearer {api_key}"}
    url_map = {"page": {}, "assignment": {}, "discussion": {}, "quiz": {}, "rubric": {}}
    endpoints = [
        ("page", f"{host}/api/v1/courses/{course_id}/pages?per_page=100", "title", "body"),
        ("assignment", f"{host}/api/v1/courses/{course_id}/assignments?per_page=100", "name", "description"),
        ("discussion", f"{host}/api/v1/courses/{course_id}/discussion_topics?per_page=100", "title", "message"),
        ("quiz", f"{host}/api/v1/courses/{course_id}/quizzes?per_page=100", "title", "description"),
        ("rubric", f"{host}/api/v1/courses/{course_id}/rubrics?per_page=100", "title", ""),
    ]
    for kind, endpoint, title_field, body_field in endpoints:
        try:
            resp = requests.get(endpoint, headers=headers, timeout=10)
            if resp.status_code != 200:
                continue
            data = resp.json()
            if not isinstance(data, list):
                continue
            for entry in data:
                if not isinstance(entry, dict):
                    continue
                t = entry.get(title_field) or entry.get("title") or entry.get("name") or ""
                html_url = entry.get("html_url") or ""
                if not html_url and kind == "page" and entry.get("url"):
                    html_url = f"{base_url}/pages/{entry['url']}"
                elif not html_url and kind == "rubric" and entry.get("id"):
                    html_url = f"{base_url}/rubrics/{entry['id']}"
                if not html_url:
                    continue
                if kind == "page" and entry.get("url"):
                    url_map["page"][f"slug:{str(entry['url']).strip()}"] = html_url
                body_text = str(entry.get(body_field) or "") if body_field else ""
                tid = ""
                if body_text:
                    tid = _body_translation_id(body_text) or extract_translation_id(body_text)
                if not tid and t:
                    tid = extract_translation_id(t)
                if tid:
                    url_map[kind][f"tid:{tid}"] = html_url
                if t:
                    norm_t = normalize_text(t)
                    if norm_t:
                        if not tid:
                            url_map[kind].setdefault(f"untagged:{norm_t}", html_url)
                        # Prefer tagged entry or first entry so an untagged duplicate
                        # never overwrites a tagged item with the same title.
                        if tid or norm_t not in url_map[kind]:
                            url_map[kind][norm_t] = html_url
                    if kind == "rubric":
                        clean_t = re.sub(
                            r"\s*[—–-]?\s*TranslationID\s*:\s*[A-Za-z0-9][A-Za-z0-9\-_]*",
                            "",
                            t,
                            flags=re.I,
                        ).strip()
                        if clean_t:
                            norm_clean = normalize_text(clean_t)
                            if norm_clean and (tid or norm_clean not in url_map[kind]):
                                url_map[kind][norm_clean] = html_url
        except Exception:
            continue
    return url_map


def build_canvas_item_url(course_url: str, item: Optional[ResourceItem], api_url_map: Optional[dict] = None) -> str:
    """Resolve the live Canvas URL for a course item (Page, Syllabus, Assignment, Discussion, Quiz, Question Bank, Rubric)."""
    base_url = (course_url or "").strip().rstrip("/")
    if not base_url.startswith(("http://", "https://")) or item is None:
        return ""

    kind = (item.kind or "").lower()
    if kind == "page":
        page_map = (api_url_map or {}).get("page") or {}
        if item.file_id and f"slug:{item.file_id}" in page_map:
            return page_map[f"slug:{item.file_id}"]
        if item.translation_id and f"tid:{item.translation_id}" in page_map:
            return page_map[f"tid:{item.translation_id}"]
        if item.file_id:
            return f"{base_url}/pages/{item.file_id}"
        norm_t = normalize_text(item.title)
        exact = page_map.get(f"untagged:{norm_t}") or page_map.get(norm_t)
        if exact:
            return exact
        return f"{base_url}/pages"
    if kind == "syllabus":
        return f"{base_url}/assignments/syllabus"
    if kind in {"assignment", "discussion", "quiz"}:
        if api_url_map:
            kind_map = api_url_map.get(kind) or {}
            norm_t = normalize_text(item.title)
            exact = None
            if item.translation_id and f"tid:{item.translation_id}" in kind_map:
                exact = kind_map[f"tid:{item.translation_id}"]
            elif not item.translation_id and f"untagged:{norm_t}" in kind_map:
                exact = kind_map[f"untagged:{norm_t}"]
            else:
                exact = kind_map.get(norm_t)
            if exact:
                if (
                    kind == "assignment"
                    and item.is_external_tool
                    and re.search(r"/assignments/\d+$", exact.rstrip("/"), re.I)
                ):
                    return f"{exact.rstrip('/')}/edit"
                return exact
        fallback_paths = {
            "assignment": "assignments",
            "discussion": "discussion_topics",
            "quiz": "quizzes",
        }
        return f"{base_url}/{fallback_paths[kind]}"
    if kind == "question_bank":
        return f"{base_url}/question_banks"
    if kind == "rubric":
        if api_url_map:
            rubric_map = api_url_map.get("rubric") or {}
            norm_t = normalize_text(item.title)
            if item.translation_id and f"tid:{item.translation_id}" in rubric_map:
                return rubric_map[f"tid:{item.translation_id}"]
            if not item.translation_id and f"untagged:{norm_t}" in rubric_map:
                return rubric_map[f"untagged:{norm_t}"]
            exact = rubric_map.get(norm_t)
            if exact:
                return exact
        return f"{base_url}/rubrics"
    return base_url


def _run_ai_qa_on_pairs(
    pairs: list,
    ai_auditor: Optional[Callable] = None,
    *,
    en_code: str = "",
    parity_state: Optional[dict] = None,
    report_date: Optional[str] = None,
) -> dict:
    """
    Run Gemini Localization QA across matched (en, pt) Canvas item pairs concurrently.
    When ``parity_state`` is provided, unchanged EN/PT item pairs reuse cached AI
    discrepancies so Discrepancy IDs remain 100% stable across weeks.
    Returns a mapping from id(en) -> QA result dict.
    """
    if not pairs:
        return {}

    from parity_tracker import (
        ai_cache_key,
        content_pair_hash,
        get_cached_ai_qa,
        store_cached_ai_qa,
    )

    results = {}
    to_audit = []
    for en, pt in pairs:
        tid = en.translation_id or pt.translation_id
        en_content = en.raw_content or _read_text_file(en.content_path or en.path)
        pt_content = pt.raw_content or _read_text_file(pt.content_path or pt.path)
        cache_k = ai_cache_key(en_code, en.kind, tid, en.title, pt.title) if parity_state is not None else ""
        pair_hash = content_pair_hash(en_content, pt_content) if parity_state is not None else ""
        if parity_state is not None:
            cached = get_cached_ai_qa(parity_state, cache_k, pair_hash)
            if cached is not None:
                results[id(en)] = cached
                continue
        to_audit.append((en, pt, tid, en_content, pt_content, cache_k, pair_hash))

    if not to_audit:
        return results

    if ai_auditor is None:
        from ai_summarizer import audit_page_localization_parity
        ai_auditor = audit_page_localization_parity

    def _audit_one(entry):
        en, pt, tid, en_content, pt_content, cache_k, pair_hash = entry
        try:
            res = ai_auditor(
                en_html=en_content,
                pt_html=pt_content,
                en_title=en.title,
                pt_title=pt.title,
                translation_id=tid,
                item_kind=en.kind,
            )
        except TypeError:
            # Backwards compatibility for test mocks without item_kind parameter
            res = ai_auditor(
                en_html=en_content,
                pt_html=pt_content,
                en_title=en.title,
                pt_title=pt.title,
                translation_id=tid,
            )
        return id(en), cache_k, pair_hash, res

    max_workers = min(8, len(to_audit))
    if max_workers <= 1:
        for entry in to_audit:
            key, cache_k, pair_hash, res = _audit_one(entry)
            results[key] = res
            if parity_state is not None:
                store_cached_ai_qa(parity_state, cache_k, pair_hash, res, report_date=report_date)
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            for key, cache_k, pair_hash, res in executor.map(_audit_one, to_audit):
                results[key] = res
                if parity_state is not None:
                    store_cached_ai_qa(parity_state, cache_k, pair_hash, res, report_date=report_date)
    return results


def compare_snapshots(
    en_code: str,
    en_snapshot: str,
    pt_code: str,
    pt_snapshot: str,
    use_ai: bool = False,
    ai_auditor: Optional[Callable] = None,
    en_course_url: str = "",
    pt_course_url: str = "",
    resolve_canvas_urls: bool = False,
    parity_state: Optional[dict] = None,
    report_date: Optional[str] = None,
) -> ParityReport:
    findings = []
    page_rows = []

    en_pages = load_pages(en_snapshot)
    pt_pages = load_pages(pt_snapshot)
    en_syllabus = load_syllabus(en_snapshot)
    pt_syllabus = load_syllabus(pt_snapshot)
    en_discussions = load_discussions(en_snapshot)
    pt_discussions = load_discussions(pt_snapshot)
    en_quizzes = load_quizzes(en_snapshot)
    pt_quizzes = load_quizzes(pt_snapshot)
    en_assignments = load_assignments(en_snapshot)
    pt_assignments = load_assignments(pt_snapshot)
    en_banks = load_question_banks(en_snapshot)
    pt_banks = load_question_banks(pt_snapshot)
    en_rubrics = load_rubrics(en_snapshot)
    pt_rubrics = load_rubrics(pt_snapshot)

    # Determine whether this course pair uses TranslationIDs
    all_en = en_pages + en_syllabus + en_discussions + en_quizzes + en_assignments + en_banks + en_rubrics
    all_pt = pt_pages + pt_syllabus + pt_discussions + pt_quizzes + pt_assignments + pt_banks + pt_rubrics
    pages_with_tid_en = sum(1 for p in en_pages if p.translation_id)
    pages_with_tid_pt = sum(1 for p in pt_pages if p.translation_id)
    total_with_tid = sum(1 for i in all_en + all_pt if i.translation_id)
    total_items = len(all_en) + len(all_pt)

    pages_use_tid = (pages_with_tid_en + pages_with_tid_pt) > 0
    if total_with_tid == 0:
        matching_mode = "legacy_heuristic"
    elif total_items > 0 and (pages_with_tid_en == len(en_pages) and pages_with_tid_pt == len(pt_pages)):
        matching_mode = "translation_id"
    else:
        matching_mode = "mixed"

    # --- Pages ---
    page_tid_res = pair_by_translation_id(en_pages, pt_pages)
    _emit_duplicate_id_findings(findings, "pages", page_tid_res)

    pages_missing_tid_count = 0
    if pages_use_tid:
        for en in page_tid_res["en_without_tid"]:
            pages_missing_tid_count += 1
            findings.append(
                ParityFinding(
                    "medium",
                    "pages",
                    en.title,
                    "",
                    f"Canonical EN page is missing a TranslationID (slug: {en.file_id}).",
                )
            )
        for pt in page_tid_res["pt_without_tid"]:
            pages_missing_tid_count += 1
            findings.append(
                ParityFinding(
                    "medium",
                    "pages",
                    "",
                    pt.title,
                    f"PT page is missing a TranslationID (slug: {pt.file_id}).",
                )
            )

    page_matched, page_missing, page_extra = pair_pages(en_pages, pt_pages)
    syl_matched, syl_missing, syl_extra = pair_by_structure(en_syllabus, pt_syllabus)
    disc_matched, disc_missing, disc_extra = pair_by_structure(en_discussions, pt_discussions)
    quiz_matched, quiz_missing, quiz_extra = pair_by_structure(en_quizzes, pt_quizzes)
    asg_matched, asg_missing, asg_extra = pair_by_structure(en_assignments, pt_assignments)
    bank_matched, bank_missing, bank_extra = pair_question_banks(en_banks, pt_banks)
    rubric_matched, rubric_missing, rubric_extra = pair_by_structure(en_rubrics, pt_rubrics)

    en_ctx_url = extract_course_url_from_snapshot(en_snapshot)
    pt_ctx_url = extract_course_url_from_snapshot(pt_snapshot)
    resolved_en_course_url = en_ctx_url or en_course_url
    # If an offline-translated PT IMSCC still carries the EN course's context.xml,
    # prefer an explicit pt_course_url when it points to a distinct PT course.
    if pt_ctx_url and pt_ctx_url == en_ctx_url and pt_course_url and pt_course_url.rstrip("/") != en_ctx_url.rstrip("/"):
        resolved_pt_course_url = pt_course_url
    else:
        resolved_pt_course_url = pt_ctx_url or pt_course_url

    en_api_urls = _fetch_canvas_item_urls(resolved_en_course_url) if (resolve_canvas_urls and resolved_en_course_url) else {}
    pt_api_urls = _fetch_canvas_item_urls(resolved_pt_course_url) if (resolve_canvas_urls and resolved_pt_course_url) else {}

    def _en_url(item: Optional[ResourceItem]) -> str:
        return build_canvas_item_url(resolved_en_course_url, item, en_api_urls)

    def _pt_url(item: Optional[ResourceItem]) -> str:
        return build_canvas_item_url(resolved_pt_course_url, item, pt_api_urls)

    # Audit ALL matched Canvas items containing a TranslationID (plus matched pages) with Gemini QA
    ai_targets = []
    if use_ai:
        for en, pt in page_matched:
            ai_targets.append((en, pt))
        for grp in (syl_matched, asg_matched, disc_matched, quiz_matched, bank_matched, rubric_matched):
            for en, pt in grp:
                if en.translation_id or pt.translation_id:
                    ai_targets.append((en, pt))
    ai_results_by_en = (
        _run_ai_qa_on_pairs(
            ai_targets,
            ai_auditor=ai_auditor,
            en_code=en_code,
            parity_state=parity_state,
            report_date=report_date,
        )
        if ai_targets
        else {}
    )

    structural_drift_count = 0
    ai_pages_checked = 0
    ai_discrepancies_total = 0

    def _record_ai_matched_row(category: str, en: ResourceItem, pt: ResourceItem) -> bool:
        nonlocal ai_pages_checked, ai_discrepancies_total, structural_drift_count
        qa = ai_results_by_en.get(id(en))
        if not (qa and qa.get("ai_checked")):
            return False
        tid = en.translation_id or pt.translation_id
        en_m = en.structure_metrics or {}
        pt_m = pt.structure_metrics or {}
        ai_pages_checked += 1
        discrepancies = qa.get("discrepancies") or []
        if discrepancies:
            ai_discrepancies_total += len(discrepancies)
            structural_drift_count += len(discrepancies)
            for disc in discrepancies:
                d_type = disc.get("discrepancy_type", "Different Content")
                loc = disc.get("location", "Content")
                desc = disc.get("description", "")
                findings.append(
                    ParityFinding(
                        _discrepancy_severity(d_type),
                        category,
                        en.title,
                        pt.title,
                        f"[{d_type}] {loc}: {desc}",
                        translation_id=tid,
                    )
                )
            detail_msg = qa.get("summary") or f"{len(discrepancies)} localization discrepancy(ies) found."
            row_status = "drift"
        else:
            detail_msg = qa.get("summary") or (
                "Comparison complete: The Portuguese translation perfectly matches the English canon."
            )
            findings.append(
                ParityFinding(
                    "info",
                    category,
                    en.title,
                    pt.title,
                    detail_msg,
                    translation_id=tid,
                )
            )
            row_status = "aligned"

        page_rows.append(
            {
                "category": en.kind,
                "translation_id": tid,
                "en_title": en.title,
                "pt_title": pt.title,
                "en_url": _en_url(en),
                "pt_url": _pt_url(pt),
                "status": row_status,
                "detail": detail_msg,
                "ai_checked": True,
                "discrepancies": discrepancies,
                "en_headings": en_m.get("heading_count", 0),
                "pt_headings": pt_m.get("heading_count", 0),
                "en_links": en_m.get("link_count", 0),
                "pt_links": pt_m.get("link_count", 0),
                "en_words": en_m.get("word_count", 0),
                "pt_words": pt_m.get("word_count", 0),
            }
        )
        return True

    # --- Pages ---
    for en in page_missing:
        id_note = f"TranslationID: {en.translation_id}" if en.translation_id else f"slug: {en.file_id}"
        findings.append(
            ParityFinding(
                "high",
                "pages",
                en.title,
                "",
                f"EN page is missing in PT ({id_note}). Course Designers should add the PT equivalent.",
                translation_id=en.translation_id,
            )
        )
        en_m = en.structure_metrics or {}
        page_rows.append(
            {
                "category": "page",
                "translation_id": en.translation_id,
                "en_title": en.title,
                "pt_title": "",
                "en_url": _en_url(en),
                "pt_url": "",
                "status": "missing_pt",
                "detail": f"Missing in PT ({id_note})",
                "ai_checked": False,
                "discrepancies": [],
                "en_headings": en_m.get("heading_count", 0),
                "pt_headings": 0,
                "en_links": en_m.get("link_count", 0),
                "pt_links": 0,
                "en_words": en_m.get("word_count", 0),
                "pt_words": 0,
            }
        )

    for pt in page_extra:
        id_note = f"TranslationID: {pt.translation_id}" if pt.translation_id else f"slug: {pt.file_id}"
        findings.append(
            ParityFinding(
                "medium",
                "pages",
                "",
                pt.title,
                f"PT page has no EN counterpart ({id_note}). Verify it is intentional.",
                translation_id=pt.translation_id,
            )
        )
        pt_m = pt.structure_metrics or {}
        page_rows.append(
            {
                "category": "page",
                "translation_id": pt.translation_id,
                "en_title": "",
                "pt_title": pt.title,
                "en_url": "",
                "pt_url": _pt_url(pt),
                "status": "extra_pt",
                "detail": f"No EN counterpart ({id_note})",
                "ai_checked": False,
                "discrepancies": [],
                "en_headings": 0,
                "pt_headings": pt_m.get("heading_count", 0),
                "en_links": 0,
                "pt_links": pt_m.get("link_count", 0),
                "en_words": 0,
                "pt_words": pt_m.get("word_count", 0),
            }
        )

    for en, pt in page_matched:
        if _record_ai_matched_row("pages", en, pt):
            continue
        tid = en.translation_id or pt.translation_id
        en_m = en.structure_metrics or {}
        pt_m = pt.structure_metrics or {}
        drift = _check_html_structural_drift(en, pt, "pages")
        if drift:
            structural_drift_count += len(drift)
            findings.extend(drift)
            detail_msg = " ".join(f.message for f in drift)
            row_status = "drift"
        else:
            match_method = f"TranslationID {tid}" if tid else "slug match"
            findings.append(
                ParityFinding(
                    "info",
                    "pages",
                    en.title,
                    pt.title,
                    f"Page pair matched ({match_method}).",
                    translation_id=tid,
                )
            )
            detail_msg = "Aligned"
            row_status = "aligned"

        page_rows.append(
            {
                "category": "page",
                "translation_id": tid,
                "en_title": en.title,
                "pt_title": pt.title,
                "en_url": _en_url(en),
                "pt_url": _pt_url(pt),
                "status": row_status,
                "detail": detail_msg,
                "ai_checked": False,
                "discrepancies": [],
                "en_headings": en_m.get("heading_count", 0),
                "pt_headings": pt_m.get("heading_count", 0),
                "en_links": en_m.get("link_count", 0),
                "pt_links": pt_m.get("link_count", 0),
                "en_words": en_m.get("word_count", 0),
                "pt_words": pt_m.get("word_count", 0),
            }
        )

    # --- Syllabus (when tagged with TranslationID) ---
    for en in syl_missing:
        findings.append(
            ParityFinding(
                "high",
                "syllabus",
                en.title,
                "",
                f"EN syllabus is missing in PT (TranslationID: {en.translation_id}).",
                translation_id=en.translation_id,
            )
        )
        page_rows.append(
            {
                "category": "syllabus",
                "translation_id": en.translation_id,
                "en_title": en.title,
                "pt_title": "",
                "en_url": _en_url(en),
                "pt_url": "",
                "status": "missing_pt",
                "detail": f"Missing in PT (TranslationID: {en.translation_id})",
                "ai_checked": False,
                "discrepancies": [],
            }
        )
    for pt in syl_extra:
        findings.append(
            ParityFinding(
                "medium",
                "syllabus",
                "",
                pt.title,
                f"PT syllabus has no EN counterpart (TranslationID: {pt.translation_id}).",
                translation_id=pt.translation_id,
            )
        )
        page_rows.append(
            {
                "category": "syllabus",
                "translation_id": pt.translation_id,
                "en_title": "",
                "pt_title": pt.title,
                "en_url": "",
                "pt_url": _pt_url(pt),
                "status": "extra_pt",
                "detail": f"No EN counterpart (TranslationID: {pt.translation_id})",
                "ai_checked": False,
                "discrepancies": [],
            }
        )
    for en, pt in syl_matched:
        if _record_ai_matched_row("syllabus", en, pt):
            continue
        tid = en.translation_id or pt.translation_id
        drift = _check_html_structural_drift(en, pt, "syllabus")
        if drift:
            structural_drift_count += len(drift)
            findings.extend(drift)
            row_status = "drift"
            detail_msg = " ".join(f.message for f in drift)
        else:
            findings.append(
                ParityFinding(
                    "info",
                    "syllabus",
                    en.title,
                    pt.title,
                    "Syllabus pair matched.",
                    translation_id=tid,
                )
            )
            row_status = "aligned"
            detail_msg = "Aligned"
        if tid:
            page_rows.append(
                {
                    "category": "syllabus",
                    "translation_id": tid,
                    "en_title": en.title,
                    "pt_title": pt.title,
                    "en_url": _en_url(en),
                    "pt_url": _pt_url(pt),
                    "status": row_status,
                    "detail": detail_msg,
                    "ai_checked": False,
                    "discrepancies": [],
                }
            )

    # --- Discussions (when tagged with TranslationID) ---
    for en in disc_missing:
        findings.append(
            ParityFinding(
                "high",
                "discussions",
                en.title,
                "",
                f"EN discussion is missing in PT (TranslationID: {en.translation_id}).",
                translation_id=en.translation_id,
            )
        )
        page_rows.append(
            {
                "category": "discussion",
                "translation_id": en.translation_id,
                "en_title": en.title,
                "pt_title": "",
                "en_url": _en_url(en),
                "pt_url": "",
                "status": "missing_pt",
                "detail": f"Missing in PT (TranslationID: {en.translation_id})",
                "ai_checked": False,
                "discrepancies": [],
            }
        )
    for pt in disc_extra:
        findings.append(
            ParityFinding(
                "medium",
                "discussions",
                "",
                pt.title,
                f"PT discussion has no EN counterpart (TranslationID: {pt.translation_id}).",
                translation_id=pt.translation_id,
            )
        )
        page_rows.append(
            {
                "category": "discussion",
                "translation_id": pt.translation_id,
                "en_title": "",
                "pt_title": pt.title,
                "en_url": "",
                "pt_url": _pt_url(pt),
                "status": "extra_pt",
                "detail": f"No EN counterpart (TranslationID: {pt.translation_id})",
                "ai_checked": False,
                "discrepancies": [],
            }
        )
    for en, pt in disc_matched:
        if _record_ai_matched_row("discussions", en, pt):
            continue
        tid = en.translation_id or pt.translation_id
        findings.append(
            ParityFinding(
                "info",
                "discussions",
                en.title,
                pt.title,
                "Discussion pair matched.",
                translation_id=tid,
            )
        )
        if tid:
            page_rows.append(
                {
                    "category": "discussion",
                    "translation_id": tid,
                    "en_title": en.title,
                    "pt_title": pt.title,
                    "en_url": _en_url(en),
                    "pt_url": _pt_url(pt),
                    "status": "aligned",
                    "detail": "Aligned",
                    "ai_checked": False,
                    "discrepancies": [],
                }
            )

    # --- Quizzes ---
    for en in quiz_missing:
        id_note = f" (TranslationID: {en.translation_id})" if en.translation_id else ""
        findings.append(
            ParityFinding(
                "high",
                "quizzes",
                en.title,
                "",
                f"EN quiz/assessment has no PT match{id_note}. Course Designers should mirror this quiz in PT.",
                translation_id=en.translation_id,
            )
        )
        if en.translation_id:
            page_rows.append(
                {
                    "category": "quiz",
                    "translation_id": en.translation_id,
                    "en_title": en.title,
                    "pt_title": "",
                    "en_url": _en_url(en),
                    "pt_url": "",
                    "status": "missing_pt",
                    "detail": f"Missing in PT (TranslationID: {en.translation_id})",
                    "ai_checked": False,
                    "discrepancies": [],
                }
            )
    for pt in quiz_extra:
        id_note = f" (TranslationID: {pt.translation_id})" if pt.translation_id else ""
        findings.append(
            ParityFinding(
                "medium",
                "quizzes",
                "",
                pt.title,
                f"PT quiz/assessment has no EN match{id_note}.",
                translation_id=pt.translation_id,
            )
        )
        if pt.translation_id:
            page_rows.append(
                {
                    "category": "quiz",
                    "translation_id": pt.translation_id,
                    "en_title": "",
                    "pt_title": pt.title,
                    "en_url": "",
                    "pt_url": _pt_url(pt),
                    "status": "extra_pt",
                    "detail": f"No EN counterpart (TranslationID: {pt.translation_id})",
                    "ai_checked": False,
                    "discrepancies": [],
                }
            )
    for en, pt in quiz_matched:
        tid = en.translation_id or pt.translation_id
        en_refs = len(en.sourcebank_refs)
        pt_refs = len(pt.sourcebank_refs)
        if en_refs and pt_refs and en_refs != pt_refs:
            findings.append(
                ParityFinding(
                    "high",
                    "quizzes",
                    en.title,
                    pt.title,
                    f"Matched quizzes differ in linked question-bank draws (EN {en_refs} vs PT {pt_refs}).",
                    translation_id=tid,
                )
            )
        if _record_ai_matched_row("quizzes", en, pt):
            continue
        if not (en_refs and pt_refs and en_refs != pt_refs):
            findings.append(
                ParityFinding(
                    "info",
                    "quizzes",
                    en.title,
                    pt.title,
                    f"Quiz pair matched ({f'TranslationID {tid}' if tid else 'structurally'}).",
                    translation_id=tid,
                )
            )
        if tid:
            page_rows.append(
                {
                    "category": "quiz",
                    "translation_id": tid,
                    "en_title": en.title,
                    "pt_title": pt.title,
                    "en_url": _en_url(en),
                    "pt_url": _pt_url(pt),
                    "status": "drift" if (en_refs and pt_refs and en_refs != pt_refs) else "aligned",
                    "detail": (
                        f"Linked question-bank draws differ (EN {en_refs} vs PT {pt_refs})."
                        if (en_refs and pt_refs and en_refs != pt_refs)
                        else "Aligned"
                    ),
                    "ai_checked": False,
                    "discrepancies": [],
                }
            )

    # --- Assignments ---
    for en in asg_missing:
        id_note = f" (TranslationID: {en.translation_id})" if en.translation_id else ""
        findings.append(
            ParityFinding(
                "high",
                "assignments",
                en.title,
                "",
                f"EN assignment is missing a PT counterpart{id_note}.",
                translation_id=en.translation_id,
            )
        )
        if en.translation_id:
            page_rows.append(
                {
                    "category": "assignment",
                    "translation_id": en.translation_id,
                    "en_title": en.title,
                    "pt_title": "",
                    "en_url": _en_url(en),
                    "pt_url": "",
                    "status": "missing_pt",
                    "detail": f"Missing in PT (TranslationID: {en.translation_id})",
                    "ai_checked": False,
                    "discrepancies": [],
                }
            )
    for pt in asg_extra:
        id_note = f" (TranslationID: {pt.translation_id})" if pt.translation_id else ""
        findings.append(
            ParityFinding(
                "medium",
                "assignments",
                "",
                pt.title,
                f"PT assignment has no EN counterpart{id_note}.",
                translation_id=pt.translation_id,
            )
        )
        if pt.translation_id:
            page_rows.append(
                {
                    "category": "assignment",
                    "translation_id": pt.translation_id,
                    "en_title": "",
                    "pt_title": pt.title,
                    "en_url": "",
                    "pt_url": _pt_url(pt),
                    "status": "extra_pt",
                    "detail": f"No EN counterpart (TranslationID: {pt.translation_id})",
                    "ai_checked": False,
                    "discrepancies": [],
                }
            )
    for en, pt in asg_matched:
        if _record_ai_matched_row("assignments", en, pt):
            continue
        tid = en.translation_id or pt.translation_id
        findings.append(
            ParityFinding(
                "info",
                "assignments",
                en.title,
                pt.title,
                "Assignment pair matched.",
                translation_id=tid,
            )
        )
        if tid:
            page_rows.append(
                {
                    "category": "assignment",
                    "translation_id": tid,
                    "en_title": en.title,
                    "pt_title": pt.title,
                    "en_url": _en_url(en),
                    "pt_url": _pt_url(pt),
                    "status": "aligned",
                    "detail": "Aligned",
                    "ai_checked": False,
                    "discrepancies": [],
                }
            )

    # --- Question Banks ---
    consolidation_note = _bank_consolidation_note(en_code)
    for en in bank_missing:
        id_note = f" TranslationID: {en.translation_id};" if en.translation_id else ""
        findings.append(
            ParityFinding(
                "high",
                "question_banks",
                en.title,
                "",
                (
                    f"EN question bank unmatched in PT "
                    f"({id_note} {en.item_count} item(s); types={', '.join(en.question_types[:3]) or 'unknown'})."
                    f"{consolidation_note}"
                ).replace("( ", "("),
                translation_id=en.translation_id,
            )
        )
        if en.translation_id:
            page_rows.append(
                {
                    "category": "question_bank",
                    "translation_id": en.translation_id,
                    "en_title": en.title,
                    "pt_title": "",
                    "en_url": _en_url(en),
                    "pt_url": "",
                    "status": "missing_pt",
                    "detail": f"Missing in PT (TranslationID: {en.translation_id})",
                    "ai_checked": False,
                    "discrepancies": [],
                }
            )
    for pt in bank_extra:
        id_note = f"TranslationID: {pt.translation_id}; " if pt.translation_id else ""
        findings.append(
            ParityFinding(
                "low",
                "question_banks",
                "",
                pt.title,
                f"PT question bank unmatched to EN ({id_note}{pt.item_count} item(s)).",
                translation_id=pt.translation_id,
            )
        )
        if pt.translation_id:
            page_rows.append(
                {
                    "category": "question_bank",
                    "translation_id": pt.translation_id,
                    "en_title": "",
                    "pt_title": pt.title,
                    "en_url": "",
                    "pt_url": _pt_url(pt),
                    "status": "extra_pt",
                    "detail": f"No EN counterpart (TranslationID: {pt.translation_id})",
                    "ai_checked": False,
                    "discrepancies": [],
                }
            )
    for en, pt in bank_matched:
        tid = en.translation_id or pt.translation_id
        if _record_ai_matched_row("question_banks", en, pt):
            continue
        ok, detail = answer_keys_compatible(en.answer_keys, pt.answer_keys)
        if not ok:
            findings.append(
                ParityFinding(
                    "high",
                    "question_banks",
                    en.title,
                    pt.title,
                    f"Matched banks differ in answer keys: {detail}",
                    translation_id=tid,
                )
            )
            row_status = "drift"
        elif en.item_count != pt.item_count:
            findings.append(
                ParityFinding(
                    "medium",
                    "question_banks",
                    en.title,
                    pt.title,
                    f"Bank pair matched but item counts differ (EN {en.item_count} vs PT {pt.item_count}). {detail}",
                    translation_id=tid,
                )
            )
            row_status = "drift"
        else:
            findings.append(
                ParityFinding(
                    "info",
                    "question_banks",
                    en.title,
                    pt.title,
                    f"Question bank pair matched. {detail}",
                    translation_id=tid,
                )
            )
            row_status = "aligned"
        if tid:
            page_rows.append(
                {
                    "category": "question_bank",
                    "translation_id": tid,
                    "en_title": en.title,
                    "pt_title": pt.title,
                    "en_url": _en_url(en),
                    "pt_url": _pt_url(pt),
                    "status": row_status,
                    "detail": detail if row_status == "drift" else "Aligned",
                    "ai_checked": False,
                    "discrepancies": [],
                }
            )

    # --- Rubrics (when tagged with TranslationID) ---
    for en in rubric_missing:
        findings.append(
            ParityFinding(
                "high",
                "rubrics",
                en.title,
                "",
                f"EN rubric is missing in PT (TranslationID: {en.translation_id}).",
                translation_id=en.translation_id,
            )
        )
        page_rows.append(
            {
                "category": "rubric",
                "translation_id": en.translation_id,
                "en_title": en.title,
                "pt_title": "",
                "en_url": _en_url(en),
                "pt_url": "",
                "status": "missing_pt",
                "detail": f"Missing in PT (TranslationID: {en.translation_id})",
                "ai_checked": False,
                "discrepancies": [],
            }
        )
    for pt in rubric_extra:
        findings.append(
            ParityFinding(
                "medium",
                "rubrics",
                "",
                pt.title,
                f"PT rubric has no EN counterpart (TranslationID: {pt.translation_id}).",
                translation_id=pt.translation_id,
            )
        )
        page_rows.append(
            {
                "category": "rubric",
                "translation_id": pt.translation_id,
                "en_title": "",
                "pt_title": pt.title,
                "en_url": "",
                "pt_url": _pt_url(pt),
                "status": "extra_pt",
                "detail": f"No EN counterpart (TranslationID: {pt.translation_id})",
                "ai_checked": False,
                "discrepancies": [],
            }
        )
    for en, pt in rubric_matched:
        tid = en.translation_id or pt.translation_id
        if _record_ai_matched_row("rubrics", en, pt):
            continue
        en_m = en.structure_metrics or {}
        pt_m = pt.structure_metrics or {}
        drift_msgs = []
        if en.item_count != pt.item_count:
            drift_msgs.append(f"Criteria count differs (EN {en.item_count} vs PT {pt.item_count}).")
        en_pts = str(en_m.get("points_possible") or "").strip()
        pt_pts = str(pt_m.get("points_possible") or "").strip()
        if en_pts and pt_pts and en_pts != pt_pts:
            drift_msgs.append(f"Total points differ (EN {en_pts} vs PT {pt_pts}).")
        if drift_msgs:
            detail_msg = " ".join(drift_msgs)
            structural_drift_count += len(drift_msgs)
            findings.append(
                ParityFinding(
                    "high",
                    "rubrics",
                    en.title,
                    pt.title,
                    detail_msg,
                    translation_id=tid,
                )
            )
            row_status = "drift"
        else:
            findings.append(
                ParityFinding(
                    "info",
                    "rubrics",
                    en.title,
                    pt.title,
                    "Rubric pair matched.",
                    translation_id=tid,
                )
            )
            detail_msg = "Aligned"
            row_status = "aligned"
        if tid:
            page_rows.append(
                {
                    "category": "rubric",
                    "translation_id": tid,
                    "en_title": en.title,
                    "pt_title": pt.title,
                    "en_url": _en_url(en),
                    "pt_url": _pt_url(pt),
                    "status": row_status,
                    "detail": detail_msg,
                    "ai_checked": False,
                    "discrepancies": [],
                }
            )

    # Collect every Canvas item lacking a TranslationID across all item types (EN and PT).
    # Missing in PT and Extra in PT take priority over Without Translation ID so an item
    # is never listed in both groups.
    prioritized_missing_extra_ids = set()
    prioritized_missing_extra_titles = set()
    for en in page_missing:
        if en.file_id:
            prioritized_missing_extra_ids.add(("EN", "page", en.file_id))
    for pt in page_extra:
        if pt.file_id:
            prioritized_missing_extra_ids.add(("PT", "page", pt.file_id))
    for row in page_rows:
        status = row.get("status")
        cat = str(row.get("category") or "page").strip().lower()
        if status == "missing_pt":
            title_key = str(row.get("en_title") or "").strip().lower()
            if title_key:
                prioritized_missing_extra_titles.add(("EN", cat, title_key))
        elif status == "extra_pt":
            title_key = str(row.get("pt_title") or "").strip().lower()
            if title_key:
                prioritized_missing_extra_titles.add(("PT", cat, title_key))

    all_en_inventory = (
        en_pages
        + load_syllabus(en_snapshot, include_untagged=True)
        + load_discussions(en_snapshot, include_untagged=True)
        + en_quizzes
        + en_assignments
        + en_banks
        + load_rubrics(en_snapshot, include_untagged=True)
    )
    all_pt_inventory = (
        pt_pages
        + load_syllabus(pt_snapshot, include_untagged=True)
        + load_discussions(pt_snapshot, include_untagged=True)
        + pt_quizzes
        + pt_assignments
        + pt_banks
        + load_rubrics(pt_snapshot, include_untagged=True)
    )
    cat_rank = {"syllabus": 0, "page": 1, "assignment": 2, "discussion": 3, "quiz": 4, "question_bank": 5, "rubric": 6}
    items_without_translation_id = []
    for lang_label, inventory, url_fn in (
        ("EN", all_en_inventory, _en_url),
        ("PT", all_pt_inventory, _pt_url),
    ):
        for item in inventory:
            if item.translation_id:
                continue
            if item.file_id and (lang_label, item.kind, item.file_id) in prioritized_missing_extra_ids:
                continue
            if (lang_label, item.kind, (item.title or "").strip().lower()) in prioritized_missing_extra_titles:
                continue
            items_without_translation_id.append(
                {
                    "category": item.kind,
                    "language": lang_label,
                    "title": item.title,
                    "url": url_fn(item),
                    "file_id": item.file_id,
                }
            )
    items_without_translation_id.sort(
        key=lambda r: (
            0 if r["language"] == "EN" else 1,
            cat_rank.get(r["category"], 9),
            (r["title"] or "").lower(),
        )
    )

    # Sort all audited items: issues first (missing_pt -> drift -> extra_pt -> aligned), then category & TranslationID
    status_rank = {"missing_pt": 0, "drift": 1, "extra_pt": 2, "aligned": 3}
    page_rows.sort(
        key=lambda r: (
            status_rank.get(r["status"], 9),
            cat_rank.get(r.get("category", "page"), 9),
            r["translation_id"] or "ZZZZ",
            r["en_title"] or r["pt_title"],
        )
    )

    actionable = [f for f in findings if f.severity != "info"]
    stats = {
        "pages_en": len(en_pages),
        "pages_pt": len(pt_pages),
        "pages_matched": len(page_matched),
        "pages_missing_in_pt": len(page_missing),
        "pages_extra_in_pt": len(page_extra),
        "pages_with_translation_id_en": pages_with_tid_en,
        "pages_with_translation_id_pt": pages_with_tid_pt,
        "pages_missing_translation_id": pages_missing_tid_count,
        "items_without_translation_id": len(items_without_translation_id),
        "syllabus_en": len(en_syllabus),
        "syllabus_pt": len(pt_syllabus),
        "syllabus_matched": len(syl_matched),
        "syllabus_missing_in_pt": len(syl_missing),
        "discussions_en": len(en_discussions),
        "discussions_pt": len(pt_discussions),
        "discussions_matched": len(disc_matched),
        "discussions_missing_in_pt": len(disc_missing),
        "quizzes_en": len(en_quizzes),
        "quizzes_pt": len(pt_quizzes),
        "quizzes_matched": len(quiz_matched),
        "quizzes_missing_in_pt": len(quiz_missing),
        "assignments_en": len(en_assignments),
        "assignments_pt": len(pt_assignments),
        "assignments_matched": len(asg_matched),
        "assignments_missing_in_pt": len(asg_missing),
        "banks_en": len(en_banks),
        "banks_pt": len(pt_banks),
        "banks_matched": len(bank_matched),
        "banks_missing_in_pt": len(bank_missing),
        "rubrics_en": len(en_rubrics),
        "rubrics_pt": len(pt_rubrics),
        "rubrics_matched": len(rubric_matched),
        "rubrics_missing_in_pt": len(rubric_missing),
        "structural_drift_count": structural_drift_count,
        "ai_pages_checked": ai_pages_checked,
        "ai_discrepancies_total": ai_discrepancies_total,
        "actionable_findings": len(actionable),
        "high_findings": sum(1 for f in actionable if f.severity == "high"),
        "medium_findings": sum(1 for f in actionable if f.severity == "medium"),
        "low_findings": sum(1 for f in actionable if f.severity == "low"),
    }

    return ParityReport(
        en_code=en_code,
        pt_code=pt_code,
        en_snapshot=os.path.basename(en_snapshot),
        pt_snapshot=os.path.basename(pt_snapshot),
        findings=findings,
        stats=stats,
        page_rows=page_rows,
        items_without_translation_id=items_without_translation_id,
        matching_mode=matching_mode,
        ai_qa_enabled=ai_pages_checked > 0,
    )


def compare_course_pair(
    history_dir: str,
    en_code: str,
    pt_code: str = None,
    use_ai: bool = False,
    ai_auditor: Optional[Callable] = None,
    en_course_url: str = "",
    pt_course_url: str = "",
    resolve_canvas_urls: bool = False,
    history_paths: Optional[dict] = None,
    parity_state: Optional[dict] = None,
    report_date: Optional[str] = None,
) -> ParityReport:
    pt_code = pt_code or f"{en_code}-PT"
    en_dir = history_paths[en_code] if history_paths is not None else os.path.join(history_dir, en_code)
    pt_dir = history_paths[pt_code] if history_paths is not None else os.path.join(history_dir, pt_code)
    en_snap = latest_extracted_dir(en_dir)
    pt_snap = latest_extracted_dir(pt_dir)
    if not en_snap:
        raise FileNotFoundError(f"No extracted snapshot for {en_code} under {en_dir}")
    if not pt_snap:
        raise FileNotFoundError(f"No extracted snapshot for {pt_code} under {pt_dir}")
    return compare_snapshots(
        en_code,
        en_snap,
        pt_code,
        pt_snap,
        use_ai=use_ai,
        ai_auditor=ai_auditor,
        en_course_url=en_course_url,
        pt_course_url=pt_course_url,
        resolve_canvas_urls=resolve_canvas_urls,
        parity_state=parity_state,
        report_date=report_date,
    )


def parity_report_to_compact(report: ParityReport, max_highlights: int = 20) -> dict:
    """
    Compact payload for the weekly HTML report.
    Keeps summary stats, page-by-page localization QA rows, plus a capped list of
    high/medium designer actions.
    """
    severity_rank = {"high": 0, "medium": 1, "low": 2}
    actionable = [
        f for f in report.findings if f.severity in {"high", "medium"}
    ]
    actionable.sort(
        key=lambda f: (
            severity_rank.get(f.severity, 9),
            f.category,
            f.translation_id or "ZZZZ",
            f.en_title or f.pt_title,
        )
    )
    highlights = [
        {
            "severity": f.severity,
            "category": f.category,
            "translation_id": f.translation_id,
            "en_title": f.en_title,
            "pt_title": f.pt_title,
            "message": f.message,
        }
        for f in actionable[:max_highlights]
    ]
    cat_aliases = {
        "pages": "page",
        "assignments": "assignment",
        "discussions": "discussion",
        "quizzes": "quiz",
        "question_banks": "question_bank",
        "rubrics": "rubric",
    }
    prioritized_keys = set()
    for row in report.page_rows:
        status = str(row.get("status") or "")
        cat = cat_aliases.get(str(row.get("category") or "page").strip().lower(), str(row.get("category") or "page").strip().lower())
        if status == "missing_pt":
            t = str(row.get("en_title") or "").strip().lower()
            if t:
                prioritized_keys.add(("EN", cat, t))
        elif status == "extra_pt":
            t = str(row.get("pt_title") or "").strip().lower()
            if t:
                prioritized_keys.add(("PT", cat, t))
    for item in highlights:
        msg_low = str(item.get("message") or "").lower()
        if "missing a translationid" in msg_low:
            continue
        raw_cat = str(item.get("category") or "page").strip().lower()
        cat = cat_aliases.get(raw_cat, raw_cat)
        en_t = str(item.get("en_title") or "").strip()
        pt_t = str(item.get("pt_title") or "").strip()
        if (en_t and not pt_t) or "missing in pt" in msg_low or "unmatched in pt" in msg_low:
            if en_t:
                prioritized_keys.add(("EN", cat, en_t.lower()))
        elif (pt_t and not en_t) or "no en counterpart" in msg_low or "no en match" in msg_low or "unmatched to en" in msg_low:
            if pt_t:
                prioritized_keys.add(("PT", cat, pt_t.lower()))

    filtered_no_tid = [
        item
        for item in report.items_without_translation_id
        if (
            str(item.get("language") or "EN").upper(),
            cat_aliases.get(str(item.get("category") or "page").strip().lower(), str(item.get("category") or "page").strip().lower()),
            str(item.get("title") or "").strip().lower(),
        )
        not in prioritized_keys
    ]
    compact_stats = dict(report.stats)
    if "items_without_translation_id" in compact_stats or filtered_no_tid:
        compact_stats["items_without_translation_id"] = len(filtered_no_tid)

    return {
        "en_code": report.en_code,
        "pt_code": report.pt_code,
        "en_snapshot": report.en_snapshot,
        "pt_snapshot": report.pt_snapshot,
        "matching_mode": report.matching_mode,
        "ai_qa_enabled": report.ai_qa_enabled,
        "stats": compact_stats,
        "highlights": highlights,
        "highlights_omitted": max(0, len(actionable) - len(highlights)),
        "page_rows": list(report.page_rows),
        "items_without_translation_id": filtered_no_tid,
    }


def snapshot_has_translation_ids(snapshot_dir: str) -> bool:
    """Fast check returning True if the snapshot contains any TranslationID."""
    if not snapshot_dir or not os.path.isdir(snapshot_dir):
        return False

    def _file_has_tid(path: str) -> bool:
        try:
            with open(path, encoding="utf-8", errors="ignore") as handle:
                return bool(extract_translation_id(handle.read()))
        except OSError:
            return False

    # 1. Wiki pages (most common and fastest check)
    wiki = os.path.join(snapshot_dir, "wiki_content")
    if os.path.isdir(wiki):
        for name in os.listdir(wiki):
            if name.endswith(".html") and _file_has_tid(os.path.join(wiki, name)):
                return True

    # 2. Syllabus & Rubrics
    for cfg_name in ("syllabus.html", "rubrics.xml"):
        cfg_path = os.path.join(snapshot_dir, "course_settings", cfg_name)
        if os.path.isfile(cfg_path) and _file_has_tid(cfg_path):
            return True

    # 3. Discussions, Quizzes, Assignments
    for name in os.listdir(snapshot_dir):
        full = os.path.join(snapshot_dir, name)
        if name.endswith(".xml") and name != "imsmanifest.xml" and os.path.isfile(full):
            if _file_has_tid(full):
                return True
        elif os.path.isdir(full) and name not in {"wiki_content", "course_settings", "non_cc_assessments", "web_resources"}:
            meta = os.path.join(full, "assessment_meta.xml")
            if os.path.isfile(meta) and _file_has_tid(meta):
                return True
            if os.path.isfile(os.path.join(full, "assignment_settings.xml")):
                for child in os.listdir(full):
                    if child.endswith(".html") and _file_has_tid(os.path.join(full, child)):
                        return True

    # 4. Question banks
    qti_dir = os.path.join(snapshot_dir, "non_cc_assessments")
    if os.path.isdir(qti_dir):
        for name in os.listdir(qti_dir):
            if name.endswith(".xml.qti") and _file_has_tid(os.path.join(qti_dir, name)):
                return True

    return False


def enrich_courses_with_en_pt_parity(
    courses_data: list,
    history_dir: str,
    require_translation_ids: bool = True,
    use_ai: bool = True,
    ai_auditor: Optional[Callable] = None,
    history_paths: Optional[dict] = None,
    parity_state: Optional[dict] = None,
    report_date: Optional[str] = None,
) -> int:
    """
    Attach compact EN/PT parity summaries to EN and PT course rows.
    When require_translation_ids is True (default), only course pairs that
    contain TranslationIDs are audited and attached.
    Does not alter week-over-week diff data. Returns number of pairs compared.
    """
    by_code = {c.get("course_name"): c for c in courses_data if c.get("course_name")}
    en_codes = set()
    for code in by_code:
        if code.endswith("-PT"):
            en_codes.add(code[:-3])
        else:
            en_codes.add(code)

    compared = 0
    for en_code in sorted(en_codes):
        pt_code = f"{en_code}-PT"
        if history_paths is not None and (en_code not in history_paths or pt_code not in history_paths):
            continue
        en_history = history_paths[en_code] if history_paths is not None else os.path.join(history_dir, en_code)
        pt_history = history_paths[pt_code] if history_paths is not None else os.path.join(history_dir, pt_code)
        if not os.path.isdir(en_history) or not os.path.isdir(pt_history):
            continue

        if require_translation_ids:
            en_snap = latest_extracted_dir(en_history)
            pt_snap = latest_extracted_dir(pt_history)
            if not en_snap or not pt_snap:
                continue
            if not (snapshot_has_translation_ids(en_snap) or snapshot_has_translation_ids(pt_snap)):
                continue

        en_course_url = (by_code.get(en_code) or {}).get("course_url", "")
        pt_course_url = (by_code.get(pt_code) or {}).get("course_url", "")

        try:
            report = compare_course_pair(
                history_dir,
                en_code,
                pt_code,
                use_ai=use_ai,
                ai_auditor=ai_auditor,
                en_course_url=en_course_url,
                pt_course_url=pt_course_url,
                resolve_canvas_urls=use_ai,
                history_paths=history_paths,
                parity_state=parity_state,
                report_date=report_date,
            )
            compact = parity_report_to_compact(report)
        except FileNotFoundError as exc:
            print(f"EN/PT parity skipped for {en_code}: {exc}")
            continue
        except Exception as exc:
            print(f"EN/PT parity failed for {en_code}: {exc}")
            continue

        if require_translation_ids and compact.get("matching_mode") not in {"translation_id", "mixed"}:
            continue

        compared += 1
        if en_code in by_code:
            by_code[en_code]["en_pt_parity"] = compact
        if pt_code in by_code:
            # Same summary on PT row so designer filters still surface it.
            by_code[pt_code]["en_pt_parity"] = compact

        actionable = compact["stats"].get("actionable_findings", 0)
        try:
            print(
                f"EN/PT parity {en_code} -> {pt_code}: "
                f"{actionable} actionable finding(s) [{compact['matching_mode']}]."
            )
        except UnicodeEncodeError:
            print(
                f"EN/PT parity {en_code} to {pt_code}: "
                f"{actionable} actionable finding(s) [{compact['matching_mode']}]."
            )

    return compared


def render_parity_markdown(report: ParityReport) -> str:
    lines = [
        f"# EN/PT Parity Report: {report.en_code} → {report.pt_code}",
        "",
        f"- EN snapshot: `{report.en_snapshot}`",
        f"- PT snapshot: `{report.pt_snapshot}`",
        f"- Matching mode: `{report.matching_mode}`",
        "- English is canon. Gaps below should be reviewed by Course Designers.",
        "",
        "## Summary",
        "",
        "| Metric | EN | PT | Matched | Missing in PT |",
        "|---|---:|---:|---:|---:|",
        f"| Pages | {report.stats['pages_en']} | {report.stats['pages_pt']} | {report.stats['pages_matched']} | {report.stats['pages_missing_in_pt']} |",
        f"| Quizzes | {report.stats['quizzes_en']} | {report.stats['quizzes_pt']} | {report.stats['quizzes_matched']} | {report.stats['quizzes_missing_in_pt']} |",
        f"| Assignments | {report.stats['assignments_en']} | {report.stats['assignments_pt']} | {report.stats['assignments_matched']} | {report.stats['assignments_missing_in_pt']} |",
        f"| Question banks | {report.stats['banks_en']} | {report.stats['banks_pt']} | {report.stats['banks_matched']} | {report.stats['banks_missing_in_pt']} |",
        "",
        f"Actionable findings: **{report.stats['actionable_findings']}** "
        f"(high={report.stats['high_findings']}, medium={report.stats['medium_findings']}, low={report.stats['low_findings']})",
        "",
    ]

    by_cat = defaultdict(list)
    for finding in report.findings:
        if finding.severity == "info":
            continue
        by_cat[finding.category].append(finding)

    for category in ("pages", "syllabus", "discussions", "quizzes", "assignments", "question_banks"):
        items = by_cat.get(category, [])
        if not items and category in {"syllabus", "discussions"}:
            continue
        lines.append(f"## {category.replace('_', ' ').title()}")
        lines.append("")
        if not items:
            lines.append("No actionable gaps.")
            lines.append("")
            continue
        for finding in sorted(items, key=lambda f: (f.severity, f.translation_id or "ZZZZ", f.en_title or f.pt_title)):
            en = finding.en_title or "—"
            pt = finding.pt_title or "—"
            tid_part = f" (`{finding.translation_id}`)" if finding.translation_id else ""
            lines.append(
                f"- **[{finding.severity.upper()}]**{tid_part} EN `{en}` | PT `{pt}` — {finding.message}"
            )
        lines.append("")

    if report.items_without_translation_id:
        lines.append(f"## Without Translation ID ({len(report.items_without_translation_id)})")
        lines.append("")
        for item in report.items_without_translation_id:
            cat_label = item.get("category", "item").replace("_", " ").title()
            lang = item.get("language", "")
            title = item.get("title") or "—"
            lines.append(f"- **[{lang}]** ({cat_label}) `{title}`")
        lines.append("")

    info_items = [f for f in report.findings if f.severity == "info"]
    lines.append("## Matched pairs (info)")
    lines.append("")
    lines.append(f"{len(info_items)} matched pairs found.")
    lines.append("")
    return "\n".join(lines)
