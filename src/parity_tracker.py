"""Persistent Discrepancy IDs, AI content-hash caching, Intentional Differences
sync, and week-over-week Fixed Issues tracking for the Language Parity Audit.
"""

from __future__ import annotations

import datetime
import difflib
import hashlib
import json
import os
import re
import tempfile
from typing import Dict, Iterable, List, Optional, Tuple


STATE_VERSION = 1
STATE_REL_PATH = os.path.join("data", "parity_state.json")
HISTORY_REL_DIR = os.path.join("data", "parity_history")
SNAPSHOT_FILENAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.json$")

INTENTIONAL_ACTION = "Intentional difference, keep as is"
OTHER_ACTION = "Other"
PARITY_ACTION_OPTIONS = {
    "missing_pt": [
        "Add to Portuguese",
        "Remove from English",
        INTENTIONAL_ACTION,
        OTHER_ACTION,
    ],
    "extra_pt": [
        "Add to English",
        "Remove from Portuguese",
        INTENTIONAL_ACTION,
        OTHER_ACTION,
    ],
    "drift": [
        INTENTIONAL_ACTION,
        "Fix Portuguese to match English",
        "Fix English to match Portuguese",
        OTHER_ACTION,
    ],
}
_LEGACY_ACTION_ALIASES = {
    "Remove from PT": "Remove from Portuguese",
    "Fix PT to match EN": "Fix Portuguese to match English",
    "Fix EN to match PT": "Fix English to match Portuguese",
}


def normalize_parity_action(entry: Optional[dict]) -> str:
    """Resolve an item's canonical action string (supporting legacy intentional=True)."""
    if not isinstance(entry, dict):
        return ""
    raw = str(entry.get("action") or "").strip()
    if raw:
        return _LEGACY_ACTION_ALIASES.get(raw, raw)
    if entry.get("intentional"):
        return INTENTIONAL_ACTION
    return ""


def _normalize_key_part(value: str) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"\s+", " ", text)
    return text


def _normalize_category(category: str) -> str:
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


def _atomic_write_json(path: str, payload: dict) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def default_parity_state() -> dict:
    return {
        "version": STATE_VERSION,
        "course_counters": {},
        "entries": {},
        "key_to_id": {},
        "ai_cache": {},
        "intentional": {},
        "actions": {},
    }


def load_parity_state(root_dir: str) -> dict:
    path = os.path.join(root_dir, STATE_REL_PATH)
    if not os.path.isfile(path):
        return default_parity_state()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return default_parity_state()
    except (OSError, ValueError):
        return default_parity_state()

    state = default_parity_state()
    state.update(data)
    for k in ("course_counters", "entries", "key_to_id", "ai_cache", "intentional", "actions"):
        if not isinstance(state.get(k), dict):
            state[k] = {}
    return state


def save_parity_state(root_dir: str, state: dict) -> str:
    path = os.path.join(root_dir, STATE_REL_PATH)
    _atomic_write_json(path, state)
    return path


def content_pair_hash(en_content: str, pt_content: str) -> str:
    """Stable SHA-256 hash of normalized EN + PT HTML/XML content."""
    en_norm = re.sub(r"\s+", " ", (en_content or "").strip())
    pt_norm = re.sub(r"\s+", " ", (pt_content or "").strip())
    digest = hashlib.sha256()
    digest.update(en_norm.encode("utf-8", errors="ignore"))
    digest.update(b"\x00||\x00")
    digest.update(pt_norm.encode("utf-8", errors="ignore"))
    return digest.hexdigest()


def ai_cache_key(
    en_code: str,
    category: str,
    translation_id: str,
    en_title: str,
    pt_title: str,
) -> str:
    course = str(en_code or "").strip().upper()
    cat = _normalize_category(category)
    tid = str(translation_id or "").strip()
    if tid:
        return f"{course}|{cat}|tid:{tid}"
    return f"{course}|{cat}|title:{_normalize_key_part(en_title)}|{_normalize_key_part(pt_title)}"


def get_cached_ai_qa(state: Optional[dict], cache_key: str, pair_hash: str) -> Optional[dict]:
    if not state or not cache_key or not pair_hash:
        return None
    entry = (state.get("ai_cache") or {}).get(cache_key)
    if not isinstance(entry, dict):
        return None
    if entry.get("content_hash") != pair_hash:
        return None
    discrepancies = entry.get("discrepancies")
    if not isinstance(discrepancies, list):
        return None
    return {
        "ai_checked": True,
        "summary": str(entry.get("summary") or ""),
        "discrepancies": [dict(d) for d in discrepancies if isinstance(d, dict)],
        "from_cache": True,
    }


