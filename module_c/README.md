# Module C：中文指令 → 驗證過的擺放位姿

把「把鯊魚擺到床上」這類指令，轉成房間點雲裡經過掃描驗證的 3D 位姿，並以 HTTP 服務提供給 web-ui。

1. **房間辨識**：SpatialLM 從房間點雲辨識牆、門、窗與家具框（layout），轉成快取；同一房間只需一次。
2. **語意解析**：MiniCPM5-2B 把指令解析成「資產、參照物、關係（旁邊／上面／底下）、選擇條件（靠窗、靠門、ID）」。
3. **擺放與驗證**：MiniCPM5 提出位姿，以掃描點雲檢查碰撞、淨空、支撐與關係；最多三輪，最後從通過幾何檢查的候選中選擇。
4. **輸出**（選用）：三階段點雲、HTML 漫遊、Rerun、PNG；有 Blender 時以 GALA 的燈光設定渲染。

## 目錄

```
module_c/
├── pipeline/
│   ├── run.py                 CLI：live（擺放）、scan（SpatialLM）、convert（layout → 場景）
│   ├── Integrate/             擺放流程：grounding、placement、live、prepare、輸出、Blender 渲染、LLM 後端
│   ├── SpatialLM/             SpatialLM 推論（layout 辨識）
│   ├── GALA/                  Blender 場景與燈光設定（渲染用）
│   ├── requirements*.txt      主環境、MiniCPM（transformers）、SpatialLM 環境
│   └── tools/                 check_llamacpp_parity.py 與 BF16 錄製紀錄
├── service/                   FastAPI 服務（app.py、test_app.py、requirements.txt）
├── setup/                     setup_linux.sh（CUDA）、setup_mac.sh、start_llama_server.sh
├── examples/room/             包內房間：SpatialLM layout、資產校正矩陣；點雲在 points/、meshes/（不進 git）
└── SOURCES.md                 程式、模型與資料的來源與授權
```

不進 git 的執行環境：`.venv/`、`.venv-spatiallm/`、`models/`、`runtime/`（Blender）、`outputs/`、`service/data/`。

## 部署

| 平台 | 安裝 | 能做的事 |
|---|---|---|
| Linux x86_64 + NVIDIA（BF16） | `bash module_c/setup/setup_linux.sh --live --spatiallm` | 全部：SpatialLM 辨識新房間、transformers MiniCPM5、Blender 渲染 |
| Linux 只要擺放 | `bash module_c/setup/setup_linux.sh --llamacpp --skip-blender` | 用 layout 建房間、llama.cpp 擺放 |
| macOS | `bash module_c/setup/setup_mac.sh` | 用 layout 建房間、llama.cpp 擺放；Blender 選用 |
| macOS Apple Silicon 加 SpatialLM | `bash module_c/setup/setup_mac.sh --spatiallm` | 再加上 SpatialLM 在 Apple GPU 辨識新房間，demo 房間約 12 秒（語言模型走 llama.cpp） |

SpatialLM 在沒有 CUDA 的機器上：點雲編碼器（Sonata）的 spconv 稀疏卷積與 torch_scatter 改用純 PyTorch 實作
（`pipeline/SpatialLM/spatiallm/model/sparse_compat.py`：先算好 27 個鄰居索引再 gather＋矩陣乘法、`scatter_reduce`），
flash attention 改用 PyTorch 的 SDPA（分批計算）；權重不變，有 CUDA 套件時行為與原本相同。
與 CUDA 產生的 demo layout 比對：同一輪取樣（seed 0）得到相同的 6 面牆（L 形，端點差 5–7.5 cm）、2 扇門、1 扇窗；
不同 seed 之間的差異（4 或 6 面牆、有無門窗）來自 SpatialLM 本身的取樣。
macOS 上 torch 與 open3d 各帶一份 OpenMP，`inference.py` 因此固定 `OMP_NUM_THREADS=1`（同時跑多執行緒會死結）。

SpatialLM 的語言模型（Qwen2.5-0.5B）可改由 llama.cpp 生成（`pipeline/SpatialLM/llamacpp/`）：
`export_gguf.py` 把它單獨轉成 Q8_0 GGUF（`models/spatiallm-gguf/`，需要同版本的 llama.cpp 原始碼），
點雲編碼器與投影層仍在 PyTorch（只載入這兩部分），算出的向量取代 `<|point_pad|>` 接進提示，
由 `spatiallm_llama.c`（連結 libllama 的小程式，另一個程序，避開 ggml 與 open3d 的 OpenMP 衝突，首次使用時自動編譯）生成。
demo 房間 25 秒 → 約 12 秒；與 CUDA layout 比對，牆端點差 2.5–7.5 cm（SpatialLM 座標的 1–3 格）、門窗差 0–7.5 cm。
GGUF 存在時 `run.py scan`（與 `POST /rooms`）自動使用；`MODULE_C_SPATIAL_LLM=transformers` 改回 PyTorch 生成。

