# Module B：家具圖片轉3D點雲

輸入一張家具圖片，輸出可與 Module A 房間點雲整合的彩色 PLY。系統保留兩種方法：

- **SF3D**：處理玩偶、動物、軟墊椅等曲面家具。
- **硬表面參數化**：處理床、衣櫃、抽屜櫃等平面與直角家具。

> VS Code請按 `Ctrl + Shift + V` 開啟Markdown預覽，README內的流程圖與對比圖片才會直接顯示。

## 1. 方法選擇

| 輸入家具 | 使用方法 | 原因 |
|---|---|---|
| 小狗、鯊魚、玩偶、軟墊椅 | SF3D | 曲面與不規則形狀較適合神經重建 |
| 床、衣櫃、抽屜櫃、方桌 | 硬表面參數化 | 必須保留平面、直角、門板與抽屜 |

## 2. 執行流程圖

<p align="center">
  <img src="./docs/images/module_b_pipeline_flowchart.png"
       alt="Module B 家具圖片轉點雲雙路線流程圖"
       width="900">
</p>

流程重點：

1. 輸入 PNG、JPG 或 WebP。
2. 判斷家具是曲面或硬表面。
3. 曲面家具交給SF3D；方正家具用尺寸與零件模板建立。
4. 將mesh表面均勻取樣成彩色PLY。
5. 每個可移動零件分配獨立 `object_id`。
6. 在瀏覽器調整位置後，放進 Module A 房間點雲。

## 3. 程式怎麼執行

所有指令都從專案根目錄 `/home/cgvsl/yu` 執行。

### A. 硬表面統一入口（建議）

常用硬表面家具都使用同一支程式。`--type auto` 會依輸入尺寸與圖片的開放區域
選擇模板；若判斷不正確，可用 `--type` 明確指定家具類型。

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/build_parametric_furniture.py \
  /path/to/furniture.jpg \
  --type auto \
  --dimensions-m 0.54 0.71 0.18 \
  --shelf-count 3 \
  --output-dir module_b_pointcloud/output/parametric_result
```

統一入口負責選擇模板並輸出 `parametric_dispatch.json`；實際幾何仍由床、衣櫃、
層架及通用模板庫產生。自動判斷屬於啟發式分類，正式資料建議保留 `--type` 覆寫能力。

目前支援：

```text
bed、wardrobe、shelf、table、desk、chair、bookshelf、open_shelf、
drawer_cabinet、cabinet、tv_stand、nightstand
```

可選填 `--shelf-count`、`--drawer-count`、`--door-count`。其中 `chair` 是規則木製／
硬表面椅模板；辦公椅、沙發及軟墊造型椅仍建議使用SF3D。

### B. SF3D：曲面家具

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/image_to_pointcloud.py \
  /home/cgvsl/yu/1007238_PE825958_S4.jpg \
  --points 50000 \
  --device cuda
```

如果知道真實尺寸，可選填 `--dimensions-m 寬 高 深`，單位為公尺：

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/image_to_pointcloud.py \
  /home/cgvsl/yu/0898797_PE782657_S4.webp \
  --output-dir module_b_pointcloud/output_metric \
  --dimensions-m 1.18 1.76 0.55
```

尺寸只修正整體比例，不會把SF3D已經生成錯誤的圓滑表面恢復成直角。

### C. 硬表面內部模板：白色衣櫃

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/build_parametric_wardrobe.py \
  /home/cgvsl/yu/0898797_PE782657_S4.webp \
  --dimensions-m 1.18 1.76 0.55 \
  --output-dir \
  module_b_pointcloud/output/0898797_PE782657_S4/hard_surface_parametric
```

輸出三個可移動物件：櫃體、左門、右門。

### D. 硬表面內部模板：白色收納床

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/build_parametric_bed.py \
  /home/cgvsl/yu/1447008_PE988916_S4.webp \
  --frame-dimensions-m 1.66 0.68 2.07 \
  --mattress-dimensions-m 1.60 0.20 2.00 \
  --drawer-open-m 0.35 \
  --output-dir \
  module_b_pointcloud/output/1447008_PE988916_S4/hard_surface_parametric