def store_cached_ai_qa(
    state: Optional[dict],
    cache_key: str,
    pair_hash: str,
    qa_result: dict,
    report_date: Optional[str] = None,
) -> None:
    if not state or not cache_key or not pair_hash or not qa_result or not qa_result.get("ai_checked"):
        return
    clean_discs = []
    for d in (qa_result.get("discrepancies") or []):
        if isinstance(d, dict):
            clean_discs.append({
                "location": str(d.get("location") or ""),
                "english": str(d.get("english") or ""),
                "portuguese": str(d.get("portuguese") or ""),
                "discrepancy_type": str(d.get("discrepancy_type") or "Different Content"),
                "description": str(d.get("description") or ""),
            })
    state.setdefault("ai_cache", {})[cache_key] = {
        "content_hash": pair_hash,
        "summary": str(qa_result.get("summary") or ""),
        "discrepancies": clean_discs,
        "updated_at": report_date or datetime.date.today().isoformat(),
    }


def _next_course_id(state: dict, course_code: str) -> str:
    prefix = re.sub(r"[^A-Za-z0-9]", "", str(course_code or "COURSE").upper()) or "COURSE"
    counters = state.setdefault("course_counters", {})
    next_num = int(counters.get(prefix, 0)) + 1
    while f"{prefix}-{next_num:03d}" in state.get("entries", {}):
        next_num += 1
    counters[prefix] = next_num
    return f"{prefix}-{next_num:03d}"


def _item_scope_key(course_code: str, category: str, row: dict) -> str:
    course = str(course_code or "").strip().upper()
    cat = _normalize_category(category)
    tid = str(row.get("translation_id") or "").strip()
    if tid:
        return f"{course}|{cat}|tid:{tid}"
    en_t = _normalize_key_part(row.get("en_title") or row.get("title") or "")
    pt_t = _normalize_key_part(row.get("pt_title") or "")
    return f"{course}|{cat}|title:{en_t}|{pt_t}"


def _discrepancy_signature(disc: dict) -> str:
    d_type = _normalize_key_part(disc.get("discrepancy_type") or "different content")
    loc = _normalize_key_part(disc.get("location") or "")
    en_s = _normalize_key_part(disc.get("english") or "")[:90]
    pt_s = _normalize_key_part(disc.get("portuguese") or "")[:90]
    desc = _normalize_key_part(disc.get("description") or "")[:90]
    raw = f"{d_type}|{loc}|{en_s}|{pt_s}"
    if not (loc or en_s or pt_s):
        raw = f"{d_type}|{desc}"
    return hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:12]


def _discrepancy_similarity(entry: dict, disc: dict) -> float:
    e_type = _normalize_key_part(entry.get("discrepancy_type") or "")
    d_type = _normalize_key_part(disc.get("discrepancy_type") or "")
    if e_type and d_type and e_type != d_type:
        return 0.0

    e_text = " ".join(
        filter(
            None,
            [
                _normalize_key_part(entry.get("location") or ""),
                _normalize_key_part(entry.get("english") or "")[:120],
                _normalize_key_part(entry.get("portuguese") or "")[:120],
                _normalize_key_part(entry.get("description") or "")[:120],
            ],
        )
    )
    d_text = " ".join(
        filter(
            None,
            [
                _normalize_key_part(disc.get("location") or ""),
                _normalize_key_part(disc.get("english") or "")[:120],
                _normalize_key_part(disc.get("portuguese") or "")[:120],
                _normalize_key_part(disc.get("description") or "")[:120],
            ],
        )
    )
    if not e_text or not d_text:
        return 0.0
    return difflib.SequenceMatcher(None, e_text, d_text).ratio()


def _upsert_entry(
    state: dict,
    *,
    key: str,
    course_code: str,
    section: str,
    category: str,
    report_date: str,
    metadata: dict,
    preferred_id: Optional[str] = None,
) -> str:
    key_to_id = state.setdefault("key_to_id", {})
    entries = state.setdefault("entries", {})

    disc_id = preferred_id or key_to_id.get(key)
    if not disc_id:
        disc_id = _next_course_id(state, course_code)
    key_to_id[key] = disc_id

    existing = entries.get(disc_id) or {}
    first_seen = existing.get("first_seen") or report_date
    record = {
        "id": disc_id,
        "course": str(course_code or "").strip().upper(),
        "section": section,
        "category": _normalize_category(category),
        "key": key,
        "first_seen": first_seen,
        "last_seen": report_date,
    }
    record.update(metadata)
    entries[disc_id] = record
    return disc_id


