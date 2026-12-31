/**
 * Google Apps Script Web App for Term Report "Show to instructors" curation
 * and one-click GitHub Actions summary regeneration.
 *
 * Setup (5 minutes):
 *   1. Create a Google Sheet (e.g. "Term Report Instructor Selections").
 *   2. Open Extensions -> Apps Script, replace starter code with this file.
 *   3. Open Project Settings -> Script Properties and add:
 *        - GITHUB_OWNER : Your GitHub username or organization
 *        - GITHUB_REPO  : Your repository name (e.g. Automated-Course-Change-Logs)
 *        - GITHUB_TOKEN : A fine-grained GitHub PAT with Actions: Read and write
 *                         permission on this repository ONLY
 *        - SHARED_TOKEN : (Optional) lightweight token matching TERM_CURATION_API_TOKEN in .env
 *   4. Click Deploy -> New deployment -> Web app:
 *        - Execute as: Me
 *        - Who has access: Anyone
 *   5. Copy the Web App URL (https://script.google.com/macros/s/.../exec) and set:
 *        - TERM_CURATION_API_URL=<that URL> in your local .env (and optionally in GitHub Secrets)
 *        - GEMINI_API_KEY=<your Gemini key> in GitHub Repo Settings -> Secrets -> Actions
 *
 * Note on CORS: The Institutional View sends POST requests with Content-Type: text/plain
 * (JSON body) so browsers skip CORS preflight and Apps Script responds cleanly.
 */

const SHEET_NAME = 'TermInstructorSelections';
const WORKFLOW_FILENAME = 'regenerate-term-instructors.yml';
const WORKFLOW_REF = 'main';
const MAX_DISPATCH_JSON_CHARS = 50000;

function _prop(name) {
  return String(PropertiesService.getScriptProperties().getProperty(name) || '').trim();
}

function _getSheet() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sheet = ss.getSheetByName(SHEET_NAME);
  if (!sheet) {
    sheet = ss.insertSheet(SHEET_NAME);
  }
  if (sheet.getLastRow() === 0) {
    sheet.appendRow(['report_key', 'item_id', 'course', 'title', 'updated_at']);
    sheet.setFrozenRows(1);
  }
  return sheet;
}

