import base64
import html
import json
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse


ASSETS_DIR = Path(__file__).with_name("assets")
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


def format_display_date(value):
    """Format YYYY-MM-DD dates as 'Sep 11, 2026'."""
    if value is None:
        return None

    text = str(value).strip()
    if not text:
        return None

    try:
        return (
            datetime.strptime(text[:10], "%Y-%m-%d")
            .strftime("%b %d, %Y")
            .replace(" 0", " ")
        )
    except ValueError:
        return text


def format_full_display_date(value):
    """Format YYYY-MM-DD dates as 'September 11, 2026'."""
    if value is None:
        return None

    text = str(value).strip()
    if not text:
        return None

    try:
        return (
            datetime.strptime(text[:10], "%Y-%m-%d")
            .strftime("%B %d, %Y")
            .replace(" 0", " ")
        )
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


def generate_impact_badge_html(impact):
    if impact not in {"Low", "Medium", "High"}:
        return ""
    impact_color = {"Low": "#4caf50", "Medium": "#ffb74d", "High": "#e57373"}[impact]
    return (
        f"<span class='impact-badge' style='background: {impact_color}22; "
        f"color: {impact_color}; border: 1px solid {impact_color};'>"
        f"Impact: {impact}</span>"
    )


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


def generate_en_pt_parity_html(parity, compact=False):
    """Render EN-canon vs PT language parity audit details for designers."""
    if not parity:
        return ""

    stats = parity.get("stats") or {}
    actionable = int(stats.get("actionable_findings") or 0)
    en_code = html.escape(str(parity.get("en_code", "")))
    pt_code = html.escape(str(parity.get("pt_code", "")))
    en_snap = html.escape(str(parity.get("en_snapshot", "")).replace("_extracted", ""))
    pt_snap = html.escape(str(parity.get("pt_snapshot", "")).replace("_extracted", ""))
    high = int(stats.get("high_findings") or 0)
    medium = int(stats.get("medium_findings") or 0)
    low = int(stats.get("low_findings") or 0)

    pages_en = int(stats.get("pages_en") or 0)
    pages_matched = int(stats.get("pages_matched") or 0)
    pages_missing = int(stats.get("pages_missing_in_pt") or 0)
    quizzes_en = int(stats.get("quizzes_en") or 0)
    quizzes_matched = int(stats.get("quizzes_matched") or 0)
    assignments_en = int(stats.get("assignments_en") or 0)
    assignments_matched = int(stats.get("assignments_matched") or 0)
    banks_en = int(stats.get("banks_en") or 0)
    banks_matched = int(stats.get("banks_matched") or 0)
    discussions_en = int(stats.get("discussions_en") or 0)
    discussions_matched = int(stats.get("discussions_matched") or 0)
    syllabus_en = int(stats.get("syllabus_en") or 0)
    syllabus_matched = int(stats.get("syllabus_matched") or 0)

    chips = [
        f"<span class='parity-stat-chip'>Pages: <strong>{pages_matched}/{pages_en}</strong> matched</span>",
        f"<span class='parity-stat-chip'>Quizzes: <strong>{quizzes_matched}/{quizzes_en}</strong> matched</span>",
        f"<span class='parity-stat-chip'>Assignments: <strong>{assignments_matched}/{assignments_en}</strong> matched</span>",
        f"<span class='parity-stat-chip'>Question Banks: <strong>{banks_matched}/{banks_en}</strong> matched</span>",
    ]
    if discussions_en:
        chips.append(
            f"<span class='parity-stat-chip'>Discussions: <strong>{discussions_matched}/{discussions_en}</strong> matched</span>"
        )
    if syllabus_en:
        chips.append(
            f"<span class='parity-stat-chip'>Syllabus: <strong>{syllabus_matched}/{syllabus_en}</strong> matched</span>"
        )
    stats_strip_html = f"<div class='parity-stats-strip'>{''.join(chips)}</div>"

    page_rows = parity.get("page_rows") or []
    ai_mode = bool(parity.get("ai_qa_enabled")) or any(
        r.get("ai_checked") for r in page_rows
    )

    # When Gemini Localization QA ran on pages, show non-page highlights in the
    # summary callout so page discrepancies aren't duplicated outside their QA tables.
    highlight_items = parity.get("highlights") or []
    if ai_mode:
        filtered_highlights = [
            item for item in highlight_items
            if item.get("category") != "pages" or not item.get("pt_title")
        ]
    else:
        filtered_highlights = highlight_items

    rows = []
    for item in filtered_highlights:
        raw_sev = str(item.get("severity", "medium")).lower()
        sev_cls = raw_sev if raw_sev in {"high", "medium", "low"} else "medium"
        severity = html.escape(raw_sev.upper())
        category = html.escape(str(item.get("category", "")).replace("_", " ").title())
        tid = html.escape(str(item.get("translation_id") or ""))
        tid_html = f"<span class='parity-tid-chip'>{tid}</span>" if tid else ""
        en_title = html.escape(item.get("en_title") or "—")
        pt_title = html.escape(item.get("pt_title") or "—")
        message = html.escape(item.get("message") or "")
        rows.append(
            "<li>"
            f"<span class='parity-sev-pill parity-sev-{sev_cls}'>{severity}</span>"
            f"{tid_html}"
            f"<strong>{category}:</strong> "
            f"EN <code>{en_title}</code> &rarr; PT <code>{pt_title}</code> &mdash; {message}"
            "</li>"
        )

    omitted = int(parity.get("highlights_omitted") or 0)
    if omitted and not ai_mode:
        rows.append(
            f"<li><em>+ {omitted} more gap(s) omitted for brevity</em></li>"
        )

    list_html = ""
    if rows:
        list_html = f"<ul class='parity-findings-list'>{''.join(rows)}</ul>"

    snap_note = ""
    if en_snap or pt_snap:
        snap_note = f" (EN snapshot: {en_snap or 'latest'}, PT snapshot: {pt_snap or 'latest'})"

    if actionable > 0:
        qa_note = ""
        if ai_mode:
            ai_checked_cnt = int(stats.get("ai_pages_checked") or sum(1 for r in page_rows if r.get("ai_checked")))
            ai_disc_cnt = int(stats.get("ai_discrepancies_total") or sum(len(r.get("discrepancies") or []) for r in page_rows))
            qa_note = f" Gemini Localization QA reviewed {ai_checked_cnt} page(s) and found {ai_disc_cnt} page discrepancy(ies)."
        summary = (
            f"{actionable} gap(s) detected where Portuguese may not mirror canonical English "
            f"(High: {high}, Medium: {medium}, Low: {low}).{qa_note}"
        )
    else:
        summary = (
            "Comparison complete: The Portuguese translation perfectly matches the English canon."
        )

    pages_section_html = ""
    if page_rows and ai_mode:
        qa_items_html = []
        for row in page_rows:
            r_status = str(row.get("status", "aligned"))
            tid = html.escape(str(row.get("translation_id") or "—"))
            en_t = html.escape(str(row.get("en_title") or "—"))
            pt_t = html.escape(str(row.get("pt_title") or "—"))
            discrepancies = row.get("discrepancies") or []

            if r_status == "missing_pt":
                pill = "<span class='parity-status-pill parity-status-missing_pt'>Missing in PT</span>"
                open_attr = " open"
                body_html = f"<div style='color: var(--audit-red); font-size: 0.88rem;'>{html.escape(str(row.get('detail') or 'EN page is missing in PT.'))}</div>"
            elif r_status == "extra_pt":
                pill = "<span class='parity-status-pill parity-status-extra_pt'>Extra in PT</span>"
                open_attr = " open"
                body_html = f"<div style='color: var(--audit-navy-2); font-size: 0.88rem;'>{html.escape(str(row.get('detail') or 'PT page has no EN counterpart.'))}</div>"
            elif discrepancies:
                cnt = len(discrepancies)
                pill = f"<span class='parity-status-pill parity-status-drift'>{cnt} Discrepanc{'y' if cnt == 1 else 'ies'}</span>"
                open_attr = " open"
                disc_rows = []
                for d in discrepancies:
                    loc = html.escape(str(d.get("location") or "Page Content"))
                    en_snip = html.escape(str(d.get("english") or "[N/A]"))
                    pt_snip = html.escape(str(d.get("portuguese") or "[N/A]"))
                    d_badge = parity_discrepancy_badge(d.get("discrepancy_type"))
                    desc = html.escape(str(d.get("description") or ""))
                    disc_rows.append(
                        "<tr>"
                        f"<td><strong>{loc}</strong></td>"
                        f"<td class='parity-snippet'>{en_snip}</td>"
                        f"<td class='parity-snippet'>{pt_snip}</td>"
                        f"<td>{d_badge}</td>"
                        f"<td>{desc}</td>"
                        "</tr>"
                    )
                body_html = f"""
                <div class="parity-table-wrap">
                    <table class="parity-table">
                        <thead>
                            <tr>
                                <th>Location / Element</th>
                                <th>English (Canon)</th>
                                <th>Portuguese (Translated)</th>
                                <th>Discrepancy Type</th>
                                <th>Description</th>
                            </tr>
                        </thead>
                        <tbody>
                            {"".join(disc_rows)}
                        </tbody>
                    </table>
                </div>
                """
            else:
                pill = "<span class='parity-status-pill parity-status-aligned'>Aligned</span>"
                open_attr = ""
                detail_txt = html.escape(
                    str(row.get("detail") or "Comparison complete: The Portuguese translation perfectly matches the English canon.")
                )
                body_html = f"<div class='parity-perfect-match'>{detail_txt}</div>"

            qa_items_html.append(
                f"""
                <details class="parity-page-qa-item"{open_attr}>
                    <summary>
                        <span class="parity-page-qa-title">
                            <span class="parity-tid-chip">{tid}</span>
                            <strong>{en_t}</strong>
                            <span style="color: var(--text-muted);">&rarr;</span>
                            <span>{pt_t}</span>
                        </span>
                        {pill}
                    </summary>
                    <div class="parity-page-qa-body">
                        {body_html}
                    </div>
                </details>
                """
            )

        pages_section_html = (
            f"<div class='parity-qa-section-title'>Page-by-Page Localization QA ({len(page_rows)} page{'s' if len(page_rows) != 1 else ''})</div>"
            + "".join(qa_items_html)
        )
    elif page_rows:
        status_labels = {
            "aligned": "Aligned",
            "drift": "Structural Drift",
            "missing_pt": "Missing in PT",
            "extra_pt": "Extra in PT",
        }
        table_body = []
        for row in page_rows:
            r_status = str(row.get("status", "aligned"))
            s_cls = r_status if r_status in status_labels else "aligned"
            s_label = status_labels.get(r_status, r_status.title())
            tid = html.escape(str(row.get("translation_id") or "—"))
            en_t = html.escape(str(row.get("en_title") or "—"))
            pt_t = html.escape(str(row.get("pt_title") or "—"))
            detail = html.escape(str(row.get("detail") or ""))
            en_h = int(row.get("en_headings") or 0)
            pt_h = int(row.get("pt_headings") or 0)
            en_l = int(row.get("en_links") or 0)
            pt_l = int(row.get("pt_links") or 0)
            metrics_hint = f"H: {en_h}/{pt_h} · L: {en_l}/{pt_l}"
            table_body.append(
                "<tr>"
                f"<td><code>{tid}</code></td>"
                f"<td>{en_t}</td>"
                f"<td>{pt_t}</td>"
                f"<td><span class='parity-status-pill parity-status-{s_cls}'>{s_label}</span></td>"
                f"<td>{detail}<div style='color: var(--text-muted); font-size: 0.78rem; margin-top: 2px;'>{metrics_hint}</div></td>"
                "</tr>"
            )
        open_attr = " open" if parity.get("matching_mode") in {"translation_id", "mixed"} else ""
        pages_section_html = f"""
        <details class="parity-pages-details"{open_attr}>
            <summary>Page-by-Page Comparison ({len(page_rows)} page{'s' if len(page_rows) != 1 else ''})</summary>
            <div class="parity-table-wrap">
                <table class="parity-table">
                    <thead>
                        <tr>
                            <th>TranslationID</th>
                            <th>Canonical EN Page</th>
                            <th>Portuguese (PT) Page</th>
                            <th>Status</th>
                            <th>Audit Notes</th>
                        </tr>
                    </thead>
                    <tbody>
                        {"".join(table_body)}
                    </tbody>
                </table>
            </div>
        </details>
        """

    margin = "margin-bottom: 1rem;" if compact else "margin-bottom: 1.5rem;"
    return f"""
    {stats_strip_html}
    <div class="parity-block" style="{margin}">
        <strong>EN/PT Parity ({en_code} &rarr; {pt_code})</strong>
        <span style="color: var(--text-muted); font-size: 0.85rem;">{snap_note}</span>
        <p style="margin: 0.45rem 0 0; color: var(--text-muted); font-size: 0.9rem;">{summary}</p>
        {list_html}
    </div>
    {pages_section_html}
    """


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

