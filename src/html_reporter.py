import base64
import html
import json
import os
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse


from parity_client_assets import build_parity_client_js


ASSETS_DIR = Path(__file__).with_name("assets")
CANONICAL_PROGRAMS = (
    "Applied Business Management",
    "Software Development",
    "Applied Health",
    "Family and Human Services",
    "Family History",
    "Graphic Design",
    "TEFL",
    "General Education",
)
MOJIBAKE_MARKERS = ("Ã", "Â", "â", "ï", "ð")
MOJIBAKE_SEQUENCE_RE = re.compile(
    r"(?:Ã(?=[\x80-\xBFƒÂ])|â(?=[\x80-\xBF€ž™œ])|"
    r"Â(?=[\x80-\xBF])|ï(?=[\x80-\xBF])|ð(?=[\x80-\xBF]))"
)
REPORT_TOKEN_RE = re.compile(r"[^<>\x20\t\r\n\f\v]+")


def load_report_asset_text(filename):
    return (ASSETS_DIR / filename).read_text(encoding="utf-8-sig")


def load_report_asset_data_uri(filename, mime_type):
    encoded = base64.b64encode((ASSETS_DIR / filename).read_bytes()).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def mojibake_score(value):
    return len(MOJIBAKE_SEQUENCE_RE.findall(value)) + value.count("�") * 4


def repair_mojibake_fragment(value):
    """Repair UTF-8 text that was accidentally decoded as a legacy code page."""
    best = value
    for _ in range(3):
        repaired = best
        for encoding in ("cp1252", "latin-1"):
            try:
                candidate = best.encode(encoding).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
            if mojibake_score(candidate) < mojibake_score(repaired):
                repaired = candidate
        if repaired == best:
            break
        best = repaired
    return best


def repair_report_mojibake(value):
    """Repair only suspicious fragments, leaving correctly encoded text untouched."""
    def repair_token(match):
        token = match.group(0)
        if not any(marker in token for marker in MOJIBAKE_MARKERS):
            return token
        return repair_mojibake_fragment(token)

    return REPORT_TOKEN_RE.sub(repair_token, value)


def safe_http_url(value):
    if not value:
        return None

    candidate = str(value).strip()
    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return html.escape(candidate, quote=True)


PT_MONTH_ABBR = {
    1: "jan", 2: "fev", 3: "mar", 4: "abr", 5: "mai", 6: "jun",
    7: "jul", 8: "ago", 9: "set", 10: "out", 11: "nov", 12: "dez",
}


def format_display_date(value, lang="en"):
    """Format YYYY-MM-DD dates as 'Sep 11, 2026' (or '11 set 2026' in Portuguese)."""
    if value is None:
        return None

    text = str(value).strip()
    if not text:
        return None

    try:
        dt = datetime.strptime(text[:10], "%Y-%m-%d")
        if str(lang or "en").lower().startswith("pt") or str(lang or "en").lower().startswith("port"):
            return f"{dt.day} {PT_MONTH_ABBR[dt.month]} {dt.year}"
        return dt.strftime("%b %d, %Y").replace(" 0", " ")
    except ValueError:
        return text


PT_MONTH_FULL = {
    1: "janeiro", 2: "fevereiro", 3: "março", 4: "abril", 5: "maio", 6: "junho",
    7: "julho", 8: "agosto", 9: "setembro", 10: "outubro", 11: "novembro", 12: "dezembro",
}


def format_full_display_date(value, lang="en"):
    """Format YYYY-MM-DD dates as 'September 11, 2026' (or '11 de setembro de 2026' in Portuguese)."""
    if value is None:
        return None

    text = str(value).strip()
    if not text:
        return None

    try:
        dt = datetime.strptime(text[:10], "%Y-%m-%d")
        if str(lang or "en").lower().startswith(("pt", "port")):
            return f"{dt.day} de {PT_MONTH_FULL[dt.month]} de {dt.year}"
        return dt.strftime("%B %d, %Y").replace(" 0", " ")
    except ValueError:
        return text


def find_report_comparison_period(courses_data):
    """Return the first complete comparison period shared by the report data."""
    for course in courses_data:
        comparison = course.get("comparison_period") or {}
        current_date = format_display_date(comparison.get("current_date"))
        previous_date = format_display_date(comparison.get("previous_date"))
        if current_date and previous_date:
            return current_date, previous_date
    return None, None


def generate_course_context_html(course):
    course_name = html.escape(str(course.get("course_name", "Unknown course")))
    course_url = safe_http_url(course.get("course_url"))

    if course_url:
        course_title = (
            f"<a class='course-live-link' href='{course_url}' target='_blank' "
            "rel='noopener noreferrer' onclick='event.stopPropagation()' "
            "title='Open live course in Canvas'>"
            f"{course_name} <span aria-hidden='true'>&#8599;</span></a>"
        )
    else:
        course_title = f"<span class='course-name'>{course_name}</span>"

    return (
        "<div class='course-context'>"
        f"<div class='course-title-row'>{course_title}</div>"
        "</div>"
    )


def link_issue_label(issue):
    """Prefer Canvas-visible title; fall back to relative path."""
    title = (issue or {}).get("display_title") or ""
    title = str(title).strip()
    if title:
        return title
    return (issue or {}).get("relative_path") or "Unknown resource"


def generate_impact_badge_html(impact, lang="en"):
    if impact not in {"Low", "Medium", "High"}:
        return ""
    impact_color = {"Low": "#4caf50", "Medium": "#ffb74d", "High": "#e57373"}[impact]
    is_pt = str(lang or "en").lower().startswith(("pt", "port"))
    if is_pt:
        pt_impact = {"Low": "Baixo", "Medium": "Médio", "High": "Alto"}[impact]
        badge_text = f"Impacto: {pt_impact}"
    else:
        badge_text = f"Impact: {impact}"
    return (
        f"<span class='impact-badge' style='background: {impact_color}22; "
        f"color: {impact_color}; border: 1px solid {impact_color};'>"
        f"{badge_text}</span>"
    )


def _ordered_program_options(program_lists):
    """Return distinct programs ordered canonically, falling back to CANONICAL_PROGRAMS."""
    present_programs = set()
    for programs in program_lists:
        for p in (programs or []):
            text = str(p).strip()
            if text:
                present_programs.add(text)
    ordered = [p for p in CANONICAL_PROGRAMS if p in present_programs] + sorted(
        p for p in present_programs if p not in CANONICAL_PROGRAMS
    )
    return ordered if ordered else list(CANONICAL_PROGRAMS)


def _format_programs_attr(programs):
    """Format a course's program list into a pipe-delimited HTML attribute value."""
    cleaned = list(dict.fromkeys(
        str(p).strip() for p in (programs or []) if str(p).strip()
    ))
    return html.escape("|".join(cleaned), quote=True)


def parity_matching_mode_badge(matching_mode):
    mode = str(matching_mode or "legacy_heuristic")
    if mode == "translation_id":
        return "<span class='parity-mode-badge mode-tid'>TranslationID</span>"
    if mode == "mixed":
        return "<span class='parity-mode-badge mode-mixed'>Mixed ID / Fallback</span>"
    return "<span class='parity-mode-badge'>Legacy Match</span>"


def parity_discrepancy_badge(discrepancy_type):
    label = str(discrepancy_type or "Different Content").strip()
    cls_map = {
        "Missing": "parity-disc-missing",
        "Extra": "parity-disc-extra",
        "Different Content": "parity-disc-different-content",
        "Different Order": "parity-disc-different-order",
    }
    cls = cls_map.get(label, "parity-disc-different-content")
    return f"<span class='parity-disc-pill {cls}'>{html.escape(label)}</span>"


def _normalize_parity_category(category):
    raw = str(category or "page").strip().lower()
    aliases = {
        "pages": "page",
        "assignments": "assignment",
        "discussions": "discussion",
        "quizzes": "quiz",
        "question_banks": "question_bank",
        "rubrics": "rubric",
    }
    return aliases.get(raw, raw)


def parity_category_badge(category):
    labels = {
        "page": "Page",
        "syllabus": "Syllabus",
        "assignment": "Assignment",
        "discussion": "Discussion",
        "quiz": "Quiz",
        "question_bank": "Question Bank",
        "rubric": "Rubric",
    }
    key = _normalize_parity_category(category)
    label = labels.get(key, key.replace("_", " ").title())
    return f"<span class='parity-cat-chip'>{html.escape(label)}</span>"


def _build_location_cell_html(en_title, pt_title, en_url, pt_url):
    """Build merged Location cell content showing clickable EN and PT page links."""
    safe_en_url = safe_http_url(en_url)
    safe_pt_url = safe_http_url(pt_url)
    en_label = html.escape(str(en_title or "English Page"))
    pt_label = html.escape(str(pt_title or "Portuguese Page"))

    parts = []
    if en_title or safe_en_url:
        if safe_en_url:
            en_link = (
                f"<a class='parity-loc-link' href='{safe_en_url}' target='_blank' "
                "rel='noopener noreferrer' title='Open canonical EN item in Canvas'>"
                f"{en_label} <span aria-hidden='true'>&#8599;</span></a>"
            )
        else:
            en_link = f"<strong>{en_label}</strong>"
        parts.append(
            f"<div class='parity-loc-lang-row'><span class='parity-lang-tag'>EN</span>{en_link}</div>"
        )

    if pt_title or safe_pt_url:
        if safe_pt_url:
            pt_link = (
                f"<a class='parity-loc-link' href='{safe_pt_url}' target='_blank' "
                "rel='noopener noreferrer' title='Open Portuguese item in Canvas'>"
                f"{pt_label} <span aria-hidden='true'>&#8599;</span></a>"
            )
        else:
            pt_link = f"<strong>{pt_label}</strong>"
        parts.append(
            f"<div class='parity-loc-lang-row'><span class='parity-lang-tag parity-lang-pt'>PT</span>{pt_link}</div>"
        )

    return "".join(parts) or "<strong>Canvas Item</strong>"


def _classify_highlight_status(item):
    en_title = str(item.get("en_title") or "").strip()
    pt_title = str(item.get("pt_title") or "").strip()
    msg = str(item.get("message") or "").lower()
    if (en_title and not pt_title) or "missing in pt" in msg or "unmatched in pt" in msg:
        return "missing_pt"
    if (pt_title and not en_title) or "no en counterpart" in msg or "no en match" in msg or "unmatched to en" in msg:
        return "extra_pt"
    return "drift"


PARITY_INTENTIONAL_ACTION = "Intentional difference, keep as is"
PARITY_OTHER_ACTION = "Other"
PARITY_ACTION_OPTIONS = {
    "missing_pt": [
        "Add to Portuguese",
        "Remove from English",
        PARITY_INTENTIONAL_ACTION,
        PARITY_OTHER_ACTION,
    ],
    "extra_pt": [
        "Add to English",
        "Remove from Portuguese",
        PARITY_INTENTIONAL_ACTION,
        PARITY_OTHER_ACTION,
    ],
    "drift": [
        PARITY_INTENTIONAL_ACTION,
        "Fix Portuguese to match English",
        "Fix English to match Portuguese",
        PARITY_OTHER_ACTION,
    ],
}
_PARITY_ACTION_ALIASES = {
    "Remove from PT": "Remove from Portuguese",
    "Fix PT to match EN": "Fix Portuguese to match English",
    "Fix EN to match PT": "Fix English to match Portuguese",
}


def _is_other_parity_action(action_val):
    val = str(action_val or "").strip()
    return val == PARITY_OTHER_ACTION or val.startswith(f"{PARITY_OTHER_ACTION}:")


def _extract_other_instructions(action_val):
    val = str(action_val or "").strip()
    if val.startswith(f"{PARITY_OTHER_ACTION}:"):
        return val[len(PARITY_OTHER_ACTION) + 1:].strip()
    return ""


def _resolve_parity_action(item):
    if not isinstance(item, dict):
        return ""
    raw = str(item.get("action") or "").strip()
    if raw:
        return _PARITY_ACTION_ALIASES.get(raw, raw)
    if item.get("intentional"):
        return PARITY_INTENTIONAL_ACTION
    return ""


def _render_parity_action_select(course_code, disc_id, source_section, selected_action=""):
    options = PARITY_ACTION_OPTIONS.get(source_section) or []
    if not options:
        return ""
    course_js = html.escape(json.dumps(str(course_code or "")), quote=True)
    disc_id_js = html.escape(json.dumps(str(disc_id or "")), quote=True)
    selected = str(selected_action or "").strip()
    is_other = _is_other_parity_action(selected)
    select_val = PARITY_OTHER_ACTION if is_other else selected
    opts_html = [f"<option value=''{'' if select_val else ' selected'}>Select action…</option>"]
    for opt in options:
        sel = " selected" if select_val == opt else ""
        safe_opt = html.escape(opt, quote=True)
        opts_html.append(f"<option value='{safe_opt}'{sel}>{html.escape(opt)}</option>")
    other_note_html = ""
    if is_other:
        instr = _extract_other_instructions(selected)
        if instr:
            other_note_html = (
                f"<div class='parity-other-saved'>"
                f"<div class='parity-other-saved-label'>Instructions</div>"
                f"<div class='parity-other-saved-text'>{html.escape(instr)}</div>"
                f"<button type='button' class='parity-other-edit-btn' "
                f"onclick=\"window.editParityOtherAction(this, {course_js}, {disc_id_js})\">Edit</button>"
                f"</div>"
            )
    return (
        f"<div class='parity-action-control' data-disc-id='{html.escape(str(disc_id or ''), quote=True)}'>"
        f"<select class='parity-action-select' aria-label='Select action' "
        f"onchange=\"window.onParityActionChange(this, {course_js}, {disc_id_js})\">"
        f"{''.join(opts_html)}</select>"
        f"{other_note_html}"
        f"</div>"
    )


def _render_parity_qa_item(row, section_kind, course_code=""):
    cat_badge = parity_category_badge(row.get("category", "page"))
    raw_en_t = str(row.get("en_title") or "")
    raw_pt_t = str(row.get("pt_title") or "")
    en_t = html.escape(raw_en_t or "—")
    pt_t = html.escape(raw_pt_t or "—")
    en_url = str(row.get("en_url") or "")
    pt_url = str(row.get("pt_url") or "")
    discrepancies = row.get("discrepancies") or []
    item_id = str(row.get("id") or "")
    safe_item_id = html.escape(item_id, quote=True)
    page_key = html.escape(str(row.get("page_key") or item_id or raw_en_t or raw_pt_t), quote=True)

    if section_kind == "missing_pt":
        pill = "<span class='parity-status-pill parity-status-missing_pt'>Missing in PT</span>"
        title_html = f"{cat_badge}<strong>{en_t}</strong>"
        loc_html = _build_location_cell_html(raw_en_t, "", en_url, "")
        detail_txt = html.escape(str(row.get("detail") or "EN item is missing in PT."))
        action_select = _render_parity_action_select(course_code, item_id, "missing_pt", _resolve_parity_action(row))
        body_html = (
            f"<div class='parity-item-detail-row' data-disc-id='{safe_item_id}' style='color: var(--audit-red); font-size: 0.88rem;'>"
            f"<div class='parity-item-detail-main'>{loc_html}<div style='margin-top: 4px;'>{detail_txt}</div></div>"
            f"<div class='parity-action-inline'><span class='parity-action-label'>Action</span>{action_select}</div>"
            f"</div>"
        )
    elif section_kind == "extra_pt":
        pill = "<span class='parity-status-pill parity-status-extra_pt'>Extra in PT</span>"
        title_html = f"{cat_badge}<strong>{pt_t}</strong>"
        loc_html = _build_location_cell_html("", raw_pt_t, "", pt_url)
        detail_txt = html.escape(str(row.get("detail") or "PT item has no EN counterpart."))
        action_select = _render_parity_action_select(course_code, item_id, "extra_pt", _resolve_parity_action(row))
        body_html = (
            f"<div class='parity-item-detail-row' data-disc-id='{safe_item_id}' style='color: var(--audit-navy-2); font-size: 0.88rem;'>"
            f"<div class='parity-item-detail-main'>{loc_html}<div style='margin-top: 4px;'>{detail_txt}</div></div>"
            f"<div class='parity-action-inline'><span class='parity-action-label'>Action</span>{action_select}</div>"
            f"</div>"
        )
    elif section_kind == "drift":
        title_html = (
            f"{cat_badge}"
            f"<strong>{en_t}</strong>"
            f'<span style="color: var(--text-muted);">&rarr;</span>'
            f"<span>{pt_t}</span>"
        )
        if discrepancies:
            cnt = len(discrepancies)
            pill = f"<span class='parity-status-pill parity-status-drift'>{cnt} Discrepanc{'y' if cnt == 1 else 'ies'}</span>"
            merged_loc_html = _build_location_cell_html(raw_en_t, raw_pt_t, en_url, pt_url)
            rowspan_attr = f" rowspan='{cnt}'" if cnt > 1 else ""
            disc_rows = []
            for idx_d, d in enumerate(discrepancies):
                disc_id = str(d.get("id") or "")
                safe_disc_id = html.escape(disc_id, quote=True)
                sub_loc = html.escape(str(d.get("location") or ""))
                en_snip = html.escape(str(d.get("english") or "[N/A]"))
                pt_snip = html.escape(str(d.get("portuguese") or "[N/A]"))
                d_badge = parity_discrepancy_badge(d.get("discrepancy_type"))
                desc = html.escape(str(d.get("description") or ""))
                desc_cell = (
                    f"<div class='parity-row-element'>{sub_loc}</div><div>{desc}</div>"
                    if sub_loc
                    else desc
                )
                loc_td = (
                    f"<td class='parity-location-merged'{rowspan_attr}>{merged_loc_html}</td>"
                    if idx_d == 0
                    else ""
                )
                action_select = _render_parity_action_select(
                    course_code, disc_id, "drift", _resolve_parity_action(d)
                )
                disc_rows.append(
                    f"<tr data-disc-id='{safe_disc_id}'>"
                    f"{loc_td}"
                    f"<td class='parity-snippet'>{en_snip}</td>"
                    f"<td class='parity-snippet'>{pt_snip}</td>"
                    f"<td>{d_badge}</td>"
                    f"<td>{desc_cell}</td>"
                    f"<td class='parity-action-cell'>{action_select}</td>"
                    "</tr>"
                )
            body_html = f"""
            <div class="parity-table-wrap">
                <table class="parity-table">
                    <thead>
                        <tr>
                            <th>Location</th>
                            <th>English (Canon)</th>
                            <th>Portuguese (Translated)</th>
                            <th>Discrepancy Type</th>
                            <th>Description</th>
                            <th>Action</th>
                        </tr>
                    </thead>
                    <tbody>
                        {"".join(disc_rows)}
                    </tbody>
                </table>
            </div>
            """
        else:
            pill = "<span class='parity-status-pill parity-status-drift'>Different Content</span>"
            loc_html = _build_location_cell_html(raw_en_t, raw_pt_t, en_url, pt_url)
            detail_txt = html.escape(str(row.get("detail") or "Content differs between EN and PT."))
            action_select = _render_parity_action_select(course_code, item_id, "drift", _resolve_parity_action(row))
            body_html = (
                f"<div class='parity-item-detail-row' data-disc-id='{safe_item_id}' style='font-size: 0.88rem;'>"
                f"<div class='parity-item-detail-main'>{loc_html}<div style='margin-top: 6px;'>{detail_txt}</div></div>"
                f"<div class='parity-action-inline'><span class='parity-action-label'>Action</span>{action_select}</div>"
                f"</div>"
            )
    elif section_kind == "no_tid":
        lang = str(row.get("language") or "EN").upper()
        is_pt = lang == "PT"
        lang_tag = (
            "<span class='parity-lang-tag parity-lang-pt'>PT</span>"
            if is_pt
            else "<span class='parity-lang-tag'>EN</span>"
        )
        raw_title = str(row.get("title") or row.get("en_title") or row.get("pt_title") or "")
        safe_title = html.escape(raw_title or "—")
        item_url = str(row.get("url") or (row.get("pt_url") if is_pt else row.get("en_url")) or "")
        pill = "<span class='parity-status-pill parity-status-no_tid'>No Translation ID</span>"
        title_html = f"{cat_badge}{lang_tag}<strong>{safe_title}</strong>"
        loc_html = (
            _build_location_cell_html("", raw_title, "", item_url)
            if is_pt
            else _build_location_cell_html(raw_title, "", item_url, "")
        )
        lang_word = "Portuguese (PT)" if is_pt else "English (EN)"
        body_html = (
            f"<div style='color: #5b21b6; font-size: 0.88rem;'>{loc_html}"
            f"<div style='margin-top: 4px;'>This {lang_word} item does not have a Translation ID.</div></div>"
        )
    else:
        pill = "<span class='parity-status-pill parity-status-aligned'>Aligned</span>"
        title_html = (
            f"{cat_badge}"
            f"<strong>{en_t}</strong>"
            f'<span style="color: var(--text-muted);">&rarr;</span>'
            f"<span>{pt_t}</span>"
        )
        detail_txt = html.escape(
            str(row.get("detail") or "Comparison complete: The Portuguese translation perfectly matches the English canon.")
        )
        body_html = f"<div class='parity-perfect-match'>{detail_txt}</div>"

    disc_attr = f" data-disc-id='{safe_item_id}'" if (item_id and section_kind in {"missing_pt", "extra_pt", "no_tid"}) else ""
    return f"""
    <details class="parity-page-qa-item">
        <summary data-page-key="{page_key}"{disc_attr}>
            <span class="parity-page-qa-title">
                {title_html}
            </span>
            {pill}
        </summary>
        <div class="parity-page-qa-body">
            {body_html}
        </div>
    </details>
    """


def _render_actioned_items_table_html(items, course_code="", empty_msg="No items found."):
    if not items:
        return f"<p class='parity-section-empty'>{html.escape(empty_msg)}</p>"
    rows_html = []
    for d in items:
        disc_id = str(d.get("id") or "")
        safe_id = html.escape(disc_id, quote=True)
        source_section = str(d.get("source_section") or "drift")
        cat_badge = parity_category_badge(d.get("category", "page"))
        loc_html = _build_location_cell_html(
            d.get("en_title") or "",
            d.get("pt_title") or "",
            d.get("en_url") or "",
            d.get("pt_url") or "",
        )
        sub_loc = html.escape(str(d.get("location") or ""))
        en_snip = html.escape(str(d.get("english") or "[N/A]"))
        pt_snip = html.escape(str(d.get("portuguese") or "[N/A]"))
        if source_section == "missing_pt":
            d_badge = "<span class='parity-status-pill parity-status-missing_pt'>Missing in PT</span>"
        elif source_section == "extra_pt":
            d_badge = "<span class='parity-status-pill parity-status-extra_pt'>Extra in PT</span>"
        else:
            d_badge = parity_discrepancy_badge(d.get("discrepancy_type"))
        desc = html.escape(str(d.get("description") or d.get("detail") or ""))
        desc_cell = (
            f"<div class='parity-row-element'>{sub_loc}</div><div>{desc}</div>"
            if sub_loc
            else desc
        )
        action_select = _render_parity_action_select(
            course_code, disc_id, source_section, _resolve_parity_action(d)
        )
        rows_html.append(
            f"<tr data-disc-id='{safe_id}'>"
            f"<td class='parity-location-merged'><div style='margin-bottom: 4px;'>{cat_badge}</div>{loc_html}</td>"
            f"<td class='parity-snippet'>{en_snip}</td>"
            f"<td class='parity-snippet'>{pt_snip}</td>"
            f"<td>{d_badge}</td>"
            f"<td>{desc_cell}</td>"
            f"<td class='parity-action-cell'>{action_select}</td>"
            "</tr>"
        )
    return f"""
    <div class="parity-table-wrap">
        <table class="parity-table">
            <thead>
                <tr>
                    <th>Location</th>
                    <th>English (Canon)</th>
                    <th>Portuguese (Translated)</th>
                    <th>Discrepancy Type</th>
                    <th>Description</th>
                    <th>Action</th>
                </tr>
            </thead>
            <tbody>
                {"".join(rows_html)}
            </tbody>
        </table>
    </div>
    """


def _render_intentional_table_html(intentional_items, course_code=""):
    return _render_actioned_items_table_html(
        intentional_items,
        course_code=course_code,
        empty_msg="No differences have been marked as intentional.",
    )


def _section_gap_count(rows_list, kind):
    if kind == "drift":
        return sum(len(r.get("discrepancies") or []) or 1 for r in rows_list)
    return len(rows_list)