function _jsonResponse(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function _checkToken(token) {
  const expected = _prop('SHARED_TOKEN');
  if (!expected) return true;
  return String(token || '').trim() === expected;
}

function _readSelectedIds(sheet, reportKey) {
  const lastRow = sheet.getLastRow();
  if (lastRow <= 1) return [];
  const rows = sheet.getRange(2, 1, lastRow - 1, 2).getValues();
  const seen = {};
  const ids = [];
  for (let i = 0; i < rows.length; i++) {
    const rk = String(rows[i][0] || '').trim();
    const id = String(rows[i][1] || '').trim();
    if (rk === reportKey && id && !seen[id]) {
      seen[id] = true;
      ids.push(id);
    }
  }
  return ids;
}

function _replaceSelections(sheet, reportKey, selectedIds) {
  const lastRow = sheet.getLastRow();
  const keptRows = [];
  if (lastRow > 1) {
    const existing = sheet.getRange(2, 1, lastRow - 1, 5).getValues();
    for (let i = 0; i < existing.length; i++) {
      if (String(existing[i][0] || '').trim() !== reportKey) {
        keptRows.push(existing[i]);
      }
    }
  }

  const nowIso = new Date().toISOString();
  const seen = {};
  const newRows = [];
  for (let i = 0; i < selectedIds.length; i++) {
    const id = String(selectedIds[i] || '').trim();
    if (!id || seen[id]) continue;
    seen[id] = true;
    newRows.push([reportKey, id, '', '', nowIso]);
  }

  const allRows = keptRows.concat(newRows);
  if (lastRow > 1) {
    sheet.getRange(2, 1, lastRow - 1, 5).clearContent();
  }
  if (allRows.length > 0) {
    sheet.getRange(2, 1, allRows.length, 5).setValues(allRows);
  }
  return Object.keys(seen);
}

function _toggleSelection(sheet, reportKey, itemId, selected, course, title) {
  const lastRow = sheet.getLastRow();
  let matchRow = -1;
  if (lastRow > 1) {
    const rows = sheet.getRange(2, 1, lastRow - 1, 2).getValues();
    for (let i = 0; i < rows.length; i++) {
      if (
        String(rows[i][0] || '').trim() === reportKey &&
        String(rows[i][1] || '').trim() === itemId
      ) {
        matchRow = i + 2;
        break;
      }
    }
  }

  const nowIso = new Date().toISOString();
  if (selected) {
    const rowData = [reportKey, itemId, String(course || ''), String(title || ''), nowIso];
    if (matchRow > 0) {
      sheet.getRange(matchRow, 1, 1, 5).setValues([rowData]);
    } else {
      sheet.appendRow(rowData);
    }
  } else if (matchRow > 0) {
    sheet.deleteRow(matchRow);
  }
}

function _dispatchGitHubWorkflow(reportKey, selectedIds) {
  const owner = _prop('GITHUB_OWNER');
  const repo = _prop('GITHUB_REPO');
  const ghToken = _prop('GITHUB_TOKEN');
  if (!owner || !repo || !ghToken) {
    throw new Error(
      'Missing GITHUB_OWNER, GITHUB_REPO, or GITHUB_TOKEN in Apps Script Script Properties.'
    );
  }

  const idsJson = JSON.stringify(selectedIds || []);
  const inputs = {
    report_key: reportKey,
    selected_ids_json: idsJson.length <= MAX_DISPATCH_JSON_CHARS ? idsJson : ''
  };

  const url =
    'https://api.github.com/repos/' +
    encodeURIComponent(owner) +
    '/' +
    encodeURIComponent(repo) +
    '/actions/workflows/' +
    encodeURIComponent(WORKFLOW_FILENAME) +
    '/dispatches';

  const resp = UrlFetchApp.fetch(url, {
    method: 'post',
    contentType: 'application/json',
    headers: {
      Authorization: 'Bearer ' + ghToken,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28'
    },
    payload: JSON.stringify({ ref: WORKFLOW_REF, inputs: inputs }),
    muteHttpExceptions: true
  });

  const code = resp.getResponseCode();
  if (code < 200 || code >= 300) {
    throw new Error('GitHub workflow dispatch failed (' + code + '): ' + resp.getContentText());
  }
}

function _fetchLatestWorkflowStatus(sinceIso) {
  const owner = _prop('GITHUB_OWNER');
  const repo = _prop('GITHUB_REPO');
  const ghToken = _prop('GITHUB_TOKEN');
  if (!owner || !repo || !ghToken) {
    return { ok: false, error: 'GitHub properties not configured in Apps Script.' };
  }

  const url =
    'https://api.github.com/repos/' +
    encodeURIComponent(owner) +
    '/' +
    encodeURIComponent(repo) +
    '/actions/workflows/' +
    encodeURIComponent(WORKFLOW_FILENAME) +
    '/runs?per_page=5';

  const resp = UrlFetchApp.fetch(url, {
    method: 'get',
    headers: {
      Authorization: 'Bearer ' + ghToken,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28'
    },
    muteHttpExceptions: true
  });

  const code = resp.getResponseCode();
  if (code < 200 || code >= 300) {
    return { ok: false, error: 'GitHub status check failed (' + code + ').' };
  }

  const parsed = JSON.parse(resp.getContentText() || '{}');
  const runs = Array.isArray(parsed.workflow_runs) ? parsed.workflow_runs : [];
  if (!runs.length) {
    return { ok: true, status: 'queued', conclusion: '' };
  }

  let run = runs[0];
  if (sinceIso) {
    const sinceMs = Date.parse(sinceIso) - 15000;
    const match = runs.find(r => Date.parse(r.created_at || '') >= sinceMs);
    if (!match) {
      return { ok: true, status: 'queued', conclusion: '' };
    }
    run = match;
  }

  return {
    ok: true,
    status: String(run.status || ''),
    conclusion: String(run.conclusion || ''),
    html_url: String(run.html_url || ''),
    updated_at: String(run.updated_at || '')
  };
}

function doGet(e) {
  const params = (e && e.parameter) || {};
  if (!_checkToken(params.token)) {
    return _jsonResponse({ ok: false, error: 'Unauthorized' });
  }

  const action = String(params.action || 'get').trim().toLowerCase();
  const reportKey = String(params.report_key || '').trim();

  if (action === 'status') {
    return _jsonResponse(_fetchLatestWorkflowStatus(String(params.since || '').trim()));
  }

  if (!reportKey) {
    return _jsonResponse({ ok: false, error: 'Missing report_key' });
  }

  const sheet = _getSheet();
  const selectedIds = _readSelectedIds(sheet, reportKey);
  return _jsonResponse({ ok: true, report_key: reportKey, selected_ids: selectedIds });
}

function doPost(e) {
  const lock = LockService.getScriptLock();
  lock.waitLock(15000);
  try {
    const raw = (e && e.postData && e.postData.contents) ? e.postData.contents : '{}';
    const body = JSON.parse(raw);
    if (!_checkToken(body.token)) {
      return _jsonResponse({ ok: false, error: 'Unauthorized' });
    }

    const action = String(body.action || 'toggle').trim().toLowerCase();
    const reportKey = String(body.report_key || '').trim();
    if (!reportKey) {
      return _jsonResponse({ ok: false, error: 'Missing report_key' });
    }

    const sheet = _getSheet();

    if (action === 'toggle') {
      const itemId = String(body.item_id || '').trim();
      if (!itemId) {
        return _jsonResponse({ ok: false, error: 'Missing item_id' });
      }
      _toggleSelection(sheet, reportKey, itemId, Boolean(body.selected), body.course, body.title);
      return _jsonResponse({ ok: true, report_key: reportKey, item_id: itemId, selected: Boolean(body.selected) });
    }

    if (action === 'save') {
      const ids = Array.isArray(body.selected_ids) ? body.selected_ids : [];
      const saved = _replaceSelections(sheet, reportKey, ids);
      return _jsonResponse({ ok: true, report_key: reportKey, selected_ids: saved });
    }

    if (action === 'regenerate') {
      const ids = Array.isArray(body.selected_ids)
        ? _replaceSelections(sheet, reportKey, body.selected_ids)
        : _readSelectedIds(sheet, reportKey);
      _dispatchGitHubWorkflow(reportKey, ids);
      return _jsonResponse({
        ok: true,
        dispatched: true,
        report_key: reportKey,
        selected_count: ids.length
      });
    }

    return _jsonResponse({ ok: false, error: 'Unknown action: ' + action });
  } catch (err) {
    return _jsonResponse({ ok: false, error: String(err) });
  } finally {
    lock.releaseLock();
  }
}