def generate_file_item_html(item):
    labels_html = "".join([f"<span class='label label-{l.lower().replace('/', '-').replace(' ', '-')}'>{l}</span>" for l in item["labels"]])
    attribution_badge, attribution_details = generate_attribution_html(item)
    display_title = html.escape(item.get('file_title', item['file_path']))
    safe_summary = html.escape(item.get('ai_summary', ''))
    
    out = f"""
    <div class="file-item">
        <div class="file-header" onclick="toggleFile(this)" style="cursor: pointer; display: flex; justify-content: space-between; align-items: center; padding: 0.5rem; background: rgba(255,255,255,0.02); border-radius: 4px;">
            <div style="display: flex; align-items: center; gap: 0.8rem; flex-wrap: wrap;">
                <span class="status status-{item['status'].split(' ')[0].lower()}">{item['status']}</span>
                <span class="file-path">{display_title}</span>
                {labels_html}
                {attribution_badge}
            </div>
            <span class="file-icon" style="color: var(--text-muted); font-size: 0.8rem;">&#9660;</span>
        </div>
    """
    
    if item["diff_lines"] or attribution_details:
        ai_html = ""
        if safe_summary:
            ai_html = f"<div class='ai-summary' style='background: rgba(187, 134, 252, 0.1); border-left: 3px solid var(--accent); padding: 0.8rem; margin-top: 0.5rem; font-size: 0.9rem; border-radius: 4px;'><strong>AI Summary:</strong> {safe_summary}</div>"
        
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

