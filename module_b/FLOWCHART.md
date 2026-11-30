# Module B 圖片轉點雲與 Module A 整合流程圖

本文件對應目前實際完成的流程。使用者只需要提供 PNG、JPG、JPEG 或 WebP，
不需要先把圖片轉成 GLB。

## 一、完整流程圖

```mermaid
flowchart TD
    U["🖼️ 使用者輸入家具圖片<br/>PNG／JPG／JPEG／WebP"]
    C{"🔎 圖中是否有多個物件？"}

    U --> C

    C -- "單一家具" --> S1["✂️ 去背、裁切、置中<br/>Pillow／rembg／RGBA alpha"]
    C -- "桌椅組等多物件" --> S2["🧩 實例分割<br/>YOLO11s-seg<br/>輸出 table／chair masks"]
    S2 --> S3["🏷️ 分離物件<br/>每件物件有獨立 object_id"]
    S3 --> OCC{"物件是否被嚴重遮擋？"}
    OCC -- "否" --> S1
    OCC -- "是" --> COMP["🪄 物件外觀補全<br/>生成式影像補全＋透明背景<br/>補出桌腳、椅背、座墊厚度"]
    COMP --> CLEAN["🧼 Alpha 清理與方形裁切<br/>prepare_rgba_input.py<br/>margin = 8%"]
    CLEAN --> S1

    S1 --> RATIO["📐 SF3D 輸入正規化<br/>foreground_ratio = 0.85<br/>前景占畫布約 85%"]
    RATIO --> SF3D["🧠 單張圖片 3D 重建<br/>Stable Fast 3D＋PyTorch＋CUDA<br/>紋理解析度 1024"]
    SF3D --> GLB["🧊 帶紋理 3D Mesh<br/>GLB：vertices／faces／UV／texture"]
    GLB --> BOUNDS["📏 量測 Mesh AABB<br/>Trimesh<br/>取得 normalized XYZ 尺寸"]

    REAL["📋 家具真實尺寸<br/>桌：1.40 × 0.74 × 0.78 m<br/>椅：0.46 × 0.80 × 0.51 m"]
    REAL --> SCALE["⚖️ 公尺尺度校正<br/>scale_xyz = 真實尺寸 ÷ normalized AABB"]
    BOUNDS --> SCALE

    SCALE --> POSE["🔄 個別姿態與位置<br/>4×4 Transform<br/>Y-up、旋轉 R、平移 t"]
    POSE --> SAMPLE["🔵 Mesh 表面取樣<br/>Trimesh 面積加權＋重心插值<br/>每件家具 50,000 點"]
    SAMPLE --> PLY["☁️ 獨立家具點雲 PLY<br/>XYZ＋Normal＋RGBA＋object_id<br/>單位：meter"]

    AIN["📷 Module A 房間影像／影片"] --> MA["🏠 房間重建<br/>VGGT／SpatialLM"]
    MA --> ROOM["🌐 房間點雲＋座標規格<br/>Module A frame／meter"]

    PLY --> ALIGN["🔗 對齊 Module A<br/>p_A = R diag(scale_xyz) p_B + t"]
    ROOM --> ALIGN
    ALIGN --> MERGE["🧩 場景合併<br/>房間 object_id = 0<br/>家具 object_id = 1, 2, 3..."]
    MERGE --> OUT["✅ 最終輸出<br/>完整場景 PLY＋JSON manifest<br/>各物件可獨立移動／旋轉／縮放"]

    classDef input fill:#e8f4ff,stroke:#2474b5,color:#102a43,stroke-width:2px;
    classDef decision fill:#fff4dc,stroke:#d98600,color:#523300,stroke-width:2px;
    classDef ai fill:#f2e8ff,stroke:#7541c8,color:#2d1657,stroke-width:2px;
    classDef process fill:#fff8e8,stroke:#c77d00,color:#523300,stroke-width:2px;
    classDef data fill:#e9f8ef,stroke:#27864b,color:#153d25,stroke-width:2px;
    classDef output fill:#e7faf8,stroke:#00897b,color:#123f3a,stroke-width:3px;

    class U,AIN,REAL input;
    class C,OCC decision;
    class S2,COMP,SF3D,MA ai;
    class S1,S3,CLEAN,RATIO,BOUNDS,SCALE,POSE,SAMPLE,ALIGN,MERGE process;
    class GLB,PLY,ROOM data;
    class OUT output;
```