def _assign_ids_to_drift_discrepancies(
    state: dict,
    course_code: str,
    category: str,
    row: dict,
    report_date: str,
    used_ids: set,
) -> None:
    scope = _item_scope_key(course_code, category, row)
    discrepancies = row.get("discrepancies") or []
    entries = state.get("entries") or {}
    key_to_id = state.get("key_to_id") or {}

    # Candidate prior drift IDs for this exact item (used for fuzzy carry-forward
    # when Gemini slightly rephrases an unfixed discrepancy after a page edit).
    prior_candidates = [
        e for e in entries.values()
        if isinstance(e, dict)
        and e.get("section") == "drift"
        and e.get("item_scope") == scope
        and e.get("id") not in used_ids
    ]

    # Pass 1: exact signature matches
    assigned_for_row: Dict[int, str] = {}
    unmatched_indices: List[int] = []
    for idx, disc in enumerate(discrepancies):
        sig = _discrepancy_signature(disc)
        exact_key = f"{scope}|drift|{sig}"
        existing_id = key_to_id.get(exact_key)
        if existing_id and existing_id not in used_ids:
            assigned_for_row[idx] = existing_id
            used_ids.add(existing_id)
        else:
            unmatched_indices.append(idx)

    # Pass 2: fuzzy match remaining discrepancies against unused prior IDs in same item
    remaining_candidates = [c for c in prior_candidates if c.get("id") not in used_ids]
    scored_pairs: List[Tuple[float, int, str]] = []
    for idx in unmatched_indices:
        disc = discrepancies[idx]
        for cand in remaining_candidates:
            score = _discrepancy_similarity(cand, disc)
            if score >= 0.68:
                scored_pairs.append((score, idx, cand["id"]))
    scored_pairs.sort(key=lambda t: t[0], reverse=True)

    matched_idxs = set()
    for _, idx, cand_id in scored_pairs:
        if idx in matched_idxs or cand_id in used_ids:
            continue
        assigned_for_row[idx] = cand_id
        used_ids.add(cand_id)
        matched_idxs.add(idx)

    # Pass 3: finalize / allocate new IDs for truly new discrepancies
    for idx, disc in enumerate(discrepancies):
        sig = _discrepancy_signature(disc)
        exact_key = f"{scope}|drift|{sig}"
        preferred = assigned_for_row.get(idx)
        disc_id = _upsert_entry(
            state,
            key=exact_key,
            course_code=course_code,
            section="drift",
            category=category,
            report_date=report_date,
            preferred_id=preferred,
            metadata={
                "item_scope": scope,
                "translation_id": str(row.get("translation_id") or ""),
                "en_title": str(row.get("en_title") or ""),
                "pt_title": str(row.get("pt_title") or ""),
                "en_url": str(row.get("en_url") or ""),
                "pt_url": str(row.get("pt_url") or ""),
                "location": str(disc.get("location") or ""),
                "discrepancy_type": str(disc.get("discrepancy_type") or "Different Content"),
                "english": str(disc.get("english") or ""),
                "portuguese": str(disc.get("portuguese") or ""),
                "description": str(disc.get("description") or ""),
            },
        )
        used_ids.add(disc_id)
        disc["id"] = disc_id


