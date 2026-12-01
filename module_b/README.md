# Module B：家具照片 → 公尺尺度彩色點雲

把使用者的家具照片（PNG／JPG／WebP）轉成可放進房間的 PLY 點雲，並以 HTTP 服務提供給 web-ui。

| 路線 | 適合 | 做法 |
|---|---|---|
| 硬表面模板 `parametric` | 床、衣櫃、層架、桌、抽屜櫃等 12 種 | 依類型模板與寬高深建立長方體、薄板、圓柱零件，再取樣成點雲；只用 CPU |
| SF3D `sf3d` | 布偶、軟墊椅等曲面物件 | Stable Fast 3D 單張影像重建帶貼圖的 GLB，再取樣成點雲 |
| 多物件 `multi` | 一張照片裡的桌椅組 | YOLO11 實例分割取得各件遮罩，逐件以 SF3D 重建，每件各自的 `object_id` |

三條路線輸出相同格式的 binary PLY：`x y z`、`nx ny nz`、RGBA、`object_id`（每個零件或每件家具一個）。
物件自身座標為 Y 朝上；有實際尺寸時單位是公尺（`module_b_metric_local`）。

另外輸出顯示用的 GLB（項目的 `mesh` 欄位）：與 PLY 相同座標，每個 object_id 一個節點 `object_<id>`，
web-ui 在 Mesh 模式畫它而不是點。模板是原始的零件幾何，SF3D 保留貼圖
（`convert_mesh_to_pointcloud.py --mesh-out` 套用與取樣點相同的矩陣，校正後也會重新輸出）。

## 目錄

```
module_b/
├── pipeline/                         Module B 核心腳本（服務以子程序呼叫）
│   ├── build_parametric_furniture.py   硬表面統一入口（自動選模板、--dry-run）
│   ├── parametric_furniture_templates.py  桌、椅、書櫃、抽屜櫃等通用模板
│   ├── build_parametric_{bed,wardrobe,shelf}.py  床、衣櫃、層架模板
│   ├── image_to_pointcloud.py          SF3D：照片 → GLB → PLY
│   ├── multi_object_image_to_pointcloud.py  YOLO11 分割 + 逐件 SF3D
│   ├── convert_mesh_to_pointcloud.py   依三角形面積取樣、尺寸校正、寫 PLY
│   ├── prepare_rgba_input.py           清理透明背景 PNG
│   ├── preview_pointcloud.py           PLY → PNG 預覽
│   ├── merge_with_module_a.py          以 4×4 矩陣對齊後與房間點雲合併
│   ├── requirements.txt
│   └── test_pointcloud_pipeline.py
├── service/                          FastAPI 服務（app.py、test_app.py、pyproject.toml）
└── setup/                            SF3D + YOLO11 安裝（setup_sf3d.sh：Linux + CUDA；setup_sf3d_mac.sh：macOS）
```

不進 git 的執行環境：`.venv-sf3d/`、`third_party/stable-fast-3d/`、`models/yolo11s-seg.pt`、`service/.venv/`、`service/data/`（生成的項目與匯出）。

## 安裝與啟動

```bash
# 模板路線只需要 uv；服務第一次執行會自動建立 service/.venv
scripts/dev.sh module-b web --device mps     # 從 repo 根目錄；或 scripts/dev.sh 全部啟動

# SF3D 與多物件（選用）：先在 Hugging Face 接受 stabilityai/stable-fast-3d 授權並 hf auth login
bash module_b/setup/setup_sf3d_mac.sh        # macOS（需 brew install libomp）；Linux 用 setup_sf3d.sh
```

第一次 SF3D 會下載 SF3D 權重（3.8 GB）、DINOv2（1.1 GB）、CLIP（0.6 GB）與 rembg 去背模型（176 MB）。
裝置為 `mps` 時（官方列為實驗性）服務會設定 `PYTORCH_ENABLE_MPS_FALLBACK=1`；M4 上單件推論約 30 秒、記憶體峰值約 13 GB。

## API（服務預設 :8100，web-ui 經 `/api/module-b/*` 轉發）

