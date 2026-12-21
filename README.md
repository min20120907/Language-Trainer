# 英日德韓四語種 Discord 學習機器人

免 Make.com、免輪詢、資料落地本機 SQLite（WAL），結合 `gemini-3.5-flash-lite` 免費額度、本機 OpenAI 相容 LLM（`qwen3.8-27b` / `inkling-2-mini`）、`edge-tts`（日文可無痛切換 `irodori-tts`）、本機 SearXNG 與 Pillow 字卡。

## 1. 快速啟動

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# 編輯 .env 填入 DISCORD_BOT_TOKEN、四個頻道 ID、GEMINI_API_KEY
python3 main.py
```

## 2. Discord Developer Portal 檢查清單

1. **Bot -> Privileged Gateway Intents**：開啟 `Message Content Intent`。
2. **OAuth2 -> URL Generator**：勾選 `bot`、`applications.commands`，權限勾選：
   - `Send Messages`
   - `Send Messages in Threads`
   - `Create Public Threads`
   - `Attach Files`
   - `Embed Links`
   - `Read Message History`

## 3. Linux / Ubuntu 字型建議（讓 Pillow 字卡正常顯示中日韓）

```bash
sudo apt-get update && sudo apt-get install -y fonts-noto-cjk
```

## 4. Webhook 手動觸發測試

```bash
curl -X POST http://127.0.0.1:8765/webhook/trigger \
  -H "Content-Type: application/json" \
  -H "X-Webhook-Secret: change_me_to_random_string" \
  -d '{"langs": ["ko", "ja"]}'
```

## 5. `systemd` 常駐範例

`/etc/systemd/system/polyglot-bot.service`:

```ini
[Unit]
Description=Polyglot Discord Learning Bot
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/path/to/polyglot-discord-bot
ExecStart=/path/to/polyglot-discord-bot/.venv/bin/python main.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

啟用：`sudo systemctl enable --now polyglot-bot`

## 6. 日後切換日文 `irodori-tts`

只需在 `.env` 填入 `IRODORI_TTS_URL=http://127.0.0.1:8000` 並重啟服務即可；若服務暫時離線會自動 fallback 回 `edge-tts`。