def assign_parity_ids(
    parity: dict,
    state: dict,
    report_date: Optional[str] = None,
) -> dict:
    """Attach persistent Discrepancy IDs to every discrepancy in a compact parity dict.

    Covers all 4 issue sections:
      - Missing in Portuguese (`row["id"]`)
      - Extra in Portuguese (`row["id"]`)
      - Different Content (`disc["id"]` on each discrepancy row, or `row["id"]` for non-AI drift)
      - Without Translation ID (`item["id"]`)
    """
    if not parity:
        return parity

    date_iso = str(report_date or datetime.date.today().isoformat())[:10]
    course_code = str(parity.get("en_code") or "COURSE").strip().upper()
    used_ids = set()

    for row in (parity.get("page_rows") or []):
        status = str(row.get("status") or "aligned")
        category = _normalize_category(row.get("category", "page"))
        scope = _item_scope_key(course_code, category, row)
        discrepancies = row.get("discrepancies") or []

        if status == "missing_pt":
            key = f"{scope}|missing_pt"
            row_id = _upsert_entry(
                state,
                key=key,
                course_code=course_code,
                section="missing_pt",
                category=category,
                report_date=date_iso,
                metadata={
                    "item_scope": scope,
                    "translation_id": str(row.get("translation_id") or ""),
                    "en_title": str(row.get("en_title") or ""),
                    "pt_title": "",
                    "en_url": str(row.get("en_url") or ""),
                    "pt_url": "",
                    "description": str(row.get("detail") or "Missing in Portuguese"),
                },
            )
            row["id"] = row_id
            used_ids.add(row_id)
        elif status == "extra_pt":
            key = f"{scope}|extra_pt"
            row_id = _upsert_entry(
                state,
                key=key,
                course_code=course_code,
                section="extra_pt",
                category=category,
                report_date=date_iso,
                metadata={
                    "item_scope": scope,
                    "translation_id": str(row.get("translation_id") or ""),
                    "en_title": "",
                    "pt_title": str(row.get("pt_title") or ""),
                    "en_url": "",
                    "pt_url": str(row.get("pt_url") or ""),
                    "description": str(row.get("detail") or "Extra in Portuguese"),
                },
            )
            row["id"] = row_id
            used_ids.add(row_id)
        elif status == "drift" or discrepancies:
            if discrepancies:
                _assign_ids_to_drift_discrepancies(
                    state, course_code, category, row, date_iso, used_ids
                )
            else:
                detail = str(row.get("detail") or "Different Content")
                sig = hashlib.sha1(_normalize_key_part(detail).encode("utf-8", errors="ignore")).hexdigest()[:12]
                key = f"{scope}|drift_item|{sig}"
                row_id = _upsert_entry(
                    state,
                    key=key,
                    course_code=course_code,
                    section="drift",
                    category=category,
                    report_date=date_iso,
                    metadata={
                        "item_scope": scope,
                        "translation_id": str(row.get("translation_id") or ""),
                        "en_title": str(row.get("en_title") or ""),
                        "pt_title": str(row.get("pt_title") or ""),
                        "en_url": str(row.get("en_url") or ""),
                        "pt_url": str(row.get("pt_url") or ""),
                        "location": "",
                        "discrepancy_type": "Different Content",
                        "description": detail,
                    },
                )
                row["id"] = row_id
                used_ids.add(row_id)

    # Highlights not already represented in page_rows (legacy/non-TID fallback)
    prioritized_missing_extra = set()
    for row in (parity.get("page_rows") or []):
        status = str(row.get("status") or "aligned")
        category = _normalize_category(row.get("category", "page"))
        if status == "missing_pt":
            t = _normalize_key_part(row.get("en_title") or "")
            if t:
                prioritized_missing_extra.add(("EN", category, t))
        elif status == "extra_pt":
            t = _normalize_key_part(row.get("pt_title") or "")
            if t:
                prioritized_missing_extra.add(("PT", category, t))

    for item in (parity.get("highlights") or []):
        msg = str(item.get("message") or "")
        msg_low = msg.lower()
        if "missing a translationid" in msg_low:
            continue
        category = _normalize_category(item.get("category", "page"))
        en_t = str(item.get("en_title") or "")
        pt_t = str(item.get("pt_title") or "")
        if (en_t and not pt_t) or "missing in pt" in msg_low or "unmatched in pt" in msg_low:
            sec = "missing_pt"
            if en_t:
                prioritized_missing_extra.add(("EN", category, _normalize_key_part(en_t)))
        elif (pt_t and not en_t) or "no en counterpart" in msg_low or "no en match" in msg_low or "unmatched to en" in msg_low:
            sec = "extra_pt"
            if pt_t:
                prioritized_missing_extra.add(("PT", category, _normalize_key_part(pt_t)))
        else:
            sec = "drift"
        if item.get("id"):
            continue
        scope = _item_scope_key(course_code, category, item)
        key = f"{scope}|{sec}"
        item_id = _upsert_entry(
            state,
            key=key,
            course_code=course_code,
            section=sec,
            category=category,
            report_date=date_iso,
            metadata={
                "item_scope": scope,
                "translation_id": str(item.get("translation_id") or ""),
                "en_title": en_t,
                "pt_title": pt_t,
                "description": msg,
            },
        )
        item["id"] = item_id
        used_ids.add(item_id)

    # Items without Translation ID (Missing in PT / Extra in PT take priority)
    deduped_no_tid = []
    for item in (parity.get("items_without_translation_id") or []):
        category = _normalize_category(item.get("category", "page"))
        lang = str(item.get("language") or "EN").upper()
        title = str(item.get("title") or "")
        if (lang, category, _normalize_key_part(title)) in prioritized_missing_extra:
            continue
        file_id = str(item.get("file_id") or "")
        ident = _normalize_key_part(file_id or title)
        key = f"{course_code}|no_tid|{lang}|{category}|{ident}"
        item_id = _upsert_entry(
            state,
            key=key,
            course_code=course_code,
            section="no_tid",
            category=category,
            report_date=date_iso,
            metadata={
                "language": lang,
                "en_title": title if lang == "EN" else "",
                "pt_title": title if lang == "PT" else "",
                "en_url": str(item.get("url") or "") if lang == "EN" else "",
                "pt_url": str(item.get("url") or "") if lang == "PT" else "",
                "description": f"{lang} {category.replace('_', ' ')} is missing a Translation ID.",
            },
        )
        item["id"] = item_id
        used_ids.add(item_id)
        deduped_no_tid.append(item)
    if "items_without_translation_id" in parity:
        parity["items_without_translation_id"] = deduped_no_tid

    return parity


