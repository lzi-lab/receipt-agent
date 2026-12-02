# Discord 設定

Discord 網頁偶爾改版，按鈕位置可能略有不同。

## Server 與頻道
1. Discord 左側按「＋」→ 建立自己的伺服器。
2. 建一個文字頻道，例如 `receipts`。
3. 使用者設定 → 進階 → 打開「開發者模式」。
4. 對頻道按右鍵 →「複製頻道 ID」，這就是 `CHANNEL_ID`。
5. 邀請同學：對 Server 按右鍵 → 邀請他人。

## Bot
1. 開啟 https://discord.com/developers/applications → New Application。
2. 左側 Bot → 打開 **Message Content Intent**（沒開就讀不到訊息文字和附件）→ 儲存。
3. 同頁按 Reset Token → 複製，只貼進 `.env` 的 `DISCORD_TOKEN`。
   **不可以貼給任何人、貼進對話或 commit。** 外洩就立刻再 Reset。
4. 左側 OAuth2 → URL Generator，Scopes 勾 `bot`，權限勾 View Channels、Send Messages、Attach Files、Read Message History、Add Reactions。
5. 開啟產生的網址，把 bot 邀進自己的 Server。

作業規定每人要用自己的 bot；不要和同學共用。
