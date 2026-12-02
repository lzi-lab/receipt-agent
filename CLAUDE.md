# 發票收據記帳 Agent

在 Discord 收收據照片，用 `claude -p` 辨識，分人記帳並回覆結果的本機程式。

- 開始任何工作前先讀 docs/architecture.md
- 四段防護要用清楚的註解標起來（開始 / 結束），預設全部開啟
- 不可以把 .env commit 進 git；DATA_DIR（data/）裡的照片和 Excel 也不要 commit
- 改完程式執行 `uv run pytest`
