# RoomCraft AI

| 目錄 | 內容 |
|---|---|
| `web-ui/` | 點雲檢視器與擺放介面（Next.js） |
| `module_b/` | 家具照片 → 公尺尺度點雲；`service/` 是 HTTP 服務 |
| `module_c/` | 中文指令 → 驗證過的擺放位姿；`service/` 是 HTTP 服務 |
| `scene/`、`object/` | 房間掃描與家具點雲，以及顯示用 mesh（`.ply`、`.glb` 不進 git） |
| `scripts/` | `dev.sh`（啟動服務）、`build_meshes.py`（點雲 → 顯示用 mesh） |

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

## 離線計算

下列結果不進 git（`*.ply`、`*.glb`），換一台機器或資料更新後要在本機重算；web-ui 和服務啟動時不會自動計算。
照順序執行，後一步依賴前一步：

| 步驟 | 指令 | 需要 | 時間 | 產出 | 什麼時候重算 |
|---|---|---|---|---|---|
| 1. 房間與家具點雲 | Module A（不在本 repo）、Module B | — | — | `scene/<id>/<id>.ply`、`object/<dir>/pointcloud.ply` | 重新掃描或新增家具 |
| 2. 顯示用 mesh | `module_c/.venv/bin/python scripts/build_meshes.py --all` | `module_c/.venv`（open3d、trimesh）、Node ≥ 23.6 | 約 2 分鐘 | `scene/<id>/<id>.mesh.glb`、`object/<dir>/mesh.glb` | 點雲變了 |
| 3. 烘焙光照 | `module_c/.venv/bin/python scripts/bake_lighting.py --all` | Blender，建議有 GPU | 第一次另加約 4 分鐘編譯 GPU kernel，之後約 5 分鐘 | 寫回步驟 2 的 GLB（`_LIGHT`、`_AO`） | 步驟 2 重跑之後（會覆蓋 mesh） |
| 4. Module C 房間辨識 | `module_c/pipeline/run.py scan`，或服務的 `POST /rooms` | SpatialLM：NVIDIA CUDA，或 Apple Silicon（`setup_mac.sh --spatiallm`） | 每間約 12 秒（M 系列 Mac，語言模型走 llama.cpp） | 房間 layout 與快取 | 新房間；demo 房間已附 layout，不用跑 |

- 只做步驟 1：web-ui 會畫點雲（Disc／Square），AI 擺放仍可用。
- 做到步驟 2：Mesh 模式可用，即時燈光顯示。
- 做到步驟 3：Mesh 模式有 Blender 的光影，最適合 demo。
- Module B 新產生的家具由服務直接輸出 mesh，不需要步驟 2，但目前沒有步驟 3 的烘焙。

## 顯示用 mesh

web-ui 預設用 mesh 畫房間與家具（顯示設定的 Render：Mesh／Disc／Square），沒有 mesh 檔時自動改畫點雲。
擺放、碰撞、Module C 與場景匯出都仍然使用點雲；mesh 只用來顯示。

```bash
module_c/.venv/bin/python scripts/build_meshes.py --all                  # 全部，約 1 分鐘
module_c/.venv/bin/python scripts/build_meshes.py --scene module_c_demo --object 03_dog
```

- 房間：`scene/<id>/<id>.mesh.glb`，screened Poisson 重建（法線沿表面一致定向），只保留 Disc 模式圓盤蓋得到的範圍（圓盤半徑由 `scripts/point_features.mjs` 執行 web-ui 的 `pointFeatures.ts` 算出，所以要 Node）；補洞點上的面另成 `inferred` 節點，跟著「Show inferred」切換。`--fill-holes` 可另外補 20 cm 以下的小洞（預設關閉）。
- 牆（房間，有 SpatialLM `layout.txt` 時；`--no-layout-walls` 關閉）：沿 layout 的牆線做平整的牆，一律從地板到天花板（像一個盒子），牆面位置依高處掃描點微調。每面牆攤平成 1 cm 的 2D 影像，用貼近牆面（±5 cm）的掃描點上色，空白處以多尺度正規化卷積（高斯）補滿，再當貼圖貼上 5 cm 網格的牆；Poisson 結果中貼近牆面的部分與房間外的雜點會移除。layout 找 `scene/<id>/layout.txt`，或 PLY 連結到的 Module C 範例旁的 `layout.txt`。
- 家具：`object/<dir>/mesh.glb`，每個 object_id 用 screened Poisson 重建，同樣依圓盤範圍裁切（薄板等失敗時改用 ball pivoting），節點名稱 `object_<id>`。
- 座標與 PLY 完全相同；頂點顏色取最近 3 點加權平均，`COLOR_0` 存 sRGB 位元組（與 PLY 相同，web-ui 解碼）。
- Module B 新產生的家具由服務直接輸出 mesh（模板是原始幾何、SF3D 保留貼圖），不需要跑這個腳本。

### 烘焙光照（選用，建議 demo 前執行）

用 Blender（Cycles）把光照烘焙進上面的 mesh：直接光、反彈光、柔和陰影與 AO，從任何角度看都接近 Blender 渲染。
需要 Blender（macOS：`brew install --cask blender`；或設 `BLENDER_BIN`），有 GPU（Metal／CUDA／OptiX）時自動使用。

```bash
module_c/.venv/bin/python scripts/bake_lighting.py --all     # 第一次會先編譯 GPU kernel；之後房間約 1 分鐘、家具數秒
module_c/.venv/bin/python scripts/bake_lighting.py scene/module_c_demo/module_c_demo.mesh.glb
```

- 房間：天花板下一盞大面光加少量環境光；家具：均勻環境光加柔和頂光。每個 GLB 的零件一起烘焙（互相遮蔽、反光）。
- 存成頂點屬性 `_LIGHT`（RGB，平均亮度 1，web-ui 以「顏色 × 光照」不打即時燈顯示，平均亮度與點雲相同）與 `_AO`（沒有 `_LIGHT` 時使用）；顏色本身不變。
- 顯示設定的「Baked lighting」可開關。重跑 `build_meshes.py` 會覆蓋 mesh，需要再烘焙一次；Module B 新產生的家具目前沒有烘焙。

### Demo 顯示

- 預設淺色背景。
- 「Overview」：從房間斜上方俯視，並隱藏天花板（切在天花板下 12 cm，只切房間，牆與家具完整）；「Hide ceiling」可單獨開關，「Reset view」回到室內視角。
- 擺放的家具底下有柔和的接觸陰影。
