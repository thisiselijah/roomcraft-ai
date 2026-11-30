# Module B 對外整合指南

這份文件提供給負責 Module A、後端或前端檢視器的同學。建議透過命令列呼叫
Module B，不要直接修改內部函式，這樣未來更換 SF3D 版本時，整合介面仍可維持不變。

## 1. 必要程式碼

| 檔案 | 用途 | 必要性 |
|---|---|---|
| `image_to_pointcloud.py` | 圖片轉 GLB 與 PLY 的主要入口 | SF3D 路線必要 |
| `build_parametric_furniture.py` | 所有硬表面模板共用入口、自動路由與參數驗證 | 硬表面路線必要 |
| `parametric_furniture_templates.py` | 桌、椅、書櫃、抽屜櫃等通用模板庫 | 硬表面路線必要 |
| `convert_mesh_to_pointcloud.py` | Mesh 表面取樣、尺寸校正、座標變換及寫入 PLY | 所有路線必要 |
| `merge_with_module_a.py` | 合併 Module A 房間與 Module B 家具點雲 | Module A 整合必要 |
| `requirements.txt` | Python 套件版本 | 必要 |
| `setup_sf3d.sh` | 建立環境及下載官方 SF3D | 使用 SF3D 時必要 |

## 2. 選用程式碼

| 檔案 | 用途 |
|---|---|
| `build_parametric_bed.py` | 參數化床架、床墊與抽屜 |
| `build_parametric_wardrobe.py` | 參數化衣櫃、門板與把手 |
| `build_parametric_shelf.py` | 參數化層架、立柱與輪子 |
| `multi_object_image_to_pointcloud.py` | 偵測並分開重建一張圖中的多個物件 |
| `assemble_metric_scene.py` | 使用真實尺寸組合多件家具 |
| `prepare_rgba_input.py` | 準備含 Alpha 的透明輸入圖片 |
| `preview_pointcloud.py` | 將 PLY 轉成 PNG 預覽 |
| `pointcloud_viewer.html` | 單一物件的網頁點雲檢視器 |
| `multi_pointcloud_viewer.html` | 多物件獨立移動檢視器 |

## 3. 建議整合方式

### 統一硬表面入口

```bash
python build_parametric_furniture.py INPUT_IMAGE \
  --type auto \
  --dimensions-m WIDTH HEIGHT DEPTH_OR_LENGTH \
  --shelf-count 4 \
  --drawer-count 3 \
  --door-count 2 \
  --output-dir OUTPUT_DIR
```

目前支援 `bed`、`wardrobe`、`shelf`、`table`、`desk`、`chair`、`bookshelf`、
`open_shelf`、`drawer_cabinet`、`cabinet`、`tv_stand`、`nightstand`。
`auto` 依尺寸與圖片開放區域選擇模板，
但它是啟發式分類；呼叫端應允許使用者用 `--type` 修正錯誤判斷。成功時會額外輸出
`parametric_dispatch.json`，記錄選中的模板、信心值、判斷原因與輸入尺寸。

軟墊辦公椅、沙發、玩偶等不規則物件不應強制套用參數化模板，應改走SF3D。

### 圖片轉點雲

```bash
.venv-sf3d/bin/python image_to_pointcloud.py INPUT_IMAGE \
  --output-dir OUTPUT_DIR \
  --points 50000 \
  --device cuda \
  --object-id 1
```

如果已知真實尺寸，加入寬、高、深，單位均為公尺：

```bash
--dimensions-m 0.54 0.71 0.18
```

成功時會在 `OUTPUT_DIR/圖片檔名/` 產生：

```text
圖片檔名.glb
圖片檔名.ply
圖片檔名.ply.json
圖片檔名_processed.png
```

外部程式應檢查程序回傳碼：`0` 代表成功，非 `0` 代表失敗。

### 合併 Module A 房間

```bash
python merge_with_module_a.py \
  --room module_a_room.ply \
  --objects chair.ply table.ply \
  --output complete_scene.ply \
  --frame module_a_room \
  --units meter
```

輸出會保留每個家具點的 `object_id`，房間固定使用 `object_id = 0`。

## 4. PLY 資料合約

Module B 輸出 binary PLY，每個 `vertex` 包含：

| 欄位 | 型別 | 說明 |
|---|---|---|
| `x`, `y`, `z` | float32 | 三維座標 |
| `nx`, `ny`, `nz` | float32 | 表面法向量 |
| `red`, `green`, `blue`, `alpha` | uint8 | RGBA 顏色 |
| `object_id` | uint32 | 可獨立選取與移動的物件編號 |

整合規則：

- 正式場景使用 `meter` 作為單位。
- 房間保留 `object_id = 0`。
- 家具從 `object_id = 1` 開始，且同一場景不得重複。
- Module A 與 Module B 必須使用相同座標軸方向與 `coordinate_frame`。
- 若要移動家具，應對同一 `object_id` 的全部點套用相同 4×4 變換矩陣。

## 5. 變換矩陣

`convert_mesh_to_pointcloud.py` 接受兩種 JSON 格式。

分開描述縮放、旋轉與平移：

```json
{
  "scale": 1.0,
  "rotation": [
    [1.0, 0.0, 0.0],
    [0.0, 1.0, 0.0],
    [0.0, 0.0, 1.0]
  ],
  "translation": [0.0, 0.0, 0.0]
}
```

或直接提供 4×4 矩陣：

```json
{
  "matrix": [
    [1.0, 0.0, 0.0, 0.0],
    [0.0, 1.0, 0.0, 0.0],
    [0.0, 0.0, 1.0, 0.0],
    [0.0, 0.0, 0.0, 1.0]
  ]
}
```

## 6. 多物件場景 Manifest

硬表面與多物件流程會輸出 `scene_manifest.json`。重要欄位如下：

```json
{
  "format_version": 2,
  "coordinate_frame": "module_b_metric_scene",
  "up_axis": "y",
  "units": "meter",
  "independently_movable": true,
  "objects": [
    {
      "name": "chair_01",
      "object_id": 1,
      "ply": "objects/chair_01/chair_01.ply",
      "transform": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    }
  ]
}
```

其他程式可以讀取 Manifest 的 `objects`，逐件載入 PLY，並依 `object_id` 或
`transform` 控制家具的位置。

## 7. 最小測試

壓縮包內的 `demo_output/` 不需要 SF3D 權重，可以直接測試讀取、合併與顯示：

```bash
python -m http.server 8765 --bind 127.0.0.1
```

開啟：

```text
http://127.0.0.1:8765/pointcloud_viewer.html?file=demo_output/module_b_demo_chair.ply
```

自動測試：

```bash
python -m unittest -v test_pointcloud_pipeline.py
```

## 8. 不應傳送的內容

- Hugging Face Token、密碼或帳號資料。
- `.venv-sf3d/` 與 `.venv-hf-auth/`。
- `third_party/` 內下載的模型與快取。
- 大量測試輸出；只需傳遞整合需要的 PLY、JSON 或 GLB。