def fetch_remote_intentional_state(
    api_url: Optional[str],
    api_token: Optional[str] = None,
    timeout: int = 15,
) -> Optional[Dict[str, dict]]:
    """Fetch active Intentional Differences from the configured Apps Script / HTTP backend.

    Returns a dict keyed by discrepancy ID when reachable, or None on error/unconfigured.
    """
    url = str(api_url or "").strip()
    if not url:
        return None
    try:
        import requests
    except ImportError:
        return None

    params = {"action": "list"}
    if api_token:
        params["token"] = api_token
    try:
        resp = requests.get(url, params=params, timeout=timeout)
        if resp.status_code != 200:
            print(f"Warning: Intentional Differences API returned HTTP {resp.status_code}.")
            return None
        payload = resp.json()
    except Exception as exc:
        print(f"Warning: Could not reach Intentional Differences API: {exc}")
        return None

    raw_items = None
    if isinstance(payload, dict):
        if isinstance(payload.get("items"), dict):
            return {str(k): dict(v) for k, v in payload["items"].items() if k and isinstance(v, dict)}
        if isinstance(payload.get("items"), list):
            raw_items = payload["items"]
        elif isinstance(payload.get("intentional"), dict):
            return {str(k): dict(v) for k, v in payload["intentional"].items() if k and isinstance(v, dict)}
        elif isinstance(payload.get("intentional"), list):
            raw_items = payload["intentional"]
    elif isinstance(payload, list):
        raw_items = payload

    if raw_items is None:
        return {}

    result: Dict[str, dict] = {}
    for entry in raw_items:
        if isinstance(entry, str) and entry.strip():
            result[entry.strip()] = {"id": entry.strip(), "action": INTENTIONAL_ACTION, "intentional": True}
        elif isinstance(entry, dict) and entry.get("id"):
            disc_id = str(entry["id"]).strip()
            action_val = normalize_parity_action(entry)
            if action_val:
                rec = dict(entry, id=disc_id, action=action_val, intentional=(action_val == INTENTIONAL_ACTION))
                result[disc_id] = rec
    return result


def sync_intentional_state(
    state: dict,
    api_url: Optional[str] = None,
    api_token: Optional[str] = None,
) -> Dict[str, dict]:
    """Pull remote Actions / Intentional Differences into ``state['actions']`` and
    ``state['intentional']`` when configured.

    Returns the dict of items marked as Intentional Differences.
    """
    remote = fetch_remote_intentional_state(api_url, api_token=api_token)
    if remote is None:
        merged_actions: Dict[str, dict] = {}
        for disc_id, info in (state.get("intentional") or {}).items():
            if not disc_id or not isinstance(info, dict):
                continue
            action_val = normalize_parity_action(info)
            if action_val:
                merged_actions[disc_id] = dict(info, id=disc_id, action=action_val, intentional=(action_val == INTENTIONAL_ACTION))
        for disc_id, info in (state.get("actions") or {}).items():
            if not disc_id or not isinstance(info, dict):
                continue
            action_val = normalize_parity_action(info)
            if action_val:
                merged_actions[disc_id] = dict(info, id=disc_id, action=action_val, intentional=(action_val == INTENTIONAL_ACTION))
        state["actions"] = merged_actions
        state["intentional"] = {
            k: v for k, v in merged_actions.items() if v.get("action") == INTENTIONAL_ACTION
        }
        return dict(state["intentional"])

    merged_actions = {}
    prev_actions = dict(state.get("intentional") or {})
    prev_actions.update(state.get("actions") or {})
    for disc_id, info in remote.items():
        if not isinstance(info, dict):
            continue
        action_val = normalize_parity_action(info)
        if not action_val:
            continue
        base = dict(prev_actions.get(disc_id) or {})
        base.update(info)
        base["id"] = disc_id
        base["action"] = action_val
        base["intentional"] = action_val == INTENTIONAL_ACTION
        merged_actions[disc_id] = base
    state["actions"] = merged_actions
    state["intentional"] = {
        k: v for k, v in merged_actions.items() if v.get("action") == INTENTIONAL_ACTION
    }
    return dict(state["intentional"])


