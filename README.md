# feishu-plugin-export-tool

Batch-export files from a **Feishu Project (project.feishu.cn) built-in plugin**
that renders inside a **cross-origin sandbox iframe** — for example the
Test-Management "use case set" plugin, where each item exports to an `.xmind`.

Ordinary browser-extension / coordinate automation cannot reach into such a
cross-origin iframe (a coordinate click only hits the `<iframe>` element and does
not propagate inside). This tool drives it with **Playwright over CDP** instead,
attached to a debug Chrome started from a *copy* of your logged-in profile.

> Contains **no** org/project identifiers or exported data — configure your own
> via environment variables. See "Security" below.

> **Deep-dive & lessons learned:** [docs/PLAYBOOK.md](docs/PLAYBOOK.md)

## What's inside

| File | Purpose |
|------|---------|
| `start-debug-chrome.sh`   | Start a debug Chrome from a profile copy + CDP port |
| `export_feishu_plugin.py` | Drive the plugin iframe, export every item per folder (idempotent) |
| `xmind_to_markdown.py`    | Offline: convert exported `.xmind` to indented Markdown test cases |

## Why a profile copy

Chrome 136+ refuses `--remote-debugging-port` on the **default** profile, and we
don't want to disturb your main browser. So we `rsync` a copy of your logged-in
profile and run a **second** Chrome instance on it — the session (cookies) carries
over, so no re-login.

## Usage

```bash
# 0) deps
python -m venv venv && . venv/bin/activate
pip install -r requirements.txt && playwright install chromium

# 1) start debug Chrome from a copy of your logged-in profile
export FEISHU_PLUGIN_URL='https://project.feishu.cn/<space>/meegoPlg/<PLUGIN_ID>'
./start-debug-chrome.sh                 # brings up CDP on :9222

# 2) batch export (folders auto-discovered from the plugin tree)
export OUT_DIR=./exports
python export_feishu_plugin.py          # all folders
python export_feishu_plugin.py FolderA  # only specific folders

# 3) (optional) convert exports to Markdown
for f in exports/*/*.xmind; do python xmind_to_markdown.py "$f"; done
```

### Environment variables

| Var | Default | Meaning |
|-----|---------|---------|
| `FEISHU_PLUGIN_URL` | – (required) | Plugin list-page URL |
| `CDP_URL` | `http://localhost:9222` | Debug Chrome CDP endpoint |
| `OUT_DIR` | `./exports` | Output root |
| `FEISHU_EXPORT_LABEL` | `导出 Xmind 文件` | Menu-item text of the export action |
| `FEISHU_LIST_FRAME_KEY` | `test_management_use_case_set` | Path fragment identifying the list iframe |

## How the download works (why it *looks* like it failed)

While Playwright is attached over CDP it sets the browser download behaviour to
`allowAndName`: downloads are saved to a **GUID-named temp file** with no download
bubble. Playwright receives a `download` event carrying the *suggested filename*
and the temp path, and `download.save_as(dest)` writes it to the correct name.
So a manual click "looks" like nothing happened (only a GUID file appears), but
the bytes are complete — the script renames them correctly. **Side effect:** while
the debug Chrome is CDP-attached, *all* downloads in it get GUID names; that's
normal and stops once you close the debug instance.

## Gotchas baked into the code

- **Async list refresh race:** after selecting a folder the footer count updates
  *before* the table rows do. Reading immediately grabs the previous folder's rows
  and files items under the wrong folder. The code waits until the first-row text
  changes *and* the row count matches the footer count before reading.
- **Frame selection:** a detail page's main frame also carries the plugin path
  fragment in its `parentUrl` query, so the iframe match requires the plugin host
  (`projectplg.feishupkg.com`) too.
- **Idempotent / resumable:** existing output files are skipped.

## Security

This repo intentionally contains **no** organisation slug, project key, plugin
instance id, product names, or exported data. Supply the URL via
`FEISHU_PLUGIN_URL`, and keep `exports/` (git-ignored) out of version control —
exported test cases are your own data.

## License

MIT