def generate_html_report(year_week: str, courses_data: list, default_designer: str = "all"):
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
        "course_settings": 0, "rubrics": 0, "discussions": 0, "files_media": 0, "other": 0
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
            category_ai_html = ""
            if category_ai_summary:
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
    css += "\n" + visual_css
    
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

        let parityPairs = 0;
        let parityGaps = 0;
        let parityHigh = 0;
        let parityAligned = 0;
        document.querySelectorAll('.parity-course-card').forEach(el => {
            const designersAttr = (el.getAttribute('data-designers') || el.getAttribute('data-designer') || '');
            const cardDesigners = designersAttr.split('|').filter(Boolean);
            const matches = (designer === 'all' || cardDesigners.includes(designer));
            el.style.display = matches ? 'block' : 'none';
            if (matches) {
                parityPairs++;
                const gaps = parseInt(el.getAttribute('data-parity-gaps'), 10) || 0;
                parityGaps += gaps;
                parityHigh += parseInt(el.getAttribute('data-parity-high'), 10) || 0;
                if (gaps === 0) {
                    parityAligned++;
                }
            }
        });
        const elParityPairs = document.getElementById('metric-parity-pairs');
        if (elParityPairs) elParityPairs.textContent = parityPairs;
        const elParityGaps = document.getElementById('metric-parity-gaps-total');
        if (elParityGaps) elParityGaps.textContent = parityGaps;
        const elParityHigh = document.getElementById('metric-parity-high');
        if (elParityHigh) elParityHigh.textContent = parityHigh;
        const elParityAligned = document.getElementById('metric-parity-aligned');
        if (elParityAligned) elParityAligned.textContent = parityAligned;
        const elParityEmpty = document.getElementById('parity-empty-state');
        if (elParityEmpty) elParityEmpty.style.display = parityPairs ? 'none' : 'block';
    }
    
    document.addEventListener('DOMContentLoaded', () => {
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

    # -----------------------------------------
    # TAB: LANGUAGE PARITY AUDIT (EN canon vs PT)
    # -----------------------------------------
    parity_pair_entries = {}
    for c in courses_data:
        parity = c.get("en_pt_parity")
        if not parity:
            continue
        if parity.get("matching_mode") not in {"translation_id", "mixed"}:
            continue
        en_code = parity.get("en_code") or str(c.get("course_name", "")).removesuffix("-PT")
        designer_val = c.get("designer", "Unknown")
        is_en_row = not str(c.get("course_name", "")).endswith("-PT")
        if en_code not in parity_pair_entries:
            parity_pair_entries[en_code] = {
                "course": c,
                "parity": parity,
                "designers": {designer_val},
                "has_en_row": is_en_row,
            }
        else:
            parity_pair_entries[en_code]["designers"].add(designer_val)
            if is_en_row and not parity_pair_entries[en_code]["has_en_row"]:
                parity_pair_entries[en_code]["course"] = c
                parity_pair_entries[en_code]["parity"] = parity
                parity_pair_entries[en_code]["has_en_row"] = True

    sorted_parity_pairs = sorted(
        parity_pair_entries.values(),
        key=lambda entry: (
            -int(((entry["parity"].get("stats") or {}).get("high_findings")) or 0),
            -int(((entry["parity"].get("stats") or {}).get("actionable_findings")) or 0),
            str(entry["parity"].get("en_code") or entry["course"].get("course_name", "")),
        ),
    )

    total_parity_pairs = len(sorted_parity_pairs)
    total_parity_gaps = sum(
        int(((e["parity"].get("stats") or {}).get("actionable_findings")) or 0)
        for e in sorted_parity_pairs
    )
    total_parity_high = sum(
        int(((e["parity"].get("stats") or {}).get("high_findings")) or 0)
        for e in sorted_parity_pairs
    )
    total_parity_aligned = sum(
        1 for e in sorted_parity_pairs
        if int(((e["parity"].get("stats") or {}).get("actionable_findings")) or 0) == 0
    )

    parity_cards_html = ""
    for entry in sorted_parity_pairs:
        c = entry["course"]
        parity = entry["parity"]
        stats = parity.get("stats") or {}
        actionable = int(stats.get("actionable_findings") or 0)
        high_cnt = int(stats.get("high_findings") or 0)
        med_cnt = int(stats.get("medium_findings") or 0)
        matching_mode = str(parity.get("matching_mode") or "legacy_heuristic")
        en_code = html.escape(str(parity.get("en_code") or c.get("course_name", "")))
        pt_code = html.escape(str(parity.get("pt_code") or f"{en_code}-PT"))
        designers_sorted = sorted(d for d in entry["designers"] if d)
        primary_designer = html.escape(c.get("designer", "Unknown"))
        designers_attr = html.escape("|".join(designers_sorted) or "Unknown", quote=True)

        if high_cnt > 0:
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

        mode_badge = parity_matching_mode_badge(matching_mode)
        ai_badge = (
            "<span class='parity-mode-badge mode-ai'>Gemini QA</span>"
            if parity.get("ai_qa_enabled")
            else ""
        )
        safe_course_name = html.escape(str(c.get("course_name", "")), quote=True)
        parity_detail_html = generate_en_pt_parity_html(parity, compact=False)

        parity_cards_html += f"""
        <div class="accordion parity-course-card" data-designer="{primary_designer}" data-designers="{designers_attr}" data-parity-gaps="{actionable}" data-parity-high="{high_cnt}" data-parity-mode="{html.escape(matching_mode, quote=True)}" data-parity-severity="{sev_state}">
            <div class="accordion-header course-accordion-header" onclick="toggleAccordion(this)">
                <div class="course-context">
                    <div class="course-title-row">
                        <span class="course-name">{en_code} &rarr; {pt_code}</span>
                    </div>
                </div>
                <div class="course-header-meta">
                    {ai_badge}
                    {mode_badge}
                    <span class="parity-badge {badge_cls}">{badge_label}</span>
                    <span class="icon">&#9660;</span>
                </div>
            </div>
            <div class="accordion-content">
                {parity_detail_html}
                <div class="parity-card-actions">
                    <button type="button" class="parity-open-course-btn" onclick="openCourse('{safe_course_name}')">View in Detailed Changes &rarr;</button>
                </div>
            </div>
        </div>
        """

    empty_display = "none" if sorted_parity_pairs else "block"
    parity_tab_html = f"""
    <h2 class="course-changes-heading">Language Parity Audit<span class="comparison-heading-subtitle">English (EN) is canonical. Only EN/PT course pairs containing TranslationIDs are audited here.</span></h2>
    <div class="parity-summary-grid">
        <div class="parity-metric-card">
            <div class="parity-metric-value" id="metric-parity-pairs">{total_parity_pairs}</div>
            <div class="parity-metric-label">Course Pairs Audited</div>
        </div>
        <div class="parity-metric-card">
            <div class="parity-metric-value" id="metric-parity-gaps-total">{total_parity_gaps}</div>
            <div class="parity-metric-label">Total Actionable Gaps</div>
        </div>
        <div class="parity-metric-card">
            <div class="parity-metric-value parity-metric-danger" id="metric-parity-high">{total_parity_high}</div>
            <div class="parity-metric-label">High-Priority Gaps</div>
        </div>
        <div class="parity-metric-card">
            <div class="parity-metric-value parity-metric-teal" id="metric-parity-aligned">{total_parity_aligned}</div>
            <div class="parity-metric-label">Aligned Pairs</div>
        </div>
    </div>
    {parity_cards_html}
    <div id="parity-empty-state" class="parity-empty-card" style="display: {empty_display};">
        No EN/PT course pairs with TranslationIDs were found for the current filter.
    </div>
    """
    parity_tab_button = '<button onclick="switchTab(\'parity-tab\', this)">Language Parity Audit</button>'
    parity_tab_panel = f'<div id="parity-tab" class="tab-content">{parity_tab_html}</div>'

    dashboard_html += """
    <h2 style='margin-top: 3rem;'>Changes by Category</h2>
    <div class="category-stats">
    """
    for k, title in category_titles.items():
        val = total_changes_by_category.get(k, 0)
        dashboard_html += f"<div class='cat-row'><span>{title}</span><strong id='metric-cat-{k}'>{val}</strong></div>"
    dashboard_html += "</div>"
    
    js = js.replace('{default_designer}', default_designer)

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
        <img class="viking-watermark" alt="" aria-hidden="true" src="{viking_watermark_uri}">
        <div class="audit-hero-inner">
            <time class="audit-report-date" datetime="{html.escape(report_date_iso, quote=True)}">{html.escape(report_date_display)}</time>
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
                    {parity_tab_button}
                </div>
            </div>
            <div class="nav-stats" aria-label="Report summary metrics">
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
    <div class="container">
        <div id="dashboard" class="tab-content active">
            {dashboard_html}
        </div>
        <div id="logs-course" class="tab-content">
            {logs_course_html}
        </div>
        {parity_tab_panel}
    </div>
    <script>{js}</script>
    <footer class="audit-footer">Generated from the {html.escape(report_date_display)} Canvas course comparison report.</footer>
</body>
</html>"""
    return repair_report_mojibake(report_html)