## 二、每一步使用的技術與實作重點

| 步驟 | 使用技術 | 實作重點 | 產生結果 |
|---|---|---|---|
| 1. 圖片輸入 | Pillow、CLI | 接受 PNG、JPG、JPEG、WebP；驗證圖片可解碼且至少 64×64。 | 合法的輸入圖片 |
| 2. 多物件辨識 | YOLO11s-seg、Ultralytics | 找出桌子及每張椅子的 instance mask；移除被其他框完整包含的重複偵測。 | 每件物件的 mask、類別與信心值 |
| 3. 物件分離 | RGBA alpha、Pillow | 依 mask 產生透明 cutout，並給桌子和椅子不同 `object_id`。 | 獨立透明物件圖 |
| 4. 遮擋補全 | 生成式影像補全 | 原圖中看不到的桌腳、椅背與座墊厚度沒有真實像素，只能依外觀推測並補成完整產品圖。 | 完整桌子及完整椅子 prototype 圖 |
| 5. Alpha 清理 | NumPy、Pillow、`prepare_rgba_input.py` | 清除半透明雜訊，依前景裁切，四周保留 8% margin，再置中到透明正方形畫布。 | 乾淨的 RGBA 圖 |
| 6. SF3D 輸入正規化 | rembg、foreground resize | 前景去背後縮放到 conditioning 畫布約 85%；這只是影像占比，不是公尺比例。 | SF3D conditioning image |
| 7. 圖片轉 3D | Stable Fast 3D、PyTorch、CUDA | 單張圖片 feed-forward 重建幾何、UV、材質與紋理；紋理解析度為 1024。 | 帶紋理三角網格 |
| 8. Mesh 保存 | glTF Binary（GLB） | 將 vertices、faces、normal、UV、texture/material 放在同一個 GLB。 | 每個 prototype 的 GLB |
| 9. 真實尺度校正 | Trimesh AABB、NumPy | 量測 SF3D normalized mesh 的 X/Y/Z extent，再以真實尺寸逐軸相除。 | `scale_xyz_normalized_to_meter` |
| 10. 個別配置 | 4×4 homogeneous transform | 每件桌椅有獨立的旋轉和平移；Y 為向上軸，只繞 Y 軸調整朝向。 | 每件物件的 transform JSON |
| 11. Mesh 轉點雲 | Trimesh、面積加權抽樣、barycentric interpolation | 依三角形面積均勻取樣，不直接只取 mesh vertices；每件預設 50,000 點。 | XYZ、face index、顏色與 normal |
| 12. PLY 輸出 | Binary PLY、plyfile | 每點包含 `x y z`、`nx ny nz`、RGBA 與 `object_id`。 | 獨立家具 PLY |
| 13. Module A 對齊 | Similarity/affine transform | 使用公尺制尺度、旋轉和平移把家具放入房間座標。 | 房間座標中的家具點雲 |
| 14. 場景合併 | PLY merge、instance labeling | 房間使用 `object_id=0`，家具使用 1 以上的 ID，因此仍可分開選取和移動。 | 完整場景 PLY、manifest JSON |

## 三、「縮小比例」的正確解釋

本流程沒有一個套用到所有圖片、所有家具的固定縮小比例。共有三種容易混淆的比例：

### 1. 圖片前景占比：0.85

```text
foreground_ratio = 0.85
```

代表家具前景的最大邊被調整成約占 SF3D 輸入畫布的 **85%**，四周約留下 15% 空間。
它只影響模型看到的圖片構圖，**不代表家具變成真實尺寸的 85%**。

每張原圖的裁切框不同，因此原始像素實際被放大或縮小多少並不固定。即使每張圖都設定
`0.85`，也不能說每張圖用了相同的像素縮小倍率；相同的是「處理後的目標占比」。

### 2. 透明圖片清理邊界：0.08

```text
margin = 0.08
```

`prepare_rgba_input.py` 會在偵測到的前景外圍保留約最大邊 **8%** 的 padding。
這也是圖片裁切留白，不是 3D 家具的真實尺度。

### 3. 3D normalized 座標轉成公尺：逐軸比例

公式為：

