import os
import filecmp
import difflib
import html as html_lib
import re
import unicodedata
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup


JSON_EXPORT_ID_RE = re.compile(
    r'"export_id"\s*:\s*"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"',
    re.IGNORECASE,
)

NON_CC_ASSESSMENT_RE = re.compile(r"^non_cc_assessments/(g[a-f0-9]{32})\.xml\.qti$", re.IGNORECASE)


CANVAS_DEFAULT_SCHEMA_RE = re.compile(
    r"^(?:"
    r"<(?:[a-z0-9_-]+:)?(?:rubric_self_assessment_enabled|hide_points|new_tab)>\s*false\s*</(?:[a-z0-9_-]+:)?(?:rubric_self_assessment_enabled|hide_points|new_tab)>"
    r"|<(?:[a-z0-9_-]+:)?new_tab\s*/>"
    r"|<(?:[a-z0-9_-]+:)?time_zone_edited\b[^>]*(?:/>|>.*?</(?:[a-z0-9_-]+:)?time_zone_edited>)"
    r")$",
    re.IGNORECASE,
)

XML_TITLE_LINE_RE = re.compile(
    r"^(<(?:[a-z0-9_-]+:)?title\b[^>]*>)(.*?)(</(?:[a-z0-9_-]+:)?title>)$",
    re.IGNORECASE,
)

SYSTEM_FILE_TITLES = {
    "imsmanifest.xml": "Modules Page",
    "course_settings/module_meta.xml": "Modules Layout",
    "course_settings/assignment_groups.xml": "Assignment Groups & Weights",
    "course_settings/files_meta.xml": "Course Files",
    "course_settings/course_settings.xml": "Course Settings",
    "course_settings/syllabus.html": "Syllabus",
    "course_settings/context.xml": "Course Context",
    "course_settings/rubrics.xml": "Rubrics",
    "course_settings/media_tracks.xml": "Media Captions & Tracks",
}

ROUTINE_DATE_XML_TAGS = (
    "due_at",
    "unlock_at",
    "lock_at",
    "all_day",
    "all_day_date",
    "available",
    "available_from",
    "available_until",
    "delayed_post_at",
    "start_at",
    "conclude_at",
    "todo_date",
    "lomimscc:dateTime",
    "dateTime",
)
_ROUTINE_TAG_ALT = "|".join(ROUTINE_DATE_XML_TAGS)
ROUTINE_DATE_XML_RE = re.compile(
    rf"^<(?:[a-z0-9_-]+:)?(?:{_ROUTINE_TAG_ALT})\b[^>]*(?:/>|>.*?</(?:[a-z0-9_-]+:)?(?:{_ROUTINE_TAG_ALT})>)$",
    re.IGNORECASE,
)


def _manifest_resource_categories(snapshot_dir):
    """Maps IMSCC resource files to report categories using manifest types."""
    manifest_path = os.path.join(snapshot_dir, "imsmanifest.xml")
    if not os.path.exists(manifest_path):
        return {}

    category_by_type = {
        "imsdt_xmlv1p1": "discussions",
        "imsqti_xmlv1p2/imscc_xmlv1p1/assessment": "quizzes_banks",
        "associatedcontent/imscc_xmlv1p1/learning-application-resource": "assignments",
        "imswl_xmlv1p1": "external_resources",
        "webcontent": "files_media",
    }
    categories = {}
    try:
        root = ET.parse(manifest_path).getroot()
    except (ET.ParseError, OSError):
        return categories

    for resource in root.iter():
        if resource.tag.rsplit("}", 1)[-1] != "resource":
            continue
        category = category_by_type.get(resource.get("type"))
        if not category:
            continue
        for child in resource.iter():
            if child.tag.rsplit("}", 1)[-1] != "file":
                continue
            href = child.get("href")
            if href:
                categories[href.replace("\\", "/")] = category
    return categories

