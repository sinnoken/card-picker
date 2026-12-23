# 這筆刷哪張

選通路、填金額，網頁告訴你該刷哪張卡。權益由 Claude API 定期查證，經你核准後才上線。

目前收錄 2 張（國泰 CUBE、台新 Richart），其餘 6 張待第一次查證。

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
- 排程在台灣時間每月 1、20 日 09:17 執行，也可到 **Actions → 查證權益 → Run workflow** 手動執行。
- `cards` 填卡片 id，例如 `cube richart`；填 `all` 才會查全部。卡片 id 見 `data/cards.json`。
- 完成後會開一個 PR，列出新增、移除與未能確認的項目。抽查來源連結後合併，網站會自動更新。
- 某張卡查證失敗時，會保留舊資料並在 PR 註明。
- 公開 repo 連續 60 天沒有活動時，GitHub 會停用排程，需到 Actions 頁重新啟用。

## 檔案
| 路徑 | 用途 |
|---|---|
| `data/cards/*.json` | 各卡權益，可手動修改 |
| `data/cards.json` | 追蹤的卡片與官方網域 |
| `data/channels.json` | 通路清單；`foreign` 是「會收海外手續費」的預設推估 |
| `prompts/collect.md` | 查證提示詞 |
| `scripts/collect.py` | 呼叫 API、比對來源、產生報告 |
| `site/calc.js` | 計算與排序規則 |

模型預設為 `claude-sonnet-5-6`，可在 repo 變數 `CLAUDE_MODEL` 更換。

## 本機執行
```
pip install -r requirements.txt pytest
python -m pytest -q && node --test tests/calc.test.js
python scripts/build.py        # 產生 _site/index.html，直接用瀏覽器開啟
```

## 已知限制
- 銀行頁面若靠 JavaScript 載入或封鎖抓取，該卡會查證失敗，需手動填 JSON。
- 一次只算一筆消費；有加碼上限的方案，已刷金額要自己在「我的卡片等級」填入。
- 初始兩張卡的資料是 2026-12-23 人工整理，`evidence` 欄為空，第一次自動查證後會補上。
- 台新假日刷（國定假日 2%）尚未納入計算。
