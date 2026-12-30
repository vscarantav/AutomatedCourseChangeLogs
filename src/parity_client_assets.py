"""Client-side JavaScript runtime for the Language Parity Audit tab.

Provides:
  1. Immediate movement of "Different Content" discrepancies to/from
     "Intentional Differences" with live counter recalculation.
  2. Shared persistence sync (Google Apps Script Web App via CORS-safe
     text/plain JSON POST + GET list, plus localStorage offline fallback).
  3. Weekly "Congratulations! This week you fixed X issues." banner and
     minimalistic Fixed Issues modal table.
  4. Zero-dependency pure-JS OOXML (.xlsx) multi-tab workbook export per course.
"""

from __future__ import annotations

import json


PARITY_CLIENT_JS_TEMPLATE = r"""
(function() {
    const PARITY_DATA = __PARITY_DATA__;
    const PARITY_FIXED_SUMMARY = __PARITY_FIXED_SUMMARY__;
    const PARITY_REPORT_DATE = __PARITY_REPORT_DATE__;
    const PARITY_API_URL = __PARITY_API_URL__;
    const PARITY_API_TOKEN = __PARITY_API_TOKEN__;
    const LOCAL_STORAGE_KEY = 'acc_parity_actions_v2';
    const LEGACY_STORAGE_KEY = 'acc_parity_intentional_v1';
    const INTENTIONAL_ACTION = 'Intentional difference, keep as is';
    const OTHER_ACTION = 'Other';
    const ACTION_OPTIONS = {
        missing_pt: [
            'Add to Portuguese',
            'Remove from English',
            INTENTIONAL_ACTION,
            OTHER_ACTION
        ],
        extra_pt: [
            'Add to English',
            'Remove from Portuguese',
            INTENTIONAL_ACTION,
            OTHER_ACTION
        ],
        drift: [
            INTENTIONAL_ACTION,
            'Fix Portuguese to match English',
            'Fix English to match Portuguese',
            OTHER_ACTION
        ]
    };
    const LEGACY_ACTION_ALIASES = {
        'Remove from PT': 'Remove from Portuguese',
        'Fix PT to match EN': 'Fix Portuguese to match English',
        'Fix EN to match PT': 'Fix English to match Portuguese'
    };
    const SOURCE_SECTION_LABELS = {
        missing_pt: 'Missing in Portuguese',
        extra_pt: 'Extra in Portuguese',
        drift: 'Different Content'
    };

    const actionMap = {};
    const initialIntentionalIds = new Set();
    let toastTimer = null;

    function escHtml(str) {
        return String(str == null ? '' : str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function safeHttpUrl(url) {
        const s = String(url || '').trim();
        if (/^https?:\/\/\S+/i.test(s)) return s;
        return '';
    }

    function categoryLabel(cat) {
        const map = {
            page: 'Page',
            syllabus: 'Syllabus',
            assignment: 'Assignment',
            discussion: 'Discussion',
            quiz: 'Quiz',
            question_bank: 'Question Bank',
            rubric: 'Rubric'
        };
        const k = String(cat || 'page').toLowerCase();
        return map[k] || k.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
    }

    function discrepancyBadgeHtml(dtype) {
        const label = String(dtype || 'Different Content').trim();
        const clsMap = {
            'Missing': 'parity-disc-missing',
            'Extra': 'parity-disc-extra',
            'Different Content': 'parity-disc-different-content',
            'Different Order': 'parity-disc-different-order'
        };
        const cls = clsMap[label] || 'parity-disc-different-content';
        return `<span class="parity-disc-pill ${cls}">${escHtml(label)}</span>`;
    }

    function locationCellHtml(enTitle, ptTitle, enUrl, ptUrl) {
        const sEnUrl = safeHttpUrl(enUrl);
        const sPtUrl = safeHttpUrl(ptUrl);
        const enLabel = escHtml(enTitle || 'English Page');
        const ptLabel = escHtml(ptTitle || 'Portuguese Page');
        const parts = [];
        if (enTitle || sEnUrl) {
            const enLink = sEnUrl
                ? `<a class="parity-loc-link" href="${escHtml(sEnUrl)}" target="_blank" rel="noopener noreferrer" title="Open canonical EN item in Canvas">${enLabel} <span aria-hidden="true">&#8599;</span></a>`
                : `<strong>${enLabel}</strong>`;
            parts.push(`<div class="parity-loc-lang-row"><span class="parity-lang-tag">EN</span>${enLink}</div>`);
        }
        if (ptTitle || sPtUrl) {
            const ptLink = sPtUrl
                ? `<a class="parity-loc-link" href="${escHtml(sPtUrl)}" target="_blank" rel="noopener noreferrer" title="Open Portuguese item in Canvas">${ptLabel} <span aria-hidden="true">&#8599;</span></a>`
                : `<strong>${ptLabel}</strong>`;
            parts.push(`<div class="parity-loc-lang-row"><span class="parity-lang-tag parity-lang-pt">PT</span>${ptLink}</div>`);
        }
        return parts.join('') || '<strong>Canvas Item</strong>';
    }

    function showSyncToast(message) {
        let el = document.getElementById('parity-sync-toast');
        if (!el) {
            el = document.createElement('div');
            el.id = 'parity-sync-toast';
            el.className = 'parity-sync-toast';
            el.setAttribute('role', 'status');
            el.setAttribute('aria-live', 'polite');
            document.body.appendChild(el);
        }
        el.textContent = message;
        el.classList.add('is-visible');
        if (toastTimer) clearTimeout(toastTimer);
        toastTimer = setTimeout(() => el.classList.remove('is-visible'), 2400);
    }

    function normalizeAction(entry) {
        if (!entry || typeof entry !== 'object') return '';
        const raw = String(entry.action || '').trim();
        if (raw) return LEGACY_ACTION_ALIASES[raw] || raw;
        if (entry.intentional) return INTENTIONAL_ACTION;
        return '';
    }

    function loadLocalActions() {
        const merged = {};
        try {
            const legacyRaw = window.localStorage.getItem(LEGACY_STORAGE_KEY);
            if (legacyRaw) {
                const legacy = JSON.parse(legacyRaw);
                if (legacy && typeof legacy === 'object') {
                    Object.keys(legacy).forEach(id => {
                        const act = normalizeAction(legacy[id]);
                        if (act) {
                            merged[id] = Object.assign({ id: id }, legacy[id], {
                                action: act,
                                intentional: act === INTENTIONAL_ACTION
                            });
                        }
                    });
                }
            }
        } catch (_) {
            // Ignore legacy parse errors
        }
        try {
            const raw = window.localStorage.getItem(LOCAL_STORAGE_KEY);
            if (raw) {
                const parsed = JSON.parse(raw);
                if (parsed && typeof parsed === 'object') {
                    Object.keys(parsed).forEach(id => {
                        const act = normalizeAction(parsed[id]);
                        if (act) {
                            merged[id] = Object.assign({ id: id }, parsed[id], {
                                action: act,
                                intentional: act === INTENTIONAL_ACTION
                            });
                        } else {
                            delete merged[id];
                        }
                    });
                }
            }
        } catch (_) {
            // Ignore storage errors
        }
        return merged;
    }

    function saveLocalActions() {
        try {
            window.localStorage.setItem(LOCAL_STORAGE_KEY, JSON.stringify(actionMap));
        } catch (_) {
            // Ignore storage quota or private-browsing errors
        }
    }

    function allCourseActionableItems(cdata) {
        if (!cdata) return [];
        const out = [];
        (cdata.missing_items || []).forEach(item => {
            out.push(Object.assign({ source_section: 'missing_pt' }, item));
        });
        (cdata.extra_items || []).forEach(item => {
            out.push(Object.assign({ source_section: 'extra_pt' }, item));
        });
        (cdata.diff_items || []).forEach(item => {
            out.push(Object.assign({ source_section: 'drift' }, item));
        });
        return out;
    }

    function seedInitialActionState() {
        // 1. Seed from server-rendered PARITY_DATA across Missing, Extra, and Different Content
        Object.keys(PARITY_DATA || {}).forEach(code => {
            const cdata = PARITY_DATA[code];
            allCourseActionableItems(cdata).forEach(item => {
                const act = normalizeAction(item);
                if (act) {
                    actionMap[item.id] = {
                        id: item.id,
                        course: code,
                        source_section: item.source_section || 'drift',
                        page_title: item.en_title || item.pt_title || 'Canvas Item',
                        location: item.location || '',
                        discrepancy_type: item.discrepancy_type || 'Different Content',
                        description: item.description || item.detail || '',
                        action: act,
                        intentional: act === INTENTIONAL_ACTION
                    };
                    if (act === INTENTIONAL_ACTION) {
                        initialIntentionalIds.add(item.id);
                    }
                }
            });
        });

        // 2. When no remote backend is configured yet, also restore localStorage selections
        if (!PARITY_API_URL) {
            const local = loadLocalActions();
            Object.keys(local).forEach(id => {
                if (local[id] && local[id].action) {
                    actionMap[id] = local[id];
                }
            });
        }
    }

    function isOtherAction(val) {
        const s = String(val || '').trim();
        return s === OTHER_ACTION || s.indexOf(`${OTHER_ACTION}:`) === 0;
    }

    function extractOtherInstructions(val) {
        const s = String(val || '').trim();
        if (s.indexOf(`${OTHER_ACTION}:`) === 0) {
            return s.slice(OTHER_ACTION.length + 1).trim();
        }
        return '';
    }

    function getAction(discId) {
        return (discId && actionMap[discId] && actionMap[discId].action) ? actionMap[discId].action : '';
    }

    function isIntentional(discId) {
        return getAction(discId) === INTENTIONAL_ACTION;
    }

    function buildActionSelectHtml(courseCode, discId, sourceSection, selectedAction) {
        const opts = ACTION_OPTIONS[sourceSection] || [];
        if (!opts.length) return '';
        const selected = String(selectedAction || '').trim();
        const isOther = isOtherAction(selected);
        const selectVal = isOther ? OTHER_ACTION : selected;
        const optsHtml = [`<option value=""${selectVal ? '' : ' selected'}>Select action\u2026</option>`]
            .concat(opts.map(opt =>
                `<option value="${escHtml(opt)}"${selectVal === opt ? ' selected' : ''}>${escHtml(opt)}</option>`
            )).join('');
        const courseArg = escHtml(JSON.stringify(courseCode));
        const discArg = escHtml(JSON.stringify(discId));
        let otherSavedHtml = '';
        if (isOther) {
            const instr = extractOtherInstructions(selected);
            if (instr) {
                otherSavedHtml = `<div class="parity-other-saved">`
                    + `<div class="parity-other-saved-label">Instructions</div>`
                    + `<div class="parity-other-saved-text">${escHtml(instr)}</div>`
                    + `<button type="button" class="parity-other-edit-btn" onclick="window.editParityOtherAction(this, ${courseArg}, ${discArg})">Edit</button>`
                    + `</div>`;
            }
        }
        return `<div class="parity-action-control" data-disc-id="${escHtml(discId)}">`
            + `<select class="parity-action-select" aria-label="Select action" onchange="window.onParityActionChange(this, ${courseArg}, ${discArg})">${optsHtml}</select>`
            + otherSavedHtml
            + `</div>`;
    }

    function buildMissingOrExtraSectionHtml(courseCode, items, sectionKind) {
        const isMissing = sectionKind === 'missing_pt';
        if (!items.length) {
            return isMissing
                ? '<p class="parity-section-empty">No canonical English items are missing in Portuguese.</p>'
                : '<p class="parity-section-empty">No unmatched Portuguese-only items found.</p>';
        }
        return items.map(item => {
            const catBadge = `<span class="parity-cat-chip">${escHtml(categoryLabel(item.category))}</span>`;
            const title = isMissing ? (item.en_title || '\u2014') : (item.pt_title || '\u2014');
            const pill = isMissing
                ? '<span class="parity-status-pill parity-status-missing_pt">Missing in PT</span>'
                : '<span class="parity-status-pill parity-status-extra_pt">Extra in PT</span>';
            const locHtml = isMissing
                ? locationCellHtml(item.en_title, '', item.en_url, '')
                : locationCellHtml('', item.pt_title, '', item.pt_url);
            const detailTxt = escHtml(item.detail || (isMissing ? 'EN item is missing in PT.' : 'PT item has no EN counterpart.'));
            const colorStyle = isMissing ? 'color: var(--audit-red); font-size: 0.88rem;' : 'color: var(--audit-navy-2); font-size: 0.88rem;';
            const selectHtml = buildActionSelectHtml(courseCode, item.id, sectionKind, getAction(item.id));
            const pageKey = item.id || title;
            return `<details class="parity-page-qa-item">`
                + `<summary data-page-key="${escHtml(pageKey)}" data-disc-id="${escHtml(item.id)}">`
                + `<span class="parity-page-qa-title">${catBadge}<strong>${escHtml(title)}</strong></span>${pill}</summary>`
                + `<div class="parity-page-qa-body">`
                + `<div class="parity-item-detail-row" data-disc-id="${escHtml(item.id)}" style="${colorStyle}">`
                + `<div class="parity-item-detail-main">${locHtml}<div style="margin-top: 4px;">${detailTxt}</div></div>`
                + `<div class="parity-action-inline"><span class="parity-action-label">Action</span>${selectHtml}</div>`
                + `</div></div></details>`;
        }).join('');
    }

    function buildDiffSectionHtml(courseCode, openDiffItems) {
        if (!openDiffItems.length) {
            return '<p class="parity-section-empty">No content discrepancies found across matched items.</p>';
        }
        // Group by page_key preserving order
        const groups = [];
        const byKey = {};
        openDiffItems.forEach(item => {
            const key = item.page_key || item.id;
            if (!byKey[key]) {
                byKey[key] = { meta: item, rows: [] };
                groups.push(byKey[key]);
            }
            byKey[key].rows.push(item);
        });

        return groups.map(grp => {
            const m = grp.meta;
            const catBadge = `<span class="parity-cat-chip">${escHtml(categoryLabel(m.category))}</span>`;
            const enT = escHtml(m.en_title || '\u2014');
            const ptT = escHtml(m.pt_title || '\u2014');
            const titleHtml = `${catBadge}<strong>${enT}</strong><span style="color: var(--text-muted);">&rarr;</span><span>${ptT}</span>`;
            const hasTableRows = grp.rows.some(r => r.has_table_detail);

            let pillHtml = '';
            let bodyHtml = '';
            if (hasTableRows) {
                const cnt = grp.rows.length;
                pillHtml = `<span class="parity-status-pill parity-status-drift">${cnt} Discrepanc${cnt === 1 ? 'y' : 'ies'}</span>`;
                const mergedLoc = locationCellHtml(m.en_title, m.pt_title, m.en_url, m.pt_url);
                const rowspanAttr = cnt > 1 ? ` rowspan="${cnt}"` : '';
                const trs = grp.rows.map((d, idx) => {
                    const locTd = idx === 0 ? `<td class="parity-location-merged"${rowspanAttr}>${mergedLoc}</td>` : '';
                    const subLoc = escHtml(d.location || '');
                    const desc = escHtml(d.description || '');
                    const descCell = subLoc ? `<div class="parity-row-element">${subLoc}</div><div>${desc}</div>` : desc;
                    const selectHtml = buildActionSelectHtml(courseCode, d.id, 'drift', getAction(d.id));
                    return `<tr data-disc-id="${escHtml(d.id)}">`
                        + locTd
                        + `<td class="parity-snippet">${escHtml(d.english || '[N/A]')}</td>`
                        + `<td class="parity-snippet">${escHtml(d.portuguese || '[N/A]')}</td>`
                        + `<td>${discrepancyBadgeHtml(d.discrepancy_type)}</td>`
                        + `<td>${descCell}</td>`
                        + `<td class="parity-action-cell">${selectHtml}</td>`
                        + `</tr>`;
                }).join('');
                bodyHtml = `<div class="parity-table-wrap"><table class="parity-table"><thead><tr><th>Location</th><th>English (Canon)</th><th>Portuguese (Translated)</th><th>Discrepancy Type</th><th>Description</th><th>Action</th></tr></thead><tbody>${trs}</tbody></table></div>`;
            } else {
                const d = grp.rows[0];
                pillHtml = `<span class="parity-status-pill parity-status-drift">Different Content</span>`;
                const locHtml = locationCellHtml(d.en_title, d.pt_title, d.en_url, d.pt_url);
                const selectHtml = buildActionSelectHtml(courseCode, d.id, 'drift', getAction(d.id));
                bodyHtml = `<div class="parity-item-detail-row" data-disc-id="${escHtml(d.id)}" style="font-size: 0.88rem;">`
                    + `<div class="parity-item-detail-main">${locHtml}<div style="margin-top: 6px;">${escHtml(d.description || d.detail || 'Content differs between EN and PT.')}</div></div>`
                    + `<div class="parity-action-inline"><span class="parity-action-label">Action</span>${selectHtml}</div>`
                    + `</div>`;
            }

            return `<details class="parity-page-qa-item">`
                + `<summary data-page-key="${escHtml(m.page_key || m.id)}"><span class="parity-page-qa-title">${titleHtml}</span>${pillHtml}</summary>`
                + `<div class="parity-page-qa-body">${bodyHtml}</div>`
                + `</details>`;
        }).join('');
    }

    function buildActionedSectionHtml(courseCode, items, emptyMsg) {
        if (!items.length) {
            return `<p class="parity-section-empty">${escHtml(emptyMsg)}</p>`;
        }
        const trs = items.map(d => {
            const src = d.source_section || 'drift';
            const catBadge = `<span class="parity-cat-chip">${escHtml(categoryLabel(d.category))}</span>`;
            const locHtml = locationCellHtml(d.en_title, d.pt_title, d.en_url, d.pt_url);
            const subLoc = escHtml(d.location || '');
            const desc = escHtml(d.description || d.detail || '');
            const descCell = subLoc ? `<div class="parity-row-element">${subLoc}</div><div>${desc}</div>` : desc;
            let badgeHtml = discrepancyBadgeHtml(d.discrepancy_type);
            if (src === 'missing_pt') {
                badgeHtml = '<span class="parity-status-pill parity-status-missing_pt">Missing in PT</span>';
            } else if (src === 'extra_pt') {
                badgeHtml = '<span class="parity-status-pill parity-status-extra_pt">Extra in PT</span>';
            }
            const selectHtml = buildActionSelectHtml(courseCode, d.id, src, getAction(d.id));
            return `<tr data-disc-id="${escHtml(d.id)}">`
                + `<td class="parity-location-merged"><div style="margin-bottom: 4px;">${catBadge}</div>${locHtml}</td>`
                + `<td class="parity-snippet">${escHtml(d.english || '[N/A]')}</td>`
                + `<td class="parity-snippet">${escHtml(d.portuguese || '[N/A]')}</td>`
                + `<td>${badgeHtml}</td>`
                + `<td>${descCell}</td>`
                + `<td class="parity-action-cell">${selectHtml}</td>`
                + `</tr>`;
        }).join('');
        return `<div class="parity-table-wrap"><table class="parity-table"><thead><tr><th>Location</th><th>English (Canon)</th><th>Portuguese (Translated)</th><th>Discrepancy Type</th><th>Description</th><th>Action</th></tr></thead><tbody>${trs}</tbody></table></div>`;
    }

    function partitionCourseItems(cdata) {
        const openMissing = [];
        const openExtra = [];
        const openDiff = [];
        const actionItems = [];
        const intentionalItems = [];

        (cdata.missing_items || []).forEach(raw => {
            const item = Object.assign({ source_section: 'missing_pt' }, raw);
            const act = getAction(item.id);
            if (act === INTENTIONAL_ACTION) {
                intentionalItems.push(Object.assign({}, item, { action: act }));
            } else if (act) {
                actionItems.push(Object.assign({}, item, { action: act }));
            } else {
                openMissing.push(item);
            }
        });

        (cdata.extra_items || []).forEach(raw => {
            const item = Object.assign({ source_section: 'extra_pt' }, raw);
            const act = getAction(item.id);
            if (act === INTENTIONAL_ACTION) {
                intentionalItems.push(Object.assign({}, item, { action: act }));
            } else if (act) {
                actionItems.push(Object.assign({}, item, { action: act }));
            } else {
                openExtra.push(item);
            }
        });

        (cdata.diff_items || []).forEach(raw => {
            const item = Object.assign({ source_section: 'drift' }, raw);
            const act = getAction(item.id);
            if (act === INTENTIONAL_ACTION) {
                intentionalItems.push(Object.assign({}, item, { action: act }));
            } else if (act) {
                actionItems.push(Object.assign({}, item, { action: act }));
            } else {
                openDiff.push(item);
            }
        });

        return { openMissing, openExtra, openDiff, actionItems, intentionalItems };
    }

    function updateAccordionSection(card, selector, count, htmlBuilder) {
        const sec = card.querySelector(selector);
        if (!sec) return;
        const openKeys = new Set();
        sec.querySelectorAll('details.parity-page-qa-item[open]').forEach(el => {
            const s = el.querySelector('summary[data-page-key]');
            const k = s && s.getAttribute('data-page-key');
            if (k) openKeys.add(k);
        });
        const body = sec.querySelector('.parity-section-body');
        if (body) {
            body.innerHTML = htmlBuilder();
            body.querySelectorAll('details.parity-page-qa-item').forEach(el => {
                const s = el.querySelector('summary[data-page-key]');
                const k = s && s.getAttribute('data-page-key');
                if (k && openKeys.has(k)) {
                    el.setAttribute('open', '');
                }
            });
        }
        const cntEl = sec.querySelector('.parity-section-count');
        if (cntEl) cntEl.textContent = String(count);
    }

    function rerenderCourseCard(courseCode, pulseTarget) {
        const cdata = PARITY_DATA[courseCode];
        if (!cdata) return;
        const card = document.querySelector(`.parity-course-card[data-course-code="${CSS.escape(courseCode)}"]`);
        if (!card) return;

        const parts = partitionCourseItems(cdata);

        updateAccordionSection(card, '.parity-section-missing', parts.openMissing.length, () =>
            buildMissingOrExtraSectionHtml(courseCode, parts.openMissing, 'missing_pt')
        );
        updateAccordionSection(card, '.parity-section-extra', parts.openExtra.length, () =>
            buildMissingOrExtraSectionHtml(courseCode, parts.openExtra, 'extra_pt')
        );
        updateAccordionSection(card, '.parity-section-diff', parts.openDiff.length, () =>
            buildDiffSectionHtml(courseCode, parts.openDiff)
        );

        const actionsSection = card.querySelector('.parity-section-actions');
        if (actionsSection) {
            const body = actionsSection.querySelector('.parity-section-body');
            if (body) {
                body.innerHTML = buildActionedSectionHtml(courseCode, parts.actionItems, 'No actions have been selected yet.');
            }
            const cntEl = actionsSection.querySelector('.parity-section-count');
            if (cntEl) {
                cntEl.textContent = String(parts.actionItems.length);
                if (pulseTarget === 'actions') {
                    cntEl.classList.add('is-pulsing');
                    setTimeout(() => cntEl.classList.remove('is-pulsing'), 700);
                }
            }
        }

        const intSection = card.querySelector('.parity-section-intentional');
        if (intSection) {
            const body = intSection.querySelector('.parity-section-body');
            if (body) {
                body.innerHTML = buildActionedSectionHtml(courseCode, parts.intentionalItems, 'No differences have been marked as intentional.');
            }
            const cntEl = intSection.querySelector('.parity-section-count');
            if (cntEl) {
                cntEl.textContent = String(parts.intentionalItems.length);
                if (pulseTarget === 'intentional') {
                    cntEl.classList.add('is-pulsing');
                    setTimeout(() => cntEl.classList.remove('is-pulsing'), 700);
                }
            }
        }

        // Recalculate course gap total (open Missing + open Extra + open Diff + No TID + Actions)
        const totalGaps = parts.openMissing.length
            + parts.openExtra.length
            + parts.openDiff.length
            + (cdata.no_tid_items || []).length
            + parts.actionItems.length;
        card.setAttribute('data-parity-gaps', String(totalGaps));

        const badge = card.querySelector('.course-header-meta .parity-badge');
        if (badge) {
            badge.classList.remove('parity-high', 'parity-medium', 'parity-aligned');
            if (totalGaps === 0) {
                badge.classList.add('parity-aligned');
                badge.textContent = 'Aligned';
                card.setAttribute('data-parity-severity', 'aligned');
            } else {
                const origHigh = parseInt(card.getAttribute('data-parity-high'), 10) || 0;
                const sev = origHigh > 0 ? 'high' : 'medium';
                badge.classList.add(sev === 'high' ? 'parity-high' : 'parity-medium');
                badge.textContent = `${totalGaps} gap${totalGaps === 1 ? '' : 's'}`;
                card.setAttribute('data-parity-severity', sev);
            }
        }

        if (typeof window.filterParityCards === 'function') {
            window.filterParityCards();
        } else if (typeof window.filterParityProgram === 'function') {
            window.filterParityProgram();
        }
        refreshParityFixedBanner();
    }

    function getCourseFixedItems(courseCode) {
        const targetCode = String(courseCode || '').trim().toUpperCase();
        const baseItems = Array.isArray(PARITY_FIXED_SUMMARY && PARITY_FIXED_SUMMARY.fixed_items)
            ? PARITY_FIXED_SUMMARY.fixed_items.slice()
            : [];

        const byId = {};
        baseItems.forEach(it => {
            if (targetCode && String(it.course || '').trim().toUpperCase() !== targetCode) return;
            // If an item was only fixed because it was intentional and user just unchecked it, drop it
            if (it.resolution === 'intentional' && !isIntentional(it.id)) return;
            byId[it.id] = it;
        });

        // Include live items marked as intentional during this week's viewing session
        const codes = targetCode ? [targetCode] : Object.keys(PARITY_DATA || {});
        codes.forEach(code => {
            const cdata = (PARITY_DATA || {})[code];
            if (!cdata) return;
            allCourseActionableItems(cdata).forEach(item => {
                if (isIntentional(item.id) && !initialIntentionalIds.has(item.id) && !byId[item.id]) {
                    const loc = item.location ? `${item.location}: ` : '';
                    byId[item.id] = {
                        id: item.id,
                        course: code,
                        page_title: item.en_title || item.pt_title || 'Canvas Item',
                        en_url: item.en_url || '',
                        pt_url: item.pt_url || '',
                        change_fixed: `${loc}${item.description || item.detail || 'Marked as intentional difference.'}`,
                        resolution: 'intentional',
                        designers: cdata.designers || [],
                        programs: cdata.programs || []
                    };
                }
            });
        });

        return Object.values(byId).sort((a, b) =>
            String(a.page_title || '').localeCompare(String(b.page_title || ''))
            || String(a.id || '').localeCompare(String(b.id || ''))
        );
    }

    function refreshParityFixedBanner() {
        document.querySelectorAll('[data-course-fixed-banner]').forEach(banner => {
            const courseCode = banner.getAttribute('data-course-fixed-banner') || '';
            const linkEl = banner.querySelector('.parity-fixed-link');
            const wordEl = banner.querySelector('.parity-fixed-word');
            const items = getCourseFixedItems(courseCode);
            if (!items.length) {
                banner.style.display = 'none';
                return;
            }
            if (linkEl) linkEl.textContent = String(items.length);
            if (wordEl) wordEl.textContent = items.length === 1 ? 'fixed issue' : 'fixed issues';
            banner.style.display = 'flex';
        });
    }

    function openParityFixedModal(evt, courseCode) {
        if (evt) {
            evt.preventDefault();
            evt.stopPropagation();
        }
        const backdrop = document.getElementById('parity-fixed-modal');
        const tbody = document.getElementById('parity-fixed-modal-tbody');
        const titleEl = document.getElementById('parity-fixed-modal-title');
        const subtitle = document.getElementById('parity-fixed-modal-subtitle');
        if (!backdrop || !tbody) return;

        const code = String(courseCode || '').trim().toUpperCase();
        const items = getCourseFixedItems(code);
        if (titleEl) {
            titleEl.textContent = code ? `${code} — Fixed This Week` : 'Fixed This Week';
        }
        if (subtitle) {
            const prevDate = PARITY_FIXED_SUMMARY && PARITY_FIXED_SUMMARY.previous_report_date;
            subtitle.textContent = prevDate
                ? `${items.length} issue${items.length === 1 ? '' : 's'} resolved since ${prevDate}`
                : `${items.length} issue${items.length === 1 ? '' : 's'} fixed this week`;
        }

        if (!items.length) {
            tbody.innerHTML = '<tr><td colspan="2" style="text-align:center;color:var(--audit-muted);padding:20px;">No fixed issues for this course this week.</td></tr>';
        } else {
            tbody.innerHTML = items.map(it => {
                const url = safeHttpUrl(it.en_url) || safeHttpUrl(it.pt_url);
                const pageHtml = url
                    ? `<a class="parity-loc-link" href="${escHtml(url)}" target="_blank" rel="noopener noreferrer">${escHtml(it.page_title || 'Canvas Item')} &#8599;</a>`
                    : `<strong>${escHtml(it.page_title || 'Canvas Item')}</strong>`;
                const badge = it.resolution === 'intentional'
                    ? '<span class="parity-resolution-pill">Intentional</span>'
                    : '';
                return `<tr data-disc-id="${escHtml(it.id)}">`
                    + `<td>${pageHtml}</td>`
                    + `<td>${escHtml(it.change_fixed || '')}${badge}</td>`
                    + `</tr>`;
            }).join('');
        }

        backdrop.classList.add('is-open');
        backdrop.setAttribute('aria-hidden', 'false');
    }

    function closeParityFixedModal() {
        const backdrop = document.getElementById('parity-fixed-modal');
        if (!backdrop) return;
        backdrop.classList.remove('is-open');
        backdrop.setAttribute('aria-hidden', 'true');
    }

    function persistActionRemote(payload) {
        const destLabel = payload.action === INTENTIONAL_ACTION
            ? 'Intentional Differences'
            : (payload.action ? 'Actions' : (SOURCE_SECTION_LABELS[payload.source_section] || 'original section'));
        if (!PARITY_API_URL) {
            showSyncToast(payload.action ? `Moved to ${destLabel} (saved locally)` : `Moved back to ${destLabel}`);
            return;
        }
        const body = Object.assign({}, payload);
        if (PARITY_API_TOKEN) body.token = PARITY_API_TOKEN;
        fetch(PARITY_API_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'text/plain;charset=utf-8' },
            body: JSON.stringify(body)
        })
            .then(r => r.json())
            .then(res => {
                if (res && res.ok) {
                    showSyncToast(payload.action ? `Saved to ${destLabel}` : `Cleared action — moved back to ${destLabel}`);
                } else {
                    showSyncToast('Saved locally (remote sync warning)');
                }
            })
            .catch(() => {
                showSyncToast('Saved locally (offline — sync retry next visit)');
            });
    }

    function setParityAction(courseCode, discId, actionValue) {
        const cdata = PARITY_DATA[courseCode];
        if (!cdata) return;
        const item = allCourseActionableItems(cdata).find(d => d.id === discId);
        if (!item) return;

        const cleanAction = String(actionValue || '').trim();
        const isInt = cleanAction === INTENTIONAL_ACTION;
        const payload = {
            id: discId,
            course: courseCode,
            source_section: item.source_section || 'drift',
            page_title: item.en_title || item.pt_title || 'Canvas Item',
            location: item.location || '',
            discrepancy_type: item.discrepancy_type || 'Different Content',
            description: item.description || item.detail || '',
            action: cleanAction,
            intentional: isInt,
            marked_at: new Date().toISOString(),
            report_date: PARITY_REPORT_DATE
        };

        if (cleanAction) {
            actionMap[discId] = payload;
        } else {
            delete actionMap[discId];
        }
        saveLocalActions();
        const pulseTarget = isInt ? 'intentional' : (cleanAction ? 'actions' : '');
        rerenderCourseCard(courseCode, pulseTarget);
        persistActionRemote(payload);
    }

    function openParityOtherBox(controlEl, courseCode, discId) {
        if (!controlEl) return;
        const existingSaved = controlEl.querySelector('.parity-other-saved');
        if (existingSaved) existingSaved.style.display = 'none';
        let box = controlEl.querySelector('.parity-other-box');
        if (!box) {
            box = document.createElement('div');
            box.className = 'parity-other-box';
            const courseArg = escHtml(JSON.stringify(courseCode));
            const discArg = escHtml(JSON.stringify(discId));
            box.innerHTML = `<label class="parity-other-label">Instructions</label>`
                + `<textarea class="parity-other-input" rows="2" placeholder="Enter instructions\u2026"></textarea>`
                + `<div class="parity-other-actions">`
                + `<button type="button" class="parity-other-save-btn" onclick="window.saveParityOtherAction(this, ${courseArg}, ${discArg})">Save Decision</button>`
                + `<button type="button" class="parity-other-cancel-btn" onclick="window.cancelParityOtherAction(this, ${courseArg}, ${discArg})">Cancel</button>`
                + `</div>`;
            controlEl.appendChild(box);
        }
        const input = box.querySelector('.parity-other-input');
        if (input) {
            input.value = extractOtherInstructions(getAction(discId));
            input.focus();
        }
    }

    function onParityActionChange(selectEl, courseCode, discId) {
        const val = String((selectEl && selectEl.value) || '').trim();
        const controlEl = selectEl && selectEl.closest ? selectEl.closest('.parity-action-control') : null;
        if (val === OTHER_ACTION) {
            openParityOtherBox(controlEl, courseCode, discId);
            return;
        }
        if (controlEl) {
            const box = controlEl.querySelector('.parity-other-box');
            if (box) box.remove();
        }
        setParityAction(courseCode, discId, val);
    }

    function editParityOtherAction(btnEl, courseCode, discId) {
        const controlEl = btnEl && btnEl.closest ? btnEl.closest('.parity-action-control') : null;
        openParityOtherBox(controlEl, courseCode, discId);
    }

    function saveParityOtherAction(btnEl, courseCode, discId) {
        const controlEl = btnEl && btnEl.closest ? btnEl.closest('.parity-action-control') : null;
        const input = controlEl ? controlEl.querySelector('.parity-other-input') : null;
        const instr = String((input && input.value) || '').trim();
        if (!instr) {
            showSyncToast('Please enter instructions before saving.');
            if (input) input.focus();
            return;
        }
        setParityAction(courseCode, discId, `${OTHER_ACTION}: ${instr}`);
    }

    function cancelParityOtherAction(btnEl, courseCode, discId) {
        const controlEl = btnEl && btnEl.closest ? btnEl.closest('.parity-action-control') : null;
        if (!controlEl) return;
        const box = controlEl.querySelector('.parity-other-box');
        if (box) box.remove();
        const existingSaved = controlEl.querySelector('.parity-other-saved');
        if (existingSaved) existingSaved.style.display = '';
        const selectEl = controlEl.querySelector('.parity-action-select');
        if (selectEl) {
            const prev = getAction(discId);
            selectEl.value = isOtherAction(prev) ? OTHER_ACTION : prev;
        }
    }

    function toggleParityIntentional(courseCode, discId, checked) {
        setParityAction(courseCode, discId, checked ? INTENTIONAL_ACTION : '');
    }

    function syncRemoteActionState() {
        if (!PARITY_API_URL) return;
        const sep = PARITY_API_URL.includes('?') ? '&' : '?';
        let url = `${PARITY_API_URL}${sep}action=list`;
        if (PARITY_API_TOKEN) url += `&token=${encodeURIComponent(PARITY_API_TOKEN)}`;

        fetch(url)
            .then(r => r.json())
            .then(res => {
                if (!res || !res.ok || !res.items || typeof res.items !== 'object') return;
                // Reconcile remote authoritative state
                Object.keys(actionMap).forEach(k => delete actionMap[k]);
                Object.keys(res.items).forEach(id => {
                    const entry = res.items[id];
                    const act = normalizeAction(entry);
                    if (act) {
                        actionMap[id] = Object.assign({ id: id }, entry, {
                            action: act,
                            intentional: act === INTENTIONAL_ACTION
                        });
                    }
                });
                saveLocalActions();
                Object.keys(PARITY_DATA || {}).forEach(code => rerenderCourseCard(code, ''));
            })
            .catch(() => {
                // Keep embedded + local state silently if offline
            });
    }

    // ------------------------------------------------------------------
    // Zero-Dependency Pure-JS OOXML (.xlsx) Multi-Tab Workbook Exporter
    // ------------------------------------------------------------------
    const CRC32_TABLE = (function() {
        const tbl = new Uint32Array(256);
        for (let i = 0; i < 256; i++) {
            let c = i;
            for (let k = 0; k < 8; k++) {
                c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
            }
            tbl[i] = c >>> 0;
        }
        return tbl;
    })();

    function crc32(bytes) {
        let crc = 0xFFFFFFFF;
        for (let i = 0; i < bytes.length; i++) {
            crc = CRC32_TABLE[(crc ^ bytes[i]) & 0xFF] ^ (crc >>> 8);
        }
        return (crc ^ 0xFFFFFFFF) >>> 0;
    }

    function xmlEsc(val) {
        return String(val == null ? '' : val)
            .replace(/[\x00-\x08\x0B\x0C\x0E-\x1F]/g, '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&apos;');
    }

    function colIndexToLetter(idx) {
        let n = idx + 1;
        let out = '';
        while (n > 0) {
            const rem = (n - 1) % 26;
            out = String.fromCharCode(65 + rem) + out;
            n = Math.floor((n - 1) / 26);
        }
        return out;
    }

    function sanitizeSheetName(name, used) {
        let base = String(name || 'Sheet').replace(/[:\\/?*\[\]]/g, ' ').trim().slice(0, 31) || 'Sheet';
        let candidate = base;
        let n = 2;
        while (used.has(candidate.toLowerCase())) {
            const suffix = ` (${n++})`;
            candidate = base.slice(0, 31 - suffix.length) + suffix;
        }
        used.add(candidate.toLowerCase());
        return candidate;
    }

    function buildWorksheetParts(headers, rows, tabColor) {
        const colWidths = headers.map(h => Math.max(12, String(h || '').length + 3));
        const allRows = [headers].concat(rows);
        allRows.forEach(r => {
            r.forEach((cell, cIdx) => {
                const cellText = (cell && typeof cell === 'object') ? (cell.text || cell.url || '') : cell;
                const len = Math.min(58, String(cellText == null ? '' : cellText).split('\n')[0].length + 3);
                if (len > (colWidths[cIdx] || 12)) colWidths[cIdx] = len;
            });
        });

        const colsXml = '<cols>' + colWidths.map((w, i) =>
            `<col min="${i + 1}" max="${i + 1}" width="${w}" customWidth="1"/>`
        ).join('') + '</cols>';

        const hyperlinks = [];
        const sheetRowsXml = allRows.map((row, rIdx) => {
            const rowNum = rIdx + 1;
            const cellsXml = row.map((val, cIdx) => {
                const ref = colIndexToLetter(cIdx) + rowNum;
                const isLinkObj = Boolean(val && typeof val === 'object');
                const rawStr = isLinkObj
                    ? String(val.text || val.url || '')
                    : String(val == null ? '' : val);
                const urlVal = rIdx > 0
                    ? safeHttpUrl(isLinkObj ? val.url : rawStr)
                    : '';
                let styleId = rIdx === 0 ? 1 : 0;
                if (urlVal && rawStr) {
                    styleId = 2;
                    const rId = `rId${hyperlinks.length + 1}`;
                    hyperlinks.push({ ref: ref, rId: rId, url: urlVal });
                }
                const safe = xmlEsc(rawStr);
                return `<c r="${ref}" t="inlineStr" s="${styleId}"><is><t xml:space="preserve">${safe}</t></is></c>`;
            }).join('');
            return `<row r="${rowNum}">${cellsXml}</row>`;
        }).join('');

        const hyperlinksXml = hyperlinks.length
            ? '<hyperlinks>' + hyperlinks.map(h => `<hyperlink ref="${h.ref}" r:id="${h.rId}"/>`).join('') + '</hyperlinks>'
            : '';

        const cleanTabColor = String(tabColor || '').replace(/[^0-9A-Fa-f]/g, '').toUpperCase();
        const sheetPrXml = (cleanTabColor.length === 8 || cleanTabColor.length === 6)
            ? `<sheetPr><tabColor rgb="${cleanTabColor.length === 6 ? 'FF' + cleanTabColor : cleanTabColor}"/></sheetPr>`
            : '';

        const sheetXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            + '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            + 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            + sheetPrXml
            + '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
            + colsXml
            + `<sheetData>${sheetRowsXml}</sheetData>`
            + hyperlinksXml
            + '</worksheet>';

        const relsXml = hyperlinks.length
            ? '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                + hyperlinks.map(h =>
                    `<Relationship Id="${h.rId}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="${xmlEsc(h.url)}" TargetMode="External"/>`
                ).join('')
                + '</Relationships>'
            : '';

        return { sheetXml: sheetXml, relsXml: relsXml };
    }

    function buildZipUint8Array(files) {
        const encoder = new TextEncoder();
        const localParts = [];
        const centralParts = [];
        let offset = 0;

        files.forEach(file => {
            const nameBytes = encoder.encode(file.name);
            const dataBytes = typeof file.content === 'string' ? encoder.encode(file.content) : file.content;
            const checksum = crc32(dataBytes);
            const size = dataBytes.length;

            // Local file header (30 bytes + name)
            const lh = new Uint8Array(30 + nameBytes.length);
            const lv = new DataView(lh.buffer);
            lv.setUint32(0, 0x04034b50, true);
            lv.setUint16(4, 20, true);      // version needed
            lv.setUint16(6, 0x0800, true);  // UTF-8 flag
            lv.setUint16(8, 0, true);       // STORE (no compression)
            lv.setUint16(10, 0, true);      // mod time
            lv.setUint16(12, 0x5421, true); // mod date
            lv.setUint32(14, checksum, true);
            lv.setUint32(18, size, true);
            lv.setUint32(22, size, true);
            lv.setUint16(26, nameBytes.length, true);
            lv.setUint16(28, 0, true);
            lh.set(nameBytes, 30);

            localParts.push(lh, dataBytes);

            // Central directory header (46 bytes + name)
            const ch = new Uint8Array(46 + nameBytes.length);
            const cv = new DataView(ch.buffer);
            cv.setUint32(0, 0x02014b50, true);
            cv.setUint16(4, 20, true);
            cv.setUint16(6, 20, true);
            cv.setUint16(8, 0x0800, true);
            cv.setUint16(10, 0, true);
            cv.setUint16(12, 0, true);
            cv.setUint16(14, 0x5421, true);
            cv.setUint32(16, checksum, true);
            cv.setUint32(20, size, true);
            cv.setUint32(24, size, true);
            cv.setUint16(28, nameBytes.length, true);
            cv.setUint16(30, 0, true);
            cv.setUint16(32, 0, true);
            cv.setUint16(34, 0, true);
            cv.setUint16(36, 0, true);
            cv.setUint32(38, 0, true);
            cv.setUint32(42, offset, true);
            ch.set(nameBytes, 46);

            centralParts.push(ch);
            offset += lh.length + dataBytes.length;
        });

        const centralStart = offset;
        let centralSize = 0;
        centralParts.forEach(p => { centralSize += p.length; });

        const eocd = new Uint8Array(22);
        const ev = new DataView(eocd.buffer);
        ev.setUint32(0, 0x06054b50, true);
        ev.setUint16(4, 0, true);
        ev.setUint16(6, 0, true);
        ev.setUint16(8, files.length, true);
        ev.setUint16(10, files.length, true);
        ev.setUint32(12, centralSize, true);
        ev.setUint32(16, centralStart, true);
        ev.setUint16(20, 0, true);

        const total = offset + centralSize + eocd.length;
        const out = new Uint8Array(total);
        let pos = 0;
        localParts.forEach(p => { out.set(p, pos); pos += p.length; });
        centralParts.forEach(p => { out.set(p, pos); pos += p.length; });
        out.set(eocd, pos);
        return out;
    }

    function buildXlsxBlob(sheets) {
        const usedNames = new Set();
        const namedSheets = sheets.map((s, idx) => ({
            id: idx + 1,
            name: sanitizeSheetName(s.name, usedNames),
            headers: s.headers,
            rows: s.rows,
            tabColor: s.tabColor || ''
        }));

        const contentTypeOverrides = namedSheets.map(s =>
            `<Override PartName="/xl/worksheets/sheet${s.id}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>`
        ).join('');

        const contentTypesXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            + '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            + '<Default Extension="xml" ContentType="application/xml"/>'
            + '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            + '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            + contentTypeOverrides
            + '</Types>';

        const rootRelsXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            + '</Relationships>';

        const workbookSheetsXml = namedSheets.map(s =>
            `<sheet name="${xmlEsc(s.name)}" sheetId="${s.id}" r:id="rId${s.id}"/>`
        ).join('');

        const workbookXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            + '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            + 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            + `<sheets>${workbookSheetsXml}</sheets>`
            + '</workbook>';

        const wbRelsEntries = namedSheets.map(s =>
            `<Relationship Id="rId${s.id}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet${s.id}.xml"/>`
        ).join('') + `<Relationship Id="rId${namedSheets.length + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>`;

        const wbRelsXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + wbRelsEntries
            + '</Relationships>';

        const stylesXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            + '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            + '<fonts count="3">'
            + '<font><sz val="11"/><name val="Calibri"/></font>'
            + '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>'
            + '<font><u/><sz val="11"/><color rgb="FF0563C1"/><name val="Calibri"/></font>'
            + '</fonts>'
            + '<fills count="3">'
            + '<fill><patternFill patternType="none"/></fill>'
            + '<fill><patternFill patternType="gray125"/></fill>'
            + '<fill><patternFill patternType="solid"><fgColor rgb="FF102A43"/><bgColor indexed="64"/></patternFill></fill>'
            + '</fills>'
            + '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            + '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            + '<cellXfs count="3">'
            + '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>'
            + '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>'
            + '<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>'
            + '</cellXfs>'
            + '</styleSheet>';

        const files = [
            { name: '[Content_Types].xml', content: contentTypesXml },
            { name: '_rels/.rels', content: rootRelsXml },
            { name: 'xl/workbook.xml', content: workbookXml },
            { name: 'xl/_rels/workbook.xml.rels', content: wbRelsXml },
            { name: 'xl/styles.xml', content: stylesXml }
        ];
        namedSheets.forEach(s => {
            const parts = buildWorksheetParts(s.headers, s.rows, s.tabColor);
            files.push({
                name: `xl/worksheets/sheet${s.id}.xml`,
                content: parts.sheetXml
            });
            if (parts.relsXml) {
                files.push({
                    name: `xl/worksheets/_rels/sheet${s.id}.xml.rels`,
                    content: parts.relsXml
                });
            }
        });

        const bytes = buildZipUint8Array(files);
        return new Blob([bytes], {
            type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        });
    }

    function exportParityCourseExcel(evt, courseCode) {
        if (evt) evt.stopPropagation();
        const cdata = PARITY_DATA[courseCode];
        if (!cdata) return;

        const parts = partitionCourseItems(cdata);

        const actionHeaders = [
            'Action', 'Description', 'Discrepancy Type',
            'English Title', 'Portuguese Title',
            'English (Canon)', 'Portuguese (Translated)'
        ];
        const actionMapper = d => {
            const descBase = d.description || d.detail || '';
            const fullDesc = d.location ? `${d.location} — ${descBase}` : descBase;
            const dtype = d.discrepancy_type
                || (d.source_section === 'missing_pt'
                    ? 'Missing in Portuguese'
                    : (d.source_section === 'extra_pt' ? 'Extra in Portuguese' : 'Different Content'));
            return [
                d.action || getAction(d.id) || '',
                fullDesc,
                dtype,
                { text: d.en_title || '', url: d.en_url || '' },
                { text: d.pt_title || '', url: d.pt_url || '' },
                d.english || '',
                d.portuguese || ''
            ];
        };

        const sheets = [
            {
                name: 'Actions',
                tabColor: 'FF16A34A',
                headers: actionHeaders,
                rows: parts.actionItems.map(actionMapper)
            }
        ];

        const blob = buildXlsxBlob(sheets);
        const safeCode = String(courseCode || 'course').replace(/[^A-Za-z0-9_\-]/g, '_');
        const filename = `${safeCode}_Language_Parity_${PARITY_REPORT_DATE || 'report'}.xlsx`;
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        setTimeout(() => {
            document.body.removeChild(a);
            URL.revokeObjectURL(url);
        }, 250);
    }

    // Expose public handlers for inline HTML event attributes
    window.onParityActionChange = onParityActionChange;
    window.editParityOtherAction = editParityOtherAction;
    window.saveParityOtherAction = saveParityOtherAction;
    window.cancelParityOtherAction = cancelParityOtherAction;
    window.setParityAction = setParityAction;
    window.toggleParityIntentional = toggleParityIntentional;
    window.openParityFixedModal = openParityFixedModal;
    window.closeParityFixedModal = closeParityFixedModal;
    window.exportParityCourseExcel = exportParityCourseExcel;
    window.refreshParityFixedBanner = refreshParityFixedBanner;
    window._buildParityXlsxBlob = buildXlsxBlob;

    document.addEventListener('keydown', e => {
        if (e.key === 'Escape') closeParityFixedModal();
    });

    document.addEventListener('DOMContentLoaded', () => {
        seedInitialActionState();
        // Re-render cards if localStorage restored any non-SSR selections
        Object.keys(PARITY_DATA || {}).forEach(code => {
            const hasLocalDiff = allCourseActionableItems(PARITY_DATA[code]).some(
                d => normalizeAction(d) !== getAction(d.id)
            );
            if (hasLocalDiff) rerenderCourseCard(code, '');
        });
        refreshParityFixedBanner();
        syncRemoteActionState();
    });
})();
"""


def build_parity_client_js(
    parity_data: dict,
    fixed_summary: dict,
    report_date: str,
    *,
    api_url: str = "",
    api_token: str = "",
) -> str:
    """Return the configured client-side JS snippet for the Language Parity Audit tab."""
    def _safe_json(obj) -> str:
        # Escape </script> sequences so embedded JSON can never prematurely close <script>
        return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")

    return (
        PARITY_CLIENT_JS_TEMPLATE
        .replace("__PARITY_DATA__", _safe_json(parity_data or {}))
        .replace("__PARITY_FIXED_SUMMARY__", _safe_json(fixed_summary or {}))
        .replace("__PARITY_REPORT_DATE__", _safe_json(str(report_date or "")[:10]))
        .replace("__PARITY_API_URL__", _safe_json(str(api_url or "").strip()))
        .replace("__PARITY_API_TOKEN__", _safe_json(str(api_token or "").strip()))
    )