def _collect_course_parity_snapshot(
    en_code: str,
    parity: dict,
    intentional_ids: set,
    designers: Iterable[str],
    programs: Iterable[str],
) -> dict:
    """Extract normalized open vs intentional ID sets and display metadata for one course."""
    open_ids: List[str] = []
    intentional_present: List[str] = []
    items_meta: Dict[str, dict] = {}
    seen = set()

    def _record_item(
        disc_id: str,
        *,
        section: str,
        category: str,
        en_title: str,
        pt_title: str,
        en_url: str,
        pt_url: str,
        location: str,
        discrepancy_type: str,
        description: str,
        can_be_intentional: bool,
    ) -> None:
        if not disc_id or disc_id in seen:
            return
        seen.add(disc_id)
        is_int = bool(can_be_intentional and disc_id in intentional_ids)
        if is_int:
            intentional_present.append(disc_id)
        else:
            open_ids.append(disc_id)

        page_title = en_title or pt_title or "Canvas Item"
        items_meta[disc_id] = {
            "id": disc_id,
            "course": en_code,
            "section": section,
            "category": _normalize_category(category),
            "page_title": page_title,
            "en_title": en_title,
            "pt_title": pt_title,
            "en_url": en_url,
            "pt_url": pt_url,
            "location": location,
            "discrepancy_type": discrepancy_type,
            "description": description,
        }

    for row in (parity.get("page_rows") or []):
        status = str(row.get("status") or "aligned")
        category = _normalize_category(row.get("category", "page"))
        en_t = str(row.get("en_title") or "")
        pt_t = str(row.get("pt_title") or "")
        en_u = str(row.get("en_url") or "")
        pt_u = str(row.get("pt_url") or "")
        discrepancies = row.get("discrepancies") or []

        if status == "missing_pt":
            _record_item(
                str(row.get("id") or ""),
                section="missing_pt",
                category=category,
                en_title=en_t,
                pt_title="",
                en_url=en_u,
                pt_url="",
                location="",
                discrepancy_type="Missing in Portuguese",
                description=str(row.get("detail") or "Added missing Portuguese item."),
                can_be_intentional=True,
            )
        elif status == "extra_pt":
            _record_item(
                str(row.get("id") or ""),
                section="extra_pt",
                category=category,
                en_title="",
                pt_title=pt_t,
                en_url="",
                pt_url=pt_u,
                location="",
                discrepancy_type="Extra in Portuguese",
                description=str(row.get("detail") or "Resolved extra Portuguese item."),
                can_be_intentional=True,
            )
        elif status == "drift" or discrepancies:
            if discrepancies:
                for disc in discrepancies:
                    _record_item(
                        str(disc.get("id") or ""),
                        section="drift",
                        category=category,
                        en_title=en_t,
                        pt_title=pt_t,
                        en_url=en_u,
                        pt_url=pt_u,
                        location=str(disc.get("location") or ""),
                        discrepancy_type=str(disc.get("discrepancy_type") or "Different Content"),
                        description=str(disc.get("description") or "Content discrepancy resolved."),
                        can_be_intentional=True,
                    )
            else:
                _record_item(
                    str(row.get("id") or ""),
                    section="drift",
                    category=category,
                    en_title=en_t,
                    pt_title=pt_t,
                    en_url=en_u,
                    pt_url=pt_u,
                    location="",
                    discrepancy_type="Different Content",
                    description=str(row.get("detail") or "Content discrepancy resolved."),
                    can_be_intentional=True,
                )

    for item in (parity.get("items_without_translation_id") or []):
        lang = str(item.get("language") or "EN").upper()
        title = str(item.get("title") or "")
        url = str(item.get("url") or "")
        cat = _normalize_category(item.get("category", "page"))
        _record_item(
            str(item.get("id") or ""),
            section="no_tid",
            category=cat,
            en_title=title if lang == "EN" else "",
            pt_title=title if lang == "PT" else "",
            en_url=url if lang == "EN" else "",
            pt_url=url if lang == "PT" else "",
            location="",
            discrepancy_type="Without Translation ID",
            description=f"Added Translation ID to {lang} {cat.replace('_', ' ')}.",
            can_be_intentional=False,
        )

    return {
        "en_code": en_code,
        "designers": sorted({str(d).strip() for d in designers if str(d).strip()}),
        "programs": list(dict.fromkeys(str(p).strip() for p in programs if str(p).strip())),
        "open_ids": open_ids,
        "intentional_ids": intentional_present,
        "items": items_meta,
    }


