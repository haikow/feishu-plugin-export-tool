#!/usr/bin/env python3
"""
Batch-export files from a Feishu Project (project.feishu.cn) built-in plugin that
renders inside a cross-origin sandbox iframe (e.g. the Test-Management "use case
set" plugin). Regular extension/coordinate automation cannot reach into such a
frame; this drives it via Playwright over CDP.

For each top-level folder in the plugin's directory tree it opens every item,
triggers the "..." -> export action, and saves the download into
<OUT_DIR>/<folder>/<name>. Idempotent (skips existing) and resumable.

Config via environment variables (no hard-coded org/project ids):
  FEISHU_PLUGIN_URL   full URL of the plugin list page (required)
                      e.g. https://project.feishu.cn/<space>/meegoPlg/<PLUGIN_ID>
  CDP_URL             CDP endpoint of the debug Chrome (default http://localhost:9222)
  OUT_DIR             output root (default ./exports)

Prerequisite: a debug Chrome started from a *copy* of your logged-in profile
(Chrome 136+ forbids remote-debugging on the default profile). See README.

Usage:
  export FEISHU_PLUGIN_URL='https://project.feishu.cn/<space>/meegoPlg/<PLUGIN_ID>'
  python export_feishu_plugin.py                 # all folders (auto-discovered)
  python export_feishu_plugin.py FolderA FolderB # only these folders
"""
import asyncio
import os
import re
import sys
from pathlib import Path
from playwright.async_api import async_playwright, TimeoutError as PWTimeout

CDP_URL = os.environ.get("CDP_URL", "http://localhost:9222")
OUT_DIR = os.environ.get("OUT_DIR", os.path.join(os.getcwd(), "exports"))
LIST_URL = os.environ.get("FEISHU_PLUGIN_URL", "")
# path fragment that identifies the plugin's *list* iframe (adjust per plugin)
LIST_FRAME_KEY = os.environ.get("FEISHU_LIST_FRAME_KEY", "test_management_use_case_set")
PLUGIN_HOST = "projectplg.feishupkg.com"   # Feishu plugin iframe host (public infra)

# tree entries that are not real folders
NON_FOLDER = ("全部用例", "根目录", "All", "Root")


def sanitize(name: str) -> str:
    return name.strip().replace("/", "_").replace("\\", "_")


def list_frame(page):
    """The plugin *list* iframe (cross-origin). Match host + path fragment;
    a detail page's main frame also carries the fragment in its parentUrl query,
    so the host check is required to avoid selecting the wrong frame."""
    for f in page.frames:
        u = f.url or ""
        if PLUGIN_HOST in u and LIST_FRAME_KEY in u:
            return f
    return page.main_frame


async def find_page(browser):
    for ctx in browser.contexts:
        for pg in ctx.pages:
            if "feishu.cn" in pg.url and "meegoPlg" in pg.url:
                return pg
    for ctx in browser.contexts:
        for pg in ctx.pages:
            if "feishu.cn" in pg.url:
                return pg
    return None


async def panel_title(page):
    frame = list_frame(page)
    try:
        return await frame.evaluate(
            r"""() => {
              const els=[...document.querySelectorAll('.semi-typography-ellipsis')];
              let best=null;
              for(const el of els){const r=el.getBoundingClientRect();
                if(r.x>300 && r.y<60){ if(!best||r.y<best.y) best={y:r.y,t:(el.textContent||'').trim()}; }}
              return best? best.t : null; }"""
        )
    except Exception:
        return None


async def read_total(page):
    frame = list_frame(page)
    try:
        txt = await frame.get_by_text(re.compile(r"共\s*\d+\s*条")).first.inner_text()
        m = re.search(r"(\d+)", txt)
        return int(m.group(1)) if m else 0
    except PWTimeout:
        return 0


async def first_row_text(page):
    frame = list_frame(page)
    try:
        return (await frame.locator("table tbody tr td:nth-child(2)").first.inner_text(timeout=2000)).strip()
    except Exception:
        return None


async def row_count(page):
    try:
        return await list_frame(page).locator("table tbody tr").count()
    except Exception:
        return 0


async def discover_folders(page):
    """Read the top-level folder names from the plugin directory tree."""
    frame = list_frame(page)
    names = []
    try:
        names = await frame.get_by_role("treeitem").all_inner_texts()
    except Exception:
        pass
    out = []
    for n in names:
        base = re.sub(r"\s*[（(]\s*\d+\s*[）)]\s*$", "", (n or "").strip())
        if not base or any(base.startswith(x) for x in NON_FOLDER):
            continue
        if base not in out:
            out.append(base)
    return out


async def wait_list_refreshed(page, prev_first, page_index=0, timeout=20):
    last, stable = None, 0
    for _ in range(int(timeout / 0.4)):
        await asyncio.sleep(0.4)
        total, rows, fr = await read_total(page), await row_count(page), await first_row_text(page)
        if not total or rows == 0 or fr is None:
            continue
        expected = max(min(total - page_index * 20, 20), 0)
        if (prev_first is None or fr != prev_first) and rows == expected:
            if last == (fr, rows, total):
                stable += 1
                if stable >= 2:
                    return total
            else:
                stable = 0
            last = (fr, rows, total)
    return await read_total(page)


