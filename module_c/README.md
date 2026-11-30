# SpatialLM + Integrate + GALA 房間擺放

在 Linux x86_64 或 Windows 的 WSL2 Ubuntu x86_64 使用 Python 3.11。首次安裝需要網路。發送這個資料夾或 ZIP 後，組員可直接從包內的案例重建或執行自己的指令。

[使用手冊](USER_GUIDE.md)涵蓋安裝、自有資料、互動檢視與問題排查。

## 用中文語意指令擺放

需要支援 BF16 的 NVIDIA GPU。安裝腳本建立獨立環境、下載官方 MiniCPM5-2B 與 Blender 4.5.0。預設房間使用包內已保存的 SpatialLM layout。

```bash
cd module_c
bash setup.sh --live
.venv/bin/python run.py live \
  --instruction '可以把狗狗挪到床邊的地上嗎？' \
  --instruction '幫我把鯊魚擺到床上。' \
  --output outputs/bedroom
```

程式會解析資產、目標類別、空間關係與選擇條件，再從房間清單選出參照物 ID。可用「靠窗」「靠門」或物件 ID 區分同類物件。指令有多個可能的參照物時，摘要會列出候選 ID，該條指令暫停擺放。沒有找到相符物件時也會回報。

同一執行中可重複傳入 `--instruction`，先後擺入的物品都會保留。不同執行可透過 `--resume` 延續同房間已擺放的物件。程式會檢查房間指紋和各資產的點雲，並把它們加入新碰撞檢查。

```bash
.venv/bin/python run.py live --resume outputs/bedroom/01 \
  --instruction '把shark.ply擺到床上。' --output outputs/bedroom_follow_up
```

新輸出請給新的 `--output`。預設使用狗、鯊魚、單椅的公尺尺度 canonical PLY。可透過 `--assets` 指定另一個 canonical RGB PLY 資料夾，指令可寫檔名。中文別名集中在 `Integrate/asset_names.json`。要快速試跑點雲、HTML、RRD 與 PNG，可加上 `--point-cloud-only`。只需要點雲功能時，安裝可用 `bash setup.sh --live --skip-blender`。使用已有模型可設 `MINICPM_MODEL_DIR`，使用已有 Blender 可傳 `--blender /path/to/blender`。

本次驗收涵蓋「旁邊」與「上面」。偵測或掃描幾何不足時會明確回報。「裡面」需要可驗證的容器內部幾何。現有入口新增資產到掃描場景，也能延續已放入的資產作為碰撞物。

## 新房間只需辨識一次

```bash
bash setup.sh --live --spatiallm
.venv/bin/python run.py live --room /path/to/room.ply \
  --cache outputs/my_room_cache \
  --instruction '在靠窗那張床旁擺一隻小狗' --output outputs/my_room_first
.venv/bin/python run.py live --cache outputs/my_room_cache \
  --instruction '把鯊魚放到床上' --output outputs/my_room_next
```

建立快取時使用 SpatialLM1.1-Qwen-0.5B 辨識。已知該 PLY 的 SpatialLM layout 時，可以用 `--room` 搭配 `--layout /path/to/layout.txt` 建立快取。同一份快取會重用。可用 `--spatial-python` 和 `--spatial-model` 指定現有本機環境與模型。此流程取代先前帶固定指令的 `live` 示範。三維驗證保留整室點雲，用目前指令解析出的參照物和觀測面驗證位姿。

每條指令在所選目錄下有自己的 `01/`、`02/` 等子目錄。成功時會匯出：

| 內容 | 檔名 |
|---|---|
| 三階段 RGB 點雲 | `01_original.ply`、`02_converted.ply`、`03_room_with_objects.ply` |
| 可離線第一人稱點雲 | `room_walkthrough.html`、`room_pointcloud.rrd` |
| 點雲圖 | `3d_cutaway.png`、`top.png` |
| Blender 圖及可編輯場景 | `04_blender/3d_cutaway.png`、`04_blender/top.png`、`04_blender/scene.blend` |
| 參照物、推論與驗證紀錄 | `grounding.json`、`inferences.json`、`summary.json` |

HTML 中可切換三階段資料。「進入房間」後以 WASD 移動、Q/E 升降、拖曳轉頭。雙擊鎖定滑鼠，Esc 解除。Rerun 的 `stage` 時間軸也能切換三個階段。父目錄的 `session.json` 記錄每條指令的狀態和 SpatialLM 呼叫次數。擺放驗證已通過但渲染失敗時，摘要會保留位姿、點雲與渲染錯誤。

## 重建原始實驗

這個入口可用 CPU。它重跑保存的 SpatialLM layout、三件資產、既有位姿驗證、GALA Bullet 和 VHACD／XPBD，再用 Blender 重新渲染。原始成品使用已通過掃描驗證的位姿。官方物理輸出會另外保存。新 `live` 指令以本次驗證通過的位姿渲染。

```bash
bash setup.sh
.venv/bin/python run.py replay
```

預設輸出到 `outputs/replay/`。可用 `--rebuild-meshes` 從掃描重建網格。各階段的 Blender 圖、三份點雲、RRD、HTML 和驗證結果都會匯出。 [驗收紀錄](VALIDATION.md)

## 單獨執行辨識和轉換

```bash
.venv/bin/python run.py scan --cloud /path/to/room.ply --layout outputs/layout.txt
.venv/bin/python run.py convert --cloud /path/to/room.ply \
  --layout outputs/layout.txt --output outputs/converted
```

用 `convert` 時可用 `--boundary-json`、`--floor-z` 和 `--scene-height` 提供掃描的測量值。若使用 Conda 提供 Python 3.11，可先執行 `conda create -n delivery-py311 python=3.11` 和 `conda activate delivery-py311`，再用 `PYTHON311=python bash setup.sh` 安裝。原始碼、模型與資料出處見 [來源與範圍](SOURCES.md)。

## 用 llama.cpp 跑語意與擺放模型（macOS／無 NVIDIA GPU）

`live` 的 MiniCPM5-2B 可以改由 llama.cpp 的 `llama-server` 執行（GGUF），在 Apple Silicon（Metal）或 CPU 上都能跑，不需要 BF16 CUDA。SpatialLM 辨識新房間仍需要 CUDA；使用包內房間或既有快取時不需要。

```bash
brew install llama.cpp                       # 或自行編譯，提供 llama-server
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python -r requirements.txt
mkdir -p models/minicpm5-gguf
curl -fL -o models/minicpm5-gguf/MiniCPM5-2B-Q8_0.gguf \
  https://huggingface.co/openbmb/MiniCPM5-2B-GGUF/resolve/main/MiniCPM5-2B-Q8_0.gguf
bash scripts/start_llama_server.sh           # 另開一個終端機，預設 http://127.0.0.1:8090

.venv/bin/python run.py live --llm llamacpp --point-cloud-only \
  --instruction '幫我把鯊魚擺到床上。' --output outputs/llamacpp_shark
```

也可以設定 `MODULE_C_LLM=llamacpp` 取代 `--llm`，用 `--llama-server` 或 `LLAMA_SERVER_URL` 指定其他位址。解碼設定與原版相同（同一個聊天模板、關閉思考、greedy、最多 110 個 token；選項題用 grammar 限制只能回答選項編號）。GGUF 是量化權重（預設 Q8_0），輸出可能和 BF16 略有差異；`summary.json` 的 `model.backend` 會記錄 `llama.cpp`，選項分數改記 log-probability。

`scripts/check_llamacpp_parity.py` 會把 `outputs/*/inferences.json` 裡記錄的提示重新送進 llama.cpp，檢查提示是否逐字相同、輸出是否一致。
