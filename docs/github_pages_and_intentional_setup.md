# GitHub Pages & Shared "Intentional Differences" Setup Guide

## 1. Enable GitHub Pages (One-Time Setup)

1. Open your repository on GitHub: `https://github.com/vscarantav/AutomatedCourseChangeLogs/settings/pages`
2. Under **Build and deployment → Source**, choose **GitHub Actions**.
3. Push to `main` (or trigger **Actions → Deploy Reports to GitHub Pages → Run workflow**).
4. Your live site URL will be:
   `https://vscarantav.github.io/AutomatedCourseChangeLogs/`
   - Visiting the root URL automatically opens the latest weekly report via `reports/index.html`.
   - All sidebar history links (`report_YYYY-MM-DD.html`, `weekly_reports_index.js`) work natively.

---

## 2. Check Whether Your Organization Allows Apps Script (30-Second Test)

1. Open [Google Sheets](https://sheets.new) signed into your organization account.
2. In the top menu, click **Extensions → Apps Script**.
   - If **Apps Script** is disabled/blocked, your org restricts it — simply repeat these steps using a **free personal Gmail account** instead (it works identically and never sleeps).
3. In the Apps Script editor, click **Deploy → New deployment → Select type: Web app**.
4. Check the **"Who has access"** dropdown:
   - If **"Anyone"** is available, your organization allows public Apps Script Web Apps and you're good to go!
   - If only *"Anyone within [Your Organization]"* is shown, your org blocks public Web Apps — use a **free personal Gmail account** for this Sheet so designers can click checkboxes from GitHub Pages without extra Google auth popups.

---

## 3. Connect Google Sheets to Your Reports

1. Create a Google Sheet (e.g., `Language Parity Intentional Differences`).
2. Click **Extensions → Apps Script**, paste the contents of `scripts/intentional_differences_apps_script.gs`, and save.
3. Click **Deploy → New deployment → Web app**:
   - **Execute as:** `Me`
   - **Who has access:** `Anyone`
4. Authorize the script once and copy the **Web app URL** (`https://script.google.com/macros/s/.../exec`).
5. Add to your local `.env`:
   ```env
   PARITY_INTENTIONAL_API_URL=https://script.google.com/macros/s/.../exec
   ```
   *(Optional)* If you set `SHARED_TOKEN` inside `intentional_differences_apps_script.gs`, also add:
   ```env
   PARITY_INTENTIONAL_API_TOKEN=your-shared-token
   ```
6. Run `py -3 run.py` (or `py -3 src/main.py`). Every future report will automatically sync checkmarks with your Google Sheet, commit generated reports, and push straight to GitHub Pages.

> **Opting out of auto-push during local testing:** Pass `--no-push` to `run.py` or set `AUTO_GIT_PUSH=false` in `.env`.