async def select_folder(page, folder):
    for _ in range(4):
        prev_first = await first_row_text(page)
        frame = list_frame(page)
        try:
            item = frame.get_by_role("treeitem", name=re.compile(r"^" + re.escape(folder) + r"[\s　（(]")).first
            await item.scroll_into_view_if_needed()
            await item.click()
        except Exception:
            await asyncio.sleep(1.0)
            continue
        ok = False
        for _ in range(16):
            await asyncio.sleep(0.4)
            if (await panel_title(page)) == folder:
                ok = True
                break
        if not ok:
            continue
        total = await wait_list_refreshed(page, prev_first, 0)
        if (await panel_title(page)) == folder:
            return total
    raise RuntimeError(f"failed to select folder: {folder}")


async def page_case_names(page):
    frame = list_frame(page)
    try:
        names = await frame.locator("table tbody tr td:nth-child(2)").all_inner_texts()
    except PWTimeout:
        names = []
    return [n.strip() for n in names if n.strip()]


async def open_more_menu(page, export_label):
    export_item = page.get_by_role("menuitem", name=export_label)
    candidates = page.get_by_role("img", name="more")
    n = await candidates.count()
    for idx in range(n - 1, -1, -1):
        try:
            await candidates.nth(idx).click()
            await asyncio.sleep(0.6)
            if await export_item.count() > 0 and await export_item.first.is_visible():
                return True
        except Exception:
            continue
    return False


async def export_one(page, case_name, target_dir, folder, export_label):
    dest = os.path.join(target_dir, sanitize(case_name))
    if not os.path.splitext(dest)[1]:
        dest += ".xmind"
    if os.path.exists(dest):
        return "skip"
    if (await panel_title(page)) != folder:
        try:
            await select_folder(page, folder)
        except Exception:
            return "fail:folder-mismatch"
        if (await panel_title(page)) != folder:
            return "fail:folder-mismatch"
    frame = list_frame(page)
    try:
        await frame.get_by_text(case_name, exact=True).first.click()
    except PWTimeout:
        return "fail:case-not-found"
    await asyncio.sleep(2.0)
    if not await open_more_menu(page, export_label):
        await page.keyboard.press("Escape")
        return "fail:no-export-menu"
    try:
        async with page.expect_download(timeout=20000) as dl:
            await page.get_by_role("menuitem", name=export_label).click()
        download = await dl.value
        Path(target_dir).mkdir(parents=True, exist_ok=True)
        await download.save_as(dest)
        result = "ok" if os.path.getsize(dest) > 0 else "fail:empty"
    except PWTimeout:
        result = "fail:download-timeout"
    except Exception as e:
        result = f"fail:{e}"
    for _ in range(2):
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.8)
    return result


async def click_next_page(page, page_index):
    prev_first = await first_row_text(page)
    nxt = list_frame(page).get_by_role("button", name="Next")
    try:
        if await nxt.count() == 0 or await nxt.first.is_disabled():
            return False
        await nxt.first.click()
        await wait_list_refreshed(page, prev_first, page_index)
        return True
    except Exception:
        return False


async def process_folder(page, folder, export_label):
    target_dir = os.path.join(OUT_DIR, sanitize(folder))
    Path(target_dir).mkdir(parents=True, exist_ok=True)
    print(f"\n=== {folder} ===")
    total = await select_folder(page, folder)
    print(f"  {total} item(s)")
    ok = skip = fail = 0
    seen = set()
    pnum = 1
    while True:
        if (await panel_title(page)) != folder:
            await select_folder(page, folder)
        names = await page_case_names(page)
        if not names:
            break
        for name in names:
            if name in seen:
                continue
            seen.add(name)
            res = await export_one(page, name, target_dir, folder, export_label)
            print(f"  [{ {'ok':'OK','skip':'--'}.get(res,'!!') }] {name[:44]} {'' if res in ('ok','skip') else res}")
            ok += res == "ok"; skip += res == "skip"; fail += res not in ("ok", "skip")
        if total and len(seen) >= total:
            break
        if not await click_next_page(page, pnum):
            break
        pnum += 1
    print(f"  done: new {ok} / skip {skip} / fail {fail}")
    return ok, skip, fail


async def main():
    if not LIST_URL:
        print("ERROR: set FEISHU_PLUGIN_URL env var to the plugin list page URL.")
        raise SystemExit(2)
    export_label = os.environ.get("FEISHU_EXPORT_LABEL", "导出 Xmind 文件")
    only = sys.argv[1:]
    async with async_playwright() as p:
        try:
            browser = await p.chromium.connect_over_cdp(CDP_URL)
        except Exception as e:
            print(f"ERROR: cannot connect CDP {CDP_URL}: {e}")
            print("Start a debug Chrome from a profile COPY (see README).")
            return
        page = await find_page(browser)
        if not page:
            page = await browser.contexts[0].new_page()
        try:
            await page.goto(LIST_URL, wait_until="domcontentloaded")
        except Exception:
            pass
        for _ in range(30):
            await asyncio.sleep(1)
            try:
                if await list_frame(page).get_by_role("treeitem", name=re.compile(r"根目录|Root")).first.is_visible():
                    break
            except Exception:
                pass
        folders = only or await discover_folders(page)
        print(f"folders: {folders}")
        tot = [0, 0, 0]
        for folder in folders:
            try:
                o, s, f = await process_folder(page, folder, export_label)
                tot = [tot[0] + o, tot[1] + s, tot[2] + f]
            except Exception as e:
                print(f"  ! folder error: {e}")
                try:
                    await page.keyboard.press("Escape")
                except Exception:
                    pass
        print(f"\nTOTAL: new {tot[0]} / skip {tot[1]} / fail {tot[2]}  -> {OUT_DIR}")


if __name__ == "__main__":
    asyncio.run(main())