def load_previous_parity_snapshot(root_dir: str, current_report_date: str) -> Optional[dict]:
    """Load the newest saved weekly parity snapshot strictly older than ``current_report_date``."""
    hist_dir = os.path.join(root_dir, HISTORY_REL_DIR)
    if not os.path.isdir(hist_dir):
        return None
    curr_iso = str(current_report_date)[:10]
    candidates = []
    for name in os.listdir(hist_dir):
        m = SNAPSHOT_FILENAME_RE.match(name)
        if m and m.group(1) < curr_iso:
            candidates.append((m.group(1), os.path.join(hist_dir, name)))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    _, prev_path = candidates[0]
    try:
        with open(prev_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def save_weekly_parity_snapshot(root_dir: str, report_date: str, snapshot: dict) -> str:
    date_iso = str(report_date)[:10]
    path = os.path.join(root_dir, HISTORY_REL_DIR, f"{date_iso}.json")
    _atomic_write_json(path, snapshot)
    return path


def _format_fixed_change_text(item: dict) -> str:
    loc = str(item.get("location") or "").strip()
    desc = str(item.get("description") or "").strip()
    d_type = str(item.get("discrepancy_type") or "").strip()
    if loc and desc:
        return f"{loc}: {desc}"
    if desc:
        return desc
    if d_type:
        return f"{d_type} resolved"
    return "Discrepancy resolved"


def compute_weekly_fixed_summary(
    previous_snapshot: Optional[dict],
    current_snapshot: dict,
    intentional_map: Optional[Dict[str, dict]] = None,
) -> dict:
    """Compare previous week's open IDs against current week's open IDs.

    Only compares courses present in BOTH weeks so skipped or replacement-week
    courses never inflate fixed counts. Items newly marked as Intentional count
    as fixed in the week they transition from open -> intentional, and are not
    re-counted in subsequent weeks because they are no longer in ``open_ids``.
    """
    intentional_ids = set((intentional_map or {}).keys())
    if not previous_snapshot or not isinstance(previous_snapshot.get("courses"), dict):
        return {
            "has_baseline": False,
            "previous_report_date": None,
            "report_date": current_snapshot.get("report_date"),
            "fixed_count": 0,
            "fixed_items": [],
        }

    prev_courses = previous_snapshot.get("courses") or {}
    curr_courses = current_snapshot.get("courses") or {}
    fixed_items: List[dict] = []

    for course_code in sorted(set(prev_courses.keys()) & set(curr_courses.keys())):
        prev_c = prev_courses[course_code] or {}
        curr_c = curr_courses[course_code] or {}
        prev_open = list(prev_c.get("open_ids") or [])
        curr_open_set = set(curr_c.get("open_ids") or [])
        curr_intentional_set = set(curr_c.get("intentional_ids") or []) | intentional_ids
        prev_items = prev_c.get("items") or {}
        curr_items = curr_c.get("items") or {}

        designers = curr_c.get("designers") or prev_c.get("designers") or []
        programs = curr_c.get("programs") or prev_c.get("programs") or []

        for disc_id in prev_open:
            if disc_id in curr_open_set:
                continue
            meta = prev_items.get(disc_id) or curr_items.get(disc_id) or {}
            is_intentional = disc_id in curr_intentional_set
            fixed_items.append({
                "id": disc_id,
                "course": course_code,
                "page_title": str(meta.get("page_title") or meta.get("en_title") or meta.get("pt_title") or "Canvas Item"),
                "en_title": str(meta.get("en_title") or ""),
                "pt_title": str(meta.get("pt_title") or ""),
                "en_url": str(meta.get("en_url") or ""),
                "pt_url": str(meta.get("pt_url") or ""),
                "section": str(meta.get("section") or ""),
                "category": str(meta.get("category") or "page"),
                "change_fixed": _format_fixed_change_text(meta),
                "resolution": "intentional" if is_intentional else "resolved",
                "designers": list(designers),
                "programs": list(programs),
            })

    return {
        "has_baseline": True,
        "previous_report_date": previous_snapshot.get("report_date"),
        "report_date": current_snapshot.get("report_date"),
        "fixed_count": len(fixed_items),
        "fixed_items": fixed_items,
    }


def apply_parity_tracking(
    root_dir: str,
    courses_data: list,
    report_date: str,
    *,
    state: Optional[dict] = None,
    api_url: Optional[str] = None,
    api_token: Optional[str] = None,
    save_state: bool = True,
) -> dict:
    """Assign persistent IDs, merge Intentional Differences, save this week's
    parity snapshot, and return the weekly fixed summary payload for the report."""
    date_iso = str(report_date)[:10]
    active_state = state if state is not None else load_parity_state(root_dir)
    intentional_map = sync_intentional_state(active_state, api_url=api_url, api_token=api_token)
    intentional_ids = set(intentional_map.keys())

    # Deduplicate EN/PT rows to one canonical parity dict per course pair
    pair_records: Dict[str, dict] = {}
    for course in courses_data:
        parity = course.get("en_pt_parity")
        if not parity or parity.get("matching_mode") not in {"translation_id", "mixed"}:
            continue
        en_code = str(parity.get("en_code") or str(course.get("course_name", "")).removesuffix("-PT")).strip().upper()
        rec = pair_records.setdefault(
            en_code,
            {"parity": parity, "designers": set(), "programs": []},
        )
        if course.get("designer"):
            rec["designers"].add(str(course["designer"]))
        for p in (course.get("programs") or []):
            p_str = str(p).strip()
            if p_str and p_str not in rec["programs"]:
                rec["programs"].append(p_str)

    # Assign stable IDs + attach saved action / intentional flags for SSR
    actions_map = dict(active_state.get("actions") or {})
    snapshot_courses: Dict[str, dict] = {}
    for en_code in sorted(pair_records.keys()):
        rec = pair_records[en_code]
        parity = rec["parity"]
        assign_parity_ids(parity, active_state, report_date=date_iso)
        for row in (parity.get("page_rows") or []):
            status = str(row.get("status") or "aligned")
            discrepancies = row.get("discrepancies") or []
            if discrepancies:
                for disc in discrepancies:
                    d_id = str(disc.get("id") or "")
                    act = normalize_parity_action(actions_map.get(d_id))
                    disc["action"] = act
                    disc["intentional"] = bool(act == INTENTIONAL_ACTION or d_id in intentional_ids)
            elif status in {"missing_pt", "extra_pt", "drift"}:
                r_id = str(row.get("id") or "")
                act = normalize_parity_action(actions_map.get(r_id))
                row["action"] = act
                row["intentional"] = bool(act == INTENTIONAL_ACTION or r_id in intentional_ids)
        for hl in (parity.get("highlights") or []):
            h_id = str(hl.get("id") or "")
            act = normalize_parity_action(actions_map.get(h_id))
            hl["action"] = act
            hl["intentional"] = bool(act == INTENTIONAL_ACTION or h_id in intentional_ids)

        snapshot_courses[en_code] = _collect_course_parity_snapshot(
            en_code,
            parity,
            intentional_ids,
            rec["designers"],
            rec["programs"],
        )

    current_snapshot = {
        "report_date": date_iso,
        "courses": snapshot_courses,
    }
    previous_snapshot = load_previous_parity_snapshot(root_dir, date_iso)
    fixed_summary = compute_weekly_fixed_summary(
        previous_snapshot,
        current_snapshot,
        intentional_map=intentional_map,
    )

    state_path = None
    snapshot_path = None
    if save_state:
        state_path = save_parity_state(root_dir, active_state)
        snapshot_path = save_weekly_parity_snapshot(root_dir, date_iso, current_snapshot)

    return {
        "fixed_summary": fixed_summary,
        "intentional_ids": sorted(intentional_ids),
        "intentional_map": intentional_map,
        "state_path": state_path,
        "snapshot_path": snapshot_path,
    }
