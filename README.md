# RoomCraft AI

| 目錄 | 內容 |
|---|---|
| `web-ui/` | 點雲檢視器與擺放介面（Next.js） |
| `module_a/` | 手機影片 → 公尺尺度房間點雲（伺服器計算、結果存在使用者電腦）；`service/` 是 HTTP 服務 |
| `module_b/` | 家具照片 → 公尺尺度點雲；`service/` 是 HTTP 服務 |
| `module_c/` | 中文指令 → 驗證過的擺放位姿；`service/` 是 HTTP 服務 |
| `object/` | 內建家具的照片與點雲 |
| `scene/` | 房間掃描（`.ply` 不進 git，請用自己的影片重建或上傳點雲） |
| `eval/placement/` | 擺放實驗：題目、評分程式、結果與圖表（實驗用的房間點雲未公開） |

## 本機啟動

```bash
scripts/dev.sh                      # 全部啟動，Ctrl+C 一起停止
scripts/dev.sh web module-b         # 只啟動部分服務
scripts/dev.sh --device mps         # Module B 的 SF3D 用哪個 torch 裝置：cuda | mps | cpu | auto（預設）
scripts/dev.sh --prod                # 正式架站：先 next build，再以 next start 提供網頁
```

| 服務 | 埠 | 說明 |
|---|---|---|
| `llama` | 8090 | llama-server，跑 MiniCPM5（GGUF） |
| `chat`（選用） | 8091 | llama-server，跑聊天用的較大模型（Qwen3.5-9B，約 5.4 GB 顯示記憶體）；有 `module_c/models/chat/Qwen3.5-9B-Q4_K_M.gguf` 時隨 `llama` 啟動，`CHAT_MODEL=` 可關閉。重建影片等需要 GPU 的工作會先把它卸載，下一句聊天再載入 |
| `module-c` | 8110 | Module C 擺放服務（需要 `llama`） |
| `module-b` | 8100 | Module B 家具生成服務 |
| `module-a` | 8120 | Module A 房間重建服務（需要 CUDA GPU） |
| `web` | 3123 | web-ui，開 http://localhost:3123 |

只有 `web` 對外開放；其他服務只聽 127.0.0.1，由 web-ui 的 `/api/module-*/` 轉發。
埠可用 `LLAMA_PORT`、`MODULE_C_PORT`、`MODULE_B_PORT`、`MODULE_A_PORT`、`WEB_PORT` 改；日誌在 `.logs/<服務>.log`。
腳本啟動前會檢查依賴，缺什麼會直接告訴你怎麼裝：

- `llama`：`llama-server`（macOS：`brew install llama.cpp`；Linux + NVIDIA：從 [llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases) 下載 `llama-<版本>-bin-ubuntu-cuda-12.8-x64` 與同版本的 `cudart-…`，解壓到同一個資料夾，再把 `llama-server` 連結到 PATH；`llama-server --list-devices` 應列出 `CUDA0`。CPU 版也能用，但在 RTX 5060 Ti 主機上擺放一次約 20 秒，CUDA 版約 2–4 秒、常駐約 2.8 GB 顯示記憶體）與 `module_c/models/minicpm5-gguf/MiniCPM5-2B-Q8_0.gguf`
- `module-c`：`module_c/.venv`（`bash module_c/setup/setup_mac.sh`；Linux + CUDA 用 `setup_linux.sh`）
- `module-b`：`uv`；SF3D 與多物件（選用）另需 `module_b/setup/setup_sf3d_mac.sh`（macOS）或 `module_b/setup/setup_sf3d.sh`（Linux + CUDA）
- `module-a`：`module_a/.venv`（`bash module_a/setup/setup_linux.sh`），或以 `MODULE_A_PYTHON` 指定已裝好 torch 的 Python
- `web`：`web-ui/node_modules`（`cd web-ui && npm install`）
