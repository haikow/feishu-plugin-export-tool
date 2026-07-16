# Runbook：跨域 iframe 插件的页面自动化批量导出

> 适用：数据在 **SaaS 内嵌的跨域 sandbox iframe 插件** 里（典型：飞书项目
> `project.feishu.cn/<space>/meegoPlg/<PLUGIN_ID>`，插件宿主在
> `projectplg.feishupkg.com`），需要逐个筛选 / 点击 / 导出文件。浏览器扩展、
> 坐标点击、油猴脚本都进不去这种 iframe。
>
> 本仓库脚本：`export_feishu_plugin.py`（批量导出）、`xmind_to_markdown.py`（离线转
> Markdown）、`start-debug-chrome.sh`（起调试 Chrome）。

---

## 0. 一句话结论

**chrome 扩展/坐标点击驱动不了跨域 iframe；正确姿势是 Playwright over CDP，连到一个
「用登录态 profile 副本 + 调试端口」起的第二个 Chrome 实例。** 其余都是细节和踩坑。

---

## 1. 为什么扩展 / 坐标点击不行

- 插件是 **cross-origin `<iframe>`**（`projectplg.feishupkg.com` ≠ `project.feishu.cn`）。
- 基于扩展的坐标点击 = `elementFromPoint` → 命中的是 `<iframe>` 元素本身，**不穿透**进去；
  可访问性树也读不到 iframe 内部，`contentDocument` 跨域为空。
- 判定方法：点 iframe 内的目录/按钮页面无任何变化；点父页面原生元素则正常。

## 2. 正确方案：Playwright over CDP

Playwright 在浏览器协议层操作，能穿透跨域 iframe（snapshot 里跨帧 ref、`frameLocator`），
并能在协议层直接抓下载流。

### 2.1 起带调试端口的 Chrome（关键坑：不能用默认 profile）

Chrome 136+ **禁止在默认 user-data-dir 上开 `--remote-debugging-port`**（报
`DevTools remote debugging requires a non-default data directory`）。

做法：复制一份**登录态 profile 副本**，用副本起第二个实例，**不动主 Chrome**——见
`start-debug-chrome.sh`，核心就是：

```bash
rsync -a --exclude 'Default/Cache' --exclude '*/GPUCache' \
      --exclude 'SingletonLock' --exclude 'SingletonSocket' --exclude 'SingletonCookie' \
      ~/.config/google-chrome/ ~/chrome-debug-profile/
google-chrome --user-data-dir=~/chrome-debug-profile --remote-debugging-port=9222 <URL> &
curl -s http://127.0.0.1:9222/json/version    # 确认 CDP
```

> Linux 上 Cookies 用 keyring 加密，同机同用户下副本能正常解密，登录态直接生效，无需重扫码。

### 2.2 用 playwright-cli 探路（快速拿 iframe 内 ref）

```bash
playwright-cli attach --cdp http://127.0.0.1:9222
playwright-cli --s=default snapshot          # iframe 内元素带跨帧前缀(如 f1e*)
playwright-cli --s=default click f1e55        # 按 ref 点, 能穿透 iframe
```

先手工点一遍确认「点目录 → 点条目 → 右上 `...` → 导出菜单项」这条链路，再写脚本。

### 2.3 批量脚本

见 `export_feishu_plugin.py`（`connect_over_cdp`）。核心循环：

```
连 CDP → 找页面 → goto 列表页 → 自动发现顶层目录 → 逐目录:
  选目录(带竞态校验+重试) → 等表格刷新到位 → 逐条:
    点条目名 → 详情右上 more → 导出菜单项 → expect_download 存盘 →
    Esc×2 回列表 → 目标文件已存在则跳过(幂等)
```

---

## 3. 踩过的坑（下次直接避开）

1. **「手动点导出没下载」≠ 失败。** Playwright 一挂 CDP 就把浏览器下载行为设成
   `allowAndName`：文件存成 **GUID 名的临时文件**、不弹下载条、不用真名。Playwright 收到
   `download` 事件（含 `suggested_filename` + 临时路径），脚本 `download.save_as(dest)`
   按正确名落盘。所以手动点「看着像没反应」（只多一个 GUID 文件），但字节是完整的。
   **副作用**：调试 Chrome 挂着 CDP 期间，里面**所有**下载都会变 GUID 名，关掉调试实例即恢复。

2. **选目录后表格是异步刷新，有竞态。** footer「共 N 条」会**先**变、表格行**后**变。
   立即读列表会读到上一个目录的旧行 → 把条目导错目录（真踩过：目录A 的条目被导进目录B）。
   **修法**：点目录后轮询等到「首行文本相对旧列表变化」且「行数 == 共N条(取 min(N,20))」
   稳定 2 次，再读列表。见 `wait_list_refreshed()`。

3. **跨域 iframe 定位别只匹配路径关键字。** 详情页主 frame 的 URL 里 `parentUrl=` 查询串
   **也含**插件路径关键字，会误命中主 frame。要用「插件域名 `projectplg.feishupkg.com`
   + 路径特征」双条件。见 `list_frame()`。

4. **每条导出前再校验一次目录标题**（右侧面板标题 == 当前目录名），漂移了就重选目录，双保险。

5. **幂等 + 断点续跑**：目标文件已存在就跳过；中途挂了重跑不重复导。

6. **坐标空间会漂**：扩展类工具的坐标在「最近截图空间 / 视口空间」间会漂，别在跨域 iframe 上
   纠结坐标——直接上 Playwright ref / `frameLocator`。

---

## 4. 数据量大时怎么扩

逐层点击几十个条目约几分钟。若到成百上千：

- **优先走后端 API，别逐层点。** 抓包看插件调的接口（飞书用例管理是
  `project.feishu.cn/m-api/v1/builtin_app/common_api/filter_search`、
  `.../test_management/directory/query`），带 cookie 可用 `page.request` 直接调，
  **批量拿清单 + ID**，再对每个条目 `goto` 它的 detail URL 直接导，省掉逐层点击。
- **并发**：多开 detail tab 或多个 Playwright context 并行（注意下载目录冲突、目标站限流、
  别把主 profile 锁死——用独立副本 profile）。
- **健壮性**：失败重试、进度日志、幂等续跑，是长任务标配。
- **导出物二次加工**（如转 md）：解析结构后写纯离线转换器，别在浏览器里搞——见
  `xmind_to_markdown.py`。

---

## 5. 快速复跑

```bash
export FEISHU_PLUGIN_URL='https://project.feishu.cn/<space>/meegoPlg/<PLUGIN_ID>'
./start-debug-chrome.sh
python -m venv venv && . venv/bin/activate && pip install -r requirements.txt && playwright install chromium
python export_feishu_plugin.py            # 全部目录(自动发现)
for f in exports/*/*.xmind; do python xmind_to_markdown.py "$f"; done   # 可选: 转 md
```
