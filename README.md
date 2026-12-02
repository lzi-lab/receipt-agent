# 發票收據記帳 Agent

在 Discord 頻道傳收據照片，自動辨識、換算、分人記帳並回覆結果。

## 功能

- **收據辨識**：店家、日期、品項、類別、總額、發票號碼
- **運算**：品項加總核對、外幣換算、每月累計、預算百分比、與上月比較
- **調用之前的結果**：累計、重複發票偵測、查詢、對獎
- **分人處理**：每個帳號的累計、預算、額度各自獨立，只能改自己的紀錄
- **其他**：手動文字記帳、修改與刪除、圓餅圖、匯率與財政部 API、每週日 20:00 主動發週報

| 指令 | 作用 |
|---|---|
| 傳圖片 | 辨識並記帳 |
| `!記 120 午餐 餐飲` | 手動記帳 |
| `!本月` `!圖表` `!最近` | 查詢 |
| `!預算 5000` | 設定自己的每月預算 |
| `!修改 3 150` `!刪除 3` | 更正紀錄 |
| `!對獎` | 對統一發票 |
| `!說明` | 指令清單 |

## 啟動

需要 Python 3.12、uv、已登入的 `claude`。先照 [Discord 設定](docs/discord-setup.md) 取得值，把 `.env.example` 複製成 `.env` 並填好，然後：

```
uv run python -m receipt_agent
```

測試：`uv run pytest`

## 四段防護

1. 檔案與工具隔離：`receipt_agent/analyzer.py` 的 `build_command()`
2. 別人的字不進指令：`receipt_agent/analyzer.py` 的 `build_input()`
3. 檔名清洗：`receipt_agent/store.py` 的 `safe_filename()`
4. Excel 清洗：`receipt_agent/store.py` 的 `safe_cell()`

詳見 [架構文件](docs/architecture.md)。