啟動（從 repo 根目錄用 `scripts/dev.sh` 會一起啟動 llama-server 與服務）：

```bash
bash module_c/setup/start_llama_server.sh                                   # llama.cpp 後端，:8090
cd module_c/service && ../.venv/bin/python -m uvicorn app:app --port 8110   # 服務
MODULE_C_LLM=transformers ../.venv/bin/python -m uvicorn app:app --port 8110  # CUDA 上改用 transformers
```

兩個後端用相同的聊天模板、關閉思考、greedy、最多 110 個 token；選項題在 llama.cpp 以 grammar 限制。
`pipeline/tools/check_llamacpp_parity.py` 會把錄下的 BF16 呼叫重送 llama.cpp 比對（提示 8/8 相同、輸出 6/8 相同、候選選擇一致）。

## 部署到遠端機器（Docker + Tailscale）

服務與 Tailscale sidecar 一起跑在容器裡，只能從 tailnet 以 `https://module-c.<tailnet>.ts.net` 存取，主機與網際網路都沒有開放埠。

### 1. 遠端機器前置
- Linux x86_64 + NVIDIA 驅動
- Docker、Docker Compose、[nvidia-container-toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/)
- 確認容器看得到 GPU：`docker run --rm --gpus all nvidia/cuda:12.8.0-base-ubuntu22.04 nvidia-smi`

### 2. Tailscale 管理後台（一次）
- 開啟 MagicDNS 與 HTTPS 憑證
- 建立一把 auth key

### 3. 在遠端機器
```bash
git clone https://github.com/thisiselijah/roomcraft-ai.git
cd roomcraft-ai/module_c/deploy
cp .env.example .env
# 編輯 .env：TS_AUTHKEY、MODULE_C_TOKEN（openssl rand -hex 32）
docker compose up -d --build
docker compose logs -f module-c     # 第一次會下載模型（MiniCPM5 約 5 GB），等它跑完
```

要 demo 房間的話，把範例點雲從本機複製過去（點雲不在 git），再 `docker compose up -d`：
```bash
rsync -av module_c/examples/room/points module_c/examples/room/meshes <遠端>:roomcraft-ai/module_c/examples/room/
```

### 4. 確認
從任一台在 tailnet 上的機器：
```bash
curl -H "Authorization: Bearer <MODULE_C_TOKEN>" https://module-c.<你的tailnet>.ts.net/health
```

### 5. web-ui 連過去
跑 web-ui 的機器也加入 tailnet，在 `web-ui/.env.local`：
```bash
MODULE_C_URL=https://module-c.<你的tailnet>.ts.net
MODULE_C_TOKEN=<與遠端 .env 相同>
```
然後 `scripts/dev.sh web module-b`（不在本機啟動 Module C）。

**更新**：遠端 `git pull && docker compose up -d --build`；模型與資料在 volume 裡會保留。

`deploy/.env` 的其他設定：`MODULE_C_LLM`（`transformers` 預設，或 `llamacpp` 並加 `--profile llamacpp`）、
`WITH_TRANSFORMERS`／`WITH_SPATIALLM`／`WITH_BLENDER`（不需要的設 `0` 縮小映像檔）、`SCENE_DIR`（`POST /rooms` 可用 id 指定的房間）。
沒有 GPU 想先試：`MODULE_C_TOKEN=dev docker compose -f compose.yaml -f compose.local.yaml --profile llamacpp up --build`（服務在 `http://127.0.0.1:8111`）。

## API（:8110，web-ui 經 `/api/module-c/*` 轉發）