def _partition_parity_sections(parity):
    """Partition a parity dict into the exact sections rendered in the report,
    ensuring every discrepancy has an ID and splitting intentional Different Content items."""
    en_code = str(parity.get("en_code") or "COURSE").strip().upper()
    prefix = re.sub(r"[^A-Za-z0-9]", "", en_code) or "COURSE"
    fallback_counter = [0]
    used_ids = set()

    def _ensure_id(existing_id):
        val = str(existing_id or "").strip()
        if val:
            used_ids.add(val)
            return val
        while True:
            fallback_counter[0] += 1
            cand = f"{prefix}-{fallback_counter[0]:03d}"
            if cand not in used_ids:
                used_ids.add(cand)
                return cand

    page_rows = parity.get("page_rows") or []
    highlight_items = parity.get("highlights") or []

    represented_tids = {
        str(r.get("translation_id") or "") for r in page_rows if r.get("translation_id")
    }
    represented_keys = {
        (
            _normalize_parity_category(r.get("category", "page")),
            str(r.get("en_title") or "").strip().lower(),
            str(r.get("pt_title") or "").strip().lower(),
        )
        for r in page_rows
    }

    combined_rows = [dict(r) for r in page_rows]
    for item in highlight_items:
        msg_low = str(item.get("message") or "").lower()
        if "missing a translationid" in msg_low:
            continue
        tid = str(item.get("translation_id") or "")
        if tid and tid in represented_tids:
            continue
        norm_cat = _normalize_parity_category(item.get("category", "page"))
        key = (
            norm_cat,
            str(item.get("en_title") or "").strip().lower(),
            str(item.get("pt_title") or "").strip().lower(),
        )
        if key in represented_keys:
            continue
        represented_keys.add(key)
        combined_rows.append({
            "id": item.get("id") or "",
            "category": norm_cat,
            "translation_id": tid,
            "en_title": item.get("en_title") or "",
            "pt_title": item.get("pt_title") or "",
            "en_url": item.get("en_url") or "",
            "pt_url": item.get("pt_url") or "",
            "status": _classify_highlight_status(item),
            "detail": item.get("message") or "",
            "action": item.get("action") or "",
            "intentional": bool(item.get("intentional")),
            "discrepancies": [],
        })

    category_order = {
        "syllabus": 0,
        "page": 1,
        "assignment": 2,
        "discussion": 3,
        "quiz": 4,
        "question_bank": 5,
        "rubric": 6,
    }

    def _row_sort_key(row):
        cat = _normalize_parity_category(row.get("category", "page"))
        title = str(row.get("en_title") or row.get("pt_title") or "").lower()
        return (category_order.get(cat, 99), cat, title)

    missing_pt_rows = []
    extra_pt_rows = []
    raw_diff_rows = []
    aligned_rows = []

    for row in combined_rows:
        status = str(row.get("status") or "aligned")
        discrepancies = row.get("discrepancies") or []
        if status == "missing_pt":
            missing_pt_rows.append(row)
        elif status == "extra_pt":
            extra_pt_rows.append(row)
        elif status == "drift" or discrepancies:
            raw_diff_rows.append(row)
        else:
            aligned_rows.append(row)

    missing_pt_rows.sort(key=_row_sort_key)
    extra_pt_rows.sort(key=_row_sort_key)
    raw_diff_rows.sort(key=_row_sort_key)
    aligned_rows.sort(key=_row_sort_key)

    # Pre-seed used_ids with any tracker-assigned IDs so fallback IDs never collide
    for r in missing_pt_rows + extra_pt_rows + raw_diff_rows:
        if r.get("id"):
            used_ids.add(str(r["id"]).strip())
        for d in (r.get("discrepancies") or []):
            if d.get("id"):
                used_ids.add(str(d["id"]).strip())
    for item in (parity.get("items_without_translation_id") or []):
        if item.get("id"):
            used_ids.add(str(item["id"]).strip())

    # Ensure IDs on missing & extra rows and partition into open vs Actions vs Intentional Differences
    open_missing_pt_rows = []
    open_extra_pt_rows = []
    diff_content_rows = []
    action_items = []
    intentional_items = []
    all_missing_client_items = []
    all_extra_client_items = []
    all_diff_client_items = []

    for r in missing_pt_rows:
        r["id"] = _ensure_id(r.get("id"))
        cat = _normalize_parity_category(r.get("category", "page"))
        act = _resolve_parity_action(r)
        is_int = act == PARITY_INTENTIONAL_ACTION
        r["action"] = act
        r["intentional"] = is_int
        flat = {
            "id": r["id"],
            "source_section": "missing_pt",
            "category": cat,
            "en_title": str(r.get("en_title") or ""),
            "pt_title": "",
            "en_url": str(r.get("en_url") or ""),
            "pt_url": "",
            "location": "",
            "english": str(r.get("en_title") or "[N/A]"),
            "portuguese": "[N/A]",
            "discrepancy_type": "Missing in PT",
            "description": str(r.get("detail") or "EN item is missing in PT."),
            "detail": str(r.get("detail") or "EN item is missing in PT."),
            "action": act,
            "intentional": is_int,
        }
        all_missing_client_items.append(flat)
        if is_int:
            intentional_items.append(flat)
        elif act:
            action_items.append(flat)
        else:
            open_missing_pt_rows.append(r)

    for r in extra_pt_rows:
        r["id"] = _ensure_id(r.get("id"))
        cat = _normalize_parity_category(r.get("category", "page"))
        act = _resolve_parity_action(r)
        is_int = act == PARITY_INTENTIONAL_ACTION
        r["action"] = act
        r["intentional"] = is_int
        flat = {
            "id": r["id"],
            "source_section": "extra_pt",
            "category": cat,
            "en_title": "",
            "pt_title": str(r.get("pt_title") or ""),
            "en_url": "",
            "pt_url": str(r.get("pt_url") or ""),
            "location": "",
            "english": "[N/A]",
            "portuguese": str(r.get("pt_title") or "[N/A]"),
            "discrepancy_type": "Extra in PT",
            "description": str(r.get("detail") or "PT item has no EN counterpart."),
            "detail": str(r.get("detail") or "PT item has no EN counterpart."),
            "action": act,
            "intentional": is_int,
        }
        all_extra_client_items.append(flat)
        if is_int:
            intentional_items.append(flat)
        elif act:
            action_items.append(flat)
        else:
            open_extra_pt_rows.append(r)

    for idx_r, row in enumerate(raw_diff_rows):
        cat = _normalize_parity_category(row.get("category", "page"))
        page_key = f"{cat}|{str(row.get('en_title') or '').strip().lower()}|{str(row.get('pt_title') or '').strip().lower()}|{idx_r}"
        discrepancies = row.get("discrepancies") or []
        if discrepancies:
            open_discs = []
            for d in discrepancies:
                d_copy = dict(d)
                d_copy["id"] = _ensure_id(d_copy.get("id"))
                act = _resolve_parity_action(d_copy)
                is_int = act == PARITY_INTENTIONAL_ACTION
                d_copy["action"] = act
                d_copy["intentional"] = is_int
                flat = {
                    "id": d_copy["id"],
                    "source_section": "drift",
                    "page_key": page_key,
                    "category": cat,
                    "en_title": str(row.get("en_title") or ""),
                    "pt_title": str(row.get("pt_title") or ""),
                    "en_url": str(row.get("en_url") or ""),
                    "pt_url": str(row.get("pt_url") or ""),
                    "location": str(d_copy.get("location") or ""),
                    "english": str(d_copy.get("english") or "[N/A]"),
                    "portuguese": str(d_copy.get("portuguese") or "[N/A]"),
                    "discrepancy_type": str(d_copy.get("discrepancy_type") or "Different Content"),
                    "description": str(d_copy.get("description") or ""),
                    "detail": str(row.get("detail") or ""),
                    "has_table_detail": True,
                    "action": act,
                    "intentional": is_int,
                }
                all_diff_client_items.append(flat)
                if is_int:
                    intentional_items.append(flat)
                elif act:
                    action_items.append(flat)
                else:
                    open_discs.append(d_copy)
            if open_discs:
                row_copy = dict(row)
                row_copy["page_key"] = page_key
                row_copy["discrepancies"] = open_discs
                diff_content_rows.append(row_copy)
        else:
            row_copy = dict(row)
            row_copy["id"] = _ensure_id(row_copy.get("id"))
            row_copy["page_key"] = page_key
            act = _resolve_parity_action(row_copy)
            is_int = act == PARITY_INTENTIONAL_ACTION
            row_copy["action"] = act
            row_copy["intentional"] = is_int
            flat = {
                "id": row_copy["id"],
                "source_section": "drift",
                "page_key": page_key,
                "category": cat,
                "en_title": str(row_copy.get("en_title") or ""),
                "pt_title": str(row_copy.get("pt_title") or ""),
                "en_url": str(row_copy.get("en_url") or ""),
                "pt_url": str(row_copy.get("pt_url") or ""),
                "location": "",
                "english": "[N/A]",
                "portuguese": "[N/A]",
                "discrepancy_type": "Different Content",
                "description": str(row_copy.get("detail") or "Content differs between EN and PT."),
                "detail": str(row_copy.get("detail") or ""),
                "has_table_detail": False,
                "action": act,
                "intentional": is_int,
            }
            all_diff_client_items.append(flat)
            if is_int:
                intentional_items.append(flat)
            elif act:
                action_items.append(flat)
            else:
                diff_content_rows.append(row_copy)

    # Missing in Portuguese and Extra in Portuguese take priority over
    # Without Translation ID — never display the same item in both sections.
    prioritized_missing_extra = set()
    for r in missing_pt_rows:
        cat = _normalize_parity_category(r.get("category", "page"))
        t = str(r.get("en_title") or "").strip().lower()
        if t:
            prioritized_missing_extra.add(("EN", cat, t))
    for r in extra_pt_rows:
        cat = _normalize_parity_category(r.get("category", "page"))
        t = str(r.get("pt_title") or "").strip().lower()
        if t:
            prioritized_missing_extra.add(("PT", cat, t))

    no_tid_rows = []
    if "items_without_translation_id" in parity:
        for item in parity.get("items_without_translation_id") or []:
            cat = _normalize_parity_category(item.get("category", "page"))
            lang = str(item.get("language") or "EN").upper()
            title = item.get("title") or ""
            if (lang, cat, str(title).strip().lower()) in prioritized_missing_extra:
                continue
            no_tid_rows.append({
                "id": _ensure_id(item.get("id")),
                "category": cat,
                "language": lang,
                "title": title,
                "url": item.get("url") or "",
            })
    else:
        seen_no_tid = set()
        for row in combined_rows:
            if row.get("translation_id") or row.get("status") in {"missing_pt", "extra_pt"}:
                continue
            cat = _normalize_parity_category(row.get("category", "page"))
            if row.get("en_title"):
                key = ("EN", cat, str(row.get("en_title")).strip().lower())
                if key not in seen_no_tid and key not in prioritized_missing_extra:
                    seen_no_tid.add(key)
                    no_tid_rows.append({
                        "id": _ensure_id(""),
                        "category": cat,
                        "language": "EN",
                        "title": row.get("en_title") or "",
                        "url": row.get("en_url") or "",
                    })
            if row.get("pt_title"):
                key = ("PT", cat, str(row.get("pt_title")).strip().lower())
                if key not in seen_no_tid and key not in prioritized_missing_extra:
                    seen_no_tid.add(key)
                    no_tid_rows.append({
                        "id": _ensure_id(""),
                        "category": cat,
                        "language": "PT",
                        "title": row.get("pt_title") or "",
                        "url": row.get("pt_url") or "",
                    })

    no_tid_rows.sort(
        key=lambda r: (
            0 if r.get("language") == "EN" else 1,
            category_order.get(_normalize_parity_category(r.get("category", "page")), 99),
            str(r.get("title") or "").lower(),
        )
    )

    total_gaps = (
        _section_gap_count(open_missing_pt_rows, "missing_pt")
        + _section_gap_count(open_extra_pt_rows, "extra_pt")
        + _section_gap_count(diff_content_rows, "drift")
        + _section_gap_count(no_tid_rows, "no_tid")
        + len(action_items)
    )

    client_data = {
        "en_code": en_code,
        "missing_items": all_missing_client_items,
        "extra_items": all_extra_client_items,
        "diff_items": all_diff_client_items,
        "no_tid_items": [
            {
                "id": r.get("id") or "",
                "language": str(r.get("language") or "EN"),
                "category": _normalize_parity_category(r.get("category", "page")),
                "title": str(r.get("title") or ""),
                "url": str(r.get("url") or ""),
            }
            for r in no_tid_rows
        ],
        "aligned_items": [
            {
                "category": _normalize_parity_category(r.get("category", "page")),
                "en_title": str(r.get("en_title") or ""),
                "pt_title": str(r.get("pt_title") or ""),
                "en_url": str(r.get("en_url") or ""),
                "pt_url": str(r.get("pt_url") or ""),
                "detail": str(r.get("detail") or "Aligned"),
            }
            for r in aligned_rows
        ],
    }

    return {
        "missing_pt_rows": open_missing_pt_rows,
        "extra_pt_rows": open_extra_pt_rows,
        "diff_content_rows": diff_content_rows,
        "action_items": action_items,
        "intentional_items": intentional_items,
        "no_tid_rows": no_tid_rows,
        "aligned_rows": aligned_rows,
        "total_gaps": total_gaps,
        "has_rows": bool(combined_rows or no_tid_rows),
        "client_data": client_data,
    }


def parity_display_gap_count(parity):
    """Return the course header gap total matching the sum of displayed issue sections."""
    if not parity:
        return 0
    sections = _partition_parity_sections(parity)
    if sections["has_rows"]:
        return sections["total_gaps"]
    stats = parity.get("stats") or {}
    return int(stats.get("actionable_findings") or 0)


def generate_en_pt_parity_html(parity, compact=False):
    """Render EN-canon vs PT language parity audit grouped into issue sections,
    Intentional Differences, and a collapsed Aligned section."""
    if not parity:
        return ""

    course_code = str(parity.get("en_code") or "COURSE").strip().upper()
    sections = _partition_parity_sections(parity)
    missing_pt_rows = sections["missing_pt_rows"]
    extra_pt_rows = sections["extra_pt_rows"]
    diff_content_rows = sections["diff_content_rows"]
    action_items = sections["action_items"]
    intentional_items = sections["intentional_items"]
    no_tid_rows = sections["no_tid_rows"]
    aligned_rows = sections["aligned_rows"]

    def _render_section(section_cls, title, rows_list, kind, empty_msg):
        if rows_list:
            content = "".join(_render_parity_qa_item(r, kind, course_code=course_code) for r in rows_list)
        else:
            content = f"<p class='parity-section-empty'>{html.escape(empty_msg)}</p>"
        gap_count = _section_gap_count(rows_list, kind)
        return f"""
        <details class="parity-section-group {section_cls}">
            <summary class="parity-section-header">
                <span class="parity-section-title">{html.escape(title)}</span>
                <span class="parity-section-meta">
                    <span class="parity-section-count">{gap_count}</span>
                    <span class="parity-section-chevron" aria-hidden="true">&#9660;</span>
                </span>
            </summary>
            <div class="parity-section-body">
                {content}
            </div>
        </details>
        """

    actions_body = _render_actioned_items_table_html(
        action_items,
        course_code=course_code,
        empty_msg="No actions have been selected yet.",
    )
    actions_section_html = f"""
        <details class="parity-section-group parity-section-actions">
            <summary class="parity-section-header">
                <span class="parity-section-title">Actions</span>
                <span class="parity-section-meta">
                    <span class="parity-section-count">{len(action_items)}</span>
                    <span class="parity-section-chevron" aria-hidden="true">&#9660;</span>
                </span>
            </summary>
            <div class="parity-section-body">
                {actions_body}
            </div>
        </details>
    """

    intentional_body = _render_intentional_table_html(intentional_items, course_code=course_code)
    intentional_section_html = f"""
        <details class="parity-section-group parity-section-intentional">
            <summary class="parity-section-header">
                <span class="parity-section-title">Intentional Differences</span>
                <span class="parity-section-meta">
                    <span class="parity-section-count">{len(intentional_items)}</span>
                    <span class="parity-section-chevron" aria-hidden="true">&#9660;</span>
                </span>
            </summary>
            <div class="parity-section-body">
                {intentional_body}
            </div>
        </details>
    """

    sections_html = [
        _render_section(
            "parity-section-missing",
            "Missing in Portuguese",
            missing_pt_rows,
            "missing_pt",
            "No canonical English items are missing in Portuguese.",
        ),
        _render_section(
            "parity-section-extra",
            "Extra in Portuguese",
            extra_pt_rows,
            "extra_pt",
            "No unmatched Portuguese-only items found.",
        ),
        _render_section(
            "parity-section-diff",
            "Different Content",
            diff_content_rows,
            "drift",
            "No content discrepancies found across matched items.",
        ),
        _render_section(
            "parity-section-no-tid",
            "Without Translation ID",
            no_tid_rows,
            "no_tid",
            "All Canvas items have a Translation ID.",
        ),
        actions_section_html,
        intentional_section_html,
    ]

    if aligned_rows:
        aligned_items_html = "".join(
            _render_parity_qa_item(r, "aligned", course_code=course_code) for r in aligned_rows
        )
        sections_html.append(
            f"""
            <details class="parity-aligned-section">
                <summary>
                    <span>Aligned</span>
                    <span class="parity-section-meta">
                        <span class="parity-section-chevron" aria-hidden="true">&#9660;</span>
                    </span>
                </summary>
                <div class="parity-aligned-body">
                    {aligned_items_html}
                </div>
            </details>
            """
        )

    return "".join(sections_html)


def generate_attribution_html(item):
    attribution = item.get("attribution")
    if not attribution:
        return "", ""

    actors = attribution.get("actors", [])
    unique_names = list(dict.fromkeys(
        actor.get("name", "Unknown user") for actor in actors
    ))
    verb = attribution.get("verb", "Changed by")

    if len(unique_names) == 1:
        badge_text = f"{verb} {unique_names[0]}"
        badge_class = "attribution-known"
    elif len(unique_names) > 1:
        badge_text = f"{verb} {len(unique_names)} people"
        badge_class = "attribution-known"
    elif attribution.get("unattributed_revision_count", 0):
        badge_text = "Canvas/system change"
        badge_class = "attribution-system"
    else:
        badge_text = "Editor Unavailable"
        badge_class = "attribution-unavailable"

    badge_html = (
        f"<span class='label {badge_class}'>"
        f"{html.escape(badge_text)}</span>"
    )

    # Skip the generic "Attribution status / no editor exposed" explainer.
    if (
        attribution.get("status") == "unavailable"
        and not actors
        and not attribution.get("unattributed_revision_count")
    ):
        return badge_html, ""

    default_source_labels = {
        "canvas_page_revisions": "Canvas page history",
        "canvas_files_api": "Canvas file metadata",
        "canvas_discussions_api": "Canvas discussion metadata",
        "canvas_course_audit_api": "Canvas course audit log",
    }
    source_label = attribution.get("source_label") or default_source_labels.get(
        attribution.get("source", "canvas_page_revisions"),
        "Attribution details",
    )
    source_label = html.escape(str(source_label))
    details = [f"<div class='attribution-details'><strong>{source_label}</strong>"]
    if actors:
        details.append("<ul>")
        for actor in actors:
            name = html.escape(str(actor.get("name", "Unknown user")))
            changed_at = html.escape(str(actor.get("changed_at", "Unknown time")))
            profile_url = actor.get("profile_url")
            if profile_url:
                safe_url = html.escape(str(profile_url), quote=True)
                name = (
                    f"<a href='{safe_url}' target='_blank' rel='noopener noreferrer'>"
                    f"{name}</a>"
                )
            details.append(f"<li>{name} — {changed_at}</li>")
        details.append("</ul>")

    unattributed_count = attribution.get("unattributed_revision_count", 0)
    if unattributed_count:
        details.append(
            f"<p>{unattributed_count} matching revision(s) had no Canvas user "
            "and may have been produced by an import or system process.</p>"
        )

    reason = attribution.get("reason")
    if reason:
        details.append(f"<p>{html.escape(str(reason))}</p>")

    if attribution.get("window_precision") == "date_fallback":
        details.append(
            "<p><em>Attribution used date-only snapshot boundaries because exact "
            "export metadata was unavailable.</em></p>"
        )

    details.append("</div>")
    return badge_html, "".join(details)

PT_STATUS_LABELS = {
    "Added": "Adicionado",
    "Deleted": "Removido",
    "Modified": "Modificado",
    "Modified (Binary/Metadata)": "Modificado (Binário/Metadados)",
}

PT_SEMANTIC_LABELS = {
    "External Resource": "Recurso Externo",
    "Content Change": "Alteração de Conteúdo",
    "Grading Rule": "Regra de Avaliação",
}

PT_SYSTEM_FILE_TITLES = {
    "Modules Page": "Página de Módulos",
    "imsmanifest.xml": "Página de Módulos",
    "Modules Layout": "Estrutura dos Módulos",
    "course_settings/module_meta.xml": "Estrutura dos Módulos",
    "Assignment Groups & Weights": "Grupos de Tarefas e Pesos",
    "course_settings/assignment_groups.xml": "Grupos de Tarefas e Pesos",
    "Course Files": "Arquivos do Curso",
    "course_settings/files_meta.xml": "Arquivos do Curso",
    "Course Settings": "Configurações do Curso",
    "course_settings/course_settings.xml": "Configurações do Curso",
    "Syllabus": "Plano de Ensino",
    "course_settings/syllabus.html": "Plano de Ensino",
    "Course Context": "Contexto do Curso",
    "course_settings/context.xml": "Contexto do Curso",
    "Rubrics": "Rubricas",
    "course_settings/rubrics.xml": "Rubricas",
    "Media Captions & Tracks": "Legendas e Faixas de Mídia",
    "course_settings/media_tracks.xml": "Legendas e Faixas de Mídia",
}


def generate_file_item_html(
    item,
    lang="en",
    hide_ai_summary=False,
    *,
    show_instructor_checkbox=False,
    instructor_checked=False,
    item_id="",
    course_name="",
):
    is_pt = str(lang or "en").lower().startswith(("pt", "port"))
    labels_html = "".join([
        f"<span class='label label-{l.lower().replace('/', '-').replace(' ', '-')}'>"
        f"{html.escape(PT_SEMANTIC_LABELS.get(l, l) if is_pt else l)}</span>"
        for l in item["labels"]
        if str(l).strip().lower() not in {"content change", "alteração de conteúdo", "alteracao de conteudo"}
    ])
    attribution_badge, attribution_details = generate_attribution_html(item)
    raw_title = item.get('file_title', item['file_path'])
    if is_pt:
        norm_title = str(raw_title).replace("\\", "/")
        raw_title = PT_SYSTEM_FILE_TITLES.get(norm_title, raw_title)
    display_title = html.escape(raw_title)
    safe_summary = html.escape(item.get('ai_summary', ''))
    raw_status = item['status']
    status_display = PT_STATUS_LABELS.get(raw_status, raw_status) if is_pt else raw_status
    ai_label = "Resumo de IA:" if is_pt else "AI Summary:"

    resolved_item_id = str(item_id or item.get("item_id") or "").strip()
    safe_item_id = html.escape(resolved_item_id, quote=True)
    safe_course_attr = html.escape(str(course_name or ""), quote=True)
    safe_title_attr = html.escape(str(raw_title or ""), quote=True)
    item_id_attr = f' data-item-id="{safe_item_id}"' if resolved_item_id else ""
    selected_cls = " is-instructor-selected" if (show_instructor_checkbox and instructor_checked) else ""

    checkbox_html = ""
    if show_instructor_checkbox and resolved_item_id:
        cb_label = "Mostrar aos instrutores" if is_pt else "Show to instructors"
        checked_attr = " checked" if instructor_checked else ""
        checkbox_html = (
            '<label class="term-instructor-check" onclick="event.stopPropagation()">'
            f'<input type="checkbox" class="term-instructor-checkbox"'
            f' data-item-id="{safe_item_id}"'
            f' data-course="{safe_course_attr}"'
            f' data-title="{safe_title_attr}"'
            f'{checked_attr}'
            ' onchange="toggleInstructorItem(this)">'
            f'<span>{cb_label}</span>'
            '</label>'
        )

    out = f"""
    <div class="file-item{selected_cls}"{item_id_attr}>
        <div class="file-header" onclick="toggleFile(this)" style="cursor: pointer; display: flex; justify-content: space-between; align-items: center; gap: 0.75rem; padding: 0.5rem; background: rgba(255,255,255,0.02); border-radius: 4px;">
            <div style="display: flex; align-items: center; gap: 0.8rem; flex-wrap: wrap; min-width: 0;">
                <span class="status status-{raw_status.split(' ')[0].lower()}">{html.escape(status_display)}</span>
                <span class="file-path">{display_title}</span>
                {labels_html}
                {attribution_badge}
            </div>
            <div style="display: flex; align-items: center; gap: 0.75rem; flex-shrink: 0;">
                {checkbox_html}
                <span class="file-icon" style="color: var(--text-muted); font-size: 0.8rem;">&#9660;</span>
            </div>
        </div>
    """
    
    if item["diff_lines"] or attribution_details:
        ai_html = ""
        if safe_summary and not hide_ai_summary:
            ai_html = f"<div class='ai-summary' style='background: rgba(187, 134, 252, 0.1); border-left: 3px solid var(--accent); padding: 0.8rem; margin-top: 0.5rem; font-size: 0.9rem; border-radius: 4px;'><strong>{ai_label}</strong> {safe_summary}</div>"
        
        out += f"<div class='diff-views-container' style='display: none; padding-top: 1rem;'>{attribution_details}{ai_html}"
        if item["diff_lines"]:
            out += "<pre class='diff-block'>"
            for line in item["diff_lines"]:
                line_safe = line.replace('<', '&lt;').replace('>', '&gt;')
                if line.startswith('+++') or line.startswith('---'):
                    out += f"<div class='diff-meta'>{line_safe}</div>"
                elif line.startswith('+'):
                    out += f"<div class='diff-add'>{line_safe}</div>"
                elif line.startswith('-'):
                    out += f"<div class='diff-remove'>{line_safe}</div>"
                elif line.startswith('@@'):
                    out += f"<div class='diff-chunk'>{line_safe}</div>"
                else:
                    out += f"<div class='diff-context'>{line_safe}</div>"
            out += "</pre>"
        out += "</div>"
        
    out += "</div>"
    return out

WEEKLY_REPORT_FILENAME_RE = re.compile(r"^report_(\d{4})-(\d{2})-(\d{2})\.html$")
PARITY_REPORT_FILENAME_RE = re.compile(r"^parity_report_(\d{4})-(\d{2})-(\d{2})\.html$")


def build_weekly_reports_index(root_dir: str, current_date: str = None) -> list:
    """
    Scan reports/ for official weekly reports matching report_YYYY-MM-DD.html
    (excluding templates, tests, and term reports) and return newest-first entries
    grouped cleanly by Year -> Month -> Week/Date in the sidebar.
    """
    reports_dir = os.path.join(root_dir, "reports")
    by_date = {}

    def _file_has_weekly_sidebar(fpath: str) -> bool:
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as fh:
                return 'id="weekly-sidebar-nav"' in fh.read()
        except OSError:
            return False

    def _add_date(date_str: str, has_sidebar: bool = False):
        try:
            dt = datetime.strptime(str(date_str)[:10], "%Y-%m-%d").date()
        except ValueError:
            return
        iso = dt.isoformat()
        short_month = dt.strftime("%b")
        by_date[iso] = {
            "date": iso,
            "year": dt.year,
            "month": dt.month,
            "month_name": dt.strftime("%B"),
            "day": dt.day,
            "label": f"{short_month} {dt.day}",
            "full_date": f"{short_month} {dt.day}, {dt.year}",
            "filename": f"report_{iso}.html",
            "has_sidebar": bool(has_sidebar),
        }

    if os.path.isdir(reports_dir):
        for name in os.listdir(reports_dir):
            m = WEEKLY_REPORT_FILENAME_RE.match(name)
            if m:
                fpath = os.path.join(reports_dir, name)
                _add_date(
                    f"{m.group(1)}-{m.group(2)}-{m.group(3)}",
                    has_sidebar=_file_has_weekly_sidebar(fpath),
                )

    if current_date:
        _add_date(current_date, has_sidebar=True)

    return [by_date[k] for k in sorted(by_date.keys(), reverse=True)]


