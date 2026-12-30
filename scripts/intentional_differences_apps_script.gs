/**
 * Google Apps Script Web App for shared "Intentional Differences" persistence.
 *
 * Setup (5 minutes):
 *   1. Create a Google Sheet (any name, e.g. "Language Parity Intentional Differences").
 *   2. Open Extensions -> Apps Script, delete any starter code, and paste this file.
 *   3. Optional: set SHARED_TOKEN below if you want a lightweight write token.
 *   4. Click Deploy -> New deployment -> Web app:
 *        - Execute as: Me
 *        - Who has access: Anyone
 *   5. Copy the Web App URL (https://script.google.com/macros/s/.../exec) and set
 *      PARITY_INTENTIONAL_API_URL=<that URL> in your project's .env file.
 *
 * Note on CORS: The report sends POST requests with Content-Type: text/plain
 * (JSON body) so browsers skip CORS preflight and Apps Script responds cleanly.
 */

const SHEET_NAME = 'IntentionalDifferences';
const SHARED_TOKEN = ''; // Optional: set a matching PARITY_INTENTIONAL_API_TOKEN in .env
const INTENTIONAL_ACTION = 'Intentional difference, keep as is';

function _getSheet() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sheet = ss.getSheetByName(SHEET_NAME);
  if (!sheet) {
    sheet = ss.insertSheet(SHEET_NAME);
  }
  if (sheet.getLastRow() === 0) {
    sheet.appendRow([
      'id',
      'course',
      'page_title',
      'location',
      'discrepancy_type',
      'description',
      'marked_at',
      'report_date',
      'action'
    ]);
    sheet.setFrozenRows(1);
  } else if (sheet.getLastColumn() < 9) {
    sheet.getRange(1, 9).setValue('action');
  }
  return sheet;
}

function _jsonResponse(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function _checkToken(token) {
  if (!SHARED_TOKEN) return true;
  return String(token || '') === SHARED_TOKEN;
}

function _readAllItems(sheet) {
  const lastRow = sheet.getLastRow();
  if (lastRow <= 1) return {};
  const colCount = Math.max(8, Math.min(9, sheet.getLastColumn()));
  const values = sheet.getRange(2, 1, lastRow - 1, colCount).getValues();
  const items = {};
  for (let i = 0; i < values.length; i++) {
    const row = values[i];
    const id = String(row[0] || '').trim();
    if (!id) continue;
    const actionVal = (colCount >= 9 && String(row[8] || '').trim())
      ? String(row[8]).trim()
      : INTENTIONAL_ACTION;
    items[id] = {
      id: id,
      course: String(row[1] || ''),
      page_title: String(row[2] || ''),
      location: String(row[3] || ''),
      discrepancy_type: String(row[4] || ''),
      description: String(row[5] || ''),
      marked_at: String(row[6] || ''),
      report_date: String(row[7] || ''),
      action: actionVal,
      intentional: actionVal === INTENTIONAL_ACTION
    };
  }
  return items;
}

function doGet(e) {
  const params = (e && e.parameter) || {};
  if (!_checkToken(params.token)) {
    return _jsonResponse({ ok: false, error: 'Unauthorized' });
  }
  const sheet = _getSheet();
  const items = _readAllItems(sheet);
  return _jsonResponse({ ok: true, items: items });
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

    const id = String(body.id || '').trim();
    if (!id) {
      return _jsonResponse({ ok: false, error: 'Missing discrepancy id' });
    }

    const actionVal = String(body.action || '').trim() || (body.intentional ? INTENTIONAL_ACTION : '');
    const isIntentional = actionVal === INTENTIONAL_ACTION;
    const sheet = _getSheet();
    const lastRow = sheet.getLastRow();
    let existingRowIndex = -1;

    if (lastRow > 1) {
      const ids = sheet.getRange(2, 1, lastRow - 1, 1).getValues();
      for (let i = 0; i < ids.length; i++) {
        if (String(ids[i][0] || '').trim() === id) {
          existingRowIndex = i + 2;
          break;
        }
      }
    }

    if (actionVal) {
      const rowData = [
        id,
        String(body.course || ''),
        String(body.page_title || ''),
        String(body.location || ''),
        String(body.discrepancy_type || ''),
        String(body.description || ''),
        String(body.marked_at || new Date().toISOString()),
        String(body.report_date || ''),
        actionVal
      ];
      if (existingRowIndex > 0) {
        sheet.getRange(existingRowIndex, 1, 1, rowData.length).setValues([rowData]);
      } else {
        sheet.appendRow(rowData);
      }
    } else if (existingRowIndex > 0) {
      sheet.deleteRow(existingRowIndex);
    }

    return _jsonResponse({ ok: true, id: id, action: actionVal, intentional: isIntentional });
  } catch (err) {
    return _jsonResponse({ ok: false, error: String(err) });
  } finally {
    lock.releaseLock();
  }
}