| 方法 | 路徑 | 說明 |
|---|---|---|
| `GET` | `/health` | 語言模型、SpatialLM、Blender 是否可用 |
| `GET` | `/rooms`、`/rooms/{id}` | 房間狀態、點雲指紋、辨識到的物件（`demo` 為包內房間） |
| `POST` | `/rooms` | multipart：`scene`（`MODULE_C_SCENE_DIR/<id>/<id>.ply`）或上傳 `cloud`（公尺、Z 朝上），可選 `layout`（SpatialLM layout.txt）、`room_id`、`name`。有 layout 在 CPU 轉換；沒有則跑 SpatialLM（CUDA，或 Apple Silicon 的 MPS） → `202` |
| `DELETE` | `/rooms/{id}` | 刪除自建房間 |
| `GET` | `/assets` | 內建（狗、鯊魚、單椅）與自訂資產：尺寸、底部中心、中文別名 |
| `POST` | `/assets` | multipart：`name`、`file`（RGB PLY，公尺）、`up_axis`（`z` 或 `y`，Module B 輸出用 `y`）、`aliases`（逗號分隔的中文別名） |
| `DELETE` | `/assets/{name}` | 刪除自訂資產 |
| `POST` | `/rooms/{id}/placements` | `{instruction, existing, outputs, render}` → `202`；`existing` 是已擺放物件（掃描座標的定向方框），加入碰撞檢查 |
| `GET` | `/placements/{id}` | 狀態；`result` 含 `status`、`accepted`（`pose`、`base_center`）、`actions`（參照物與候選 ID） |
| `GET` | `/placements/{id}/files/{path}` | `outputs`／`render` 產生的 PLY、HTML、RRD、PNG、`scene.blend` |

座標為掃描座標（公尺、Z 朝上）。`pose.center` 是資產包圍盒中心、`rotation` 是 XYZ 歐拉角（度）；`base_center` 是擺放後資產的底部中心。
資產的 canonical 格式：公尺、Z 朝上、原點在包圍盒中心；上傳時會自動置中，Y 朝上的檔案會轉成 Z 朝上。

## 設定（環境變數）

| 變數 | 預設 | 說明 |
|---|---|---|
| `MODULE_C_LLM` | `llamacpp` | `llamacpp` 或 `transformers`（CUDA BF16，需 `--live` 安裝） |
| `LLAMA_SERVER_URL` | `http://127.0.0.1:8090` | llama-server 位址 |
| `MODULE_C_DATA_DIR` | `service/data` | 房間、自訂資產與工作輸出 |
| `MODULE_C_SPATIAL_PYTHON`／`MODULE_C_SPATIAL_MODEL` | `.venv-spatiallm/bin/python`／`models/spatiallm` | SpatialLM 環境與權重 |
| `MODULE_C_BLENDER` | `BLENDER_BIN`、`runtime/…`、或 PATH 上的 `blender` | Blender 執行檔 |
| `MODULE_C_SAMPLES` | `24` | Blender 渲染採樣數 |
| `MODULE_C_SCENE_DIR` | `../scene` | `POST /rooms` 可用 `scene` 指定的房間 |
| `MODULE_C_TOKEN` | 無 | 設定後需帶 `Authorization: Bearer <token>`（web-ui 端設 `MODULE_C_TOKEN`） |

工作（建房間、擺放）一次跑一個；房間、資產與工作都存在資料夾裡，重啟後保留，進行中的工作會標成失敗。

## CLI

```bash
cd module_c
.venv/bin/python pipeline/run.py live --llm llamacpp --point-cloud-only --instruction '把鯊魚擺到床上' --output outputs/demo
.venv/bin/python pipeline/run.py live --room room.ply --layout layout.txt --cache outputs/my_cache --instruction '…' --output outputs/my_room
.venv/bin/python pipeline/run.py scan --cloud room.ply --layout outputs/layout.txt        # SpatialLM（CUDA 或 Apple Silicon）
.venv/bin/python pipeline/run.py live --assets my_assets/ --instruction '把my_chair.ply放到書桌旁邊' --output …
```

自訂資產資料夾可放一份 `asset_names.json`（`{"my_chair": ["我的椅子", "my_chair.ply"]}`）提供中文別名。

## 測試

```bash
cd module_c/service && ../.venv/bin/python -m pytest -q         # CPU 測試；llama-server 有開時含擺放測試
MODULE_C_TEST_GPU=1 ../.venv/bin/python -m pytest -q            # 有 SpatialLM（CUDA 或 Apple Silicon）與 Blender：辨識與渲染
```

## 限制

- 擺放關係支援旁邊、上面、底下；「裡面」需要容器內部幾何，會回報 `reference_interior_geometry_required`。
- 參照物類別來自 SpatialLM；掃描漏框或分錯類時，指令會找不到參照物。
- 已移除原始實驗重建（`run.py replay`：GALA Bullet、VHACD／XPBD 物理修正與其渲染）與相關紀錄，可從 git 取回：`git show 0b47dd9:module_c/Integrate/replay.py`。