```

輸出四個可移動物件：床架、床墊、關閉抽屜、拉出抽屜。以上床尺寸是測試假設，
取得正確尺寸後直接替換參數即可。

## 4. 開啟點雲

```bash
python3 -m http.server 8765 \
  --directory module_b_pointcloud \
  --bind 127.0.0.1
```

單一點雲：`http://localhost:8765/pointcloud_viewer.html`

衣櫃三個獨立物件：

```text
http://localhost:8765/multi_pointcloud_viewer.html?manifest=output/0898797_PE782657_S4/hard_surface_parametric/scene_manifest.json
```

床的四個獨立物件：

```text
http://localhost:8765/multi_pointcloud_viewer.html?manifest=output/1447008_PE988916_S4/hard_surface_parametric/scene_manifest.json
```

## 5. 為什麼方正家具不直接使用SF3D

SF3D沒有強制「平面、平行、垂直、90°」等家具規則，因此會發生：

- 白色低紋理表面缺少深度線索。
- 門縫與抽屜縫被視為顏色，而不是幾何凹槽。
- 床墊、床架、門板和抽屜被融合成封閉曲面。
- 直角被圓滑化，細門板與床腳容易消失。
- 增加點數只會更密集地取樣錯誤mesh，不能修復幾何。

硬表面方法先用長方體、薄板和抽屜建立正確mesh，再轉成點雲，因此能保留平面、
90°直角、真實尺寸與獨立零件。

## 6. 實際圖片對比

### 白色衣櫃

<table>
  <tr><th>輸入照片</th><th>SF3D點雲</th><th>硬表面點雲</th></tr>
  <tr>
    <td><img src="./docs/images/wardrobe_input.webp" alt="白色衣櫃輸入照片" width="280"></td>
    <td><img src="./docs/images/wardrobe_sf3d.png" alt="SF3D衣櫃點雲" width="280"></td>
    <td><img src="./docs/images/wardrobe_hard_surface.png" alt="硬表面衣櫃點雲" width="280"></td>
  </tr>
  <tr><td>原始白色雙門衣櫃</td><td>圓滑薄板，門板與把手消失</td><td>保留櫃體、兩扇門、門框與把手</td></tr>
</table>

### 白色收納床

<table>
  <tr><th>輸入照片</th><th>SF3D點雲</th><th>硬表面點雲</th></tr>
  <tr>
    <td><img src="./docs/images/bed_input.webp" alt="白色床輸入照片" width="280"></td>
    <td><img src="./docs/images/bed_sf3d.png" alt="SF3D床點雲" width="280"></td>
    <td><img src="./docs/images/bed_hard_surface.png" alt="硬表面床點雲" width="280"></td>
  </tr>
  <tr><td>原始白色收納床</td><td>床墊與床架融合成封閉楔形</td><td>保留床架、床墊與獨立抽屜</td></tr>
</table>

## 7. 輸出格式

每個PLY點包含 `x y z`、`nx ny nz`、`RGBA` 與 `object_id`。多物件輸出另包含
`scene_manifest.json`，供檢視器逐件平移、旋轉與縮放。

---

<details>
<summary>展開完整技術參考與其他測試場景</summary>


Stable Fast 3D 的主要輸出保留為 mesh（通常是 GLB）；這個工具在 mesh 表面依三角形面積均勻取樣，輸出 Module A 可直接載入的 binary PLY。

完整圖示流程與圖例請見 [FLOWCHART.md](FLOWCHART.md)。

## 現行方案：保留兩種重建方法

Module B 不把所有家具都交給同一個模型。現在保留兩條路線，最後都轉成相同的
彩色 PLY，讓 Module A 可以使用同一套載入與合併介面。

| 家具特性 | 建議方法 | 目前程式 |
|---|---|---|
| 玩偶、動物、軟墊椅、沙發、曲面物件 | SF3D 單張圖片重建 | `image_to_pointcloud.py` |
| 衣櫃、床架、抽屜櫃、方桌等平面／直角家具 | 硬表面參數化重建 | `build_parametric_wardrobe.py`、`build_parametric_bed.py` |
| 同時有曲面與方形零件 | 分件後混合兩種方法 | 各零件獨立輸出，再用 manifest 組合 |

### 完整流程圖

![Module B 家具圖片轉點雲雙路線流程](docs/images/module_b_pipeline_flowchart.png)

<details>
<summary>展開可編輯的 Mermaid 原始流程圖</summary>

