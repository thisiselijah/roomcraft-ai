# Module C 服務

把 `run.py live` 的流程（中文指令 → 語意解析 → SpatialLM 參照物 → 位姿提出與掃描驗證）
包成 HTTP API，供 web-ui 的 AI 對話框使用。語言模型預設走 llama.cpp，可在 macOS 執行。

## 啟動

```bash
cd module_c
bash scripts/start_llama_server.sh                      # 終端機 1：MiniCPM5（GGUF）在 :8090
cd service && ../.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8110   # 終端機 2
```

環境準備（`.venv`、GGUF 模型）見 `../README.md` 的「用 llama.cpp 跑語意與擺放模型」。
服務另外需要 `fastapi`、`uvicorn`：`uv pip install --python ../.venv/bin/python fastapi uvicorn`。

web-ui 透過 `/api/module-c/*` 轉發（預設 `http://127.0.0.1:8110`，可用 `MODULE_C_URL`、
`MODULE_C_TOKEN` 設定）。

## API

| 方法 | 路徑 | 說明 |
|---|---|---|
| `GET` | `/health` | 語言模型後端與狀態 |
| `GET` | `/rooms` | 有 SpatialLM 快取的房間（目前為包內的 `demo`） |
| `GET` | `/rooms/{room}` | 房間 SHA-256、地面高度、辨識到的物件 |
| `GET` | `/assets` | 可擺放的資產（尺寸、中文別名） |
| `POST` | `/rooms/{room}/placements` | `{instruction, existing}`，回傳 `202` 與工作 |
| `GET` | `/placements/{id}` | 工作狀態；完成後 `result` 含 `status`、`accepted`（位姿與 `base_center`）、`actions`（參照物與候選 ID） |

`existing` 是呼叫端已擺放的物件，以掃描座標的定向方框表示：
`{center: [x,y,z], size: [sx,sy,sz], yaw: 度}`。服務會把方框表面取樣成點，加入碰撞檢查。

座標皆為掃描座標（公尺、Z 朝上）。`pose.center` 是資產包圍盒中心、`rotation` 是 XYZ
歐拉角（度），與 `summary.json` 相同；`base_center` 是擺放後資產的底部中心。

## 設定

| 變數 | 預設 | 說明 |
|---|---|---|
| `MODULE_C_LLM` | `llamacpp` | `llamacpp` 或 `transformers`（CUDA BF16） |
| `LLAMA_SERVER_URL` | `http://127.0.0.1:8090` | llama-server 位址 |
| `MODULE_C_DATA_DIR` | `./data` | 工作輸出（每個工作的 `summary.json`、`inferences.json`） |
| `MODULE_C_TOKEN` | 無 | 設定後需帶 `Authorization: Bearer <token>` |

工作一次跑一個；每個請求從房間快取重建場景，不保留前一次擺放的狀態，
已擺放的物件一律由呼叫端透過 `existing` 提供。

## 測試

```bash
../.venv/bin/python -m pytest -q        # 需要 llama-server 在執行
```

## 限制

- 只有包內房間（`demo`）可用；新房間要先用 SpatialLM（CUDA）建立快取。
- 資產限 Module C 的 canonical 資產（狗、鯊魚、單椅）。
- 支援「旁邊」「上面」「底下」；「裡面」需要容器內部幾何，目前回報無法擺放。