```text
scale_x = real_width_or_length / normalized_extent_x
scale_y = real_height          / normalized_extent_y
scale_z = real_depth           / normalized_extent_z
```

本次 LISABO 測試使用的尺寸與實際倍率如下：

| 物件 | 目標真實尺寸 X×Y×Z | X 倍率 | Y 倍率 | Z 倍率 | 說明 |
|---|---:|---:|---:|---:|---|
| 桌子 | 1.40 × 0.74 × 0.78 m | `1.450177`（145.02%） | `1.255111`（125.51%） | `1.131098`（113.11%） | 三軸都放大，不是縮小 |
| 椅子 | 0.46 × 0.80 × 0.51 m | `0.689835`（68.98%） | `0.875316`（87.53%） | `0.765772`（76.58%） | X/Y/Z 分別縮小 31.02%／12.47%／23.42% |

因此：

- 桌子與椅子的縮放比例不一樣。
- 同一物件的 X、Y、Z 也不一定使用相同比例。
- 這裡使用三軸尺度是為了讓生成模型的外框精確符合已知產品尺寸。
- 四張椅子共用同一個 chair prototype，所以四張椅子的三軸尺度相同；位置、朝向及
  `object_id` 則彼此獨立。
- 將來換一張新圖片或換一種家具，必須重新量測 mesh AABB 並重新計算，不能直接沿用
  上表的倍率。

## 四、座標轉換公式

目前公尺制轉換採用三軸尺度：

```text
p_scene = R · diag(scale_x, scale_y, scale_z) · p_normalized + t
```

- `p_normalized`：SF3D 產生的局部 normalized 座標。
- `scale_x/y/z`：依真實家具尺寸計算的三軸倍率。
- `R`：家具朝向，目前只使用繞 Y 軸的 yaw，沒有額外 pitch/roll。
- `t`：家具在場景中的公尺制位置，並將家具最低點放在地面 `Y=0`。
- `p_scene`：可與 Module A 房間點雲整合的公尺制座標。

如果 Module A 需要保持物體形狀、禁止非等比縮放，可改成單一尺度 `s`：

```text
p_A = s R p_B + t
```

但單一視角生成的 X/Y/Z 誤差通常不同，因此本次展示場景使用逐軸校正。

## 五、本次桌椅測試的輸出

```text
output/1255122_PE924440_S4/improved_metric_scene/
├── scene_manifest.json
├── complete_metric_scene.ply              # 250,000 點
├── complete_metric_scene.ply.json
└── objects/
    ├── table_01/                           # 50,000 點，object_id=1
    ├── chair_01/                           # 50,000 點，object_id=2
    ├── chair_02/                           # 50,000 點，object_id=3
    ├── chair_03/                           # 50,000 點，object_id=4
    └── chair_04/                           # 50,000 點，object_id=5
```

桌子和四張椅子各有獨立 GLB、PLY 和 transform，因此在網頁檢視器中可以分開移動、
旋轉與縮放。最終輸出使用公尺，Y 軸向上。

## 六、程式檔案對照

| 檔案 | 負責工作 |
|---|---|
| `multi_object_image_to_pointcloud.py` | YOLO 多物件實例分割、cutout、獨立 ID |
| `prepare_rgba_input.py` | Alpha 清理、8% margin、方形置中 |
| `image_to_pointcloud.py` | 圖片驗證、SF3D 推論、GLB 與 PLY 輸出 |
| `third_party/stable-fast-3d/run.py` | 去背、0.85 前景占比、SF3D GPU 推論 |
| `assemble_metric_scene.py` | 依真實尺寸計算三軸尺度、配置桌椅、建立 manifest |
| `convert_mesh_to_pointcloud.py` | GLB 表面取樣、顏色／normal、transform、PLY 輸出 |
| `merge_with_module_a.py` | 家具點雲與 Module A 房間點雲合併 |
| `multi_object_viewer.html` | 在瀏覽器中分別選取、移動、旋轉與縮放物件 |

## 七、限制

單張圖片沒有提供背面、底面與被遮擋區域的真實資訊。生成式補全與 SF3D 可以產生合理
外觀，但隱藏幾何仍是模型推測，不等同 CAD 或實物掃描。公尺尺度校正只能確保整體
X/Y/Z 外框符合已知尺寸，不能保證桌板厚度、椅腳直徑或局部角度具有工程精度。