```mermaid
flowchart TD
    A["使用者輸入家具圖片<br/>PNG / JPG / WebP"] --> B["圖片檢查<br/>格式、大小、家具數量"]
    B --> C{"判斷家具幾何類型"}

    C -->|"曲面／軟質／不規則<br/>玩偶、動物、軟墊椅"| D["方法一：SF3D"]
    C -->|"平面／直角／硬式<br/>床、衣櫃、抽屜櫃"| E["方法二：硬表面參數化"]

    subgraph SF3D["方法一：SF3D重建"]
        D --> D1["圖片去背、置中"]
        D1 --> D2["SF3D推測三維表面"]
        D2 --> D3["生成帶材質的GLB Mesh"]
        D3 --> D4{"是否輸入真實尺寸？"}
        D4 -->|"有"| D5["依寬、高、深縮放成公尺"]
        D4 -->|"沒有"| D6["保留Normalized尺度"]
        D5 --> D7["三角形表面均勻取樣"]
        D6 --> D7
    end

    subgraph HARD["方法二：硬表面重建"]
        E --> E1["選擇家具模板<br/>床／衣櫃／抽屜櫃"]
        E1 --> E2{"是否有真實尺寸？"}
        E2 -->|"有"| E3["使用實際公尺尺寸"]
        E2 -->|"沒有"| E4["使用估計尺寸<br/>Metadata標記為推測"]
        E3 --> E5["建立幾何零件"]
        E4 --> E5
        E5 --> E6["長方體、平面、門板<br/>床架、床墊、抽屜"]
        E6 --> E7["強制幾何限制<br/>平面、平行、垂直、90度"]
        E7 --> E8["分配獨立Object ID"]
        E8 --> E9["各零件表面均勻取樣"]
    end

    D7 --> F["統一輸出彩色PLY"]
    E9 --> F

    F --> F1["XYZ位置"]
    F --> F2["Normal法向量"]
    F --> F3["RGBA顏色"]
    F --> F4["Object ID"]

    F1 --> G["輸出結果"]
    F2 --> G
    F3 --> G
    F4 --> G

    G --> G1["完整PLY"]
    G --> G2["各物件獨立PLY"]
    G --> G3["GLB Mesh"]
    G --> G4["Metadata JSON"]
    G --> G5["Scene Manifest"]

    G1 --> H["瀏覽器點雲檢視器"]
    G2 --> H
    G5 --> H

    H --> H1["選取物件"]
    H1 --> H2["平移／旋轉／縮放"]
    H2 --> H3["下載Transform"]

    H3 --> I["套用Module B到Module A<br/>4×4變換矩陣"]
    I --> J["與房間點雲合併"]
    J --> K["完成可編輯的家具房間場景"]
```

</details>

### 共同執行流程（步驟）

1. **讀取輸入**：接受 PNG、JPG、JPEG 或 WebP；檢查圖片與尺寸參數。
2. **選擇方法**：曲面家具使用 SF3D，方正家具使用硬表面模板。
3. **建立 mesh**：SF3D 從照片推測三維表面；硬表面方法使用長方體、薄板等零件組裝。
4. **處理尺度**：沒有尺寸時維持 normalized；有尺寸時換算成公尺。硬表面模板以尺寸直接建立幾何。
5. **分配零件**：可移動零件使用不同 `object_id`，並輸出成獨立 PLY。
6. **表面取樣**：依三角形面積均勻取樣，不只輸出 mesh vertices。
7. **寫出結果**：保存 GLB、PLY、PLY metadata、預覽 PNG；多物件另存 `scene_manifest.json`。
8. **檢視與擺放**：在瀏覽器中旋轉、平移、縮放，必要時下載更新後 transform。
9. **對接 Module A**：套用物件到房間的 4×4 transform，再合併房間與家具點雲。

## 方法一：執行 SF3D 圖片重建

適合小狗、鯊魚、玩偶、軟墊椅等曲面物件。第一次使用先完成安裝與
Hugging Face 模型授權（見下一節），之後執行：

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/image_to_pointcloud.py \
  /home/cgvsl/yu/1007238_PE825958_S4.jpg \
  --points 50000 \
  --device cuda