def write_weekly_reports_index_js(root_dir: str, entries: list) -> str:
    """Write reports/weekly_reports_index.js so all saved weekly reports share live sidebar links."""
    import tempfile

    reports_dir = os.path.join(root_dir, "reports")
    os.makedirs(reports_dir, exist_ok=True)
    index_path = os.path.join(reports_dir, "weekly_reports_index.js")
    payload = "window.WEEKLY_REPORTS_INDEX = " + json.dumps(entries, indent=2) + ";\n"
    fd, tmp_path = tempfile.mkstemp(dir=reports_dir, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, index_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    return index_path


def write_reports_index_html(root_dir: str, entries: list) -> str:
    """Write reports/index.html redirecting to the newest weekly report for GitHub Pages."""
    import tempfile

    reports_dir = os.path.join(root_dir, "reports")
    os.makedirs(reports_dir, exist_ok=True)
    index_path = os.path.join(reports_dir, "index.html")
    latest = entries[0] if entries else None
    target_filename = str((latest or {}).get("filename") or "")
    target_label = str((latest or {}).get("full_date") or target_filename or "Latest Report")

    if target_filename:
        safe_href = html.escape(target_filename, quote=True)
        safe_js = json.dumps(target_filename)
        payload = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta http-equiv="refresh" content="0; url={safe_href}">
    <title>Weekly Course Changes Report</title>
    <script>window.location.replace({safe_js});</script>
</head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; padding: 2rem; color: #102a43;">
    <p>Opening the latest Weekly Course Changes Report ({html.escape(target_label)})&hellip;</p>
    <p><a href="{safe_href}">Continue to {html.escape(target_filename)}</a></p>
</body>
</html>
"""
    else:
        payload = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Weekly Course Changes Report</title>
</head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; padding: 2rem; color: #102a43;">
    <p>No weekly reports have been generated yet.</p>
</body>
</html>
"""

    fd, tmp_path = tempfile.mkstemp(dir=reports_dir, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, index_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    return index_path


def build_parity_reports_index(root_dir: str, current_date: str = None) -> list:
    """
    Scan reports/ for weekly Language Parity Audit reports matching
    parity_report_YYYY-MM-DD.html as well as older combined weekly reports
    (report_YYYY-MM-DD.html) that contained Language Parity Audit cards,
    returning newest-first entries grouped by Year -> Month -> Date.
    """
    reports_dir = os.path.join(root_dir, "reports")
    by_date = {}

    def _legacy_report_has_parity(fpath: str) -> bool:
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as fh:
                content = fh.read()
            return 'id="parity-tab"' in content and 'class="accordion parity-course-card"' in content
        except OSError:
            return False

    def _add_date(date_str: str, filename: str, has_sidebar: bool = True):
        try:
            dt = datetime.strptime(str(date_str)[:10], "%Y-%m-%d").date()
        except ValueError:
            return
        iso = dt.isoformat()
        short_month = dt.strftime("%b")
        by_date[iso] = {
            "date": iso,
            "year": dt.year,
            "month": dt.month,
            "month_name": dt.strftime("%B"),
            "day": dt.day,
            "label": f"{short_month} {dt.day}",
            "full_date": f"{short_month} {dt.day}, {dt.year}",
            "filename": filename,
            "has_sidebar": bool(has_sidebar),
        }

    # First include older combined weekly reports that contained Language Parity Audit cards
    if os.path.isdir(reports_dir):
        for name in os.listdir(reports_dir):
            m_wk = WEEKLY_REPORT_FILENAME_RE.match(name)
            if m_wk:
                fpath = os.path.join(reports_dir, name)
                if _legacy_report_has_parity(fpath):
                    iso = f"{m_wk.group(1)}-{m_wk.group(2)}-{m_wk.group(3)}"
                    _add_date(iso, filename=name, has_sidebar=False)

        # Dedicated parity_report_YYYY-MM-DD.html files always take precedence
        for name in os.listdir(reports_dir):
            m = PARITY_REPORT_FILENAME_RE.match(name)
            if m:
                iso = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
                _add_date(iso, filename=name, has_sidebar=True)

    if current_date:
        iso = str(current_date)[:10]
        _add_date(iso, filename=f"parity_report_{iso}.html", has_sidebar=True)

    return [by_date[k] for k in sorted(by_date.keys(), reverse=True)]


def write_parity_reports_index_js(root_dir: str, entries: list) -> str:
    """Write reports/parity_reports_index.js so all Language Parity Audit pages share live sidebar links."""
    import tempfile

    reports_dir = os.path.join(root_dir, "reports")
    os.makedirs(reports_dir, exist_ok=True)
    index_path = os.path.join(reports_dir, "parity_reports_index.js")
    payload = "window.PARITY_REPORTS_INDEX = " + json.dumps(entries, indent=2) + ";\n"
    fd, tmp_path = tempfile.mkstemp(dir=reports_dir, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, index_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    return index_path


def write_parity_index_html(root_dir: str, entries: list) -> str:
    """Write reports/parity.html redirecting to the newest Language Parity Audit report."""
    import tempfile

    reports_dir = os.path.join(root_dir, "reports")
    os.makedirs(reports_dir, exist_ok=True)
    index_path = os.path.join(reports_dir, "parity.html")
    latest = entries[0] if entries else None
    target_filename = str((latest or {}).get("filename") or "")
    target_label = str((latest or {}).get("full_date") or target_filename or "Latest Report")

    if target_filename:
        safe_href = html.escape(target_filename, quote=True)
        safe_js = json.dumps(target_filename)
        payload = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta http-equiv="refresh" content="0; url={safe_href}">
    <title>Language Parity Audit</title>
    <script>window.location.replace({safe_js});</script>
</head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; padding: 2rem; color: #102a43;">
    <p>Opening the latest Language Parity Audit ({html.escape(target_label)})&hellip;</p>
    <p><a href="{safe_href}">Continue to {html.escape(target_filename)}</a></p>
</body>
</html>
"""
    else:
        payload = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Language Parity Audit</title>
</head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; padding: 2rem; color: #102a43;">
    <p>No Language Parity Audit reports have been generated yet.</p>
</body>
</html>
"""

    fd, tmp_path = tempfile.mkstemp(dir=reports_dir, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, index_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    return index_path


def _render_weekly_sidebar_markup(entries: list, current_filename: str) -> str:
    """Server-render Year -> Month -> Week/Date sidebar HTML for weekly reports."""
    if not entries:
        return ""

    by_year = {}
    active_year = None
    active_month = None
    for e in entries:
        yr = e.get("year")
        mo = e.get("month")
        if not yr or not mo:
            continue
        yr_i, mo_i = int(yr), int(mo)
        by_year.setdefault(yr_i, {}).setdefault(mo_i, []).append(e)
        if current_filename and e.get("filename") == current_filename:
            active_year = yr_i
            active_month = mo_i

    if not by_year:
        return ""

    sorted_years = sorted(by_year.keys(), reverse=True)
    if active_year is None:
        active_year = sorted_years[0]
        active_month = max(by_year[active_year].keys())

    parts = []
    for yr in sorted_years:
        yr_open = " open" if yr == active_year else ""
        month_parts = []
        for mo in sorted(by_year[yr].keys(), reverse=True):
            items = sorted(by_year[yr][mo], key=lambda x: str(x.get("date") or ""), reverse=True)
            month_name = items[0].get("month_name") or str(mo)
            mo_open = " open" if (yr == active_year and mo == active_month) else ""
            item_parts = []
            for it in items:
                label = html.escape(str(it.get("label") or it.get("date") or ""))
                fname = str(it.get("filename") or "")
                is_act = bool(current_filename and fname == current_filename)
                if is_act:
                    item_parts.append(
                        '<span class="weekly-sidebar-item is-active" aria-current="page">'
                        f'<span class="weekly-sidebar-label">{label}</span></span>'
                    )
                else:
                    is_legacy = it.get("has_sidebar") is False
                    new_tab_attrs = (
                        ' target="_blank" rel="noopener noreferrer" title="Opens in a new tab"'
                        if is_legacy
                        else ""
                    )
                    ext_icon = (
                        '<span class="weekly-ext-icon" aria-hidden="true">&#8599;</span>'
                        if is_legacy
                        else ""
                    )
                    item_parts.append(
                        f'<a class="weekly-sidebar-item is-available" href="{html.escape(fname, quote=True)}"{new_tab_attrs}>'
                        f'<span class="weekly-sidebar-label">{label}</span>{ext_icon}</a>'
                    )
            month_parts.append(
                f'<details class="weekly-month-group"{mo_open}>'
                f'<summary class="weekly-month-summary">'
                f'<span class="weekly-month-name">{html.escape(month_name)}</span>'
                f'<span class="weekly-month-meta"><span class="weekly-month-count">{len(items)}</span>'
                f'<span class="weekly-chevron" aria-hidden="true"></span></span>'
                '</summary>'
                f'<div class="weekly-sidebar-list">{"".join(item_parts)}</div>'
                "</details>"
            )
        parts.append(
            f'<details class="weekly-year-group"{yr_open}>'
            f'<summary class="weekly-year-summary"><span>{yr}</span>'
            '<span class="weekly-chevron" aria-hidden="true"></span></summary>'
            f'<div class="weekly-year-months">{"".join(month_parts)}</div>'
            "</details>"
        )
    return "".join(parts)


def generate_html_report(
    year_week: str,
    courses_data: list,
    default_designer: str = "all",
    available_reports=None,
    parity_fixed_summary=None,
    parity_api_url: str = "",
    parity_api_token: str = "",
):
    designers = sorted(list(set(c.get("designer", "Unknown") for c in courses_data if c.get("designer"))))
    report_date_iso = str(year_week)[:10]
    report_date_display = format_full_display_date(year_week) or str(year_week)
    comparison_current_date, comparison_previous_date = find_report_comparison_period(courses_data)
    comparison_subtitle = ""
    if comparison_current_date and comparison_previous_date:
        comparison_subtitle = (
            '<span class="comparison-heading-subtitle">Compared Snapshots from '
            f"{html.escape(comparison_current_date)} with "
            f"{html.escape(comparison_previous_date)}</span>"
        )

    visual_css = load_report_asset_text("report_visual.css")
    viking_watermark_uri = load_report_asset_data_uri("viking-watermark.png", "image/png")
    
    total_courses = len(courses_data)
    courses_with_changes = sum(1 for c in courses_data if c.get("has_changes", False))
    courses_with_link_issues = sum(
        1 for c in courses_data if c.get("inaccessible_google_exports")
    )
    total_link_issues = sum(
        len(c.get("inaccessible_google_exports") or []) for c in courses_data
    )
    
    total_changes_by_category = {
        "manifest": 0, "assignments": 0, "pages": 0, "quizzes_banks": 0,
        "course_settings": 0, "rubrics": 0, "discussions": 0, "external_resources": 0,
        "files_media": 0, "other": 0
    }
    
    for c in courses_data:
        cats = c.get("categories", {})
        for k, v in cats.items():
            if k in total_changes_by_category:
                total_changes_by_category[k] += len(v)
                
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
        "other": "Other Files"
    }

    # -----------------------------------------
    # TAB: RAW LOGS BY COURSE
    # -----------------------------------------
    impact_order = {"High": 0, "Medium": 1, "Low": 2}
    courses_by_impact = sorted(
        courses_data,
        key=lambda c: (
            impact_order.get(c.get("course_ai_impact"), 3),
            0 if c.get("has_changes") else 1,
            str(c.get("course_name", "")),
        ),
    )

    logs_course_html = ""
    for c in courses_by_impact:
        designer = c.get("designer", "Unknown")
        course_name = c['course_name']
        course_context_html = generate_course_context_html(c)
        
        has_changes_str = 'true' if c.get("has_changes", False) else 'false'
        has_link_issues = 'true' if c.get("inaccessible_google_exports") else 'false'
        impact_badge = generate_impact_badge_html(c.get("course_ai_impact", ""))
        change_total = sum(len(items) for items in c.get("categories", {}).values())
        change_count_html = (
            f"<span class='course-change-count'>{change_total} change"
            f"{'' if change_total == 1 else 's'}</span>"
        )
        link_count = len(c.get("inaccessible_google_exports") or [])
        link_badge = ""
        if link_count:
            link_badge = (
                f"<span class='link-issue-badge'>{link_count} Google export link"
                f"{'' if link_count == 1 else 's'}</span>"
            )
        logs_course_html += f"""
        <div class='course-section accordion' data-designer='{designer}' data-course='{course_name}' data-has-changes='{has_changes_str}' data-link-issues='{has_link_issues}'>
            <div class="accordion-header course-accordion-header" onclick="toggleAccordion(this)">
                {course_context_html}
                <div class="course-header-meta">{change_count_html}{link_badge}{impact_badge}<span class="icon">&#9660;</span></div>
            </div>
            <div class="accordion-content">
        """
        
        streak = c.get("zero_changes_streak", 0)
        if streak >= 5:
            logs_course_html += f"""
            <div style="background: rgba(255, 152, 0, 0.1); border-left: 4px solid #ff9800; padding: 1rem; margin-bottom: 1.5rem; border-radius: 4px;">
                <strong style="color: #ff9800;">⚠️ Maintenance Recommendation:</strong> This course has had zero changes for {streak} consecutive weeks. Course Designers are recommended to check standard pages and resources to ensure course material is being actively maintained.
            </div>
            """
        elif streak > 0:
            logs_course_html += f"<p style='color: var(--text-muted); font-size: 0.9rem; margin-top: -10px;'><em>No changes for {streak} consecutive weeks.</em></p>"

        link_issues = c.get("inaccessible_google_exports") or []
        if link_issues:
            logs_course_html += """
            <div style="background: rgba(229, 115, 115, 0.1); border-left: 4px solid #e57373; padding: 1rem; margin-bottom: 1.5rem; border-radius: 4px;">
                <strong style="color: #e57373;">Student Access Issue:</strong>
                Google Doc/Sheet links that export as downloadable files (docx/xlsx) instead of published web documents.
                Students typically cannot open these. Replace them with published links (<code>/pub</code> or <code>/pubhtml</code>).
                <ul style="margin: 0.75rem 0 0; padding-left: 1.25rem;">
            """
            for issue in link_issues[:25]:
                safe_url = html.escape(issue.get("url", ""), quote=True)
                safe_title = html.escape(link_issue_label(issue))
                safe_issue = html.escape(issue.get("issue", ""))
                logs_course_html += (
                    f"<li style='margin-bottom: 0.4rem;'><strong>{safe_title}</strong><br>"
                    f"<a href='{safe_url}' target='_blank' rel='noopener noreferrer' "
                    f"style='color: var(--accent); word-break: break-all;'>{safe_url}</a><br>"
                    f"<span style='color: var(--text-muted); font-size: 0.85rem;'>{safe_issue}</span></li>"
                )
            if len(link_issues) > 25:
                logs_course_html += (
                    f"<li><em>+ {len(link_issues) - 25} more link(s)</em></li>"
                )
            logs_course_html += "</ul></div>"

        if c.get("is_new"):
            logs_course_html += "<p><em>No previous export found. All files considered new.</em></p></div></div>"
            continue
            
        if not c.get("has_changes"):
            logs_course_html += "<p><em>No meaningful content changes detected this week.</em></p></div></div>"
            continue
            
        for cat_key, cat_title in category_titles.items():
            items = c["categories"].get(cat_key, [])
            if not items:
                continue

            category_ai_summary = (c.get("category_ai_summaries") or {}).get(cat_key, "")
            skip_cat_summary = bool(
                len(items) == 1
                and items[0].get("ai_summary")
                and (items[0].get("diff_lines") or items[0].get("attribution"))
            )
            category_ai_html = ""
            if category_ai_summary and not skip_cat_summary:
                category_ai_html = (
                    "<div class='ai-summary' style='background: rgba(187, 134, 252, 0.1); "
                    "border-left: 3px solid var(--accent); padding: 0.8rem; margin-bottom: 1rem; "
                    "font-size: 0.9rem; border-radius: 4px;'>"
                    f"<strong>AI Summary:</strong> {category_ai_summary}</div>"
                )
                
            logs_course_html += f"""
            <div class="accordion" data-category="{cat_key}">
                <div class="accordion-header cat-accordion-header" onclick="toggleAccordion(this)">
                    <span>{cat_title} ({len(items)} changes)</span>
                    <span class="icon">&#9660;</span>
                </div>
                <div class="accordion-content">
                    {category_ai_html}
            """
            for item in items:
                logs_course_html += generate_file_item_html(item)
            logs_course_html += "</div></div>"
            
        logs_course_html += "</div></div>"

    # -----------------------------------------
    # CSS & JS
    # -----------------------------------------
    css = """
    :root {
        --bg: #121212; --surface: #1e1e1e; --surface-hover: #2a2a2a;
        --text: #e0e0e0; --text-muted: #9e9e9e; --accent: #bb86fc;
        --add-bg: rgba(76, 175, 80, 0.15); --add-text: #81c784;
        --rem-bg: rgba(244, 67, 54, 0.15); --rem-text: #e57373;
        --border: #333;
    }
    body {
        font-family: 'Inter', -apple-system, sans-serif;
        background-color: var(--bg); color: var(--text);
        margin: 0; padding: 0;
    }
    .nav {
        background: rgba(30, 30, 30, 0.8); backdrop-filter: blur(10px);
        position: sticky; top: 0; z-index: 100; padding: 1rem 2rem;
        border-bottom: 1px solid var(--border);
        display: flex; gap: 2rem; align-items: center; justify-content: space-between;
    }
    .nav-left { display: flex; gap: 2rem; align-items: center; }
    .nav h1 { margin: 0; font-size: 1.2rem; color: var(--accent); }
    .nav-links button, .nav-actions button {
        background: none; border: none; color: var(--text-muted);
        font-size: 1rem; cursor: pointer; padding: 0.5rem 1rem;
        border-radius: 4px; transition: 0.2s;
    }
    .nav-links button:hover, .nav-actions button:hover { background: var(--surface-hover); color: var(--text); }
    .nav-links button.active { color: var(--accent); background: rgba(187, 134, 252, 0.1); }
    
    .container { padding: 2rem; max-width: 1200px; margin: 0 auto; }
    .tab-content { display: none; }
    .tab-content.active { display: block; animation: fadeIn 0.3s; }
    
    @keyframes fadeIn { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: translateY(0); } }
    
    .metric-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 1rem; margin-bottom: 2rem; }
    .metric-card {
        background: var(--surface); padding: 1.5rem; border-radius: 12px;
        border: 1px solid var(--border); text-align: center;
    }
    .metric-value { font-size: 2rem; font-weight: bold; color: var(--accent); }
    .metric-label { color: var(--text-muted); font-size: 0.9rem; margin-top: 0.5rem; }
    
    .category-stats { background: var(--surface); padding: 1.5rem; border-radius: 12px; border: 1px solid var(--border); }
    .cat-row { display: flex; justify-content: space-between; padding: 0.8rem 0.5rem; border-bottom: 1px solid var(--border); border-radius: 4px; }
    .cat-row:last-child { border-bottom: none; }
    
    .accordion { margin-bottom: 1rem; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; background: var(--surface); }
    .accordion-header {
        padding: 1rem; cursor: pointer; display: flex; justify-content: space-between;
        align-items: center; gap: 1rem;
        background: rgba(255,255,255,0.02); transition: 0.2s; font-weight: 600;
    }
    .course-accordion-header { background: rgba(187, 134, 252, 0.05); font-size: 1.1rem; }
    .course-header-meta { display: flex; align-items: center; gap: 0.75rem; flex-shrink: 0; }
    .course-change-count { color: var(--text-muted); font-size: 0.9rem; font-weight: 600; white-space: nowrap; }
    .link-issue-badge { background: rgba(229, 115, 115, 0.15); color: #e57373; border: 1px solid #e57373; padding: 0.3rem 0.8rem; border-radius: 20px; font-weight: bold; font-size: 0.8rem; white-space: nowrap; }
    .parity-badge { background: rgba(100, 181, 246, 0.15); color: #64b5f6; border: 1px solid #64b5f6; padding: 0.3rem 0.8rem; border-radius: 20px; font-weight: bold; font-size: 0.8rem; white-space: nowrap; }
    .impact-badge { padding: 0.3rem 0.8rem; border-radius: 20px; font-weight: bold; font-size: 0.85rem; white-space: nowrap; }
    .course-context { min-width: 0; }
    .course-title-row { line-height: 1.3; }
    .course-live-link { color: var(--accent); text-decoration: none; }
    .course-live-link:hover { text-decoration: underline; }
    .comparison-period { display: block; margin-top: 0.25rem; color: var(--text-muted); font-size: 0.78rem; font-weight: 400; }
    .cat-accordion-header { background: rgba(255, 255, 255, 0.02); }
    .accordion-header:hover { background: var(--surface-hover); }
    .accordion-content { display: none; padding: 1rem; border-top: 1px solid var(--border); }
    
    .course-insight { background: var(--surface); padding: 1.5rem; border-radius: 12px; border: 1px solid var(--border); margin-bottom: 1rem; position: relative; cursor: pointer; transition: 0.2s; }
    .course-insight:hover { border-color: var(--accent); background: var(--surface-hover); }
    
    .file-item { margin-bottom: 1.5rem; }
    .status { padding: 0.2rem 0.5rem; border-radius: 4px; font-size: 0.8rem; font-weight: bold; }
    .status-modified { background: #ffb74d; color: #000; }
    .status-added { background: #81c784; color: #000; }
    .status-deleted { background: #e57373; color: #000; }
    .label { font-size: 0.75rem; padding: 0.2rem 0.5rem; border-radius: 12px; border: 1px solid var(--text-muted); color: var(--text-muted); background: rgba(255,255,255,0.05); }
    .attribution-known { border-color: #64b5f6; color: #90caf9; background: rgba(33, 150, 243, 0.12); }
    .attribution-system { border-color: #ffb74d; color: #ffcc80; background: rgba(255, 152, 0, 0.12); }
    .attribution-unavailable { border-color: #757575; color: #bdbdbd; }
    .attribution-details { background: rgba(33, 150, 243, 0.08); border-left: 3px solid #64b5f6; padding: 0.8rem; margin-bottom: 0.8rem; border-radius: 4px; font-size: 0.9rem; }
    .attribution-details ul { margin: 0.5rem 0 0; padding-left: 1.5rem; }
    .attribution-details p { margin: 0.5rem 0 0; color: var(--text-muted); }
    
    .diff-block {
        background: #000; padding: 1rem; border-radius: 6px; overflow-x: auto;
        font-family: monospace; font-size: 0.85rem; line-height: 1.4; margin: 0;
    }
    .diff-add { background: var(--add-bg); color: var(--add-text); display: block; }
    .diff-remove { background: var(--rem-bg); color: var(--rem-text); display: block; }
    .diff-meta { color: #569cd6; font-weight: bold; }
    .diff-chunk { color: #4ec9b0; }
    .diff-context { color: #cccccc; }
    """
    css += "\n" + visual_css + """
    .weekly-shell {
        max-width: 1428px;
        margin: 0 auto;
        padding: 28px clamp(18px, 4vw, 56px) 56px;
        display: grid;
        grid-template-columns: 252px minmax(0, 1fr);
        gap: 28px;
        align-items: start;
    }
    .weekly-main {
        min-width: 0;
    }
    .weekly-main > .container {
        padding: 0;
        max-width: none;
        margin: 0;
    }
    .weekly-sidebar {
        position: sticky;
        top: 78px;
        max-height: calc(100vh - 96px);
        overflow-y: auto;
        scrollbar-width: thin;
        scrollbar-color: #cbd5e1 transparent;
        background: var(--audit-paper);
        border: 1px solid var(--audit-border);
        border-radius: 14px;
        padding: 16px 14px 14px;
        box-shadow: 0 12px 32px rgba(16, 42, 67, 0.07);
    }
    .weekly-sidebar::-webkit-scrollbar {
        width: 5px;
    }
    .weekly-sidebar::-webkit-scrollbar-thumb {
        background: #cbd5e1;
        border-radius: 999px;
    }
    .weekly-sidebar-header {
        list-style: none;
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 0 6px 11px;
        margin-bottom: 10px;
        border-bottom: 1px solid var(--audit-border);
        cursor: default;
        user-select: none;
    }
    .weekly-sidebar-header::-webkit-details-marker {
        display: none;
    }
    .weekly-sidebar-caret {
        display: none;
        font-size: 0.72rem;
        color: var(--audit-muted);
        transition: transform 0.18s ease;
    }
    .weekly-sidebar-panel[open] > .weekly-sidebar-header .weekly-sidebar-caret {
        transform: rotate(180deg);
    }
    .weekly-sidebar-title {
        margin: 0;
        padding: 0;
        border: none;
        font-size: 0.78rem;
        font-weight: 800;
        letter-spacing: 0.08em;
        text-transform: uppercase;
        color: var(--audit-navy);
    }
    .weekly-chevron {
        display: inline-block;
        width: 6px;
        height: 6px;
        border-right: 1.8px solid var(--audit-muted);
        border-bottom: 1.8px solid var(--audit-muted);
        transform: rotate(-45deg);
        transition: transform 0.18s ease, border-color 0.15s ease;
        margin-right: 2px;
        flex-shrink: 0;
    }
    .weekly-year-group[open] > .weekly-year-summary .weekly-chevron,
    .weekly-month-group[open] > .weekly-month-summary .weekly-chevron {
        transform: rotate(45deg);
        border-color: var(--audit-teal);
    }
    .weekly-year-group {
        margin-bottom: 8px;
    }
    .weekly-year-group:last-child {
        margin-bottom: 0;
    }
    .weekly-year-summary {
        cursor: pointer;
        list-style: none;
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 7px 9px;
        border-radius: 9px;
        font-size: 0.88rem;
        font-weight: 800;
        letter-spacing: 0.01em;
        color: var(--audit-navy);
        background: #f8fafc;
        border: 1px solid #e6edf5;
        user-select: none;
        transition: background 0.15s ease, border-color 0.15s ease;
    }
    .weekly-year-summary::-webkit-details-marker {
        display: none;
    }
    .weekly-year-summary:hover {
        background: #eef4f9;
        border-color: #d5e0ec;
    }
    .weekly-year-months {
        padding: 6px 0 2px 4px;
    }
    .weekly-month-group {
        margin-bottom: 3px;
    }
    .weekly-month-summary {
        cursor: pointer;
        list-style: none;
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
        padding: 6px 9px;
        border-radius: 8px;
        font-size: 0.83rem;
        font-weight: 700;
        color: var(--audit-navy-2);
        user-select: none;
        transition: background 0.15s ease, color 0.15s ease;
    }
    .weekly-month-summary::-webkit-details-marker {
        display: none;
    }
    .weekly-month-summary:hover {
        background: #f1f5f9;
        color: var(--audit-navy);
    }
    .weekly-month-meta {
        display: inline-flex;
        align-items: center;
        gap: 8px;
    }
    .weekly-month-count {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        min-width: 20px;
        height: 18px;
        padding: 0 6px;
        border-radius: 999px;
        background: #eef2f6;
        color: var(--audit-muted);
        font-size: 0.7rem;
        font-weight: 700;
        font-variant-numeric: tabular-nums;
    }
    .weekly-month-group[open] > .weekly-month-summary .weekly-month-count {
        background: var(--audit-teal-soft);
        color: var(--audit-teal-deep);
    }
    .weekly-sidebar-list {
        display: flex;
        flex-direction: column;
        gap: 2px;
        margin: 2px 0 6px 11px;
        padding: 2px 0 2px 10px;
        border-left: 2px solid #e2e8f0;
    }
    .weekly-sidebar-item {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 6px;
        padding: 7px 11px;
        border-radius: 8px;
        font-size: 0.835rem;
        font-weight: 600;
        text-decoration: none;
        color: var(--audit-ink);
        border: 1px solid transparent;
        transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease, transform 0.12s ease;
    }
    .weekly-sidebar-item .weekly-sidebar-label {
        flex: 1;
        min-width: 0;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
    }
    .weekly-ext-icon {
        font-size: 0.74rem;
        color: var(--audit-muted);
        opacity: 0.55;
        flex-shrink: 0;
        transition: opacity 0.15s ease, color 0.15s ease, transform 0.15s ease;
    }
    .weekly-sidebar-item.is-available:hover {
        background: var(--audit-teal-soft);
        border-color: rgba(15, 118, 110, 0.18);
        color: var(--audit-teal-deep);
    }
    .weekly-sidebar-item.is-available:hover .weekly-ext-icon {
        opacity: 1;
        color: var(--audit-teal-deep);
        transform: translate(1px, -1px);
    }
    .weekly-sidebar-item.is-active {
        background: linear-gradient(135deg, var(--audit-teal) 0%, #0d6a63 100%);
        color: #ffffff;
        font-weight: 700;
        box-shadow: 0 4px 12px rgba(15, 118, 110, 0.24);
    }
    @media (max-width: 960px) {
        .weekly-shell {
            grid-template-columns: 1fr;
            gap: 20px;
        }
        .weekly-sidebar {
            position: static;
            max-height: none;
            padding: 12px 14px;
        }
        .weekly-sidebar-header {
            cursor: pointer;
            padding: 2px 4px;
            margin-bottom: 0;
        }
        .weekly-sidebar-panel[open] > .weekly-sidebar-header {
            margin-bottom: 8px;
        }
        .weekly-sidebar-caret {
            display: inline-block;
        }
    }
    @media print {
        .weekly-sidebar {
            display: none;
        }
        .weekly-shell {
            display: block;
            padding: 0;
        }
    }
    """
    
    js = """
    function switchTab(tabId, el) {
        document.querySelectorAll('.tab-content').forEach(e => e.classList.remove('active'));
        document.querySelectorAll('.nav-links button').forEach(e => e.classList.remove('active'));
        document.getElementById(tabId).classList.add('active');
        if (el) {
            el.classList.add('active');
        } else {
            document.querySelector(`button[onclick*="${tabId}"]`).classList.add('active');
        }
        const isParity = (tabId === 'parity-tab');
        const elChangesStats = document.getElementById('nav-stats-changes');
        const elParityStats = document.getElementById('nav-stats-parity');
        if (elChangesStats) elChangesStats.style.display = isParity ? 'none' : '';
        if (elParityStats) elParityStats.style.display = isParity ? '' : 'none';
    }
    
    function toggleAccordion(header) {
        const content = header.nextElementSibling;
        const icon = header.querySelector('.icon');
        if (content.style.display === 'block') {
            content.style.display = 'none';
            if(icon) icon.textContent = '\\u25BC';
        } else {
            content.style.display = 'block';
            if(icon) icon.textContent = '\\u25B2';
        }
    }
    
    function toggleFile(header) {
        const content = header.nextElementSibling;
        if (!content || !content.classList.contains('diff-views-container')) return;
        
        const icon = header.querySelector('.file-icon');
        if (content.style.display === 'block') {
            content.style.display = 'none';
            if (icon) icon.textContent = '\\u25BC';
        } else {
            content.style.display = 'block';
            if (icon) icon.textContent = '\\u25B2';
        }
    }
    
    function openCourse(courseName) {
        switchTab('logs-course', null);
        document.querySelectorAll('#logs-course .course-section').forEach(acc => {
            const content = acc.querySelector('.accordion-content');
            const icon = acc.querySelector('.icon');
            if (acc.getAttribute('data-course') === courseName && acc.style.display !== 'none') {
                content.style.display = 'block';
                if(icon) icon.textContent = '\\u25B2';
                setTimeout(() => acc.scrollIntoView({ behavior: 'smooth', block: 'start' }), 100);
            } else {
                content.style.display = 'none';
                if(icon) icon.textContent = '\\u25BC';
            }
        });
    }
    
    function filterDesigner(designer) {
        let scanned = 0;
        let changed = 0;
        let totalFiles = 0;
        const catTotals = {};
        
        document.querySelectorAll('.course-insight').forEach(el => {
            el.style.display = (designer === 'all' || el.getAttribute('data-designer') === designer) ? 'block' : 'none';
        });

        let linkIssueCount = 0;
        let linkIssueCourses = 0;
        document.querySelectorAll('.link-issue-insight').forEach(el => {
            if (el.style.display === 'none') return;
            linkIssueCount += parseInt(el.getAttribute('data-link-count'), 10) || 0;
            linkIssueCourses++;
        });
        const elLinkIssues = document.getElementById('metric-link-issue-count');
        if (elLinkIssues) elLinkIssues.textContent = linkIssueCount;
        const elLinkIssueCourses = document.getElementById('metric-link-issue-courses');
        if (elLinkIssueCourses) elLinkIssueCourses.textContent = linkIssueCourses;
        const elLinkIssueHeader = document.getElementById('link-issues-header');
        if (elLinkIssueHeader) elLinkIssueHeader.style.display = linkIssueCourses ? 'block' : 'none';
        
        document.querySelectorAll('#logs-course .course-section').forEach(el => {
            if (designer === 'all' || el.getAttribute('data-designer') === designer) {
                el.style.display = 'block';
                scanned++;
                if (el.getAttribute('data-has-changes') === 'true') {
                    changed++;
                }
                el.querySelectorAll('[data-category]').forEach(cat => {
                    const catKey = cat.getAttribute('data-category');
                    const count = cat.querySelectorAll('.file-item').length;
                    catTotals[catKey] = (catTotals[catKey] || 0) + count;
                    totalFiles += count;
                });
            } else {
                el.style.display = 'none';
            }
        });
        
        const elScanned = document.getElementById('metric-scanned');
        if (elScanned) elScanned.textContent = scanned;
        const elChanged = document.getElementById('metric-changed');
        if (elChanged) elChanged.textContent = changed;
        const elModified = document.getElementById('metric-modified');
        if (elModified) elModified.textContent = totalFiles;
        
        document.querySelectorAll('.cat-row strong').forEach(el => {
            const catKey = el.id.replace('metric-cat-', '');
            el.textContent = catTotals[catKey] || 0;
        });
    }
    
    const EMBEDDED_WEEKLY_REPORTS = __EMBEDDED_WEEKLY_REPORTS__;
    const CURRENT_WEEKLY_FILENAME = __CURRENT_WEEKLY_FILENAME__;

    function escapeWeeklyHtml(str) {
        return String(str || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function renderWeeklySidebar() {
        const container = document.getElementById('weekly-sidebar-nav');
        if (!container) return;
        const externalList = Array.isArray(window.WEEKLY_REPORTS_INDEX) ? window.WEEKLY_REPORTS_INDEX : null;
        const entries = (externalList && externalList.length) ? externalList : EMBEDDED_WEEKLY_REPORTS;
        if (!Array.isArray(entries) || !entries.length) return;

        const currentPageFile = decodeURIComponent((window.location.pathname || '').split('/').pop() || '') || CURRENT_WEEKLY_FILENAME;
        const byYear = {};
        let activeYear = null;
        let activeMonth = null;

        entries.forEach(e => {
            if (!e || !e.year || !e.month) return;
            const yr = parseInt(e.year, 10);
            const mo = parseInt(e.month, 10);
            if (!byYear[yr]) byYear[yr] = {};
            if (!byYear[yr][mo]) byYear[yr][mo] = [];
            byYear[yr][mo].push(e);
            if (currentPageFile && e.filename === currentPageFile) {
                activeYear = yr;
                activeMonth = mo;
            }
        });

        const sortedYears = Object.keys(byYear).map(Number).sort((a, b) => b - a);
        if (!sortedYears.length) return;
        if (activeYear === null) {
            activeYear = sortedYears[0];
            activeMonth = Math.max(...Object.keys(byYear[activeYear]).map(Number));
        }

        let htmlOut = '';
        sortedYears.forEach(yr => {
            const yrOpen = (yr === activeYear) ? ' open' : '';
            const sortedMonths = Object.keys(byYear[yr]).map(Number).sort((a, b) => b - a);
            let monthsHtml = '';
            sortedMonths.forEach(mo => {
                const items = byYear[yr][mo].slice().sort((a, b) => String(b.date || '').localeCompare(String(a.date || '')));
                const monthName = (items[0] && items[0].month_name) || String(mo);
                const moOpen = (yr === activeYear && mo === activeMonth) ? ' open' : '';
                const itemsHtml = items.map(it => {
                    const label = escapeWeeklyHtml(it.label || it.date || '');
                    const fname = String(it.filename || '');
                    const isAct = (currentPageFile && fname === currentPageFile);
                    if (isAct) {
                        return `<span class="weekly-sidebar-item is-active" aria-current="page"><span class="weekly-sidebar-label">${label}</span></span>`;
                    }
                    const isLegacy = (it.has_sidebar === false);
                    const newTabAttrs = isLegacy
                        ? ' target="_blank" rel="noopener noreferrer" title="Opens in a new tab"'
                        : '';
                    const extIcon = isLegacy
                        ? '<span class="weekly-ext-icon" aria-hidden="true">&#8599;</span>'
                        : '';
                    return `<a class="weekly-sidebar-item is-available" href="${escapeWeeklyHtml(fname)}"${newTabAttrs}><span class="weekly-sidebar-label">${label}</span>${extIcon}</a>`;
                }).join('');
                monthsHtml += `<details class="weekly-month-group"${moOpen}><summary class="weekly-month-summary"><span class="weekly-month-name">${escapeWeeklyHtml(monthName)}</span><span class="weekly-month-meta"><span class="weekly-month-count">${items.length}</span><span class="weekly-chevron" aria-hidden="true"></span></span></summary><div class="weekly-sidebar-list">${itemsHtml}</div></details>`;
            });
            htmlOut += `<details class="weekly-year-group"${yrOpen}><summary class="weekly-year-summary"><span>${yr}</span><span class="weekly-chevron" aria-hidden="true"></span></summary><div class="weekly-year-months">${monthsHtml}</div></details>`;
        });
        container.innerHTML = htmlOut;
    }

    function syncWeeklySidebarResponsiveState() {
        const panel = document.getElementById('weekly-sidebar-panel');
        if (!panel || !window.matchMedia) return;
        const mq = window.matchMedia('(max-width: 960px)');
        panel.open = !mq.matches;
        const onChange = (e) => { panel.open = !e.matches; };
        if (typeof mq.addEventListener === 'function') {
            mq.addEventListener('change', onChange);
        } else if (typeof mq.addListener === 'function') {
            mq.addListener(onChange);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        try {
            if (window.self !== window.top) {
                document.body.classList.add('is-embedded');
            }
        } catch (_) {
            document.body.classList.add('is-embedded');
        }
        const fsBtn = document.getElementById('embedded-fullscreen-btn');
        if (fsBtn) fsBtn.href = window.location.href;
        syncWeeklySidebarResponsiveState();
        renderWeeklySidebar();
        const dFilter = document.getElementById('designerFilter');
        if (dFilter) {
            dFilter.value = '{default_designer}';
            filterDesigner('{default_designer}');
        }
    });
    """
    
    # -----------------------------------------
    # DASHBOARD HTML
    # -----------------------------------------
    dashboard_html = (
        '<h2 class="course-changes-heading">Course Changes'
        f"{comparison_subtitle}</h2>"
    )
    
    insights_courses = [c for c in courses_data if c.get("has_changes") and c.get("course_ai_summary")]
    
    # Sort by impact: High -> Medium -> Low
    insights_courses.sort(key=lambda c: impact_order.get(c.get("course_ai_impact", "Medium"), 1))
    
    insights_html = ""
    for c in insights_courses:
        impact = c.get("course_ai_impact", "Medium")
        impact_badge = generate_impact_badge_html(impact)
        course_context_html = generate_course_context_html(c)
        
        insights_html += f"""
        <div class="course-insight" data-designer="{c.get('designer', 'Unknown')}" onclick="openCourse('{c['course_name']}')">
            <div style="margin-top: 0; color: var(--accent); width: 80%; font-size: 1.17rem; font-weight: 600;">{course_context_html}</div>
            <span style="position: absolute; top: 1.5rem; right: 1.5rem;">{impact_badge}</span>
            <p style="margin-bottom: 0; line-height: 1.6;">{c['course_ai_summary']}</p>
        </div>
        """
            
    if insights_html:
        dashboard_html += insights_html

    link_issue_courses = [
        c for c in courses_data if c.get("inaccessible_google_exports")
    ]
    if link_issue_courses:
        dashboard_html += (
            "<div id='link-issues-header'>"
            "<h2 style='margin-top: 3rem;'>Google Export Link Issues</h2>"
            "<p style='color: var(--text-muted); font-size: 0.9rem;'>"
            f"<span id='metric-link-issue-count'>{total_link_issues}</span> inaccessible "
            "Google Doc/Sheet export link(s) across "
            f"<span id='metric-link-issue-courses'>{courses_with_link_issues}</span> course(s). "
            "These download as docx/xlsx instead of "
            "published web documents, so students often cannot open them. "
            "Use published <code>/pub</code> or <code>/pubhtml</code> links.</p>"
            "</div>"
        )
        for c in link_issue_courses:
            issues = c.get("inaccessible_google_exports") or []
            course_context_html = generate_course_context_html(c)
            dashboard_html += f"""
            <div class="course-insight link-issue-insight" data-designer="{c.get('designer', 'Unknown')}" data-link-count="{len(issues)}" onclick="openCourse('{c['course_name']}')">
                <div style="margin-top: 0; color: var(--accent); width: 80%; font-size: 1.17rem; font-weight: 600;">{course_context_html}</div>
                <span class="link-issue-badge" style="position: absolute; top: 1.5rem; right: 1.5rem;">{len(issues)} link{'s' if len(issues) != 1 else ''}</span>
                <ul style="margin: 0.75rem 0 0; padding-left: 1.25rem;">
            """
            for issue in issues[:8]:
                safe_url = html.escape(issue.get("url", ""), quote=True)
                safe_title = html.escape(link_issue_label(issue))
                dashboard_html += (
                    f"<li style='margin-bottom: 0.35rem;'><strong>{safe_title}</strong> — "
                    f"<a href='{safe_url}' target='_blank' rel='noopener noreferrer' "
                    f"style='color: var(--accent); word-break: break-all;' "
                    f"onclick='event.stopPropagation()'>{safe_url}</a></li>"
                )
            if len(issues) > 8:
                dashboard_html += f"<li><em>+ {len(issues) - 8} more</em></li>"
            dashboard_html += "</ul></div>"

    weekly_sidebar_entries = list(available_reports) if available_reports else []
    current_weekly_filename = f"report_{report_date_iso}.html"
    weekly_sidebar_initial_html = (
        _render_weekly_sidebar_markup(weekly_sidebar_entries, current_weekly_filename)
        if weekly_sidebar_entries
        else ""
    )

    js = (
        js.replace('{default_designer}', default_designer)
          .replace('__EMBEDDED_WEEKLY_REPORTS__', json.dumps(weekly_sidebar_entries))
          .replace('__CURRENT_WEEKLY_FILENAME__', json.dumps(current_weekly_filename))
    )

    main_tabs_html = f"""<div class="container">
        <div id="dashboard" class="tab-content active">
            {dashboard_html}
        </div>
        <div id="logs-course" class="tab-content">
            {logs_course_html}
        </div>
    </div>"""

    if weekly_sidebar_entries:
        body_content_html = f"""    <div class="weekly-shell">
        <aside class="weekly-sidebar" aria-label="Weekly Reports History">
            <details id="weekly-sidebar-panel" class="weekly-sidebar-panel" open>
                <summary class="weekly-sidebar-header">
                    <span class="weekly-sidebar-title">Reports History</span>
                    <span class="weekly-sidebar-caret" aria-hidden="true">&#9660;</span>
                </summary>
                <nav id="weekly-sidebar-nav" aria-label="Weekly reports by year and month">
                    {weekly_sidebar_initial_html}
                </nav>
            </details>
        </aside>
        <main class="weekly-main">
            {main_tabs_html}
        </main>
    </div>
    <script src="weekly_reports_index.js"></script>"""
    else:
        body_content_html = f"    {main_tabs_html}"

    report_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Weekly Course Changes Report - {year_week}</title>
    <style>{css}</style>
</head>
<body>
    <header class="audit-hero">
        <div class="audit-hero-inner">
            <img class="viking-watermark" alt="" aria-hidden="true" src="{viking_watermark_uri}">
            <time id="ui-report-date" class="audit-report-date" datetime="{html.escape(report_date_iso, quote=True)}">{html.escape(report_date_display)}</time>
            <a id="embedded-fullscreen-btn" class="embedded-fullscreen-btn" href="{html.escape(current_weekly_filename, quote=True)}" target="_blank" rel="noopener noreferrer" title="Open full-screen report in a new tab">Open Full Screen <span aria-hidden="true">&#8599;</span></a>
            <h1>Weekly Course Changes Report</h1>
            <p class="audit-hero-copy">
                See what changed across your courses this week, what matters most,
                and what may need your attention.
            </p>
        </div>
    </header>
    <nav class="nav">
        <div class="nav-inner">
            <div class="nav-left">
                <div class="nav-links">
                    <button class="active" onclick="switchTab('dashboard', this)">Summary</button>
                    <button onclick="switchTab('logs-course', this)">Detailed Changes</button>
                </div>
            </div>
            <div id="nav-stats-changes" class="nav-stats" aria-label="Report summary metrics">
                <div class="nav-stat"><strong id="metric-changed">{courses_with_changes}</strong><span>Courses w/ Changes</span></div>
                <div class="nav-stat"><strong id="metric-modified">{sum(total_changes_by_category.values())}</strong><span>Total Pages Modified</span></div>
            </div>
            <div class="nav-actions">
                <select id="designerFilter" onchange="filterDesigner(this.value)" style="padding: 0.5rem; background: var(--surface); color: var(--text); border: 1px solid var(--border); border-radius: 4px; cursor: pointer; outline: none;">
                    <option value="all">Select Designer</option>
                    {"".join([f'<option value="{html.escape(d, quote=True)}">{html.escape(d)}</option>' for d in designers])}
                </select>
            </div>
        </div>
    </nav>
{body_content_html}
    <script>{js}</script>
    <footer class="audit-footer">Generated from the {html.escape(report_date_display)} Canvas course comparison report.</footer>
</body>
</html>"""
    return repair_report_mojibake(report_html)


def generate_parity_html_report(
    year_week: str,
    courses_data: list,
    default_designer: str = "all",
    available_reports=None,
    parity_fixed_summary=None,
    parity_api_url: str = "",
    parity_api_token: str = "",
):
    """Generate the dedicated Language Parity Audit HTML page (with Reports History
    sidebar, Designer + Program filters, Intentional Differences, Fixed modal, and Excel export)."""
    report_date_iso = str(year_week)[:10]
    report_date_display = format_full_display_date(year_week) or str(year_week)
    visual_css = load_report_asset_text("report_visual.css")
    viking_watermark_uri = load_report_asset_data_uri("viking-watermark.png", "image/png")

    parity_pair_entries = {}
    for c in courses_data:
        parity = c.get("en_pt_parity")
        if not parity:
            continue
        if parity.get("matching_mode") not in {"translation_id", "mixed"}:
            continue
        en_code = parity.get("en_code") or str(c.get("course_name", "")).removesuffix("-PT")
        designer_val = c.get("designer", "Unknown")
        course_programs = [
            str(p).strip()
            for p in (c.get("programs") or [])
            if str(p).strip()
        ]
        is_en_row = not str(c.get("course_name", "")).endswith("-PT")
        if en_code not in parity_pair_entries:
            parity_pair_entries[en_code] = {
                "course": c,
                "parity": parity,
                "designers": {designer_val},
                "programs": list(dict.fromkeys(course_programs)),
                "has_en_row": is_en_row,
            }
        else:
            parity_pair_entries[en_code]["designers"].add(designer_val)
            for p in course_programs:
                if p not in parity_pair_entries[en_code]["programs"]:
                    parity_pair_entries[en_code]["programs"].append(p)
            if is_en_row and not parity_pair_entries[en_code]["has_en_row"]:
                parity_pair_entries[en_code]["course"] = c
                parity_pair_entries[en_code]["parity"] = parity
                parity_pair_entries[en_code]["has_en_row"] = True

    sorted_parity_pairs = sorted(
        parity_pair_entries.values(),
        key=lambda entry: (
            -int(((entry["parity"].get("stats") or {}).get("high_findings")) or 0),
            -parity_display_gap_count(entry["parity"]),
            str(entry["parity"].get("en_code") or entry["course"].get("course_name", "")),
        ),
    )

    designers = sorted({
        d for entry in sorted_parity_pairs for d in entry["designers"] if d
    } or {c.get("designer", "Unknown") for c in courses_data if c.get("designer")})

    parity_ordered_programs = _ordered_program_options(
        entry.get("programs") for entry in sorted_parity_pairs
    )
    parity_program_options_html = "".join(
        f'<option value="{html.escape(p, quote=True)}">{html.escape(p)}</option>'
        for p in parity_ordered_programs
    )

    fixed_summary_payload = parity_fixed_summary if isinstance(parity_fixed_summary, dict) else {
        "has_baseline": False,
        "previous_report_date": None,
        "report_date": report_date_iso,
        "fixed_count": 0,
        "fixed_items": [],
    }
    fixed_counts_by_course = {}
    for fi in (fixed_summary_payload.get("fixed_items") or []):
        f_code = str((fi or {}).get("course") or "").strip().upper()
        if f_code:
            fixed_counts_by_course[f_code] = fixed_counts_by_course.get(f_code, 0) + 1

    parity_courses_with_unmatched = 0
    parity_total_gaps = 0
    parity_cards_html = ""
    parity_client_data = {}
    for entry in sorted_parity_pairs:
        c = entry["course"]
        parity = entry["parity"]
        stats = parity.get("stats") or {}
        sections_data = _partition_parity_sections(parity)
        actionable = sections_data["total_gaps"] if sections_data["has_rows"] else int(stats.get("actionable_findings") or 0)
        if actionable > 0:
            parity_courses_with_unmatched += 1
            parity_total_gaps += actionable
        high_cnt = int(stats.get("high_findings") or 0)
        matching_mode = str(parity.get("matching_mode") or "legacy_heuristic")
        raw_en_code = str(parity.get("en_code") or c.get("course_name", "")).strip().upper()
        en_code = html.escape(raw_en_code)
        en_code_js = html.escape(json.dumps(raw_en_code), quote=True)
        designers_sorted = sorted(d for d in entry["designers"] if d)
        primary_designer = html.escape(c.get("designer", "Unknown"))
        designers_attr = html.escape("|".join(designers_sorted) or "Unknown", quote=True)
        programs_attr = _format_programs_attr(entry.get("programs"))

        client_entry = dict(sections_data["client_data"])
        client_entry["designers"] = designers_sorted or [c.get("designer", "Unknown")]
        client_entry["programs"] = list(entry.get("programs") or [])
        parity_client_data[raw_en_code] = client_entry

        if actionable > 0 and high_cnt > 0:
            sev_state = "high"
            badge_cls = "parity-high"
            badge_label = f"{actionable} gap{'s' if actionable != 1 else ''}"
        elif actionable > 0:
            sev_state = "medium"
            badge_cls = "parity-medium"
            badge_label = f"{actionable} gap{'s' if actionable != 1 else ''}"
        else:
            sev_state = "aligned"
            badge_cls = "parity-aligned"
            badge_label = "Aligned"

        course_fixed_cnt = fixed_counts_by_course.get(raw_en_code, 0)
        course_fixed_display = "flex" if course_fixed_cnt > 0 else "none"
        course_fixed_word = "fixed issue" if course_fixed_cnt == 1 else "fixed issues"
        course_fixed_banner_html = (
            f'<div class="parity-fixed-banner parity-course-fixed-banner" '
            f'data-course-fixed-banner="{en_code}" style="display: {course_fixed_display};">'
            f'<span>Congratulations! This week this course had '
            f'<a href="#" class="parity-fixed-link" onclick="openParityFixedModal(event, {en_code_js})">{course_fixed_cnt}</a> '
            f'<span class="parity-fixed-word">{course_fixed_word}</span>.</span>'
            f'</div>'
        )

        parity_detail_html = generate_en_pt_parity_html(parity, compact=False)

        parity_cards_html += f"""
        <div class="accordion parity-course-card" data-course-code="{en_code}" data-designer="{primary_designer}" data-designers="{designers_attr}" data-programs="{programs_attr}" data-parity-gaps="{actionable}" data-parity-high="{high_cnt}" data-parity-mode="{html.escape(matching_mode, quote=True)}" data-parity-severity="{sev_state}">
            <div class="accordion-header course-accordion-header" onclick="toggleAccordion(this)">
                <div class="course-context">
                    <div class="course-title-row">
                        <span class="course-name">{en_code}</span>
                    </div>
                </div>
                <div class="course-header-meta">
                    <button type="button" class="parity-excel-btn" onclick="exportParityCourseExcel(event, {en_code_js})" title="Export {en_code} Actions to Excel (.xlsx)">Export Actions to Excel</button>
                    <span class="parity-badge {badge_cls}">{badge_label}</span>
                    <span class="icon">&#9660;</span>
                </div>
            </div>
            <div class="accordion-content">
                {course_fixed_banner_html}
                {parity_detail_html}
            </div>
        </div>
        """

    empty_display = "none" if sorted_parity_pairs else "block"

    parity_sidebar_entries = list(available_reports) if available_reports else []
    current_parity_filename = f"parity_report_{report_date_iso}.html"
    parity_sidebar_initial_html = (
        _render_weekly_sidebar_markup(parity_sidebar_entries, current_parity_filename)
        if parity_sidebar_entries
        else ""
    )

    css = """
    :root {
        --bg: #121212; --surface: #1e1e1e; --surface-hover: #2a2a2a;
        --text: #e0e0e0; --text-muted: #9e9e9e; --accent: #bb86fc;
        --border: #333;
    }
    body {
        font-family: 'Inter', -apple-system, sans-serif;
        background-color: var(--bg); color: var(--text);
        margin: 0; padding: 0;
    }
    .nav {
        background: rgba(30, 30, 30, 0.8); backdrop-filter: blur(10px);
        position: sticky; top: 0; z-index: 100; padding: 1rem 2rem;
        border-bottom: 1px solid var(--border);
        display: flex; gap: 2rem; align-items: center; justify-content: space-between;
    }
    .nav-left { display: flex; gap: 1.5rem; align-items: center; }
    .nav-links button, .nav-actions button {
        background: none; border: none; color: var(--text-muted);
        font-size: 1rem; cursor: pointer; padding: 0.5rem 1rem;
        border-radius: 4px; transition: 0.2s;
    }
    .nav-links button.active { color: var(--accent); background: rgba(187, 134, 252, 0.1); }
    .container { padding: 2rem; max-width: 1200px; margin: 0 auto; }
    .accordion { margin-bottom: 1rem; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; background: var(--surface); }
    .accordion-header {
        padding: 1rem; cursor: pointer; display: flex; justify-content: space-between;
        align-items: center; gap: 1rem;
        background: rgba(255,255,255,0.02); transition: 0.2s; font-weight: 600;
    }
    .course-accordion-header { background: rgba(187, 134, 252, 0.05); font-size: 1.1rem; }
    .course-header-meta { display: flex; align-items: center; gap: 0.75rem; flex-shrink: 0; }
    .parity-badge { background: rgba(100, 181, 246, 0.15); color: #64b5f6; border: 1px solid #64b5f6; padding: 0.3rem 0.8rem; border-radius: 20px; font-weight: bold; font-size: 0.8rem; white-space: nowrap; }
    .accordion-content { display: none; padding: 1rem; border-top: 1px solid var(--border); }
    """ + "\n" + visual_css + """
    .parity-nav-inner {
        display: grid;
        grid-template-columns: 1fr auto 1fr;
        align-items: center;
        gap: 16px;
    }
    .parity-nav-inner > #nav-stats-parity {
        grid-column: 2;
        justify-self: center;
    }
    .parity-nav-inner > .nav-actions {
        grid-column: 3;
        justify-self: end;
    }
    .parity-nav-filters {
        display: flex;
        align-items: center;
        gap: 10px;
        flex-wrap: wrap;
    }
    @media (max-width: 1020px) {
        .parity-nav-inner {
            display: flex;
            flex-wrap: wrap;
            justify-content: center;
            gap: 12px;
        }
    }
    .weekly-shell {
        max-width: 1428px;
        margin: 0 auto;
        padding: 28px clamp(18px, 4vw, 56px) 56px;
        display: grid;
        grid-template-columns: 252px minmax(0, 1fr);
        gap: 28px;
        align-items: start;
    }
    .weekly-main { min-width: 0; }
    .weekly-main > .container { padding: 0; max-width: none; margin: 0; }
    .weekly-sidebar {
        position: sticky;
        top: 78px;
        max-height: calc(100vh - 96px);
        overflow-y: auto;
        scrollbar-width: thin;
        scrollbar-color: #cbd5e1 transparent;
        background: var(--audit-paper);
        border: 1px solid var(--audit-border);
        border-radius: 14px;
        padding: 16px 14px 14px;
        box-shadow: 0 12px 32px rgba(16, 42, 67, 0.07);
    }
    .weekly-sidebar-header {
        list-style: none;
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 0 6px 11px;
        margin-bottom: 10px;
        border-bottom: 1px solid var(--audit-border);
        cursor: default;
        user-select: none;
    }
    .weekly-sidebar-header::-webkit-details-marker { display: none; }
    .weekly-sidebar-caret { display: none; font-size: 0.72rem; color: var(--audit-muted); transition: transform 0.18s ease; }
    .weekly-sidebar-panel[open] > .weekly-sidebar-header .weekly-sidebar-caret { transform: rotate(180deg); }
    .weekly-sidebar-title {
        margin: 0; padding: 0; border: none;
        font-size: 0.78rem; font-weight: 800; letter-spacing: 0.08em;
        text-transform: uppercase; color: var(--audit-navy);
    }
    .weekly-chevron {
        display: inline-block; width: 6px; height: 6px;
        border-right: 1.8px solid var(--audit-muted);
        border-bottom: 1.8px solid var(--audit-muted);
        transform: rotate(-45deg);
        transition: transform 0.18s ease, border-color 0.15s ease;
        margin-right: 2px; flex-shrink: 0;
    }
    .weekly-year-group[open] > .weekly-year-summary .weekly-chevron,
    .weekly-month-group[open] > .weekly-month-summary .weekly-chevron {
        transform: rotate(45deg);
        border-color: var(--audit-teal);
    }
    .weekly-year-group { margin-bottom: 8px; }
    .weekly-year-group:last-child { margin-bottom: 0; }
    .weekly-year-summary {
        cursor: pointer; list-style: none; display: flex; align-items: center; justify-content: space-between;
        padding: 7px 9px; border-radius: 9px; font-size: 0.88rem; font-weight: 800;
        color: var(--audit-navy); background: #f8fafc; border: 1px solid #e6edf5; user-select: none;
    }
    .weekly-year-summary::-webkit-details-marker { display: none; }
    .weekly-year-summary:hover { background: #eef4f9; border-color: #d5e0ec; }
    .weekly-year-months { padding: 6px 0 2px 4px; }
    .weekly-month-group { margin-bottom: 3px; }
    .weekly-month-summary {
        cursor: pointer; list-style: none; display: flex; align-items: center; justify-content: space-between;
        gap: 8px; padding: 6px 9px; border-radius: 8px; font-size: 0.83rem; font-weight: 700;
        color: var(--audit-navy-2); user-select: none;
    }
    .weekly-month-summary::-webkit-details-marker { display: none; }
    .weekly-month-summary:hover { background: #f1f5f9; color: var(--audit-navy); }
    .weekly-month-meta { display: inline-flex; align-items: center; gap: 8px; }
    .weekly-month-count {
        display: inline-flex; align-items: center; justify-content: center;
        min-width: 20px; height: 18px; padding: 0 6px; border-radius: 999px;
        background: #eef2f6; color: var(--audit-muted); font-size: 0.7rem; font-weight: 700;
    }
    .weekly-month-group[open] > .weekly-month-summary .weekly-month-count {
        background: var(--audit-teal-soft); color: var(--audit-teal-deep);
    }
    .weekly-sidebar-list {
        display: flex; flex-direction: column; gap: 2px;
        margin: 2px 0 6px 11px; padding: 2px 0 2px 10px; border-left: 2px solid #e2e8f0;
    }
    .weekly-sidebar-item {
        display: flex; align-items: center; justify-content: space-between; gap: 6px;
        padding: 7px 11px; border-radius: 8px; font-size: 0.835rem; font-weight: 600;
        text-decoration: none; color: var(--audit-ink); border: 1px solid transparent;
    }
    .weekly-ext-icon {
        font-size: 0.74rem; color: var(--audit-muted); opacity: 0.55; flex-shrink: 0;
        transition: opacity 0.15s ease, color 0.15s ease, transform 0.15s ease;
    }
    .weekly-sidebar-item.is-available:hover {
        background: var(--audit-teal-soft); border-color: rgba(15, 118, 110, 0.18); color: var(--audit-teal-deep);
    }
    .weekly-sidebar-item.is-available:hover .weekly-ext-icon {
        opacity: 1; color: var(--audit-teal-deep); transform: translate(1px, -1px);
    }
    .weekly-sidebar-item.is-active {
        background: linear-gradient(135deg, var(--audit-teal) 0%, #0d6a63 100%);
        color: #ffffff; font-weight: 700; box-shadow: 0 4px 12px rgba(15, 118, 110, 0.24);
    }
    @media (max-width: 960px) {
        .weekly-shell { grid-template-columns: 1fr; gap: 20px; }
        .weekly-sidebar { position: static; max-height: none; padding: 12px 14px; }
        .weekly-sidebar-header { cursor: pointer; padding: 2px 4px; margin-bottom: 0; }
        .weekly-sidebar-panel[open] > .weekly-sidebar-header { margin-bottom: 8px; }
        .weekly-sidebar-caret { display: inline-block; }
    }
    @media print {
        .weekly-sidebar { display: none; }
        .weekly-shell { display: block; padding: 0; }
    }
    """

    page_js = """
    function toggleAccordion(header) {
        const content = header.nextElementSibling;
        const icon = header.querySelector('.icon');
        if (content.style.display === 'block') {
            content.style.display = 'none';
            if (icon) icon.textContent = '\\u25BC';
        } else {
            content.style.display = 'block';
            if (icon) icon.textContent = '\\u25B2';
        }
    }

    function filterParityCards(designerOverride) {
        const dFilter = document.getElementById('designerFilter');
        const designer = (designerOverride !== undefined) ? designerOverride : (dFilter ? dFilter.value : 'all');
        const pFilter = document.getElementById('parityProgramFilter');
        const activeProgram = pFilter ? pFilter.value : 'all';

        let parityPairs = 0;
        let unmatchedCourses = 0;
        let totalGaps = 0;
        document.querySelectorAll('.parity-course-card').forEach(el => {
            const designersAttr = (el.getAttribute('data-designers') || el.getAttribute('data-designer') || '');
            const cardDesigners = designersAttr.split('|').filter(Boolean);
            const designerOk = (designer === 'all' || cardDesigners.includes(designer));
            const progsAttr = (el.getAttribute('data-programs') || '');
            const cardPrograms = progsAttr.split('|').filter(Boolean);
            const programOk = (!activeProgram || activeProgram === 'all' || cardPrograms.includes(activeProgram));
            const matches = designerOk && programOk;
            el.style.display = matches ? 'block' : 'none';
            if (matches) {
                parityPairs++;
                const gaps = parseInt(el.getAttribute('data-parity-gaps'), 10) || 0;
                if (gaps > 0) {
                    unmatchedCourses++;
                    totalGaps += gaps;
                }
            }
        });
        const elUnmatched = document.getElementById('metric-parity-unmatched-courses');
        if (elUnmatched) elUnmatched.textContent = unmatchedCourses;
        const elTotalGaps = document.getElementById('metric-parity-total-gaps');
        if (elTotalGaps) elTotalGaps.textContent = totalGaps;
        const elParityEmpty = document.getElementById('parity-empty-state');
        if (elParityEmpty) elParityEmpty.style.display = parityPairs ? 'none' : 'block';
        if (typeof window.refreshParityFixedBanner === 'function') {
            window.refreshParityFixedBanner();
        }
    }

    const EMBEDDED_PARITY_REPORTS = __EMBEDDED_PARITY_REPORTS__;
    const CURRENT_PARITY_FILENAME = __CURRENT_PARITY_FILENAME__;

    function escapeSidebarHtml(str) {
        return String(str || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function renderParitySidebar() {
        const container = document.getElementById('parity-sidebar-nav');
        if (!container) return;
        const externalList = Array.isArray(window.PARITY_REPORTS_INDEX) ? window.PARITY_REPORTS_INDEX : null;
        const entries = (externalList && externalList.length) ? externalList : EMBEDDED_PARITY_REPORTS;
        if (!Array.isArray(entries) || !entries.length) return;

        const currentPageFile = decodeURIComponent((window.location.pathname || '').split('/').pop() || '') || CURRENT_PARITY_FILENAME;
        const byYear = {};
        let activeYear = null;
        let activeMonth = null;

        entries.forEach(e => {
            if (!e || !e.year || !e.month) return;
            const yr = parseInt(e.year, 10);
            const mo = parseInt(e.month, 10);
            if (!byYear[yr]) byYear[yr] = {};
            if (!byYear[yr][mo]) byYear[yr][mo] = [];
            byYear[yr][mo].push(e);
            if (currentPageFile && e.filename === currentPageFile) {
                activeYear = yr;
                activeMonth = mo;
            }
        });

        const sortedYears = Object.keys(byYear).map(Number).sort((a, b) => b - a);
        if (!sortedYears.length) return;
        if (activeYear === null) {
            activeYear = sortedYears[0];
            activeMonth = Math.max(...Object.keys(byYear[activeYear]).map(Number));
        }

        let htmlOut = '';
        sortedYears.forEach(yr => {
            const yrOpen = (yr === activeYear) ? ' open' : '';
            const sortedMonths = Object.keys(byYear[yr]).map(Number).sort((a, b) => b - a);
            let monthsHtml = '';
            sortedMonths.forEach(mo => {
                const items = byYear[yr][mo].slice().sort((a, b) => String(b.date || '').localeCompare(String(a.date || '')));
                const monthName = (items[0] && items[0].month_name) || String(mo);
                const moOpen = (yr === activeYear && mo === activeMonth) ? ' open' : '';
                const itemsHtml = items.map(it => {
                    const label = escapeSidebarHtml(it.label || it.date || '');
                    const fname = String(it.filename || '');
                    const isAct = (currentPageFile && fname === currentPageFile);
                    if (isAct) {
                        return `<span class="weekly-sidebar-item is-active" aria-current="page"><span class="weekly-sidebar-label">${label}</span></span>`;
                    }
                    const isLegacy = (it.has_sidebar === false);
                    const newTabAttrs = isLegacy
                        ? ' target="_blank" rel="noopener noreferrer" title="Opens in a new tab"'
                        : '';
                    const extIcon = isLegacy
                        ? '<span class="weekly-ext-icon" aria-hidden="true">&#8599;</span>'
                        : '';
                    return `<a class="weekly-sidebar-item is-available" href="${escapeSidebarHtml(fname)}"${newTabAttrs}><span class="weekly-sidebar-label">${label}</span>${extIcon}</a>`;
                }).join('');
                monthsHtml += `<details class="weekly-month-group"${moOpen}><summary class="weekly-month-summary"><span class="weekly-month-name">${escapeSidebarHtml(monthName)}</span><span class="weekly-month-meta"><span class="weekly-month-count">${items.length}</span><span class="weekly-chevron" aria-hidden="true"></span></span></summary><div class="weekly-sidebar-list">${itemsHtml}</div></details>`;
            });
            htmlOut += `<details class="weekly-year-group"${yrOpen}><summary class="weekly-year-summary"><span>${yr}</span><span class="weekly-chevron" aria-hidden="true"></span></summary><div class="weekly-year-months">${monthsHtml}</div></details>`;
        });
        container.innerHTML = htmlOut;
    }

    function syncParitySidebarResponsiveState() {
        const panel = document.getElementById('parity-sidebar-panel');
        if (!panel || !window.matchMedia) return;
        const mq = window.matchMedia('(max-width: 960px)');
        panel.open = !mq.matches;
        const onChange = (e) => { panel.open = !e.matches; };
        if (typeof mq.addEventListener === 'function') {
            mq.addEventListener('change', onChange);
        } else if (typeof mq.addListener === 'function') {
            mq.addListener(onChange);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        try {
            if (window.self !== window.top) {
                document.body.classList.add('is-embedded');
            }
        } catch (_) {
            document.body.classList.add('is-embedded');
        }
        const fsBtn = document.getElementById('embedded-fullscreen-btn');
        if (fsBtn) fsBtn.href = window.location.href;
        syncParitySidebarResponsiveState();
        renderParitySidebar();
        const dFilter = document.getElementById('designerFilter');
        if (dFilter) {
            dFilter.value = __DEFAULT_DESIGNER__;
        }
        filterParityCards();
    });
    """

    page_js = (
        page_js
        .replace("__EMBEDDED_PARITY_REPORTS__", json.dumps(parity_sidebar_entries))
        .replace("__CURRENT_PARITY_FILENAME__", json.dumps(current_parity_filename))
        .replace("__DEFAULT_DESIGNER__", json.dumps(default_designer))
    )

    parity_client_js = build_parity_client_js(
        parity_client_data,
        fixed_summary_payload,
        report_date_iso,
        api_url=parity_api_url,
        api_token=parity_api_token,
    )

    parity_panel_html = f"""<div class="container">
        <div id="parity-tab" class="tab-content active">
            <div class="parity-header-bar">
                <h2 class="course-changes-heading">Language Parity Audit<span class="comparison-heading-subtitle">As of {html.escape(report_date_display)}</span></h2>
            </div>
            {parity_cards_html}
            <div id="parity-empty-state" class="parity-empty-card" style="display: {empty_display};">
                No EN/PT course pairs with TranslationIDs were found for the current filter.
            </div>
            <div id="parity-fixed-modal" class="parity-modal-backdrop" aria-hidden="true" onclick="if (event.target === this) closeParityFixedModal()">
                <div class="parity-modal" role="dialog" aria-modal="true" aria-labelledby="parity-fixed-modal-title">
                    <div class="parity-modal-header">
                        <div>
                            <h3 id="parity-fixed-modal-title" class="parity-modal-title">Fixed This Week</h3>
                            <p id="parity-fixed-modal-subtitle" class="parity-modal-subtitle"></p>
                        </div>
                        <button type="button" class="parity-modal-close" aria-label="Close modal" onclick="closeParityFixedModal()">&times;</button>
                    </div>
                    <div class="parity-modal-body">
                        <table class="parity-modal-table">
                            <thead>
                                <tr>
                                    <th>Page</th>
                                    <th>Change Fixed</th>
                                </tr>
                            </thead>
                            <tbody id="parity-fixed-modal-tbody"></tbody>
                        </table>
                    </div>
                </div>
            </div>
        </div>
    </div>"""

    if parity_sidebar_entries:
        body_content_html = f"""    <div class="weekly-shell">
        <aside class="weekly-sidebar" aria-label="Language Parity Reports History">
            <details id="parity-sidebar-panel" class="weekly-sidebar-panel" open>
                <summary class="weekly-sidebar-header">
                    <span class="weekly-sidebar-title">Reports History</span>
                    <span class="weekly-sidebar-caret" aria-hidden="true">&#9660;</span>
                </summary>
                <nav id="parity-sidebar-nav" aria-label="Language parity reports by year and month">
                    {parity_sidebar_initial_html}
                </nav>
            </details>
        </aside>
        <main class="weekly-main">
            {parity_panel_html}
        </main>
    </div>
    <script src="parity_reports_index.js"></script>"""
    else:
        body_content_html = f"    {parity_panel_html}"

    report_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Language Parity Audit - {year_week}</title>
    <style>{css}</style>
</head>
<body>
    <header class="audit-hero">
        <div class="audit-hero-inner">
            <img class="viking-watermark" alt="" aria-hidden="true" src="{viking_watermark_uri}">
            <time id="ui-report-date" class="audit-report-date" datetime="{html.escape(report_date_iso, quote=True)}">{html.escape(report_date_display)}</time>
            <a id="embedded-fullscreen-btn" class="embedded-fullscreen-btn" href="{html.escape(current_parity_filename, quote=True)}" target="_blank" rel="noopener noreferrer" title="Open full-screen report in a new tab">Open Full Screen <span aria-hidden="true">&#8599;</span></a>
            <h1>Language Parity Audit</h1>
            <p class="audit-hero-copy">
                Compare courses against their translated versions, and take the
                necessary actions to ensure consistency across translations.
            </p>
        </div>
    </header>
    <nav class="nav">
        <div class="nav-inner parity-nav-inner">
            <div id="nav-stats-parity" class="nav-stats" aria-label="Language parity summary metrics">
                <div class="nav-stat"><strong id="metric-parity-unmatched-courses">{parity_courses_with_unmatched}</strong><span>Courses with Unmatched Items</span></div>
                <div class="nav-stat"><strong id="metric-parity-total-gaps">{parity_total_gaps}</strong><span>Total Gaps Across Languages</span></div>
            </div>
            <div class="nav-actions">
                <div class="parity-nav-filters">
                    <select id="parityProgramFilter" aria-label="Select Program" onchange="filterParityCards()">
                        <option value="all">Select Program</option>
                        {parity_program_options_html}
                    </select>
                    <select id="designerFilter" aria-label="Select Designer" onchange="filterParityCards(this.value)" style="padding: 0.5rem; background: var(--surface); color: var(--text); border: 1px solid var(--border); border-radius: 4px; cursor: pointer; outline: none;">
                        <option value="all">Select Designer</option>
                        {"".join([f'<option value="{html.escape(d, quote=True)}">{html.escape(d)}</option>' for d in designers])}
                    </select>
                </div>
            </div>
        </div>
    </nav>
{body_content_html}
    <script>{page_js}</script>
    <script>{parity_client_js}</script>
    <footer class="audit-footer">Generated as of {html.escape(report_date_display)} &mdash; Language Parity Audit.</footer>
</body>
</html>"""
    return repair_report_mojibake(report_html)


def _default_term_sidebar_entries(report_meta, view_mode="institutional"):
    """Build default sidebar block entries from BLOCK_SCHEDULE when none are provided."""
    try:
        from term_schedule import BLOCK_SCHEDULE
    except ImportError:
        BLOCK_SCHEDULE = ()

    is_instructors = str(view_mode or "institutional").strip().lower() == "instructors"
    current_block_id = str((report_meta or {}).get("block_id") or "")
    current_filename = str((report_meta or {}).get("filename") or "")

    entries = []
    for block in BLOCK_SCHEDULE:
        fname = (
            f"term_report_{block.block_id}_instructors.html"
            if is_instructors
            else f"term_report_{block.block_id}.html"
        )
        entries.append({
            "id": block.block_id,
            "label": f"{block.year} Block {block.term}",
            "year": block.year,
            "term": block.term,
            "filename": fname,
            "available": (block.block_id == current_block_id or fname == current_filename),
            "is_sample": False,
        })

    return entries


def _render_term_sidebar_markup(entries, current_block_id, current_filename):
    """Server-render sidebar HTML so it works even with JS disabled."""
    by_year = {}
    for entry in entries:
        yr = entry.get("year")
        if yr and not entry.get("is_sample"):
            by_year.setdefault(int(yr), []).append(entry)

    if not by_year:
        return ""

    active_year = None
    max_available_year = None
    for entry in entries:
        yr = entry.get("year")
        if not yr or entry.get("is_sample"):
            continue
        yr_int = int(yr)
        is_active = (
            (current_filename and entry.get("filename") == current_filename)
            or (current_block_id and entry.get("id") == current_block_id)
        )
        if is_active:
            active_year = yr_int
        if entry.get("available"):
            max_available_year = yr_int if max_available_year is None else max(max_available_year, yr_int)

    earliest_year = min(by_year.keys())
    max_visible_year = max(
        yr for yr in (earliest_year, active_year, max_available_year) if yr is not None
    )
    if active_year is None:
        active_year = max_visible_year

    def _render_item(entry):
        label = html.escape(str(entry.get("label") or entry.get("id") or "Term Report"))
        fname = str(entry.get("filename") or "")
        available = bool(entry.get("available"))
        is_active = (
            (current_filename and fname == current_filename)
            or (current_block_id and entry.get("id") == current_block_id)
        )
        if is_active:
            return (
                f"<span class='term-sidebar-item is-active' aria-current='page'>"
                f"<span class='term-sidebar-dot'></span><span class='term-sidebar-label'>{label}</span></span>"
            )
        if available and fname:
            safe_href = html.escape(fname, quote=True)
            return (
                f"<a class='term-sidebar-item is-available' href='{safe_href}'>"
                f"<span class='term-sidebar-dot'></span><span class='term-sidebar-label'>{label}</span></a>"
            )
        return (
            f"<span class='term-sidebar-item is-upcoming' aria-disabled='true'>"
            f"<span class='term-sidebar-label'>{label}</span></span>"
        )

    parts = []
    visible_years = [yr for yr in sorted(by_year.keys()) if yr <= max_visible_year]
    for year in visible_years:
        year_entries = sorted(by_year[year], key=lambda e: int(e.get("term") or 0))
        open_attr = " open" if year == active_year else ""
        items_html = "".join(_render_item(e) for e in year_entries)
        parts.append(
            f"<details class='term-year-group'{open_attr}>"
            f"<summary class='term-year-summary'>{year}</summary>"
            f"<div class='term-sidebar-list'>{items_html}</div>"
            "</details>"
        )

    return "".join(parts)


def generate_term_html_report(
    courses_data,
    report_meta,
    skipped_courses=None,
    available_reports=None,
    *,
    view_mode="institutional",
    curation_api_url="",
    curation_api_token="",
    initial_selected_ids=None,
):
    """
    Generate a standalone Term Master-vs-Master HTML report in either
    ``institutional`` mode (all changes, "Show to instructors" checkboxes, and
    the floating bottom-left "Regenerate Summaries" button) or ``instructors``
    mode (only curated instructor-visible changes & regenerated summaries, with
    its own independent sidebar and no link back to the Institutional view).
    """
    import hashlib

    report_meta = report_meta or {}
    skipped_courses = list(skipped_courses or [])
    is_instructors_view = str(view_mode or "institutional").strip().lower() == "instructors"
    is_institutional_view = not is_instructors_view
    selected_id_set = {
        str(x).strip() for x in (initial_selected_ids or []) if str(x).strip()
    }

    report_date_iso = str(report_meta.get("report_date") or datetime.now().strftime("%Y-%m-%d"))[:10]
    report_date_display = format_full_display_date(report_date_iso) or report_date_iso
    report_date_display_pt = format_full_display_date(report_date_iso, lang="pt") or report_date_iso
    block_id = str(report_meta.get("block_id") or "")
    current_filename = str(report_meta.get("filename") or "")
    instructors_filename = str(report_meta.get("instructors_filename") or "")
    if is_institutional_view and not instructors_filename and current_filename.endswith(".html"):
        instructors_filename = current_filename[:-5] + "_instructors.html"
    report_key = str(report_meta.get("report_key") or "")
    if not report_key:
        stem = os.path.splitext(current_filename)[0] if current_filename else (f"term_report_{block_id}" if block_id else "term_report")
        report_key = stem[:-len("_instructors")] if stem.endswith("_instructors") else stem

    block_label = str(report_meta.get("block_label") or block_id or "Term Report")
    prev_block_label = str(report_meta.get("prev_block_label") or report_meta.get("prev_block_id") or "Previous Block")
    is_sample = bool(report_meta.get("is_sample"))

    sidebar_entries = (
        list(available_reports)
        if available_reports is not None
        else _default_term_sidebar_entries(report_meta, view_mode=view_mode)
    )
    sidebar_initial_html = _render_term_sidebar_markup(
        sidebar_entries, block_id, current_filename
    )
    sidebar_index_script = (
        "term_instructors_index.js" if is_instructors_view else "term_reports_index.js"
    )
    sidebar_index_var = (
        "TERM_INSTRUCTORS_INDEX" if is_instructors_view else "TERM_REPORTS_INDEX"
    )

    comparison_current_date, comparison_previous_date = find_report_comparison_period(courses_data)
    if comparison_previous_date and comparison_current_date:
        comparison_subtitle_text = (
            f"Comparing {prev_block_label} ({comparison_previous_date}) "
            f"with {block_label} ({comparison_current_date}) Master snapshots"
        )
    else:
        comparison_subtitle_text = (
            f"Comparing {prev_block_label} with {block_label} Master snapshots"
        )
    comparison_subtitle = (
        f'<span class="comparison-heading-subtitle">{html.escape(comparison_subtitle_text)}</span>'
    )

    visual_css = load_report_asset_text("report_visual.css")
    viking_watermark_uri = load_report_asset_data_uri("viking-watermark.png", "image/png")

    courses_with_changes = sum(1 for c in courses_data if c.get("has_changes", False))
    total_changes_by_category = {
        "manifest": 0, "assignments": 0, "pages": 0, "quizzes_banks": 0,
        "course_settings": 0, "rubrics": 0, "discussions": 0, "external_resources": 0,
        "files_media": 0, "other": 0,
    }
    for c in courses_data:
        cats = c.get("categories", {})
        for k, v in cats.items():
            if k in total_changes_by_category:
                total_changes_by_category[k] += len(v)

    category_titles_en = {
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
    category_titles_pt = {
        "manifest": "Página de Módulos",
        "assignments": "Tarefas",
        "pages": "Páginas",
        "quizzes_banks": "Questionários e Bancos de Questões",
        "course_settings": "Configurações do Curso",
        "rubrics": "Rubricas",
        "discussions": "Discussões",
        "external_resources": "Recursos Externos",
        "files_media": "Arquivos e Mídia",
        "other": "Outros Arquivos",
    }

    courses_sorted = sorted(
        courses_data,
        key=lambda c: str(c.get("course_name", "")).casefold(),
    )

    all_course_codes = sorted({
        str(c.get("course_name", "")).strip()
        for c in courses_data
        if str(c.get("course_name", "")).strip()
    })
    course_datalist_options = "".join(
        f'<option value="{html.escape(code, quote=True)}"></option>'
        for code in all_course_codes
    )

    ordered_programs = _ordered_program_options(
        c.get("programs") for c in courses_data
    )

    program_options_html = "".join(
        f'<option value="{html.escape(p, quote=True)}">{html.escape(p)}</option>'
        for p in ordered_programs
    )

    def _course_programs_attr(course_obj):
        return _format_programs_attr(course_obj.get("programs"))

    def _course_lang(course):
        lang = str(course.get("language") or "").strip()
        if lang:
            return lang
        return "Portuguese" if str(course.get("course_name", "")).upper().endswith("-PT") else "English"

    # -----------------------------------------
    # TAB: DETAILED CHANGES BY COURSE
    # -----------------------------------------
    logs_course_html = ""
    for c in courses_sorted:
        course_name = str(c.get("course_name", "Unknown"))
        safe_course_attr = html.escape(course_name, quote=True)
        lang = _course_lang(c)
        is_pt_course = lang.lower().startswith("port")
        ui_lang = "pt" if is_pt_course else "en"
        safe_lang_attr = html.escape(lang, quote=True)
        safe_programs_attr = _course_programs_attr(c)
        course_context_html = generate_course_context_html(c)

        has_changes_str = "true" if c.get("has_changes", False) else "false"
        impact_badge = generate_impact_badge_html(c.get("course_ai_impact", ""), lang=ui_lang)
        change_total = sum(len(items) for items in c.get("categories", {}).values())
        if is_pt_course:
            change_word = "alteração" if change_total == 1 else "alterações"
        else:
            change_word = "change" if change_total == 1 else "changes"
        change_count_html = (
            f"<span class='course-change-count'>{change_total} {change_word}</span>"
        )

        comp = c.get("comparison") or {}
        prev_d = format_display_date(comp.get("previous_date"), lang=ui_lang)
        curr_d = format_display_date(comp.get("current_date"), lang=ui_lang)
        period_note = ""
        if prev_d and curr_d:
            period_label = "Versões do curso comparadas:" if is_pt_course else "Compared Course snapshots:"
            period_note = (
                f"<p class='term-course-period'>{period_label} "
                f"<strong>{html.escape(prev_d)}</strong> &rarr; <strong>{html.escape(curr_d)}</strong></p>"
            )

        course_sel_badge_html = (
            "<span class='course-instructor-count' style='display: none;'></span>"
            if is_institutional_view
            else ""
        )
        logs_course_html += f"""
        <div class='course-section accordion' data-course='{safe_course_attr}' data-language='{safe_lang_attr}' data-programs='{safe_programs_attr}' data-has-changes='{has_changes_str}'>
            <div class="accordion-header course-accordion-header" onclick="toggleAccordion(this)">
                {course_context_html}
                <div class="course-header-meta">{course_sel_badge_html}{change_count_html}{impact_badge}<span class="icon">&#9660;</span></div>
            </div>
            <div class="accordion-content">
                {period_note}
        """

        if not c.get("has_changes"):
            no_changes_msg = (
                "Nenhuma alteração significativa de conteúdo detectada entre os blocos."
                if is_pt_course
                else "No meaningful content changes detected between blocks."
            )
            logs_course_html += f"<p><em>{no_changes_msg}</em></p></div></div>"
            continue

        cat_titles = category_titles_pt if is_pt_course else category_titles_en
        ai_summary_label = "Resumo de IA:" if is_pt_course else "AI Summary:"

        for cat_key, cat_title in cat_titles.items():
            items = c.get("categories", {}).get(cat_key, [])
            if not items:
                continue

            category_ai_summary = (c.get("category_ai_summaries") or {}).get(cat_key, "")
            skip_cat_summary = bool(
                len(items) == 1
                and items[0].get("ai_summary")
                and items[0].get("diff_lines")
            )
            category_ai_html = ""
            if category_ai_summary and not skip_cat_summary:
                category_ai_html = (
                    "<div class='ai-summary' style='background: rgba(187, 134, 252, 0.1); "
                    "border-left: 3px solid var(--accent); padding: 0.8rem; margin-bottom: 1rem; "
                    "font-size: 0.9rem; border-radius: 4px;'>"
                    f"<strong>{ai_summary_label}</strong> {category_ai_summary}</div>"
                )

            if is_pt_course:
                item_count_word = "alteração" if len(items) == 1 else "alterações"
            else:
                item_count_word = "change" if len(items) == 1 else "changes"

            logs_course_html += f"""
            <div class="accordion" data-category="{cat_key}">
                <div class="accordion-header cat-accordion-header" onclick="toggleAccordion(this)">
                    <span>{cat_title} ({len(items)} {item_count_word})</span>
                    <span class="icon">&#9660;</span>
                </div>
                <div class="accordion-content">
                    {category_ai_html}
            """
            seen_item_sigs = {}
            for item in items:
                clean_item = {k: v for k, v in item.items() if k != "attribution"}
                item_id_val = str(clean_item.get("item_id") or "").strip()
                if not item_id_val:
                    fp_norm = str(clean_item.get("file_path") or clean_item.get("file_title") or "").replace("\\", "/").strip()
                    st_val = str(clean_item.get("status") or "")
                    sig = (cat_key, fp_norm, st_val)
                    occ = seen_item_sigs.get(sig, 0)
                    seen_item_sigs[sig] = occ + 1
                    raw_key = f"{course_name}|{cat_key}|{fp_norm}|{st_val}" + (f"#{occ}" if occ > 0 else "")
                    item_id_val = hashlib.sha1(raw_key.encode("utf-8")).hexdigest()[:16]
                logs_course_html += generate_file_item_html(
                    clean_item,
                    lang=ui_lang,
                    show_instructor_checkbox=is_institutional_view,
                    instructor_checked=(item_id_val in selected_id_set),
                    item_id=item_id_val,
                    course_name=course_name,
                )
            logs_course_html += "</div></div>"

        logs_course_html += "</div></div>"

    empty_logs_text_en = (
        "No course updates have been selected for the Instructors View yet."
        if (is_instructors_view and not courses_sorted)
        else "No courses match the current filter."
    )
    empty_logs_display = "block" if not courses_sorted else "none"
    logs_course_html += (
        f"<div id='term-empty-logs' class='term-empty-state' style='display: {empty_logs_display};'>"
        f"{empty_logs_text_en}</div>"
    )

    # -----------------------------------------
    # TAB: SUMMARY
    # -----------------------------------------
    dashboard_html = '<h2 id="ui-changes-heading" class="course-changes-heading">Course Changes</h2>'

    insights_courses = [c for c in courses_data if c.get("has_changes")]
    insights_courses.sort(
        key=lambda c: str(c.get("course_name", "")).casefold()
    )

    insights_html = ""
    for c in insights_courses:
        course_name = str(c.get("course_name", "Unknown"))
        safe_course_attr = html.escape(course_name, quote=True)
        safe_course_js = json.dumps(course_name)
        lang = _course_lang(c)
        is_pt_course = lang.lower().startswith("port")
        ui_lang = "pt" if is_pt_course else "en"
        safe_lang_attr = html.escape(lang, quote=True)
        safe_programs_attr = _course_programs_attr(c)
        impact = c.get("course_ai_impact", "Medium")
        impact_badge = generate_impact_badge_html(impact, lang=ui_lang)
        course_context_html = generate_course_context_html(c)
        fallback_summary = (
            "Alterações detectadas entre os blocos. Clique para ver os detalhes."
            if is_pt_course
            else "Changes detected between block snapshots. Click to inspect details."
        )
        summary_text = c.get("course_ai_summary") or fallback_summary

        insights_html += f"""
        <div class="course-insight" data-course="{safe_course_attr}" data-language="{safe_lang_attr}" data-programs="{safe_programs_attr}" onclick='openCourse({safe_course_js})'>
            <div style="margin-top: 0; color: var(--accent); width: 80%; font-size: 1.17rem; font-weight: 600;">{course_context_html}</div>
            <span class="term-insight-badges">{impact_badge}</span>
            <p style="margin-bottom: 0; line-height: 1.6;">{summary_text}</p>
        </div>
        """

    if insights_html:
        dashboard_html += insights_html

    empty_insights_display = "none" if insights_html else "block"
    empty_insights_text_en = (
        "No course updates have been selected for the Instructors View yet."
        if (is_instructors_view and not insights_courses)
        else "No courses with content changes match the current filter."
    )
    dashboard_html += (
        f"<div id='term-empty-insights' class='term-empty-state' style='display: {empty_insights_display};'>"
        f"{empty_insights_text_en}</div>"
    )

    # -----------------------------------------
    # CSS & JS
    # -----------------------------------------
    css = """
    :root {
        --bg: #121212; --surface: #1e1e1e; --surface-hover: #2a2a2a;
        --text: #e0e0e0; --text-muted: #9e9e9e; --accent: #bb86fc;
        --add-bg: rgba(76, 175, 80, 0.15); --add-text: #81c784;
        --rem-bg: rgba(244, 67, 54, 0.15); --rem-text: #e57373;
        --border: #333;
    }
    body {
        font-family: 'Inter', -apple-system, sans-serif;
        background-color: var(--bg); color: var(--text);
        margin: 0; padding: 0;
    }
    .nav {
        background: rgba(30, 30, 30, 0.8); backdrop-filter: blur(10px);
        position: sticky; top: 0; z-index: 100; padding: 1rem 2rem;
        border-bottom: 1px solid var(--border);
        display: flex; gap: 2rem; align-items: center; justify-content: space-between;
    }
    .nav-left { display: flex; gap: 2rem; align-items: center; }
    .nav h1 { margin: 0; font-size: 1.2rem; color: var(--accent); }
    .nav-links button, .nav-actions button {
        background: none; border: none; color: var(--text-muted);
        font-size: 1rem; cursor: pointer; padding: 0.5rem 1rem;
        border-radius: 4px; transition: 0.2s;
    }
    .nav-links button:hover, .nav-actions button:hover { background: var(--surface-hover); color: var(--text); }
    .nav-links button.active { color: var(--accent); background: rgba(187, 134, 252, 0.1); }
    .container { padding: 2rem; max-width: 1200px; margin: 0 auto; }
    .tab-content { display: none; }
    .tab-content.active { display: block; animation: fadeIn 0.3s; }
    @keyframes fadeIn { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: translateY(0); } }
    .category-stats { background: var(--surface); padding: 1.5rem; border-radius: 12px; border: 1px solid var(--border); }
    .cat-row { display: flex; justify-content: space-between; padding: 0.8rem 0.5rem; border-bottom: 1px solid var(--border); border-radius: 4px; }
    .cat-row:last-child { border-bottom: none; }
    .accordion { margin-bottom: 1rem; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; background: var(--surface); }
    .accordion-header {
        padding: 1rem; cursor: pointer; display: flex; justify-content: space-between;
        align-items: center; gap: 1rem;
        background: rgba(255,255,255,0.02); transition: 0.2s; font-weight: 600;
    }
    .course-accordion-header { background: rgba(187, 134, 252, 0.05); font-size: 1.1rem; }
    .course-header-meta { display: flex; align-items: center; gap: 0.75rem; flex-shrink: 0; }
    .course-change-count { color: var(--text-muted); font-size: 0.9rem; font-weight: 600; white-space: nowrap; }
    .impact-badge { padding: 0.3rem 0.8rem; border-radius: 20px; font-weight: bold; font-size: 0.85rem; white-space: nowrap; }
    .course-context { min-width: 0; }
    .course-title-row { line-height: 1.3; }
    .course-live-link { color: var(--accent); text-decoration: none; }
    .course-live-link:hover { text-decoration: underline; }
    .cat-accordion-header { background: rgba(255, 255, 255, 0.02); }
    .accordion-header:hover { background: var(--surface-hover); }
    .accordion-content { display: none; padding: 1rem; border-top: 1px solid var(--border); }
    .course-insight { background: var(--surface); padding: 1.5rem; border-radius: 12px; border: 1px solid var(--border); margin-bottom: 1rem; position: relative; cursor: pointer; transition: 0.2s; }
    .course-insight:hover { border-color: var(--accent); background: var(--surface-hover); }
    .file-item { margin-bottom: 1.5rem; }
    .status { padding: 0.2rem 0.5rem; border-radius: 4px; font-size: 0.8rem; font-weight: bold; }
    .status-modified { background: #ffb74d; color: #000; }
    .status-added { background: #81c784; color: #000; }
    .status-deleted { background: #e57373; color: #000; }
    .label { font-size: 0.75rem; padding: 0.2rem 0.5rem; border-radius: 12px; border: 1px solid var(--text-muted); color: var(--text-muted); background: rgba(255,255,255,0.05); }
    .diff-block {
        background: #000; padding: 1rem; border-radius: 6px; overflow-x: auto;
        font-family: monospace; font-size: 0.85rem; line-height: 1.4; margin: 0;
    }
    .diff-add { background: var(--add-bg); color: var(--add-text); display: block; }
    .diff-remove { background: var(--rem-bg); color: var(--rem-text); display: block; }
    .diff-meta { color: #569cd6; font-weight: bold; }
    .diff-chunk { color: #4ec9b0; }
    .diff-context { color: #cccccc; }
    """
    css += "\n" + visual_css + """
    .term-filter-bar {
        display: flex;
        align-items: center;
        gap: 10px;
        flex-wrap: wrap;
        justify-content: flex-end;
    }
    .term-lang-toggle {
        display: inline-flex;
        align-items: center;
        border: 1px solid var(--audit-border);
        border-radius: 10px;
        background: var(--audit-paper);
        overflow: hidden;
    }
    .term-lang-toggle button {
        min-height: 36px;
        padding: 0 11px;
        border: none;
        border-radius: 0;
        background: transparent;
        color: var(--audit-muted);
        font-size: 0.84rem;
        font-weight: 700;
        cursor: pointer;
    }
    .term-lang-toggle button + button {
        border-left: 1px solid var(--audit-border);
    }
    .term-lang-toggle button:hover {
        background: var(--audit-teal-soft);
        color: var(--audit-teal-deep);
    }
    .term-lang-toggle button.active {
        background: var(--audit-teal);
        color: #ffffff;
    }
    .term-course-search-wrap {
        position: relative;
        display: inline-flex;
        align-items: center;
    }
    #courseFilterInput {
        min-height: 38px;
        width: 220px;
        padding: 0 32px 0 12px;
        border: 1px solid var(--audit-border);
        border-radius: 10px;
        background: var(--audit-paper);
        color: var(--audit-ink);
        font-size: 0.9rem;
        font-weight: 600;
        outline: none;
    }
    #courseFilterInput:focus, #courseFilterInput:hover {
        border-color: var(--audit-teal);
    }
    #courseFilterClear {
        position: absolute;
        right: 6px;
        min-height: 24px;
        width: 24px;
        padding: 0;
        border: none;
        border-radius: 6px;
        background: transparent;
        color: var(--audit-muted);
        font-size: 1rem;
        line-height: 1;
        cursor: pointer;
        display: none;
    }
    #courseFilterClear:hover {
        background: var(--audit-teal-soft);
        color: var(--audit-teal-deep);
    }
    .term-lang-badge {
        display: inline-flex;
        align-items: center;
        padding: 0.22rem 0.6rem;
        border-radius: 999px;
        font-size: 0.74rem;
        font-weight: 700;
        border: 1px solid var(--audit-border);
        background: #f0f4f8;
        color: var(--audit-navy-2);
        white-space: nowrap;
    }
    .term-lang-badge.term-lang-pt {
        border-color: rgba(15, 118, 110, 0.35);
        background: var(--audit-teal-soft);
        color: var(--audit-teal-deep);
    }
    .term-insight-badges {
        position: absolute;
        top: 1.4rem;
        right: 1.5rem;
        display: inline-flex;
        align-items: center;
        gap: 0.5rem;
    }
    .term-sample-pill {
        display: inline-block;
        margin-left: 0.65rem;
        padding: 0.2rem 0.65rem;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 700;
        letter-spacing: 0.03em;
        background: rgba(255, 255, 255, 0.16);
        color: #ffffff;
        vertical-align: middle;
    }
    .term-course-period {
        margin: 0 0 1rem;
        font-size: 0.86rem;
        color: var(--text-muted);
    }
    .term-empty-state {
        background: var(--surface);
        border: 1px dashed var(--border);
        border-radius: 12px;
        padding: 1.5rem;
        color: var(--text-muted);
        text-align: center;
        margin-bottom: 1.5rem;
    }
    .term-skipped-list {
        margin: 0;
        padding-left: 1.25rem;
        display: grid;
        gap: 0.45rem;
    }
    .term-shell {
        position: relative;
        z-index: 2;
        display: grid;
        grid-template-columns: 244px minmax(0, 1fr);
        gap: 28px;
        align-items: start;
        width: 100%;
        max-width: 1540px;
        margin: 0 auto;
        padding: 30px clamp(18px, 4vw, 56px) 72px;
    }
    .term-main {
        min-width: 0;
    }
    .term-sidebar {
        position: sticky;
        top: 78px;
        max-height: calc(100vh - 96px);
        overflow-y: auto;
        background: var(--audit-paper);
        border: 1px solid var(--audit-border);
        border-radius: 14px;
        padding: 16px 14px;
        box-shadow: 0 10px 28px rgba(16, 42, 67, 0.06);
    }
    .term-sidebar-header {
        list-style: none;
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 0 6px 8px;
        margin-bottom: 4px;
        cursor: default;
        user-select: none;
    }
    .term-sidebar-header::-webkit-details-marker {
        display: none;
    }
    .term-sidebar-caret {
        display: none;
        font-size: 0.72rem;
        color: var(--audit-muted);
        transition: transform 0.15s ease;
    }
    .term-sidebar-panel[open] > .term-sidebar-header .term-sidebar-caret {
        transform: rotate(180deg);
    }
    .term-sidebar-title {
        margin: 0;
        padding: 0;
        border: none;
        font-size: 0.84rem;
        font-weight: 800;
        letter-spacing: 0.06em;
        text-transform: uppercase;
        color: var(--audit-navy);
    }
    .term-year-group {
        margin-bottom: 8px;
    }
    .term-year-summary {
        cursor: pointer;
        list-style: none;
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 6px 8px;
        border-radius: 8px;
        font-size: 0.84rem;
        font-weight: 800;
        color: var(--audit-navy-2);
        user-select: none;
    }
    .term-year-summary::-webkit-details-marker {
        display: none;
    }
    .term-year-summary::after {
        content: "\\25BC";
        font-size: 0.65rem;
        color: var(--audit-muted);
        transition: transform 0.15s ease;
    }
    .term-year-group[open] > .term-year-summary::after {
        transform: rotate(180deg);
    }
    .term-year-summary:hover {
        background: #f0f4f8;
    }
    .term-sidebar-list {
        display: flex;
        flex-direction: column;
        gap: 4px;
        padding: 4px 0 6px;
    }
    .term-sidebar-item {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
        padding: 8px 10px;
        border-radius: 9px;
        font-size: 0.88rem;
        font-weight: 600;
        text-decoration: none;
        color: var(--audit-ink);
        border: 1px solid transparent;
        transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
    }
    .term-sidebar-item .term-sidebar-label {
        flex: 1;
        min-width: 0;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
    }
    .term-sidebar-dot {
        width: 7px;
        height: 7px;
        border-radius: 999px;
        background: var(--audit-teal);
        flex-shrink: 0;
    }
    .term-sidebar-item.is-available:hover {
        background: var(--audit-teal-soft);
        border-color: rgba(15, 118, 110, 0.25);
        color: var(--audit-teal-deep);
    }
    .term-sidebar-item.is-active {
        background: var(--audit-teal);
        color: #ffffff;
        font-weight: 700;
        box-shadow: 0 3px 10px rgba(15, 118, 110, 0.22);
    }
    .term-sidebar-item.is-active .term-sidebar-dot {
        background: #ffffff;
    }
    .term-sidebar-item.is-upcoming {
        color: var(--audit-muted);
        font-weight: 500;
        cursor: default;
        opacity: 0.78;
    }
    .nav-inner {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 16px;
        flex-wrap: nowrap;
        width: 100%;
        max-width: 1540px;
        margin: 0 auto;
        padding: 12px 0;
    }
    .nav-left {
        flex-shrink: 0;
    }
    .nav-stats {
        flex-shrink: 0;
        margin: 0 auto;
    }
    .nav-actions {
        flex-shrink: 0;
    }
    .term-filter-bar {
        display: flex;
        align-items: center;
        gap: 10px;
        flex-wrap: nowrap;
    }
    #programFilter {
        min-height: 38px;
        max-width: 215px;
        padding: 0 28px 0 12px;
        border: 1px solid var(--audit-border);
        border-radius: 10px;
        background: var(--audit-paper);
        color: var(--audit-ink);
        font-size: 0.88rem;
        font-weight: 600;
        cursor: pointer;
        outline: none;
    }
    #programFilter:hover, #programFilter:focus {
        border-color: var(--audit-teal);
    }
    #courseFilterInput {
        min-height: 38px;
        width: 190px;
        padding: 0 30px 0 12px;
        border: 1px solid var(--audit-border);
        border-radius: 10px;
        background: var(--audit-paper);
        color: var(--audit-ink);
        font-size: 0.88rem;
        font-weight: 600;
        outline: none;
    }
    @media (max-width: 1320px) {
        .nav-inner {
            flex-wrap: wrap;
            row-gap: 10px;
        }
        .nav-stats {
            margin: 0 0 0 auto;
        }
        .nav-actions {
            flex: 1 0 100%;
            width: 100%;
            padding-top: 10px;
            border-top: 1px solid var(--audit-border);
        }
        .term-filter-bar {
            width: 100%;
            justify-content: space-between;
            flex-wrap: wrap;
        }
        #programFilter {
            flex: 1 1 180px;
            max-width: 260px;
        }
        .term-course-search-wrap {
            flex: 1 1 180px;
            max-width: 260px;
        }
        #courseFilterInput {
            width: 100%;
        }
    }
    @media (max-width: 960px) {
        .nav-left {
            width: 100%;
            display: flex;
            justify-content: center;
        }
        .nav-links {
            justify-content: center;
        }
        .nav-stats {
            width: 100%;
            margin: 0;
            justify-content: center;
        }
        .term-shell {
            grid-template-columns: 1fr;
            gap: 20px;
        }
        .term-sidebar {
            position: static;
            max-height: none;
            padding: 12px 14px;
        }
        .term-sidebar-header {
            cursor: pointer;
            padding: 2px 4px;
            margin-bottom: 0;
        }
        .term-sidebar-panel[open] > .term-sidebar-header {
            margin-bottom: 8px;
        }
        .term-sidebar-caret {
            display: inline-block;
        }
    }
    @media (max-width: 640px) {
        #programFilter,
        .term-course-search-wrap {
            max-width: none;
        }
    }
    .term-view-pill {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        margin-left: 10px;
        padding: 4px 12px;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 700;
        letter-spacing: 0.04em;
        text-transform: uppercase;
        background: rgba(255, 255, 255, 0.16);
        border: 1px solid rgba(255, 255, 255, 0.28);
        color: #ffffff;
        vertical-align: middle;
    }
    .term-view-pill-instructors {
        background: rgba(20, 184, 166, 0.28);
        border-color: rgba(153, 246, 228, 0.45);
    }
    .term-instructor-check {
        display: inline-flex;
        align-items: center;
        gap: 7px;
        padding: 5px 11px;
        border-radius: 999px;
        border: 1px solid var(--audit-border);
        background: var(--audit-paper);
        color: var(--audit-navy-2);
        font-size: 0.8rem;
        font-weight: 600;
        cursor: pointer;
        user-select: none;
        white-space: nowrap;
        transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
    }
    .term-instructor-check:hover {
        border-color: var(--audit-teal);
        background: var(--audit-teal-soft);
        color: var(--audit-teal-deep);
    }
    .term-instructor-check input[type="checkbox"] {
        width: 15px;
        height: 15px;
        margin: 0;
        accent-color: var(--audit-teal);
        cursor: pointer;
    }
    .file-item.is-instructor-selected > .file-header {
        background: rgba(15, 118, 110, 0.08) !important;
        border: 1px solid rgba(15, 118, 110, 0.32);
    }
    .file-item.is-instructor-selected .term-instructor-check {
        background: var(--audit-teal);
        border-color: var(--audit-teal);
        color: #ffffff;
    }
    .course-instructor-count {
        display: inline-flex;
        align-items: center;
        padding: 0.22rem 0.65rem;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 700;
        background: var(--audit-teal-soft);
        border: 1px solid rgba(15, 118, 110, 0.35);
        color: var(--audit-teal-deep);
        white-space: nowrap;
    }
    .term-floating-dock {
        position: fixed;
        bottom: 24px;
        left: 24px;
        z-index: 250;
        display: flex;
        flex-direction: column;
        align-items: flex-start;
        gap: 8px;
        max-width: calc(100vw - 48px);
    }
    .term-floating-controls {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        flex-wrap: wrap;
        padding: 6px;
        border-radius: 999px;
        background: rgba(16, 42, 67, 0.94);
        backdrop-filter: blur(10px);
        box-shadow: 0 12px 30px rgba(16, 42, 67, 0.32);
        border: 1px solid rgba(255, 255, 255, 0.14);
    }
    .term-regen-btn {
        display: inline-flex;
        align-items: center;
        gap: 9px;
        padding: 10px 18px;
        border: none;
        border-radius: 999px;
        background: var(--audit-teal);
        color: #ffffff;
        font-family: inherit;
        font-size: 0.9rem;
        font-weight: 700;
        cursor: pointer;
        transition: background 0.15s ease, transform 0.1s ease, opacity 0.15s ease;
    }
    .term-regen-btn:hover:not(:disabled) {
        background: #0d9488;
        transform: translateY(-1px);
    }
    .term-regen-btn:disabled {
        opacity: 0.72;
        cursor: wait;
    }
    .term-regen-count {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        min-width: 22px;
        height: 22px;
        padding: 0 7px;
        border-radius: 999px;
        background: rgba(255, 255, 255, 0.22);
        color: #ffffff;
        font-size: 0.78rem;
        font-weight: 800;
    }
    .term-instructors-link {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        padding: 9px 14px;
        border-radius: 999px;
        background: rgba(255, 255, 255, 0.1);
        color: #e2e8f0;
        font-size: 0.84rem;
        font-weight: 600;
        text-decoration: none;
        transition: background 0.15s ease, color 0.15s ease;
    }
    .term-instructors-link:hover {
        background: rgba(255, 255, 255, 0.2);
        color: #ffffff;
    }
    .term-regen-status {
        display: none;
        align-items: center;
        gap: 8px;
        padding: 8px 14px;
        border-radius: 10px;
        background: rgba(16, 42, 67, 0.95);
        color: #f8fafc;
        font-size: 0.82rem;
        font-weight: 600;
        box-shadow: 0 8px 20px rgba(16, 42, 67, 0.24);
        border: 1px solid rgba(255, 255, 255, 0.14);
    }
    .term-regen-status.is-visible {
        display: inline-flex;
    }
    .term-regen-status.is-error {
        background: #991b1b;
    }
    .term-regen-status.is-success {
        background: #0f766e;
    }
    .term-regen-status a {
        color: #99f6e4;
        text-decoration: underline;
    }
    .term-regen-modal-backdrop {
        position: fixed;
        inset: 0;
        z-index: 400;
        background: rgba(15, 23, 42, 0.6);
        display: none;
        align-items: center;
        justify-content: center;
        padding: 20px;
    }
    .term-regen-modal-backdrop.is-open {
        display: flex;
    }
    .term-regen-modal {
        width: 100%;
        max-width: 620px;
        background: var(--audit-paper);
        color: var(--audit-ink);
        border-radius: 14px;
        padding: 22px 24px;
        box-shadow: 0 24px 60px rgba(15, 23, 42, 0.35);
        border: 1px solid var(--audit-border);
    }
    .term-regen-modal h3 {
        margin: 0 0 8px;
        color: var(--audit-navy);
        font-size: 1.1rem;
    }
    .term-regen-modal p {
        margin: 0 0 12px;
        font-size: 0.9rem;
        line-height: 1.5;
        color: var(--audit-muted);
    }
    .term-regen-cmd-box {
        background: #0f172a;
        color: #e2e8f0;
        padding: 12px 14px;
        border-radius: 8px;
        font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        font-size: 0.82rem;
        overflow-x: auto;
        white-space: pre-wrap;
        word-break: break-all;
        margin: 0 0 14px;
    }
    .term-regen-modal-actions {
        display: flex;
        justify-content: flex-end;
        gap: 10px;
    }
    .term-regen-modal-actions button {
        padding: 8px 16px;
        border-radius: 8px;
        border: 1px solid var(--audit-border);
        background: var(--audit-paper);
        color: var(--audit-ink);
        font-weight: 600;
        cursor: pointer;
    }
    .term-regen-modal-actions button.primary {
        background: var(--audit-teal);
        border-color: var(--audit-teal);
        color: #ffffff;
    }
    """

    js = """
    let activeLanguage = 'all';

    function switchTab(tabId, el) {
        document.querySelectorAll('.tab-content').forEach(e => e.classList.remove('active'));
        document.querySelectorAll('.nav-links button').forEach(e => e.classList.remove('active'));
        document.getElementById(tabId).classList.add('active');
        if (el) {
            el.classList.add('active');
        } else {
            const btn = document.querySelector(`button[onclick*="${tabId}"]`);
            if (btn) btn.classList.add('active');
        }
    }

    function toggleAccordion(header) {
        const content = header.nextElementSibling;
        const icon = header.querySelector('.icon');
        if (content.style.display === 'block') {
            content.style.display = 'none';
            if (icon) icon.textContent = '\\u25BC';
        } else {
            content.style.display = 'block';
            if (icon) icon.textContent = '\\u25B2';
        }
    }

    function toggleFile(header) {
        const content = header.nextElementSibling;
        if (!content || !content.classList.contains('diff-views-container')) return;
        const icon = header.querySelector('.file-icon');
        if (content.style.display === 'block') {
            content.style.display = 'none';
            if (icon) icon.textContent = '\\u25BC';
        } else {
            content.style.display = 'block';
            if (icon) icon.textContent = '\\u25B2';
        }
    }

    function openCourse(courseName) {
        switchTab('logs-course', null);
        document.querySelectorAll('#logs-course .course-section').forEach(acc => {
            const content = acc.querySelector('.accordion-content');
            const icon = acc.querySelector('.icon');
            if (acc.getAttribute('data-course') === courseName && acc.style.display !== 'none') {
                content.style.display = 'block';
                if (icon) icon.textContent = '\\u25B2';
                setTimeout(() => acc.scrollIntoView({ behavior: 'smooth', block: 'start' }), 100);
            } else {
                content.style.display = 'none';
                if (icon) icon.textContent = '\\u25BC';
            }
        });
    }

    const PT_PROGRAM_LABELS = {
        'Applied Business Management': 'Gestão Empresarial Aplicada',
        'Software Development': 'Desenvolvimento de Software',
        'Applied Health': 'Saúde Aplicada',
        'Family and Human Services': 'Serviços Familiares e Humanos',
        'Family History': 'História da Família',
        'Graphic Design': 'Design Gráfico',
        'TEFL': 'TEFL',
        'General Education': 'Educação Geral',
    };

    const UI_STRINGS = {
        en: {
            heroTitle: 'Course Update Report',
            heroCopy: 'See the newest updates in your courses.',
            viewBadge: __VIEW_BADGE_EN__,
            reportDate: __REPORT_DATE_EN__,
            footerText: __FOOTER_TEXT_EN__,
            tabSummary: 'Summary',
            tabDetails: 'Detailed Changes',
            statChanged: 'Courses w/ Changes',
            statModified: 'Total Items Modified',
            programDefault: 'Select Program',
            coursePlaceholder: 'Select Courses',
            sidebarTitle: 'Reports History',
            changesHeading: 'Course Changes',
            emptyInsights: __EMPTY_INSIGHTS_EN__,
            emptyLogs: __EMPTY_LOGS_EN__,
            blockWord: 'Block',
            __INST_STRINGS_EN__
        },
        pt: {
            heroTitle: 'Relatório de Atualizações de Cursos',
            heroCopy: 'Veja as atualizações mais recentes dos seus cursos.',
            viewBadge: __VIEW_BADGE_PT__,
            reportDate: __REPORT_DATE_PT__,
            footerText: __FOOTER_TEXT_PT__,
            tabSummary: 'Resumo',
            tabDetails: 'Alterações Detalhadas',
            statChanged: 'Cursos com Alterações',
            statModified: 'Itens Modificados',
            programDefault: 'Selecionar Programa',
            coursePlaceholder: 'Selecionar Cursos',
            sidebarTitle: 'Histórico de Relatórios',
            changesHeading: 'Alterações nos Cursos',
            emptyInsights: __EMPTY_INSIGHTS_PT__,
            emptyLogs: __EMPTY_LOGS_PT__,
            blockWord: 'Bloco',
            __INST_STRINGS_PT__
        }
    };

    function applyUiLanguage(lang) {
        const isPt = (lang || '').toLowerCase().startsWith('port');
        const t = isPt ? UI_STRINGS.pt : UI_STRINGS.en;
        const setText = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
        setText('ui-hero-title', t.heroTitle);
        setText('ui-hero-copy', t.heroCopy);
        setText('ui-view-badge', t.viewBadge);
        setText('ui-report-date', t.reportDate);
        setText('ui-report-footer', t.footerText);
        setText('ui-tab-summary', t.tabSummary);
        setText('ui-tab-details', t.tabDetails);
        setText('ui-stat-changed-label', t.statChanged);
        setText('ui-stat-modified-label', t.statModified);
        setText('ui-sidebar-title', t.sidebarTitle);
        setText('ui-changes-heading', t.changesHeading);
        setText('term-empty-insights', t.emptyInsights);
        setText('term-empty-logs', t.emptyLogs);
        setText('ui-regen-btn-label', t.regenBtn);
        setText('term-open-instructors-link', t.instructorsLink);
        const progSelect = document.getElementById('programFilter');
        if (progSelect) {
            progSelect.setAttribute('aria-label', t.programDefault);
            Array.from(progSelect.options).forEach(opt => {
                if (opt.value === 'all') {
                    opt.textContent = t.programDefault;
                } else {
                    opt.textContent = isPt ? (PT_PROGRAM_LABELS[opt.value] || opt.value) : opt.value;
                }
            });
        }
        const searchInput = document.getElementById('courseFilterInput');
        if (searchInput) {
            searchInput.placeholder = t.coursePlaceholder;
            searchInput.setAttribute('aria-label', t.coursePlaceholder);
        }
        document.title = t.heroTitle;
        renderTermSidebar();
        if (typeof updateInstructorSelectionCounters === 'function') {
            updateInstructorSelectionCounters();
        }
    }

    function setLanguageFilter(lang, btn) {
        activeLanguage = lang;
        document.querySelectorAll('.term-lang-toggle button').forEach(b => b.classList.remove('active'));
        if (btn) btn.classList.add('active');
        applyUiLanguage(lang);
        applyTermFilters();
    }

    function clearCourseFilter() {
        const input = document.getElementById('courseFilterInput');
        if (input) {
            input.value = '';
            input.focus();
        }
        applyTermFilters();
    }

    function matchesTermFilter(courseCode, language, programsAttr, query, activeProgram) {
        const langOk = (activeLanguage === 'all' || (language || '').toLowerCase() === activeLanguage.toLowerCase());
        const progs = (programsAttr || '').split('|').filter(Boolean);
        const progOk = (!activeProgram || activeProgram === 'all' || progs.includes(activeProgram));
        const courseOk = (!query || (courseCode || '').toLowerCase().includes(query));
        return langOk && progOk && courseOk;
    }

    function applyTermFilters() {
        const input = document.getElementById('courseFilterInput');
        const clearBtn = document.getElementById('courseFilterClear');
        const progSelect = document.getElementById('programFilter');
        const query = input ? input.value.trim().toLowerCase() : '';
        const activeProgram = progSelect ? progSelect.value : 'all';
        if (clearBtn) clearBtn.style.display = query ? 'inline-block' : 'none';

        // Keep Select Courses suggestions scoped to active language + program
        const dataList = document.getElementById('courseFilterList');
        if (dataList) {
            const matchingCodes = [];
            document.querySelectorAll('#logs-course .course-section').forEach(el => {
                if (matchesTermFilter(el.getAttribute('data-course'), el.getAttribute('data-language'), el.getAttribute('data-programs'), '', activeProgram)) {
                    const code = el.getAttribute('data-course');
                    if (code && !matchingCodes.includes(code)) matchingCodes.push(code);
                }
            });
            matchingCodes.sort();
            dataList.innerHTML = matchingCodes.map(c => `<option value="${escapeHtmlText(c)}"></option>`).join('');
        }

        let visibleInsights = 0;
        document.querySelectorAll('.course-insight').forEach(el => {
            const ok = matchesTermFilter(el.getAttribute('data-course'), el.getAttribute('data-language'), el.getAttribute('data-programs'), query, activeProgram);
            el.style.display = ok ? 'block' : 'none';
            if (ok) visibleInsights++;
        });
        const emptyInsights = document.getElementById('term-empty-insights');
        if (emptyInsights) emptyInsights.style.display = visibleInsights ? 'none' : 'block';

        let visibleCourses = 0;
        let changed = 0;
        let totalFiles = 0;
        const catTotals = {};

        document.querySelectorAll('#logs-course .course-section').forEach(el => {
            const ok = matchesTermFilter(el.getAttribute('data-course'), el.getAttribute('data-language'), el.getAttribute('data-programs'), query, activeProgram);
            if (ok) {
                el.style.display = 'block';
                visibleCourses++;
                if (el.getAttribute('data-has-changes') === 'true') {
                    changed++;
                }
                el.querySelectorAll('[data-category]').forEach(cat => {
                    const catKey = cat.getAttribute('data-category');
                    const count = cat.querySelectorAll('.file-item').length;
                    catTotals[catKey] = (catTotals[catKey] || 0) + count;
                    totalFiles += count;
                });
            } else {
                el.style.display = 'none';
            }
        });

        const emptyLogs = document.getElementById('term-empty-logs');
        if (emptyLogs) emptyLogs.style.display = visibleCourses ? 'none' : 'block';

        const elChanged = document.getElementById('metric-changed');
        if (elChanged) elChanged.textContent = changed;
        const elModified = document.getElementById('metric-modified');
        if (elModified) elModified.textContent = totalFiles;

        document.querySelectorAll('.cat-row strong').forEach(el => {
            const catKey = el.id.replace('metric-cat-', '');
            el.textContent = catTotals[catKey] || 0;
        });
    }

    const EMBEDDED_TERM_REPORTS = __EMBEDDED_TERM_REPORTS__;
    const CURRENT_BLOCK_ID = __CURRENT_BLOCK_ID__;
    const CURRENT_REPORT_FILENAME = __CURRENT_REPORT_FILENAME__;
    const SIDEBAR_INDEX_VAR = __SIDEBAR_INDEX_VAR__;

    function escapeHtmlText(str) {
        return String(str || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function renderTermSidebar() {
        const container = document.getElementById('term-sidebar-nav');
        if (!container) return;
        const externalList = Array.isArray(window[SIDEBAR_INDEX_VAR]) ? window[SIDEBAR_INDEX_VAR] : null;
        const entries = (externalList && externalList.length) ? externalList : EMBEDDED_TERM_REPORTS;
        if (!Array.isArray(entries) || !entries.length) return;

        const currentPageFile = decodeURIComponent((window.location.pathname || '').split('/').pop() || '') || CURRENT_REPORT_FILENAME;
        const byYear = {};
        let activeYear = null;
        let maxAvailableYear = null;

        entries.forEach(e => {
            if (!e.year || e.is_sample) return;
            const yrNum = parseInt(e.year, 10);
            if (!byYear[yrNum]) byYear[yrNum] = [];
            byYear[yrNum].push(e);
            const isAct = (currentPageFile && e.filename === currentPageFile) || (CURRENT_BLOCK_ID && e.id === CURRENT_BLOCK_ID);
            if (isAct) activeYear = yrNum;
            if (e.available) {
                maxAvailableYear = (maxAvailableYear === null) ? yrNum : Math.max(maxAvailableYear, yrNum);
            }
        });

        const allYears = Object.keys(byYear).map(Number).sort((a, b) => a - b);
        if (!allYears.length) return;
        const earliestYear = allYears[0];
        const maxVisibleYear = Math.max(
            earliestYear,
            activeYear !== null ? activeYear : earliestYear,
            maxAvailableYear !== null ? maxAvailableYear : earliestYear
        );
        if (activeYear === null) activeYear = maxVisibleYear;

        function itemHtml(e) {
            const isPtUi = (activeLanguage || '').toLowerCase().startsWith('port');
            const rawLabel = (e.label || e.id || 'Block Report');
            const localizedLabel = isPtUi ? rawLabel.replace(/\\bBlock\\b/g, 'Bloco') : rawLabel;
            const label = escapeHtmlText(localizedLabel);
            const fname = e.filename || '';
            const isAct = (currentPageFile && fname === currentPageFile) || (CURRENT_BLOCK_ID && e.id === CURRENT_BLOCK_ID);
            if (isAct) {
                return `<span class="term-sidebar-item is-active" aria-current="page"><span class="term-sidebar-dot"></span><span class="term-sidebar-label">${label}</span></span>`;
            }
            if (e.available && fname) {
                return `<a class="term-sidebar-item is-available" href="${escapeHtmlText(fname)}"><span class="term-sidebar-dot"></span><span class="term-sidebar-label">${label}</span></a>`;
            }
            return `<span class="term-sidebar-item is-upcoming" aria-disabled="true"><span class="term-sidebar-label">${label}</span></span>`;
        }

        let htmlOut = '';
        allYears.filter(yr => yr <= maxVisibleYear).forEach(yr => {
            const items = byYear[yr].slice().sort((a, b) => (a.term || 0) - (b.term || 0));
            const openAttr = yr === activeYear ? ' open' : '';
            htmlOut += `<details class="term-year-group"${openAttr}><summary class="term-year-summary">${escapeHtmlText(yr)}</summary><div class="term-sidebar-list">${items.map(itemHtml).join('')}</div></details>`;
        });
        container.innerHTML = htmlOut;
    }

    function syncSidebarResponsiveState() {
        const panel = document.getElementById('term-sidebar-panel');
        if (!panel || !window.matchMedia) return;
        const mq = window.matchMedia('(max-width: 960px)');
        panel.open = !mq.matches;
        const onChange = (e) => { panel.open = !e.matches; };
        if (typeof mq.addEventListener === 'function') {
            mq.addEventListener('change', onChange);
        } else if (typeof mq.addListener === 'function') {
            mq.addListener(onChange);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        syncSidebarResponsiveState();
        renderTermSidebar();
        applyTermFilters();
        if (typeof initInstitutionalCuration === 'function') {
            initInstitutionalCuration();
        }
    });
    """
    institutional_curation_js = ""
    if is_institutional_view:
        institutional_curation_js = """
    const TERM_REPORT_KEY = __TERM_REPORT_KEY__;
    const TERM_INSTRUCTORS_FILENAME = __TERM_INSTRUCTORS_FILENAME__;
    const TERM_CURATION_API_URL = __TERM_CURATION_API_URL__;
    const TERM_CURATION_API_TOKEN = __TERM_CURATION_API_TOKEN__;
    const INITIAL_SELECTED_IDS = __INITIAL_SELECTED_IDS__;
    const STORAGE_KEY = 'acc_term_instructor_sel_v1:' + TERM_REPORT_KEY;
    const selectedInstructorIds = new Set(Array.isArray(INITIAL_SELECTED_IDS) ? INITIAL_SELECTED_IDS : []);
    let statusHideTimer = null;

    function setRegenStatus(message, variant, keepOpen) {
        const el = document.getElementById('term-regen-status');
        if (!el) return;
        el.innerHTML = message;
        el.className = 'term-regen-status is-visible' + (variant ? (' is-' + variant) : '');
        if (statusHideTimer) {
            clearTimeout(statusHideTimer);
            statusHideTimer = null;
        }
        if (!keepOpen) {
            statusHideTimer = setTimeout(() => {
                el.classList.remove('is-visible');
            }, 4200);
        }
    }

    function saveLocalSelections() {
        try {
            window.localStorage.setItem(STORAGE_KEY, JSON.stringify(Array.from(selectedInstructorIds)));
        } catch (_) {}
    }

    function loadLocalSelections() {
        try {
            const raw = window.localStorage.getItem(STORAGE_KEY);
            if (!raw) return null;
            const parsed = JSON.parse(raw);
            return Array.isArray(parsed) ? parsed.map(String) : null;
        } catch (_) {
            return null;
        }
    }

    function updateInstructorSelectionCounters() {
        const isPt = (activeLanguage || '').toLowerCase().startsWith('port');
        const suffix = isPt ? UI_STRINGS.pt.forInstructors : UI_STRINGS.en.forInstructors;
        const countEl = document.getElementById('term-selected-count');
        if (countEl) countEl.textContent = String(selectedInstructorIds.size);

        document.querySelectorAll('#logs-course .course-section').forEach(section => {
            const checked = section.querySelectorAll('.term-instructor-checkbox:checked').length;
            const badge = section.querySelector('.course-instructor-count');
            if (!badge) return;
            if (checked > 0) {
                badge.textContent = `${checked} ${suffix}`;
                badge.style.display = 'inline-flex';
            } else {
                badge.style.display = 'none';
            }
        });
    }

    function syncCheckboxesFromSet() {
        document.querySelectorAll('.term-instructor-checkbox').forEach(cb => {
            const id = cb.getAttribute('data-item-id') || '';
            const isSel = selectedInstructorIds.has(id);
            cb.checked = isSel;
            const itemEl = cb.closest('.file-item');
            if (itemEl) itemEl.classList.toggle('is-instructor-selected', isSel);
        });
        updateInstructorSelectionCounters();
    }

    async function toggleInstructorItem(checkbox) {
        const itemId = checkbox.getAttribute('data-item-id') || '';
        if (!itemId) return;
        const isSel = Boolean(checkbox.checked);
        if (isSel) {
            selectedInstructorIds.add(itemId);
        } else {
            selectedInstructorIds.delete(itemId);
        }
        const itemEl = checkbox.closest('.file-item');
        if (itemEl) itemEl.classList.toggle('is-instructor-selected', isSel);
        saveLocalSelections();
        updateInstructorSelectionCounters();

        if (!TERM_CURATION_API_URL) return;
        try {
            const resp = await fetch(TERM_CURATION_API_URL, {
                method: 'POST',
                headers: { 'Content-Type': 'text/plain;charset=utf-8' },
                body: JSON.stringify({
                    action: 'toggle',
                    report_key: TERM_REPORT_KEY,
                    item_id: itemId,
                    selected: isSel,
                    course: checkbox.getAttribute('data-course') || '',
                    title: checkbox.getAttribute('data-title') || '',
                    token: TERM_CURATION_API_TOKEN || ''
                })
            });
            const data = await resp.json();
            if (!data || !data.ok) {
                throw new Error((data && data.error) || 'Failed to save selection');
            }
            setRegenStatus('Saved selection.', 'success', false);
        } catch (err) {
            setRegenStatus('Saved locally (sync warning: ' + escapeHtmlText(err.message || err) + ').', 'error', false);
        }
    }

    function openOfflineRegenModal(filename, cliCommand) {
        const backdrop = document.getElementById('term-regen-modal-backdrop');
        const cmdEl = document.getElementById('term-regen-cmd-text');
        const descEl = document.getElementById('term-regen-modal-desc');
        if (descEl) {
            descEl.textContent = `Downloaded "${filename}" with ${selectedInstructorIds.size} selected item(s). Run the command below to regenerate the Instructors View summaries locally, or configure TERM_CURATION_API_URL for one-click GitHub Actions updates.`;
        }
        if (cmdEl) cmdEl.textContent = cliCommand;
        if (backdrop) backdrop.classList.add('is-open');
    }

    function closeOfflineRegenModal() {
        const backdrop = document.getElementById('term-regen-modal-backdrop');
        if (backdrop) backdrop.classList.remove('is-open');
    }

    function copyOfflineRegenCommand() {
        const cmdEl = document.getElementById('term-regen-cmd-text');
        const text = cmdEl ? cmdEl.textContent : '';
        if (!text) return;
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(() => {
                setRegenStatus('Command copied to clipboard.', 'success', false);
            }).catch(() => {});
        }
    }

    async function pollWorkflowUntilComplete(startedAtIso) {
        const maxAttempts = 30;
        for (let attempt = 0; attempt < maxAttempts; attempt++) {
            await new Promise(r => setTimeout(r, 6000));
            try {
                const qs = new URLSearchParams({
                    action: 'status',
                    report_key: TERM_REPORT_KEY,
                    since: startedAtIso || ''
                });
                if (TERM_CURATION_API_TOKEN) qs.set('token', TERM_CURATION_API_TOKEN);
                const resp = await fetch(`${TERM_CURATION_API_URL}?${qs.toString()}`);
                const data = await resp.json();
                if (!data || !data.ok) continue;
                const st = String(data.status || '').toLowerCase();
                const conc = String(data.conclusion || '').toLowerCase();
                if (st === 'queued' || st === 'waiting' || st === 'pending') {
                    setRegenStatus('Queued on GitHub Actions&#8230;', '', true);
                } else if (st === 'in_progress') {
                    setRegenStatus('Regenerating Instructors View summaries &amp; publishing&#8230;', '', true);
                } else if (st === 'completed') {
                    if (conc === 'success') {
                        const freshHref = TERM_INSTRUCTORS_FILENAME
                            ? `${escapeHtmlText(TERM_INSTRUCTORS_FILENAME)}?v=${Date.now()}`
                            : '';
                        const linkEl = document.getElementById('term-open-instructors-link');
                        if (linkEl && freshHref) linkEl.setAttribute('href', freshHref);
                        const linkHtml = freshHref
                            ? ` <a href="${freshHref}" target="_blank" rel="noopener noreferrer">Open Instructors View &#8599;</a>`
                            : '';
                        setRegenStatus('Instructors View updated!' + linkHtml, 'success', true);
                        return;
                    }
                    const runLink = data.html_url
                        ? ` <a href="${escapeHtmlText(data.html_url)}" target="_blank" rel="noopener noreferrer">View run</a>`
                        : '';
                    setRegenStatus(`Regeneration ended with status: ${escapeHtmlText(conc || 'failed')}.${runLink}`, 'error', true);
                    return;
                }
            } catch (_) {
                // Transient poll failure; keep polling
            }
        }
        setRegenStatus('Workflow is still running on GitHub Actions. Refresh the Instructors View shortly.', '', true);
    }

    async function regenerateInstructorSummaries() {
        const ids = Array.from(selectedInstructorIds);
        const btn = document.getElementById('term-regenerate-btn');

        if (!TERM_CURATION_API_URL) {
            const filename = `term_selections_${TERM_REPORT_KEY}.json`;
            const payload = JSON.stringify({
                report_key: TERM_REPORT_KEY,
                selected_ids: ids,
                exported_at: new Date().toISOString()
            }, null, 2);
            try {
                const blob = new Blob([payload], { type: 'application/json' });
                const url = URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = filename;
                document.body.appendChild(a);
                a.click();
                a.remove();
                URL.revokeObjectURL(url);
            } catch (_) {}
            const cliCmd = `py -3 run.py --regenerate-term-instructors ${TERM_REPORT_KEY} --selections-file "${filename}" --no-push`;
            openOfflineRegenModal(filename, cliCmd);
            return;
        }

        if (btn) btn.disabled = true;
        setRegenStatus(`Saving ${ids.length} selection(s) &amp; triggering GitHub workflow&#8230;`, '', true);
        const startedAtIso = new Date().toISOString();
        try {
            const resp = await fetch(TERM_CURATION_API_URL, {
                method: 'POST',
                headers: { 'Content-Type': 'text/plain;charset=utf-8' },
                body: JSON.stringify({
                    action: 'regenerate',
                    report_key: TERM_REPORT_KEY,
                    selected_ids: ids,
                    token: TERM_CURATION_API_TOKEN || ''
                })
            });
            const data = await resp.json();
            if (!data || !data.ok) {
                throw new Error((data && data.error) || 'Could not trigger regeneration workflow');
            }
            setRegenStatus('Workflow triggered! Regenerating summaries on GitHub&#8230;', '', true);
            await pollWorkflowUntilComplete(startedAtIso);
        } catch (err) {
            setRegenStatus('Regeneration error: ' + escapeHtmlText(err.message || err), 'error', true);
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    async function initInstitutionalCuration() {
        if (!TERM_CURATION_API_URL) {
            const localIds = loadLocalSelections();
            if (localIds) {
                selectedInstructorIds.clear();
                localIds.forEach(id => selectedInstructorIds.add(id));
            }
            syncCheckboxesFromSet();
            return;
        }
        syncCheckboxesFromSet();
        try {
            const qs = new URLSearchParams({ action: 'get', report_key: TERM_REPORT_KEY });
            if (TERM_CURATION_API_TOKEN) qs.set('token', TERM_CURATION_API_TOKEN);
            const resp = await fetch(`${TERM_CURATION_API_URL}?${qs.toString()}`);
            const data = await resp.json();
            if (data && data.ok && Array.isArray(data.selected_ids)) {
                selectedInstructorIds.clear();
                data.selected_ids.forEach(id => selectedInstructorIds.add(String(id)));
                saveLocalSelections();
                syncCheckboxesFromSet();
            }
        } catch (_) {
            // Keep server-seeded / local selections if offline
        }
    }
        """
        institutional_curation_js = (
            institutional_curation_js
            .replace("__TERM_REPORT_KEY__", json.dumps(report_key))
            .replace("__TERM_INSTRUCTORS_FILENAME__", json.dumps(instructors_filename))
            .replace("__TERM_CURATION_API_URL__", json.dumps(str(curation_api_url or "").strip()))
            .replace("__TERM_CURATION_API_TOKEN__", json.dumps(str(curation_api_token or "").strip()))
            .replace("__INITIAL_SELECTED_IDS__", json.dumps(sorted(selected_id_set)))
        )

    view_badge_en = "Instructors View" if is_instructors_view else "Institutional View"
    view_badge_pt = "Visão dos Instrutores" if is_instructors_view else "Visão Institucional"
    view_badge_cls = "term-view-pill term-view-pill-instructors" if is_instructors_view else "term-view-pill"

    empty_insights_en = (
        "No course updates have been selected for the Instructors View yet."
        if (is_instructors_view and not insights_courses)
        else "No courses with content changes match the current filter."
    )
    empty_insights_pt = (
        "Nenhuma atualização de curso foi selecionada para a Visão dos Instrutores ainda."
        if (is_instructors_view and not insights_courses)
        else "Nenhum curso com alterações corresponde ao filtro atual."
    )
    empty_logs_en = (
        "No course updates have been selected for the Instructors View yet."
        if (is_instructors_view and not courses_sorted)
        else "No courses match the current filter."
    )
    empty_logs_pt = (
        "Nenhuma atualização de curso foi selecionada para a Visão dos Instrutores ainda."
        if (is_instructors_view and not courses_sorted)
        else "Nenhum curso corresponde ao filtro atual."
    )

    inst_strings_en = (
        "regenBtn: 'Regenerate Summaries', instructorsLink: 'Instructors View \\\\u2197', forInstructors: 'for instructors',"
        if is_institutional_view
        else ""
    )
    inst_strings_pt = (
        "regenBtn: 'Regenerar Resumos', instructorsLink: 'Visão dos Instrutores \\\\u2197', forInstructors: 'p/ instrutores',"
        if is_institutional_view
        else ""
    )

    footer_text_en = f"Generated from the {report_date_display} Course Update Report."
    footer_text_pt = f"Gerado a partir do Relatório de Atualizações de Cursos de {report_date_display_pt}."
    js = (
        js.replace("__EMBEDDED_TERM_REPORTS__", json.dumps(sidebar_entries))
          .replace("__CURRENT_BLOCK_ID__", json.dumps(block_id))
          .replace("__CURRENT_REPORT_FILENAME__", json.dumps(current_filename))
          .replace("__SIDEBAR_INDEX_VAR__", json.dumps(sidebar_index_var))
          .replace("__VIEW_BADGE_EN__", json.dumps(view_badge_en))
          .replace("__VIEW_BADGE_PT__", json.dumps(view_badge_pt))
          .replace("__EMPTY_INSIGHTS_EN__", json.dumps(empty_insights_en))
          .replace("__EMPTY_INSIGHTS_PT__", json.dumps(empty_insights_pt))
          .replace("__EMPTY_LOGS_EN__", json.dumps(empty_logs_en))
          .replace("__EMPTY_LOGS_PT__", json.dumps(empty_logs_pt))
          .replace("__INST_STRINGS_EN__", inst_strings_en)
          .replace("__INST_STRINGS_PT__", inst_strings_pt)
          .replace("__REPORT_DATE_EN__", json.dumps(report_date_display))
          .replace("__REPORT_DATE_PT__", json.dumps(report_date_display_pt))
          .replace("__FOOTER_TEXT_EN__", json.dumps(footer_text_en))
          .replace("__FOOTER_TEXT_PT__", json.dumps(footer_text_pt))
        + "\n"
        + institutional_curation_js
    )

    floating_dock_html = ""
    if is_institutional_view:
        inst_link_html = ""
        if instructors_filename:
            safe_inst_href = html.escape(instructors_filename, quote=True)
            inst_link_html = (
                f'<a id="term-open-instructors-link" class="term-instructors-link" '
                f'href="{safe_inst_href}" target="_blank" rel="noopener noreferrer">'
                'Instructors View &#8599;</a>'
            )
        floating_dock_html = f"""
    <div class="term-floating-dock" aria-label="Instructor summary actions">
        <div id="term-regen-status" class="term-regen-status" role="status" aria-live="polite"></div>
        <div class="term-floating-controls">
            <button id="term-regenerate-btn" type="button" class="term-regen-btn" onclick="regenerateInstructorSummaries()">
                <span id="ui-regen-btn-label">Regenerate Summaries</span>
                <span id="term-selected-count" class="term-regen-count">{len(selected_id_set)}</span>
            </button>
            {inst_link_html}
        </div>
    </div>
    <div id="term-regen-modal-backdrop" class="term-regen-modal-backdrop" onclick="if (event.target === this) closeOfflineRegenModal()">
        <div class="term-regen-modal" role="dialog" aria-modal="true" aria-labelledby="term-regen-modal-title">
            <h3 id="term-regen-modal-title">Regenerate Instructors View Summaries</h3>
            <p id="term-regen-modal-desc"></p>
            <pre id="term-regen-cmd-text" class="term-regen-cmd-box"></pre>
            <div class="term-regen-modal-actions">
                <button type="button" onclick="closeOfflineRegenModal()">Close</button>
                <button type="button" class="primary" onclick="copyOfflineRegenCommand()">Copy Command</button>
            </div>
        </div>
    </div>"""

    hero_title = "Course Update Report"
    page_title = f"Course Update Report — {view_badge_en}"

    report_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{html.escape(page_title)}</title>
    <style>{css}</style>
</head>
<body>
    <header class="audit-hero">
        <div class="audit-hero-inner">
            <img class="viking-watermark" alt="" aria-hidden="true" src="{viking_watermark_uri}">
            <time id="ui-report-date" class="audit-report-date" datetime="{html.escape(report_date_iso, quote=True)}">{html.escape(report_date_display)}</time>
            <span id="ui-view-badge" class="{view_badge_cls}">{html.escape(view_badge_en)}</span>
            <h1 id="ui-hero-title">{hero_title}</h1>
            <p id="ui-hero-copy" class="audit-hero-copy">
                See the newest updates in your courses.
            </p>
        </div>
    </header>
    <nav class="nav">
        <div class="nav-inner">
            <div class="nav-left">
                <div class="nav-links">
                    <button id="ui-tab-summary" class="active" onclick="switchTab('dashboard', this)">Summary</button>
                    <button id="ui-tab-details" onclick="switchTab('logs-course', this)">Detailed Changes</button>
                </div>
            </div>
            <div class="nav-stats" aria-label="Term report summary metrics">
                <div class="nav-stat"><strong id="metric-changed">{courses_with_changes}</strong><span id="ui-stat-changed-label">Courses w/ Changes</span></div>
                <div class="nav-stat"><strong id="metric-modified">{sum(total_changes_by_category.values())}</strong><span id="ui-stat-modified-label">Total Items Modified</span></div>
            </div>
            <div class="nav-actions">
                <div class="term-filter-bar">
                    <div class="term-lang-toggle" role="group" aria-label="Filter by language">
                        <button type="button" class="active" data-lang="all" onclick="setLanguageFilter('all', this)">All</button>
                        <button type="button" data-lang="English" onclick="setLanguageFilter('English', this)">English</button>
                        <button type="button" data-lang="Portuguese" onclick="setLanguageFilter('Portuguese', this)">Portuguese</button>
                    </div>
                    <select id="programFilter" aria-label="Select Program" onchange="applyTermFilters()">
                        <option value="all">Select Program</option>
                        {program_options_html}
                    </select>
                    <div class="term-course-search-wrap">
                        <input id="courseFilterInput" type="search" list="courseFilterList" placeholder="Select Courses" aria-label="Select Courses" oninput="applyTermFilters()" onchange="applyTermFilters()">
                        <button id="courseFilterClear" type="button" aria-label="Clear course filter" title="Clear course filter" onclick="clearCourseFilter()">&times;</button>
                        <datalist id="courseFilterList">{course_datalist_options}</datalist>
                    </div>
                </div>
            </div>
        </div>
    </nav>
    <div class="term-shell">
        <aside class="term-sidebar" aria-label="Select Block Report">
            <details id="term-sidebar-panel" class="term-sidebar-panel" open>
                <summary class="term-sidebar-header">
                    <span id="ui-sidebar-title" class="term-sidebar-title">Reports History</span>
                    <span class="term-sidebar-caret" aria-hidden="true">&#9660;</span>
                </summary>
                <nav id="term-sidebar-nav" aria-label="Course blocks">
                    {sidebar_initial_html}
                </nav>
            </details>
        </aside>
        <main class="term-main">
            <div id="dashboard" class="tab-content active">
                {dashboard_html}
            </div>
            <div id="logs-course" class="tab-content">
                {logs_course_html}
            </div>
        </main>
    </div>{floating_dock_html}
    <script src="{sidebar_index_script}"></script>
    <script>{js}</script>
    <footer id="ui-report-footer" class="audit-footer">{html.escape(footer_text_en)}</footer>
</body>
</html>"""
    return repair_report_mojibake(report_html)


def generate_standalone_parity_html_report(
    report_date: str,
    parity,
    designer: str = "",
    en_url: str = "",
    pt_url: str = "",
    programs=None,
    parity_fixed_summary=None,
    parity_api_url: str = "",
    parity_api_token: str = "",
):
    """Generate a standalone HTML report showing only the Language Parity Audit.

    ``parity`` may be either a single compact parity dict or a list of dicts
    (each either a compact parity dict directly, or ``{"parity": ..., "designer": ...,
    "en_url": ..., "pt_url": ..., "programs": ...}``).
    """
    report_date_iso = str(report_date)[:10]
    report_date_display = format_full_display_date(report_date_iso) or report_date_iso
    visual_css = load_report_asset_text("report_visual.css")
    viking_watermark_uri = load_report_asset_data_uri("viking-watermark.png", "image/png")

    if isinstance(parity, list):
        raw_entries = parity
    else:
        raw_entries = [{
            "parity": parity,
            "designer": designer,
            "en_url": en_url,
            "pt_url": pt_url,
            "programs": list(programs or []),
        }]

    entries = []
    for raw in raw_entries:
        if not raw:
            continue
        if "parity" in raw and isinstance(raw["parity"], dict):
            p_dict = raw["parity"]
            entry_designer = raw.get("designer") or designer or "Unknown"
            entry_en_url = raw.get("en_url") or ""
            entry_pt_url = raw.get("pt_url") or ""
            entry_programs = raw.get("programs") or p_dict.get("programs") or programs or []
        else:
            p_dict = raw
            entry_designer = raw.get("designer") or designer or "Unknown"
            entry_en_url = raw.get("en_url") or en_url or ""
            entry_pt_url = raw.get("pt_url") or pt_url or ""
            entry_programs = raw.get("programs") or programs or []
        entries.append({
            "parity": p_dict,
            "designer": entry_designer,
            "en_url": entry_en_url,
            "pt_url": entry_pt_url,
            "programs": list(entry_programs),
        })

    ordered_programs = _ordered_program_options(
        e.get("programs") for e in entries
    )
    program_options_html = "".join(
        f'<option value="{html.escape(p, quote=True)}">{html.escape(p)}</option>'
        for p in ordered_programs
    )

    is_multi = len(entries) > 1
    codes_plain = [str((e["parity"] or {}).get("en_code") or "EN") for e in entries]
    if len(codes_plain) == 1:
        title_suffix = html.escape(codes_plain[0])
        hero_title = f"Language Parity Audit &mdash; {title_suffix}"
        safe_en_url = safe_http_url(entries[0]["en_url"])
        safe_pt_url = safe_http_url(entries[0]["pt_url"])
        en_code_0 = html.escape(codes_plain[0])
        pt_code_0 = html.escape(str((entries[0]["parity"] or {}).get("pt_code") or f"{codes_plain[0]}-PT"))
        en_hero_link = (
            f'<a href="{safe_en_url}" target="_blank" rel="noopener noreferrer" '
            f'style="color: #fff; text-decoration: underline;">{en_code_0} (EN)</a>'
            if safe_en_url
            else f"{en_code_0} (EN)"
        )
        pt_hero_link = (
            f'<a href="{safe_pt_url}" target="_blank" rel="noopener noreferrer" '
            f'style="color: #fff; text-decoration: underline;">{pt_code_0} (PT)</a>'
            if safe_pt_url
            else f"{pt_code_0} (PT)"
        )
        hero_copy = f"EN vs. PT language parity audit for {en_hero_link} and {pt_hero_link}."
        footer_scope = title_suffix
    else:
        joined_codes = ", ".join(codes_plain)
        title_suffix = html.escape(joined_codes) if joined_codes else "Courses"
        hero_title = "Language Parity Audit"
        hero_copy = (
            f"EN vs. PT language parity audit covering {html.escape(joined_codes)}."
            if joined_codes
            else "EN vs. PT language parity audit."
        )
        footer_scope = title_suffix

    standalone_fixed_payload = parity_fixed_summary if isinstance(parity_fixed_summary, dict) else {
        "has_baseline": False,
        "previous_report_date": None,
        "report_date": report_date_iso,
        "fixed_count": 0,
        "fixed_items": [],
    }
    standalone_fixed_by_course = {}
    for fi in (standalone_fixed_payload.get("fixed_items") or []):
        f_code = str((fi or {}).get("course") or "").strip().upper()
        if f_code:
            standalone_fixed_by_course[f_code] = standalone_fixed_by_course.get(f_code, 0) + 1

    parity_courses_with_unmatched = 0
    parity_total_gaps = 0
    cards_html = []
    standalone_client_data = {}
    for entry in entries:
        p = entry["parity"] or {}
        stats = p.get("stats") or {}
        sections_data = _partition_parity_sections(p)
        actionable = sections_data["total_gaps"] if sections_data["has_rows"] else int(stats.get("actionable_findings") or 0)
        if actionable > 0:
            parity_courses_with_unmatched += 1
            parity_total_gaps += actionable
        high_cnt = int(stats.get("high_findings") or 0)
        matching_mode = str(p.get("matching_mode") or "mixed")
        raw_en_code = str(p.get("en_code") or "EN").strip().upper()
        en_code = html.escape(raw_en_code)
        en_code_js = html.escape(json.dumps(raw_en_code), quote=True)

        client_entry = dict(sections_data["client_data"])
        client_entry["designers"] = [entry["designer"]]
        client_entry["programs"] = list(entry.get("programs") or [])
        standalone_client_data[raw_en_code] = client_entry

        if actionable > 0 and high_cnt > 0:
            sev_state = "high"
            badge_cls = "parity-high"
            badge_label = f"{actionable} gap{'s' if actionable != 1 else ''}"
        elif actionable > 0:
            sev_state = "medium"
            badge_cls = "parity-medium"
            badge_label = f"{actionable} gap{'s' if actionable != 1 else ''}"
        else:
            sev_state = "aligned"
            badge_cls = "parity-aligned"
            badge_label = "Aligned"

        c_fixed_cnt = standalone_fixed_by_course.get(raw_en_code, 0)
        c_fixed_display = "flex" if c_fixed_cnt > 0 else "none"
        c_fixed_word = "fixed issue" if c_fixed_cnt == 1 else "fixed issues"
        c_fixed_banner = (
            f'<div class="parity-fixed-banner parity-course-fixed-banner" '
            f'data-course-fixed-banner="{en_code}" style="display: {c_fixed_display};">'
            f'<span>Congratulations! This week this course had '
            f'<a href="#" class="parity-fixed-link" onclick="openParityFixedModal(event, {en_code_js})">{c_fixed_cnt}</a> '
            f'<span class="parity-fixed-word">{c_fixed_word}</span>.</span>'
            f'</div>'
        )

        parity_detail_html = generate_en_pt_parity_html(p, compact=False)
        content_style = "" if is_multi else ' style="display: block;"'
        icon_entity = "&#9660;" if is_multi else "&#9650;"
        programs_attr = _format_programs_attr(entry.get("programs"))

        cards_html.append(
            f"""
        <div class="accordion parity-course-card" data-course-code="{en_code}" data-designer="{html.escape(entry['designer'], quote=True)}" data-programs="{programs_attr}" data-parity-gaps="{actionable}" data-parity-high="{high_cnt}" data-parity-mode="{html.escape(matching_mode, quote=True)}" data-parity-severity="{sev_state}">
            <div class="accordion-header course-accordion-header" onclick="toggleAccordion(this)">
                <div class="course-context">
                    <div class="course-title-row">
                        <span class="course-name">{en_code}</span>
                    </div>
                </div>
                <div class="course-header-meta">
                    <button type="button" class="parity-excel-btn" onclick="exportParityCourseExcel(event, {en_code_js})" title="Export {en_code} Actions to Excel (.xlsx)">Export Actions to Excel</button>
                    <span class="parity-badge {badge_cls}">{badge_label}</span>
                    <span class="icon">{icon_entity}</span>
                </div>
            </div>
            <div class="accordion-content"{content_style}>
                {c_fixed_banner}
                {parity_detail_html}
            </div>
        </div>
            """
        )

    base_css = """
    :root {
        --bg: #121212; --surface: #1e1e1e; --surface-hover: #2a2a2a;
        --text: #e0e0e0; --text-muted: #9e9e9e; --accent: #bb86fc;
        --border: #333;
    }
    body {
        font-family: 'Inter', -apple-system, sans-serif;
        background-color: var(--bg); color: var(--text);
        margin: 0; padding: 0;
    }
    .nav {
        background: rgba(30, 30, 30, 0.8); backdrop-filter: blur(10px);
        position: sticky; top: 0; z-index: 100; padding: 1rem 2rem;
        border-bottom: 1px solid var(--border);
        display: flex; gap: 2rem; align-items: center; justify-content: space-between;
    }
    .nav-left { display: flex; gap: 1.5rem; align-items: center; }
    .nav-links button, .nav-actions button {
        background: none; border: none; color: var(--text-muted);
        font-size: 0.95rem; cursor: pointer; padding: 0.5rem 0.9rem;
        border-radius: 4px; transition: 0.2s;
    }
    .nav-links button.active { color: var(--accent); background: rgba(187, 134, 252, 0.1); }
    .container { padding: 2rem; max-width: 1200px; margin: 0 auto; }
    .accordion { margin-bottom: 1rem; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; background: var(--surface); }
    .accordion-header {
        padding: 1rem; cursor: pointer; display: flex; justify-content: space-between;
        align-items: center; gap: 1rem;
        background: rgba(255,255,255,0.02); transition: 0.2s; font-weight: 600;
    }
    .course-accordion-header { background: rgba(187, 134, 252, 0.05); font-size: 1.1rem; }
    .course-header-meta { display: flex; align-items: center; gap: 0.75rem; flex-shrink: 0; }
    .parity-badge { background: rgba(100, 181, 246, 0.15); color: #64b5f6; border: 1px solid #64b5f6; padding: 0.3rem 0.8rem; border-radius: 20px; font-weight: bold; font-size: 0.8rem; white-space: nowrap; }
    .accordion-content { display: none; padding: 1rem; border-top: 1px solid var(--border); }
"""

    css = base_css + "\n" + visual_css + """
    .nav-inner {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 16px;
    }
    #programFilter {
        min-height: 38px;
        max-width: 240px;
        padding: 0 28px 0 12px;
        border: 1px solid var(--audit-border);
        border-radius: 10px;
        background-color: var(--audit-paper);
        color: var(--audit-ink);
        font-size: 0.88rem;
        font-weight: 600;
        cursor: pointer;
        outline: none;
    }
    #programFilter:hover,
    #programFilter:focus {
        border-color: var(--audit-teal);
    }
    @media (max-width: 620px) {
        #programFilter {
            width: 100%;
            max-width: none;
        }
    }
"""

    js = """
function toggleAccordion(header) {
    const content = header.nextElementSibling;
    const icon = header.querySelector('.icon');
    if (content.style.display === 'block') {
        content.style.display = 'none';
        if (icon) icon.innerHTML = '&#9660;';
    } else {
        content.style.display = 'block';
        if (icon) icon.innerHTML = '&#9650;';
    }
}

function filterParityProgram() {
    const pFilter = document.getElementById('programFilter');
    const activeProgram = pFilter ? pFilter.value : 'all';
    let visible = 0;
    let unmatchedCourses = 0;
    let totalGaps = 0;
    document.querySelectorAll('.parity-course-card').forEach(el => {
        const progsAttr = (el.getAttribute('data-programs') || '');
        const cardPrograms = progsAttr.split('|').filter(Boolean);
        const matches = (!activeProgram || activeProgram === 'all' || cardPrograms.includes(activeProgram));
        el.style.display = matches ? 'block' : 'none';
        if (matches) {
            visible++;
            const gaps = parseInt(el.getAttribute('data-parity-gaps'), 10) || 0;
            if (gaps > 0) {
                unmatchedCourses++;
                totalGaps += gaps;
            }
        }
    });
    const elUnmatched = document.getElementById('metric-parity-unmatched-courses');
    if (elUnmatched) elUnmatched.textContent = unmatchedCourses;
    const elTotalGaps = document.getElementById('metric-parity-total-gaps');
    if (elTotalGaps) elTotalGaps.textContent = totalGaps;
    const emptyEl = document.getElementById('parity-empty-state');
    if (emptyEl) emptyEl.style.display = visible ? 'none' : 'block';
    if (typeof window.refreshParityFixedBanner === 'function') {
        window.refreshParityFixedBanner();
    }
}
"""

    standalone_parity_js = build_parity_client_js(
        standalone_client_data,
        standalone_fixed_payload,
        report_date_iso,
        api_url=parity_api_url,
        api_token=parity_api_token,
    )

    empty_display = "none" if cards_html else "block"
    report_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Language Parity Audit - {title_suffix} ({report_date_iso})</title>
    <style>{css}</style>
</head>
<body>
    <header class="audit-hero">
        <div class="audit-hero-inner">
            <img class="viking-watermark" alt="" aria-hidden="true" src="{viking_watermark_uri}">
            <time id="ui-report-date" class="audit-report-date" datetime="{html.escape(report_date_iso, quote=True)}">{html.escape(report_date_display)}</time>
            <h1>{hero_title}</h1>
            <p class="audit-hero-copy">
                {hero_copy}
            </p>
        </div>
    </header>
    <nav class="nav">
        <div class="nav-inner parity-nav-inner">
            <div id="nav-stats-parity" class="nav-stats" aria-label="Language parity summary metrics">
                <div class="nav-stat"><strong id="metric-parity-unmatched-courses">{parity_courses_with_unmatched}</strong><span>Courses with Unmatched Items</span></div>
                <div class="nav-stat"><strong id="metric-parity-total-gaps">{parity_total_gaps}</strong><span>Total Gaps Across Languages</span></div>
            </div>
            <div class="nav-actions">
                <select id="programFilter" aria-label="Select Program" onchange="filterParityProgram()">
                    <option value="all">Select Program</option>
                    {program_options_html}
                </select>
            </div>
        </div>
    </nav>
    <div class="container">
        <h2 class="course-changes-heading">Language Parity Audit<span class="comparison-heading-subtitle">As of {html.escape(report_date_display)}</span></h2>
        {"".join(cards_html)}
        <div id="parity-empty-state" class="parity-empty-card" style="display: {empty_display};">
            No EN/PT course pairs match the selected program.
        </div>
        <div id="parity-fixed-modal" class="parity-modal-backdrop" aria-hidden="true" onclick="if (event.target === this) closeParityFixedModal()">
            <div class="parity-modal" role="dialog" aria-modal="true" aria-labelledby="parity-fixed-modal-title">
                <div class="parity-modal-header">
                    <div>
                        <h3 id="parity-fixed-modal-title" class="parity-modal-title">Fixed This Week</h3>
                        <p id="parity-fixed-modal-subtitle" class="parity-modal-subtitle"></p>
                    </div>
                    <button type="button" class="parity-modal-close" aria-label="Close modal" onclick="closeParityFixedModal()">&times;</button>
                </div>
                <div class="parity-modal-body">
                    <table class="parity-modal-table">
                        <thead>
                            <tr>
                                <th>Page</th>
                                <th>Change Fixed</th>
                            </tr>
                        </thead>
                        <tbody id="parity-fixed-modal-tbody"></tbody>
                    </table>
                </div>
            </div>
        </div>
    </div>
    <script>{js}</script>
    <script>{standalone_parity_js}</script>
    <footer class="audit-footer">Generated as of {html.escape(report_date_display)} &mdash; Language Parity Audit for {footer_scope}.</footer>
</body>
</html>"""
    return repair_report_mojibake(report_html)