def _xml_local_tag(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _extract_external_resources(snapshot_dir):
    """
    Index Canvas IMSCC External URL resources (type='imswl_xmlv1p1') by relative href,
    combining imsmanifest.xml, course_settings/module_meta.xml, and the webLink XML file.
    """
    if not snapshot_dir or not os.path.isdir(snapshot_dir):
        return {}

    manifest_path = os.path.join(snapshot_dir, "imsmanifest.xml")
    if not os.path.isfile(manifest_path):
        return {}

    try:
        manifest_root = ET.parse(manifest_path).getroot()
    except (ET.ParseError, OSError):
        return {}

    by_res_id = {}
    for el in manifest_root.iter():
        if _xml_local_tag(el.tag) != "resource" or el.get("type") != "imswl_xmlv1p1":
            continue
        res_id = el.get("identifier") or ""
        href = ""
        for child in el:
            if _xml_local_tag(child.tag) == "file" and child.get("href"):
                href = child.get("href").replace("\\", "/")
                break
        if res_id and href:
            by_res_id[res_id] = {
                "resource_id": res_id,
                "href": href,
                "item_ids": set(),
                "module_ids": set(),
                "module_titles": [],
                "title": "",
                "url": "",
                "workflow_state": "",
            }

    if not by_res_id:
        return {}

    item_to_res = {}
    for el in manifest_root.iter():
        if _xml_local_tag(el.tag) != "item":
            continue
        ref = el.get("identifierref") or ""
        if ref in by_res_id:
            item_id = el.get("identifier") or ""
            if item_id:
                by_res_id[ref]["item_ids"].add(item_id)
                item_to_res[item_id] = ref
            for child in el:
                if _xml_local_tag(child.tag) == "title" and (child.text or "").strip():
                    by_res_id[ref]["title"] = child.text.strip()

    module_meta_path = os.path.join(snapshot_dir, "course_settings", "module_meta.xml")
    if os.path.isfile(module_meta_path):
        try:
            mod_root = ET.parse(module_meta_path).getroot()
            for mod in mod_root.iter():
                if _xml_local_tag(mod.tag) != "module":
                    continue
                mod_id = mod.get("identifier") or ""
                mod_title = ""
                items_el = None
                for child in mod:
                    tag = _xml_local_tag(child.tag)
                    if tag == "title" and (child.text or "").strip():
                        mod_title = child.text.strip()
                    elif tag == "items":
                        items_el = child
                if items_el is None:
                    continue
                for item in items_el:
                    if _xml_local_tag(item.tag) != "item":
                        continue
                    item_id = item.get("identifier") or ""
                    res_id = item_to_res.get(item_id)
                    if not res_id:
                        continue
                    rec = by_res_id[res_id]
                    if mod_id:
                        rec["module_ids"].add(mod_id)
                    if mod_title and mod_title not in rec["module_titles"]:
                        rec["module_titles"].append(mod_title)
                    for field in item:
                        ftag = _xml_local_tag(field.tag)
                        ftext = (field.text or "").strip()
                        if ftag == "title" and ftext:
                            rec["title"] = ftext
                        elif ftag == "url" and ftext:
                            rec["url"] = ftext
                        elif ftag == "workflow_state" and ftext:
                            rec["workflow_state"] = ftext
        except (ET.ParseError, OSError):
            pass

    result = {}
    for rec in by_res_id.values():
        xml_path = os.path.join(snapshot_dir, rec["href"])
        if os.path.isfile(xml_path):
            try:
                wl_root = ET.parse(xml_path).getroot()
                for child in wl_root.iter():
                    ctag = _xml_local_tag(child.tag)
                    if ctag == "title" and (child.text or "").strip() and not rec["title"]:
                        rec["title"] = child.text.strip()
                    elif ctag == "url" and child.get("href") and not rec["url"]:
                        rec["url"] = child.get("href").strip()
            except (ET.ParseError, OSError):
                pass
        result[rec["href"]] = rec

    return result


def _strip_absorbed_external_xml_lines(
    file_path,
    *,
    item_ids,
    resource_ids,
    affected_module_ids,
    is_module_meta=False,
):
    """
    Remove XML blocks belonging to consolidated external resources (and sibling
    <position> shifts inside affected modules) so redundant manifest/module_meta
    boilerplate is absorbed while unrelated edits remain intact.
    """
    try:
        root = ET.parse(file_path).getroot()
    except (ET.ParseError, OSError):
        return _get_xml_text_content(file_path)

    def _prune(parent):
        for child in list(parent):
            tag = _xml_local_tag(child.tag)
            cid = child.get("identifier") or ""
            cref = child.get("identifierref") or ""
            if tag == "item" and (cid in item_ids or cref in resource_ids):
                parent.remove(child)
                continue
            if tag == "resource" and cid in resource_ids:
                parent.remove(child)
                continue
            _prune(child)

    _prune(root)

    # Canvas emits <resources> in arbitrary DB order across exports; sort canonically
    # so export shuffling never creates false diffs while real <organizations> edits remain.
    if not is_module_meta:
        for el in root.iter():
            if _xml_local_tag(el.tag) == "resources":
                children = list(el)
                children.sort(key=lambda r: (r.get("identifier") or "", r.get("type") or ""))
                el[:] = children

    if is_module_meta and affected_module_ids:
        for mod in root.iter():
            if _xml_local_tag(mod.tag) != "module":
                continue
            if (mod.get("identifier") or "") not in affected_module_ids:
                continue
            for item in mod.iter():
                if _xml_local_tag(item.tag) != "item":
                    continue
                for child in list(item):
                    if _xml_local_tag(child.tag) == "position":
                        item.remove(child)

    serialized = ET.tostring(root, encoding="unicode")
    # Split tags onto distinct lines for clean line-by-line diffing
    serialized = re.sub(r">\s*<", ">\n<", serialized)
    return [line.strip() for line in serialized.splitlines() if line.strip()]


def _extract_display_title(target_path: str, fallback_title: str) -> str:
    """
    Resolve a human-readable Canvas title for XML, HTML, and QTI files instead of
    falling back to opaque Canvas hash filenames (e.g. gfc304.../assessment_qti.xml
    or non_cc_assessments/g5edd....xml.qti).
    """
    if not target_path or not os.path.isfile(target_path):
        return fallback_title
    norm_fallback = (fallback_title or "").replace("\\", "/").lower()
    if norm_fallback in SYSTEM_FILE_TITLES:
        return SYSTEM_FILE_TITLES[norm_fallback]
    lower = target_path.lower()
    if os.path.basename(lower) == "imsmanifest.xml":
        return "Modules Page"
    if not lower.endswith((".xml", ".html", ".qti")):
        return fallback_title

    def _title_from_text(content: str):
        # 1) QTI Quiz: <assessment ident="..." title="Quiz Title">
        m_ass = re.search(r'<assessment\b[^>]*\btitle="([^"]+)"', content, re.IGNORECASE)
        if m_ass and m_ass.group(1).strip():
            return html_lib.unescape(m_ass.group(1).strip())
        # 2) QTI Question Bank: <fieldlabel>bank_title</fieldlabel><fieldentry>Bank Title</fieldentry>
        m_bank = re.search(
            r'<fieldlabel>\s*bank_title\s*</fieldlabel>\s*<fieldentry>(.*?)</fieldentry>',
            content,
            re.IGNORECASE | re.DOTALL,
        )
        if m_bank and m_bank.group(1).strip():
            return html_lib.unescape(m_bank.group(1).strip())
        # 3) QTI Objectbank title attribute fallback
        m_obj = re.search(r'<objectbank\b[^>]*\btitle="([^"]+)"', content, re.IGNORECASE)
        if m_obj and m_obj.group(1).strip():
            return html_lib.unescape(m_obj.group(1).strip())
        # 4) Standard HTML/XML <title>...</title> or namespaced <blti:title>...</blti:title>
        m_title = re.search(
            r'<(?:[a-z0-9_-]+:)?title[^>]*>(.*?)</(?:[a-z0-9_-]+:)?title>',
            content,
            re.IGNORECASE | re.DOTALL,
        )
        if m_title and m_title.group(1).strip():
            return html_lib.unescape(m_title.group(1).strip())
        return None

    try:
        with open(target_path, "r", encoding="utf-8", errors="ignore") as f:
            found = _title_from_text(f.read(65536))
            if found:
                return found
    except OSError:
        pass

    # 5) Sibling metadata fallbacks (assessment_meta.xml or assignment_settings.xml)
    parent_dir = os.path.dirname(target_path)
    base_name = os.path.basename(lower)
    sibling_candidates = []
    if base_name == "assessment_qti.xml":
        sibling_candidates.append(os.path.join(parent_dir, "assessment_meta.xml"))
    elif lower.endswith(".html"):
        sibling_candidates.append(os.path.join(parent_dir, "assignment_settings.xml"))

    for sib in sibling_candidates:
        if os.path.isfile(sib):
            try:
                with open(sib, "r", encoding="utf-8", errors="ignore") as f:
                    found = _title_from_text(f.read(65536))
                    if found:
                        return found
            except OSError:
                pass

    return fallback_title


def _is_duplicate_non_cc_quiz(normalized_path: str, old_dir: str, new_dir: str) -> bool:
    """
    Canvas exports every quiz's QTI twice: once as <id>/assessment_qti.xml and again
    as non_cc_assessments/<id>.xml.qti. Skip the duplicate copy while keeping
    standalone question banks in non_cc_assessments/.
    """
    m = NON_CC_ASSESSMENT_RE.match(normalized_path)
    if not m:
        return False
    ident = m.group(1)
    return (
        os.path.isfile(os.path.join(new_dir, ident, "assessment_qti.xml"))
        or os.path.isfile(os.path.join(old_dir, ident, "assessment_qti.xml"))
    )


def _is_unfiled_questions_title(title: str) -> bool:
    """Match Canvas's auto-generated 'Unfiled Questions' / 'Perguntas não arquivadas' banks."""
    if not title:
        return False
    norm = unicodedata.normalize("NFKD", str(title))
    norm = "".join(ch for ch in norm if not unicodedata.combining(ch)).lower()
    norm = re.sub(r"\s+", " ", norm).strip()
    return (
        "unfiled questions" in norm
        or "perguntas nao arquivadas" in norm
        or "questoes nao arquivadas" in norm
    )


def _is_ignored_qti_file(normalized_path: str, old_dir: str, new_dir: str) -> bool:
    """
    Skip duplicate non_cc_assessments/<id>.xml.qti copies of quizzes AND skip
    Canvas's auto-generated 'Unfiled Questions' / 'Perguntas não arquivadas' banks.
    """
    if _is_duplicate_non_cc_quiz(normalized_path, old_dir, new_dir):
        return True
    if normalized_path.lower().endswith((".qti", "assessment_qti.xml", "assessment_meta.xml")):
        for base in (new_dir, old_dir):
            candidate = os.path.join(base, normalized_path)
            if os.path.isfile(candidate):
                title = _extract_display_title(candidate, "")
                if _is_unfiled_questions_title(title):
                    return True
    return False


def _get_xml_text_content(file_path):
    """Parses XML/HTML and returns text. HTML is stripped of tags, XML retains tags for schema readability."""
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            if file_path.endswith('.xml'):
                # Return raw lines but stripped of whitespace
                return [line.strip() for line in f.readlines() if line.strip()]
            else:
                soup = BeautifulSoup(f.read(), 'html.parser')
                for script in soup(["script", "style"]):
                    script.extract()
                return soup.get_text(separator='\n').splitlines()
    except Exception:
        with open(file_path, 'r', encoding='utf-8') as f:
            return f.readlines()

def get_semantic_labels(diff_lines):
    """Parses diff lines to assign semantic labels."""
    labels = set()
    for line in diff_lines:
        if line.startswith('+') or line.startswith('-'):
            if line.startswith('+++') or line.startswith('---'):
                continue
            text = line[1:].lower()

            # Grading Rule
            if 'points_possible' in text or 'grading_type' in text or 'rubric' in text or 'weight' in text:
                labels.add("Grading Rule")

    return sorted(list(labels))

def generate_diff_data(
    old_dir: str,
    new_dir: str,
    course_id: str,
    update_streak: bool = True,
    summary_language: str = "English",
    summary_timeframe: str = "week",
    ignore_routine_dates: bool = False,
):
    """
    Compares two directories recursively and returns a structured dictionary of differences.
    """
    resource_categories = _manifest_resource_categories(old_dir)
    resource_categories.update(_manifest_resource_categories(new_dir))

    data = {
        "course_name": course_id,
        "is_new": False,
        "has_changes": False,
        "categories": {
            "manifest": [],
            "assignments": [],
            "pages": [],
            "quizzes_banks": [],
            "course_settings": [],
            "rubrics": [],
            "discussions": [],
            "external_resources": [],
            "files_media": [],
            "other": []
        }
    }
    
    if not old_dir or not os.path.exists(old_dir):
        data["is_new"] = True
        return data

    old_external = _extract_external_resources(old_dir)
    new_external = _extract_external_resources(new_dir)
    absorbed_ext_hrefs = set()
    absorbed_ext_item_ids = set()
    absorbed_ext_resource_ids = set()
    absorbed_ext_module_ids = set()

    def _ext_signature(rec):
        return (
            rec.get("title") or "",
            rec.get("url") or "",
            rec.get("workflow_state") or "",
            tuple(rec.get("module_titles") or []),
        )

    def _format_ext_lines(rec, prefix):
        lines = []
        title = rec.get("title") or rec.get("href") or "External Resource"
        lines.append(f"{prefix}External Resource: {title}")
        if rec.get("url"):
            lines.append(f"{prefix}URL: {rec['url']}")
        if rec.get("module_titles"):
            state = f" ({rec['workflow_state']})" if rec.get("workflow_state") else ""
            lines.append(f"{prefix}Module: {', '.join(rec['module_titles'])}{state}")
        elif rec.get("workflow_state"):
            lines.append(f"{prefix}State: {rec['workflow_state']}")
        return lines

    for href in sorted(set(old_external.keys()) | set(new_external.keys())):
        old_rec = old_external.get(href)
        new_rec = new_external.get(href)
        if old_rec and new_rec and _ext_signature(old_rec) == _ext_signature(new_rec):
            continue

        if new_rec and not old_rec:
            status = "Added"
            active_rec = new_rec
            diff_lines = ["--- Previous", "+++ Current"] + _format_ext_lines(new_rec, "+")
        elif old_rec and not new_rec:
            status = "Deleted"
            active_rec = old_rec
            diff_lines = ["--- Previous", "+++ Current"] + _format_ext_lines(old_rec, "-")
        else:
            status = "Modified"
            active_rec = new_rec
            diff_lines = (
                ["--- Previous", "+++ Current"]
                + _format_ext_lines(old_rec, "-")
                + _format_ext_lines(new_rec, "+")
            )

        absorbed_ext_hrefs.add(href)
        for rec in (old_rec, new_rec):
            if not rec:
                continue
            if rec.get("resource_id"):
                absorbed_ext_resource_ids.add(rec["resource_id"])
            absorbed_ext_item_ids.update(rec.get("item_ids") or set())
            absorbed_ext_module_ids.update(rec.get("module_ids") or set())

        from ai_summarizer import is_backend_noise_summary, summarize_change
        context_text = "\n".join(_format_ext_lines(active_rec, ""))
        ai_summary = summarize_change(
            context_text,
            diff_lines,
            active_rec.get("title") or href,
            summary_language=summary_language,
        )
        if is_backend_noise_summary(ai_summary):
            continue
        data["categories"]["external_resources"].append({
            "file_path": href,
            "file_title": active_rec.get("title") or href,
            "status": status,
            "labels": ["External Resource"],
            "diff_lines": diff_lines,
            "ai_summary": ai_summary,
        })
        data["has_changes"] = True
        
    dcmp = filecmp.dircmp(old_dir, new_dir)
    
    def add_change(file_path, status, diff_lines=None, labels=None, ai_summary=""):
        normalized = file_path.replace('\\', '/')
        
        target_path = os.path.join(new_dir, file_path)
        if status == "Deleted":
            target_path = os.path.join(old_dir, file_path)
        file_title = _extract_display_title(target_path, file_path)
        
        category = "other"
        if normalized == "imsmanifest.xml":
            category = "manifest"
        elif "wiki_content" in normalized:
            category = "pages"
        elif "non_cc_assessments" in normalized or normalized.endswith("assessment_meta.xml") or normalized.endswith("assessment_qti.xml"):
            category = "quizzes_banks"
        elif normalized == "course_settings/rubrics.xml":
            category = "rubrics"
        elif "course_settings" in normalized:
            category = "course_settings"
        elif "discussion_topics" in normalized:
            category = "discussions"
        elif "lti_resource_links" in normalized:
            category = "external_resources"
        elif "web_resources" in normalized:
            category = "files_media"
        elif normalized in resource_categories:
            category = resource_categories[normalized]
        else:
            if re.match(r'^g?[a-f0-9]{32}(?:/|$)', normalized, re.IGNORECASE) or "assignment" in normalized:
                category = "assignments"
                
        data["categories"][category].append({
            "file_path": file_path,
            "file_title": file_title,
            "status": status,
            "labels": labels or [],
            "diff_lines": diff_lines or [],
            "ai_summary": ai_summary
        })
        data["has_changes"] = True

    seen_lti_titles = set()

    def _add_only_entry(rel_path, status, base_dir):
        norm_rel = rel_path.replace("\\", "/")
        if norm_rel in absorbed_ext_hrefs or _is_ignored_qti_file(norm_rel, old_dir, new_dir):
            return
        full_path = os.path.join(base_dir, rel_path)
        if os.path.isdir(full_path):
            try:
                entries = sorted(os.listdir(full_path))
            except OSError:
                return
            entry_set = set(entries)
            # Canvas quiz folder (<id>/assessment_meta.xml + assessment_qti.xml): emit 1 titled quiz item
            if "assessment_meta.xml" in entry_set or "assessment_qti.xml" in entry_set:
                rep = "assessment_meta.xml" if "assessment_meta.xml" in entry_set else "assessment_qti.xml"
                rep_rel = os.path.join(rel_path, rep)
                rep_norm = rep_rel.replace("\\", "/")
                if rep_norm not in absorbed_ext_hrefs and not _is_ignored_qti_file(rep_norm, old_dir, new_dir):
                    add_change(rep_rel, status)
                return
            # Canvas assignment folder (<id>/assignment_settings.xml + *.html): emit 1 titled assignment item
            if "assignment_settings.xml" in entry_set:
                rep_rel = os.path.join(rel_path, "assignment_settings.xml")
                add_change(rep_rel, status)
                return
            if re.match(r"^g?[a-f0-9]{32}$", os.path.basename(rel_path), re.IGNORECASE):
                html_files = [e for e in entries if e.lower().endswith(".html")]
                if html_files:
                    add_change(os.path.join(rel_path, html_files[0]), status)
                    return
            # Generic added/deleted directory (e.g. lti_resource_links/, web_resources/sub/): walk files
            for walk_root, _, walk_files in os.walk(full_path):
                for fname in sorted(walk_files):
                    file_full = os.path.join(walk_root, fname)
                    file_rel = os.path.relpath(file_full, base_dir)
                    file_norm = file_rel.replace("\\", "/")
                    if file_norm in absorbed_ext_hrefs or _is_ignored_qti_file(file_norm, old_dir, new_dir):
                        continue
                    if "lti_resource_links" in file_norm:
                        lti_title = _extract_display_title(file_full, file_rel)
                        lti_key = (status, lti_title.casefold())
                        if lti_key in seen_lti_titles:
                            continue
                        seen_lti_titles.add(lti_key)
                    add_change(file_rel, status)
            return

        if "lti_resource_links" in norm_rel:
            lti_title = _extract_display_title(full_path, rel_path)
            lti_key = (status, lti_title.casefold())
            if lti_key in seen_lti_titles:
                return
            seen_lti_titles.add(lti_key)
        add_change(rel_path, status)

    def process_dircmp(cmp_obj, current_path=""):
        for name in cmp_obj.right_only:
            rel_path = os.path.join(current_path, name)
            _add_only_entry(rel_path, "Added", new_dir)

        for name in cmp_obj.left_only:
            rel_path = os.path.join(current_path, name)
            _add_only_entry(rel_path, "Deleted", old_dir)
            
        for name in cmp_obj.diff_files:
            file_path = os.path.join(current_path, name)
            normalized_fp = file_path.replace("\\", "/")
            if normalized_fp in absorbed_ext_hrefs or _is_ignored_qti_file(normalized_fp, old_dir, new_dir):
                continue
            diff_lines = []
            labels = []
            ai_summary = ""
            status = "Modified (Binary/Metadata)"
            
            if name.endswith(('.xml', '.html', '.txt', '.qti', '.json')):
                old_file = os.path.join(cmp_obj.left, name)
                new_file = os.path.join(cmp_obj.right, name)
                
                try:
                    def clean_lines(lines):
                        cleaned = []
                        # Allow optional XML wrappers around the metadata to effectively filter them out
                        uuid_pattern = re.compile(r'^(<[^>]+>)?\s*[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}\s*(</[^>]+>)?$', re.IGNORECASE)
                        canvas_id_pattern = re.compile(r'^(<[^>]+>)?\s*g[a-f0-9]{32}\s*(</[^>]+>)?$', re.IGNORECASE)
                        timestamp_pattern = re.compile(r'^(<[^>]+>)?\s*\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}Z)?\s*(</[^>]+>)?$')
                        
                        for l in lines:
                            l = l.strip()
                            if not l:
                                continue
                            if 'require_lockdown_browser' in l:
                                continue
                            if CANVAS_DEFAULT_SCHEMA_RE.match(l):
                                continue
                            if ignore_routine_dates and ROUTINE_DATE_XML_RE.match(l):
                                continue
                            if uuid_pattern.match(l):
                                continue
                            if canvas_id_pattern.match(l):
                                continue
                            if timestamp_pattern.match(l):
                                continue
                            if name.endswith(".json"):
                                l = JSON_EXPORT_ID_RE.sub('"export_id":""', l)
                            m_title_line = XML_TITLE_LINE_RE.match(l)
                            if m_title_line:
                                norm_inner = re.sub(r"\s+", " ", m_title_line.group(2)).strip()
                                l = f"{m_title_line.group(1)}{norm_inner}{m_title_line.group(3)}"
                            cleaned.append(l)
                        return cleaned

                    if (
                        normalized_fp == "imsmanifest.xml"
                        or (
                            (absorbed_ext_item_ids or absorbed_ext_resource_ids)
                            and normalized_fp == "course_settings/module_meta.xml"
                        )
                    ):
                        is_mod_meta = normalized_fp == "course_settings/module_meta.xml"
                        raw1 = _strip_absorbed_external_xml_lines(
                            old_file,
                            item_ids=absorbed_ext_item_ids,
                            resource_ids=absorbed_ext_resource_ids,
                            affected_module_ids=absorbed_ext_module_ids,
                            is_module_meta=is_mod_meta,
                        )
                        raw2 = _strip_absorbed_external_xml_lines(
                            new_file,
                            item_ids=absorbed_ext_item_ids,
                            resource_ids=absorbed_ext_resource_ids,
                            affected_module_ids=absorbed_ext_module_ids,
                            is_module_meta=is_mod_meta,
                        )
                    else:
                        raw1 = _get_xml_text_content(old_file)
                        raw2 = _get_xml_text_content(new_file)

                    lines1 = clean_lines(raw1)
                    lines2 = clean_lines(raw2)
                    
                    diff = list(difflib.unified_diff(
                        lines1,
                        lines2,
                        fromfile='Previous',
                        tofile='Current',
                        n=2,
                        lineterm=''
                    ))
                    
                    if not diff:
                        continue
                        
                    labels = get_semantic_labels(diff)
                    
                    from ai_summarizer import is_backend_noise_summary, summarize_change
                    page_content = "\n".join(lines2)
                    ai_summary = summarize_change(
                        page_content, diff, name, summary_language=summary_language
                    )
                    if is_backend_noise_summary(ai_summary):
                        continue
                    
                    # Trim extremely long diffs for display
                    if len(diff) > 30:
                        diff_lines = diff[:30]
                        diff_lines.append("... (diff truncated)")
                    else:
                        diff_lines = diff
                    status = "Modified"
                except Exception:
                    pass
            
            add_change(file_path, status, diff_lines, labels, ai_summary=ai_summary)
                
        for sub_dir, sub_cmp in cmp_obj.subdirs.items():
            process_dircmp(sub_cmp, os.path.join(current_path, sub_dir))

    process_dircmp(dcmp)
    
    # Generate Course-Level and Category-Level AI Summaries
    category_titles = {
        "manifest": "Modules page",
        "assignments": "Assignments",
        "pages": "Pages",
        "quizzes_banks": "Quizzes & Question Banks",
        "course_settings": "Course Settings",
        "rubrics": "Rubrics",
        "discussions": "Discussions",
        "external_resources": "External Resources",
        "files_media": "Files & Media",
        "other": "Other Files",
    }

    all_file_summaries = []
    data["category_ai_summaries"] = {}
    for cat_key, cat_items in data["categories"].items():
        cat_summaries = [
            item["ai_summary"] for item in cat_items if item.get("ai_summary")
        ]
        all_file_summaries.extend(cat_summaries)
        if cat_summaries:
            try:
                from ai_summarizer import summarize_category_changes
                data["category_ai_summaries"][cat_key] = summarize_category_changes(
                    category_titles.get(cat_key, cat_key),
                    cat_summaries,
                    summary_language=summary_language,
                )
            except Exception:
                pass

    if all_file_summaries:
        try:
            from ai_summarizer import summarize_course_changes
            course_ai_data = summarize_course_changes(
                all_file_summaries,
                summary_language=summary_language,
                timeframe=summary_timeframe,
            )
            data["course_ai_summary"] = course_ai_data.get("summary", "")
            data["course_ai_impact"] = course_ai_data.get("impact", "N/A")
        except Exception:
            pass
    
    # Per-course zero-change streak (counts each distinct weekly snapshot once)
    if not update_streak:
        data["zero_changes_streak"] = 0
        return data

    course_dir = os.path.dirname(new_dir)
    state_file = os.path.join(course_dir, 'state.json')
    current_snapshot = os.path.basename(new_dir)

    zero_changes_streak = 0
    last_current_snapshot = None
    if os.path.exists(state_file):
        try:
            import json
            with open(state_file, 'r') as f:
                state = json.load(f)
                zero_changes_streak = int(state.get('zero_changes_streak', 0) or 0)
                last_current_snapshot = state.get('last_current_snapshot')
        except Exception:
            pass

    if data["has_changes"]:
        zero_changes_streak = 0
    elif last_current_snapshot != current_snapshot:
        # First time this current snapshot is compared with no changes
        zero_changes_streak += 1

    data["zero_changes_streak"] = zero_changes_streak

    try:
        import json
        with open(state_file, 'w') as f:
            json.dump({
                'zero_changes_streak': zero_changes_streak,
                'last_current_snapshot': current_snapshot,
            }, f)
    except Exception:
        pass

    return data

def generate_diff(old_dir: str, new_dir: str, course_id: str):
    """
    Legacy wrapper for markdown output. Not used if using HTML reporter, 
    but kept for backwards compatibility.
    """
    data = generate_diff_data(old_dir, new_dir, course_id)
    if data["is_new"]:
        return f"## Course {course_id}\n\n*No previous export found. All files are considered new.*\n"
        
    md_lines = [f"## Course {course_id}\n"]
    
    category_titles = {
        "manifest": "Modules page",
        "assignments": "Assignments",
        "pages": "Pages",
        "quizzes_banks": "Quizzes & Question Banks",
        "course_settings": "Course Settings",
        "rubrics": "Rubrics",
        "discussions": "Discussions",
        "files_media": "Files & Media",
        "other": "Other Files"
    }
    
    for key, title in category_titles.items():
        items = data["categories"][key]
        if items:
            md_lines.append(f"### {title}")
            for item in items:
                labels_str = f" **[{']['.join(item['labels'])}]**" if item['labels'] else ""
                md_lines.append(f"- **{item['status']}**: `{item['file_path']}`{labels_str}")
                if item['diff_lines']:
                    md_lines.append("  ```diff")
                    for line in item['diff_lines']:
                        md_lines.append("  " + line)
                    md_lines.append("  ```")
            md_lines.append("")
        
    if not data["has_changes"]:
        md_lines.append("*No meaningful content changes detected this week.*\n")
        
    return "\n".join(md_lines)