```

如果知道家具尺寸，可選填 `--dimensions-m 寬 高 深`（公尺）：

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/image_to_pointcloud.py \
  /home/cgvsl/yu/0898797_PE782657_S4.webp \
  --output-dir module_b_pointcloud/output_metric \
  --dimensions-m 1.18 1.76 0.55
```

這個尺寸選項只把 SF3D mesh 的 AABB 縮放到指定長寬高，**不會**把已經圓滑或
融合的表面恢復成門板、抽屜或直角。

SF3D 的步驟是：

1. 官方 runner 去背、置中並正規化圖片。
2. SF3D 從單張圖片推測完整三維 mesh。
3. 保存帶材質的 GLB。
4. `convert_mesh_to_pointcloud.py` 在三角形表面取樣。
5. 保存50,000點的 PLY與metadata。

## 方法二：執行硬表面參數化重建

硬表面方法不是把照片直接變成自由曲面，而是先判斷家具結構，再用具有明確尺寸的
平面、長方體、門板和抽屜組裝 mesh。因為幾何規則在取樣之前就已建立，所以 PLY
能保留平面、90°邊角與獨立零件。

### 衣櫃測試

以下指令建立 `118 × 176 × 55 cm` 的衣櫃。櫃體、左門、右門是三個獨立物件：

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/build_parametric_wardrobe.py \
  /home/cgvsl/yu/0898797_PE782657_S4.webp \
  --dimensions-m 1.18 1.76 0.55 \
  --output-dir \
  module_b_pointcloud/output/0898797_PE782657_S4/hard_surface_parametric
```

輸出：

- `wardrobe_complete.ply`：三個零件合併、保留不同 `object_id`。
- `wardrobe_complete.glb`：完整硬表面 mesh。
- `objects/cabinet_body/`：櫃體獨立 GLB／PLY。
- `objects/left_door/`、`objects/right_door/`：左右門獨立 GLB／PLY。
- `scene_manifest.json`：多物件檢視器載入清單。

### 白色收納床測試

這張照片沒有唯一確認的官方型號；以下尺寸是測試假設，不是照片自動量出的真值：

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/build_parametric_bed.py \
  /home/cgvsl/yu/1447008_PE988916_S4.webp \
  --frame-dimensions-m 1.66 0.68 2.07 \
  --mattress-dimensions-m 1.60 0.20 2.00 \
  --drawer-open-m 0.35 \
  --output-dir \
  module_b_pointcloud/output/1447008_PE988916_S4/hard_surface_parametric
```

床架、床墊、關閉抽屜與拉出抽屜是四個獨立物件。若之後取得正確尺寸，只要替換
指令參數即可重新生成，不需要修改程式。

### 硬表面方法的步驟

1. 根據家具類型選擇衣櫃或床的模板。
2. 讀入實際尺寸；測試階段若沒有尺寸，必須在metadata標示假設值。
3. 用長方體建立櫃體、床架、門板、床墊與抽屜。
4. 使用明確的位置與厚度，維持平行、垂直、對稱與零件間隙。
5. 將可移動零件分配不同 `object_id`。
6. 為每個零件輸出獨立 GLB與PLY，另輸出完整合併 PLY。
7. 以 `scene_manifest.json` 在瀏覽器逐件移動。

目前硬表面原型的顏色是依照片近似的材質色，尚未完成精準照片紋理投影；照片看不到
的背板、抽屜內部與底部是依家具結構推定，metadata 會保留這項警告。

## 為什麼硬表面家具不適合直接使用 SF3D

問題不在 PLY 格式，而在點雲取樣之前的 mesh 已經不正確。增加點數只會更密集地
取樣錯誤表面，不能把圓滑 mesh 變回平面家具。

主要原因：

1. **單張圖片有深度歧義**：照片沒有提供背面、底部、抽屜內部與真實厚度。
2. **白色低紋理表面缺少特徵**：白色床和衣櫃的大片平面很難提供深度線索，且容易與白色背景融合。
3. **線條不一定是幾何**：門縫、抽屜縫與把手可能被模型視為顏色紋理，而不是凹槽或獨立零件。
4. **沒有硬式幾何約束**：SF3D 的隱式場與等值面擷取沒有強制平面、平行、垂直及90°角。
5. **傾向連續封閉表面**：相鄰零件容易被融合成平滑外殼，細床腳和薄門板也容易消失。
6. **尺寸縮放不能修復拓樸**：輸入長寬高只會縮放現有表面，不會重建遺失的零件。

