# RoomCraft AI

| 目錄 | 內容 |
|---|---|
| `web-ui/` | 點雲檢視器與擺放介面（Next.js） |
| `module_b/` | 家具照片 → 公尺尺度點雲；`service/` 是 HTTP 服務 |
| `module_c/` | 中文指令 → 驗證過的擺放位姿；`service/` 是 HTTP 服務 |
| `scene/`、`object/` | 房間掃描與家具點雲（`.ply` 不進 git） |

## 本機啟動

```bash
scripts/dev.sh                      # 全部啟動，Ctrl+C 一起停止
scripts/dev.sh web module-b         # 只啟動部分服務
scripts/dev.sh --device mps         # Module B 的 SF3D 用哪個 torch 裝置：cuda | mps | cpu | auto（預設）
```

| 服務 | 埠 | 說明 |
|---|---|---|
| `llama` | 8090 | llama-server，跑 MiniCPM5（GGUF） |
| `module-c` | 8110 | Module C 擺放服務（需要 `llama`） |
| `module-b` | 8100 | Module B 家具生成服務 |
| `web` | 3123 | web-ui，開 http://localhost:3123 |

埠可用 `LLAMA_PORT`、`MODULE_C_PORT`、`MODULE_B_PORT`、`WEB_PORT` 改；日誌在 `.logs/<服務>.log`。
腳本啟動前會檢查依賴，缺什麼會直接告訴你怎麼裝：

- `llama`：`llama-server`（`brew install llama.cpp`）與 `module_c/models/minicpm5-gguf/MiniCPM5-2B-Q8_0.gguf`
- `module-c`：`module_c/.venv`（`bash module_c/setup/setup_mac.sh`；Linux + CUDA 用 `setup_linux.sh`）
- `module-b`：`uv`；SF3D 與多物件（選用）另需 `module_b/setup/setup_sf3d_mac.sh`（macOS）或 `module_b/setup/setup_sf3d.sh`（Linux + CUDA）
- `web`：`web-ui/node_modules`（`cd web-ui && npm install`）