| 方法 | 路徑 | 說明 |
|---|---|---|
| `POST` | `/furniture` | multipart：`image`、`method`、`name`、`points` 與各路線參數（下表）→ `202` 與工作 |
| `POST` | `/classify` | `build_parametric_furniture.py --dry-run`：`auto` 會選的模板、信心值與原因 |
| `GET` | `/furniture`、`/furniture/{id}` | 項目狀態、零件（object_id、尺寸、GLB）、PLY、GLB、顯示用 `mesh`、預覽圖、分割預覽 |
| `POST` | `/furniture/{id}/calibrate` | `{size: [w,h,d], object_id?}`：把正規化的 SF3D 結果（或多物件中的一件）校正成實際尺寸 |
| `GET` | `/furniture/{id}/files/{path}` | 輸出檔 |
| `DELETE` | `/furniture/{id}` | 刪除項目 |
| `POST` | `/exports` | `{scene, objects: [{source, item, object_id?, matrix, label?}]}`：各零件依 4×4（列優先）轉到房間座標，再用 `merge_with_module_a.py` 合併；房間 object_id = 0，家具從 1 起 |
| `GET` | `/exports/{id}/files/{path}` | 合併後的 PLY 與 `scene_manifest.json`（各零件的 transform） |
| `GET` | `/templates`、`/health` | 家具類型、`sf3d`／`multi` 是否可用與裝置 |

| `method` | 參數 |
|---|---|
| `parametric` | `width_m`、`height_m`、`depth_m`（必填）、`type`（`auto` 或 12 種）、`shelf_count`、`drawer_count`、`door_count`、床：`mattress_width_m`／`_thickness_m`／`_length_m`、`drawer_open_m` |
| `sf3d` | 尺寸（選填；不給則為正規化，需校正才能放進房間）、`category`、`texture_resolution`、`foreground_ratio`、`remesh`、`target_vertex_count`、`prepare_rgba`、`alpha_floor`、`margin` |
| `multi` | `category`、`confidence`、`reuse_class_prototypes`、`table_{width,height,depth}_m`、`chair_{width,height,depth}_m`（選填，給了就校正該類物件）；目前偵測椅子與餐桌 |

工作一次跑一個、各自在子程序執行；每個結果另以 `preview_pointcloud.py` 產生預覽圖。
多物件的各件排成一列合併成一個 PLY，各自保留 object_id，可在 web-ui 分別選取、移動、旋轉、縮放。

## 設定（環境變數）

| 變數 | 預設 | 說明 |
|---|---|---|
| `MODULE_B_DEVICE` | `auto` | SF3D／YOLO 的裝置：`cuda`、`mps`、`cpu`、`auto`；`scripts/dev.sh --device` 會設定 |
| `MODULE_B_DATA_DIR` | `service/data` | 項目與匯出存放位置 |
| `MODULE_B_TOKEN` | 無 | 設定後需帶 `Authorization: Bearer <token>`（web-ui 端設 `MODULE_B_TOKEN`） |
| `MODULE_B_SF3D_PYTHON` | `.venv-sf3d/bin/python` | 裝有 SF3D 與 ultralytics 的 Python |
| `MODULE_B_SF3D_DIR` | `third_party/stable-fast-3d` | 官方 SF3D 原始碼 |
| `MODULE_B_SEG_MODEL` | `models/yolo11s-seg.pt` | YOLO11 分割權重 |
| `MODULE_B_SCENE_DIR`／`MODULE_B_OBJECT_DIR` | `../scene`／`../object` | 匯出時讀取的房間與內建家具 |
| `MODULE_B_PYTHON` | 服務的 Python | 執行 CPU 腳本的直譯器 |
| `MODULE_B_TIMEOUT_S`／`MODULE_B_SF3D_TIMEOUT_S` | `300`／`1800` | 逾時秒數 |
| `MODULE_B_SF3D_RUNNER` | 無 | 取代 SF3D `run.py`（測試用） |

## 測試

```bash
module_b/service/.venv/bin/python -m pytest -q module_b/pipeline   # Module B 腳本
cd module_b/service && uv run pytest -q                             # 服務：模板、SF3D 參數、校正、匯出
MODULE_B_REAL_SF3D=1 uv run pytest -q -k multi                      # 真的 YOLO11 + SF3D 跑桌椅組照片
```

服務測試包含五抽屜櫃案例：寬 36、高 70、深 58 cm，50,000 點，櫃體與五個抽屜共 6 個零件。

已移除的原始檔案（舊檢視器、示範資料、`assemble_metric_scene.py`、交接文件與對比圖）可從 git
歷史取回，例如 `git show 815ddb8:module_b/docs/images/bed_sf3d.png > bed_sf3d.png`。