硬表面模板則在生成 mesh 時直接加入這些限制，因此能保留直角、門縫、抽屜與獨立
零件；代價是必須知道家具類型，且尺寸或隱藏結構仍需要使用者輸入或合理假設。

## 實測截圖比較

所有截圖使用相同藍灰背景。左右差異來自 mesh 建立方式，不是單純增加點數；硬表面
方法先建立正確幾何，再取樣成點雲。

### 白色衣櫃

| SF3D直接重建：50,000點 | 硬表面重建：90,000點 |
|---|---|
| ![SF3D衣櫃點雲](docs/images/wardrobe_sf3d.png) | ![硬表面衣櫃點雲](docs/images/wardrobe_hard_surface.png) |
| 外形接近圓滑薄板，門縫、門框與把手幾乎沒有幾何 | 保留長方體櫃身、兩扇門、門板框線、把手與55 cm深度 |

### 白色收納床

| SF3D直接重建：50,000點 | 硬表面重建：106,000點 |
|---|---|
| ![SF3D床點雲](docs/images/bed_sf3d.png) | ![硬表面床點雲](docs/images/bed_hard_surface.png) |
| 床墊與床架融合成封閉楔形，抽屜和直角消失 | 保留床架、床墊、床頭／床尾板與兩個可移動抽屜 |

### 方法差異總結

| 比較項目 | SF3D | 硬表面參數化 |
|---|---|---|
| 幾何來源 | 神經網路從單張照片推測 | 模板、尺寸與零件規則 |
| 平面與90°角 | 不保證 | 明確保證 |
| 隱藏面 | 模型推測 | 結構規則推定並標記 |
| 真實尺度 | 選填尺寸後縮放 | 直接以公尺建立 |
| 門板／抽屜獨立移動 | 通常融合，需要額外分件 | 原生獨立 `object_id` 和PLY |
| 適用物件 | 曲面、軟質、不規則物件 | 床、衣櫃、抽屜櫃、方桌 |

## 啟動檢視器

先啟動本機 HTTP server：

```bash
python3 -m http.server 8765 \
  --directory module_b_pointcloud \
  --bind 127.0.0.1
```

查看單一 PLY：

```text
http://localhost:8765/pointcloud_viewer.html?file=output/1007238_PE825958_S4/1007238_PE825958_S4.ply
```

查看可獨立移動的硬表面衣櫃：

```text
http://localhost:8765/multi_pointcloud_viewer.html?manifest=output/0898797_PE782657_S4/hard_surface_parametric/scene_manifest.json
```

查看可獨立移動的硬表面床：

```text
http://localhost:8765/multi_pointcloud_viewer.html?manifest=output/1447008_PE988916_S4/hard_surface_parametric/scene_manifest.json
```

檢視器操作：滑鼠左鍵旋轉、滾輪縮放、右鍵平移；多物件頁面可選取零件後使用
`W`平移、`E`旋轉、`R`縮放，並下載更新後的transform。

## 使用者入口：直接輸入 PNG/JPG/WebP

第一次使用先安裝官方 Stable Fast 3D：

```bash
bash module_b_pointcloud/setup_sf3d.sh
```

Stable Fast 3D 權重受 Hugging Face gated model 管理。需先在模型頁接受授權，再登入：

```bash
module_b_pointcloud/.venv-sf3d/bin/huggingface-cli login
```

使用者之後只需執行：

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/image_to_pointcloud.py input/chair.jpg
```

也可以直接輸入 WebP，不需要先轉檔：

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/image_to_pointcloud.py chair.webp
```

### 選填：輸入家具真實尺寸

尺寸不是必要條件。不輸入時維持 SF3D 的標準化座標；知道尺寸時，可用
`--dimensions-m 寬 高 深`（單位：公尺），把點雲外框換算成真實尺度：

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/image_to_pointcloud.py wardrobe.jpg \
  --dimensions-m 1.20 2.00 0.60
