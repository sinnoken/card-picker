# 這筆刷哪張

選通路、填金額，網頁告訴你該刷哪張卡。權益由 Claude API 定期查證，經你核准後才上線。

收錄進度以網站顯示為準。

## 設定（約五個步驟）
1. 建立 GitHub repo，把這個資料夾的內容推到 `main`。免費方案的 Pages 需要公開 repo，網站任何人都看得到。
2. **Settings → Pages → Source** 選 **GitHub Actions**。
3. 設定免金鑰登入（見下節）。
4. **Settings → Actions → General** 勾選 **Allow GitHub Actions to create and approve pull requests**。
5. **Actions → 發布網頁 → Run workflow**，網站就會上線。

## 免金鑰登入 Claude API
GitHub 每次執行時用短效憑證換取 API 權限，repo 裡不存任何金鑰。用量仍由 Claude Console 的 API 帳戶付費，建議設定每月花費上限。

1. 在 Claude Console 開啟 **連接至 Claude API → CI 管線 → GitHub Actions**。
2. 規則的 subject 填 `repo:sinnoken@12607544/card-picker@1507976432:ref:refs/heads/main`。2026/7/15 後建立的 repo 會帶數字 ID，少了就會被拒絕。audience 填 `https://api.anthropic.com`。
3. 在 **Settings → Secrets and variables → Actions → Variables** 新增以下變數（不是密鑰，可用一般變數）：

| 變數 | 值 |
|---|---|
| `ANTHROPIC_FEDERATION_RULE_ID` | `fdrl_` 開頭 |
| `ANTHROPIC_ORGANIZATION_ID` | 組織 ID（UUID） |
| `ANTHROPIC_SERVICE_ACCOUNT_ID` | `svac_` 開頭 |
| `ANTHROPIC_WORKSPACE_ID` | `wrkspc_` 開頭；規則涵蓋多個工作區時才需要 |

本機執行 `scripts/collect.py` 時，改用環境變數 `ANTHROPIC_API_KEY`。

## 每次更新
- 排程在台灣時間每月 1、20 日 09:17 執行，也可到 **Actions → 查證權益 → Run workflow** 手動執行。`cards` 填卡片 id，例如 `cube richart`；填 `all` 查全部。
- 完成後會開**草稿 PR**。先看最上方每張卡的結果，再看「首選的改變」表和標示「請確認」的項目，沒問題再按 **Ready for review** 並合併，網站會自動更新。
- 某張卡查證失敗時，會保留舊資料並在 PR 註明原因。
- 公開 repo 連續 60 天沒有活動時，GitHub 會停用排程，需到 Actions 頁重新啟用。

## 資料流程
1. **抓頁**（`fetch.py`，不用 AI）：抓 `cards.json` 列出的官方頁，展開合併儲存格。缺頁、內容過少或找不到必含字串，該卡就不查證，並由 `clues.py` 到上層列表頁找出可能的新網址寫進報告。
2. **抽取**：Claude 一次讀完整張卡的頁面，每個欄位都要附原文。
3. **複查**：另一次獨立呼叫，只找遺漏的條件、上限與排除項目；有問題才修正。
4. **評級**（`validate.py`，不用 AI）：回饋率、期間、通路、上限、條件都能在原文中找到才是「官方確認」；否則是「待確認」，不會成為首選。
5. **比較**（`diff.js`）：用新舊資料各算一次，列出哪些消費的首選改變。

## 檔案
| 路徑 | 用途 |
|---|---|
| `data/cards/*.json` | 各卡權益與原文證據 |
| `data/cards.json` | 追蹤的卡片與必讀官方頁。`default_plan` 是平常停在的方案。`render` 表示要用瀏覽器開啟，`manual` 表示需人工維護 |
| `data/defaults/*.json` | 官方頁讀不到時的預設資料，一律標為待確認；官方頁有寫就不採用 |
| `data/channels.json` | 通路清單與別名。id 不要改，只改名稱；新增通路後要重新查證 |
| `data/payments.json` | 支付方式、類別與別名，和通路、卡片各自獨立 |
| `data/accepts.json` | 各通路收哪些支付，格式見下方；用網站的 `edit.html` 整理 |
| `data/holidays.json` | 國定假日與補假（行政院人事行政總處辦公日曆），每年底補下一年 |
| `prompts/` | 抽取與複查的提示詞 |
| `site/calc.js` | 計算與排序規則 |

模型預設為 `claude-sonnet-5-6`，可在 repo 變數 `CLAUDE_MODEL` 更換。

## 通路收哪些支付
每筆是「通路 × 支付」的一個事實，和卡片權益分開存：
```json
"family": {
  "linepay": {"accept": "yes", "banks": {"ok": ["中信", "台新"], "no": [], "rest": "no"}, "note": "", "source": "official", "source_url": "https://…", "checked": "2026-12-23"}
}
```
- `accept`：`yes` 可用、`no` 不可用、`some` 還沒確認但有線索（寫在 `note`，網站會附上並詢問）。完全不知道就不要列。
- `banks`：發卡銀行限制，省略代表不限。`ok`、`no` 是點名的銀行，`rest` 是其餘銀行：`yes`、`no` 或 `unknown`。
- `source`：`official` 官方、`media` 媒體整理、`self` 親自確認、`rule` 只用於排除。
- 同一通路的不同賣場若付款規則經常不同，另立一個通路，不要塞進 `note`。

整理方式：開啟 <https://sinnoken.github.io/card-picker/edit.html>，改完複製整份 JSON，貼到 GitHub 的 `data/accepts.json` 並提交。格式不對時網站不會更新，會保留舊版。

## 排名規則
- 以扣除海外手續費後的實拿金額排名，只用卡片目前的方案，預設直接刷卡或輸入卡號。
- 需要另外滿足條件的回饋不直接排名，改列為提示並標明原因：活動、切換方案、指定支付、有條件、固定方案、待確認。
- 同一筆消費要「卡片承認這種支付」而且「店家收這種支付」才算。前者看官方條款；後者看 `accepts.json`，沒有資料時：感應支付在實體店視為可用，超商只採信銀行條款點名的組合，其餘由使用者確認並只記在瀏覽器。
- 官方沒寫某種支付有沒有回饋時，標為待確認，不當成有，也不當成沒有。
- 付款方式預設「不限」，由程式建議；指定後，每張卡都用同一種付法比較。

## 本機執行
```
pip install -r requirements.txt pytest playwright && python -m playwright install chromium
python -m pytest -q && node --test tests/calc.test.js
python scripts/fetch.py cube   # 只測試抓頁，不花費用
python scripts/build.py        # 產生 _site/index.html，直接用瀏覽器開啟
```
畫面測試在 `tests/test_ui.py`：操作行為用固定的假資料，不受每月權益更新影響；真實資料只檢查版面與錯誤。任何測試失敗時，網站不會更新。

## 已知限制
- 臺灣銀行網站不允許程式讀取，該卡由人工維護，一律標為待確認。
- 一次只算一筆消費；有加碼上限的方案，已用額度要自己在「卡片」設定填入。
- 引文能證明數字存在，不能保證沒有漏掉其他條件，所以仍需要人工看過 PR。