```

尺寸依序對應局部 `X/Y/Z = 寬/高/深`。公尺制點雲會以底部接觸
`Y=0`，並在 `X/Z` 水平置中；metadata 會記錄輸入尺寸與三軸縮放比例。
尺寸只修正整體尺度和長寬高比例，不會修復 SF3D 已經遺失的門縫、抽屜、
直角或隱藏面。若同時提供 `--transform`，會先套用尺寸，再放進 Module A 房間。

預設結果位於 `module_b_pointcloud/output/chair/`：

- `chair.glb`：Stable Fast 3D mesh
- `chair.ply`：50,000 點、含 RGB/normal/object_id 的點雲
- `chair.ply.json`：座標系、AABB 與來源 metadata
- `chair_processed.png`：去背與置中後的輸入（若官方 runner 有輸出）

將 PLY 轉成可直接開啟的 PNG 預覽：

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/preview_pointcloud.py \
  module_b_pointcloud/output/chair/chair.ply \
  --up-axis y
```

需要旋轉、縮放和平移時，可啟動瀏覽器互動檢視器：

```bash
python3 -m http.server 8765 --directory module_b_pointcloud --bind 127.0.0.1
```

透過 VS Code Ports 轉送 `8765`，再開啟
`http://localhost:8765/pointcloud_viewer.html`。預設載入
`output/chair/chair.ply`，也可按「開啟其他 PLY」讀取其他點雲。

未提供 `--transform` 時，輸出標記為 `module_b_object_local`／`normalized`；
提供 Module B → A 變換後，才標記為 `module_a_room`／`meter`。

每個點包含：

- `x y z`：Module A 房間座標
- `nx ny nz`：表面法向量
- `red green blue alpha`：由 mesh 材質／貼圖取得的顏色
- `object_id`：物件實例 ID

## 使用方式

```bash
python -m pip install -r module_b_pointcloud/requirements.txt

python module_b_pointcloud/convert_mesh_to_pointcloud.py \
  output/model.glb output/chair_01.ply \
  --points 50000 \
  --transform module_b_pointcloud/example_transform.json \
  --object-id 1
```

程式也會產生 `chair_01.ply.json`，記錄座標系、單位、來源 mesh、AABB 與實際使用的變換。

## 多物件圖片：桌子與椅子分開輸出

同一張圖片含多件家具時，先以實例分割產生獨立透明 cutout，再逐件執行 SF3D：

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/multi_object_image_to_pointcloud.py \
  input/dining_set.webp \
  --reuse-class-prototypes
```

每件家具會有獨立 GLB、PLY、`object_id` 和 4×4 transform。`scene_manifest.json`
記錄所有物件，因此桌子與每張椅子可分別平移、旋轉與縮放。遮擋嚴重的物件只保留
原圖可見資訊，單張影像重建的隱藏部分仍由模型推測。同款家具可使用
`--reuse-class-prototypes`，選擇信心最高的完整實例重建一次，再產生多個獨立實例。

啟動 HTTP server 後，可用多物件編輯器分別操作每件家具：

```text
http://localhost:8765/multi_object_viewer.html
```

選取物件後可切換移動／旋轉／縮放 gizmo；「下載 transforms」會輸出含更新後
4×4 矩陣的 `scene_manifest_transformed.json`，供 Module A/C 或整合模組使用。

若要操作真正的 PLY 點雲，而不是 GLB mesh，請開啟：

```text
http://localhost:8765/multi_pointcloud_viewer.html
```

此頁面分別載入桌子與每張椅子的獨立 PLY。可逐件選取、移動、旋轉及縮放；
「下載點雲 transforms」會保存每件點雲相對原始公尺位置的變換矩陣。

### 單張照片的隱藏側對稱補全

單張照片看不到物件另一側時，可保留原始照片生成的可見側，並以水平 PCA 估計
物件的身體長軸及垂直對稱面，再將可見半側的座標、顏色與法向量鏡射到隱藏側：

```bash
module_b_pointcloud/.venv-sf3d/bin/python \
  module_b_pointcloud/complete_pointcloud_by_symmetry.py \
  output/original.ply output/completed.ply \
  --plane-mode horizontal-pca \
  --source-side min \
  --points 50000
```

這種方式適合左右近似對稱的玩偶或家具，能讓隱藏側保留對稱的眼睛、材質及厚度，
而不必重新生成一個外觀不同的物件。輸出仍應維持每件物件一個 PLY、非零
`object_id`，並在 `scene_manifest.json` 中給每件物件獨立 transform，才能在
`multi_pointcloud_viewer.html` 中分別移動。隱藏側是依對稱假設推測，不是實際掃描。

### LISABO 測試場景：遮擋補全與公尺制校正

多物件原圖中的桌腳與後排椅子被遮擋，不能直接以碎片 mask 重建。改善版先產生完整、
獨立的桌子與椅子產品圖，清理透明邊緣，再以 SF3D 建立兩個 prototype。四張同款椅子
共用完整 chair prototype，但各自保有不同 `object_id` 與 transform。

原圖資產對應 [IKEA LISABO / LISABO 795.548.27](https://www.ikea.com/sg/en/p/lisabo-lisabo-table-and-4-chairs-ash-tallmyra-white-black-s79554827/)。
官方尺寸以 X/Y/Z（寬或長／高／深）表示：

- 桌子：`1.40 × 0.74 × 0.78 m`
- 椅子：`0.46 × 0.80 × 0.51 m`

SF3D 會分別正規化每件物件，因此沒有共同的固定縮小率。此測試從 normalized AABB
校正到公尺的三軸倍率為：

- 桌子：`[1.450177, 1.255111, 1.131098]`
- 椅子：`[0.689835, 0.875316, 0.765772]`

改善版輸出位於 `output/1255122_PE924440_S4/improved_metric_scene/`，包含 5 個獨立
GLB/PLY、transform JSON、250,000 點合併場景和 `scene_manifest.json`。瀏覽器 viewer
會直接讀取 manifest 的真實公尺 transform，不再使用任意顯示倍率。

## Module A/B 座標介面

Module B 先輸出物件局部座標的 mesh。Module A、C 或整合模組提供從物件到房間座標的相似變換：

```text
p_A = s R p_B + t
```

其中 `s` 是尺度、`R` 是 3×3 旋轉矩陣、`t` 是公尺制平移。把三者填入 `example_transform.json` 即可。若上游已經提供 4×4 矩陣，也可以使用：

```json
{
  "matrix": [
    [1, 0, 0, 0],
    [0, 1, 0, 0],
    [0, 0, 1, 0],
    [0, 0, 0, 1]
  ]
}
```

也接受 `.npy` 或含 16 個數值的文字矩陣。

## 對接約定

1. Module A 與 Module B 必須確認同一個軸向、右／左手座標系及公尺單位。
2. 不要只把 mesh vertices 當點雲；網格密度不均會造成顯示破洞與 Chamfer Distance 偏差。
3. 建議預覽用每件家具 2–5 萬點；最終場景可依表面積降採樣。
4. 原始 GLB 與 PLY 都保留。GLB 用於渲染，PLY 用於和房間點雲疊合、對齊及評估。
5. 合併場景時保留 `object_id`，避免房間與家具點雲混在一起後失去實例資訊。

這個流程與 MV-SAM3D 的做法一致：生成結果維持 mesh，利用場景／深度點雲做對齊，再將物件置於共享場景座標中。論文中的 pose refinement 也是針對 `s, R, t`，以 transformed mesh 與對應點雲的 Chamfer Distance 作為 alignment term。

## 與 Module A 房間點雲合併

家具 PLY 已經用 `--transform` 轉到 Module A 座標後，可合併成一個場景檔：

```bash
python module_b_pointcloud/merge_with_module_a.py \
  --room module_a_room.ply \
  --objects chair_01.ply table_01.ply \
  --output complete_scene.ply
```

若整體點數過多，可加入例如 `--voxel-size 0.01`，分別對每個來源做 1 公分 voxel downsampling。房間點在缺少標籤時使用 `object_id=0`；家具會保留轉換階段寫入的 `object_id`。輸出的 `complete_scene.ply` 可用 CloudCompare、MeshLab 或 Open3D 顯示。

## 執行測試

```bash
python module_b_pointcloud/test_pointcloud_pipeline.py
```

測試會在系統暫存目錄建立合成 GLB 與 PLY，不會覆寫正式資料。它會驗證 mesh 取樣、顏色、normal、`s/R/t` 轉換、metadata、場景合併及 `object_id`。

## 產生可查看的示範輸出

```bash
python module_b_pointcloud/generate_demo_output.py
```

結果會保留在 `module_b_pointcloud/demo_output/`，包含家具 GLB、房間與家具 PLY、合併場景 PLY、JSON metadata 和 PNG 預覽。

</details>
