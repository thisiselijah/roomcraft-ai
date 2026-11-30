# Module C 使用手冊

在房間點雲中新增物件後，可以用瀏覽器走進場景查看，或匯出 3D 剖視圖、俯視圖與 Blender 檔。本手冊從跑包內範例開始，再說明如何換成自己的點雲與資產。

| 想做的事 | 入口 | 執行條件 |
| --- | --- | --- |
| 重建原本的椅子、狗與鯊魚結果 | `run.py replay` | CPU 與 Blender |
| 用中文下新指令、匯出互動點雲 | `run.py live --point-cloud-only` | NVIDIA GPU 與 MiniCPM5 |
| 在自己的新房間辨識並擺放 | `run.py live --room …` | 首次辨識要裝 SpatialLM。使用同一房間已有的 layout 時可直接使用該份辨識結果。 |
| 只辨識房間或轉換資料 | `run.py scan`、`run.py convert` | `scan` 使用 GPU 和 SpatialLM。`convert` 可用 CPU。 |

## 安裝

在 **Linux x86_64** 或 **Windows 的 WSL2 Ubuntu x86_64** 終端機執行。先解壓縮並進入 `module_c`。下文的相對路徑都從這個資料夾算起。首次安裝需連網，模型權重由安裝腳本下載。模型和套件準備好後，執行與 HTML 瀏覽都可以離線。

```bash
cd /你的路徑/module_c
python3.11 --version
```

`replay` 或 `convert` 可走 CPU。執行 `live` 或 `scan` 時，確認 Linux 或 WSL 終端能用 `nvidia-smi` 看到支援 BF16 的 NVIDIA GPU。原本的範例已在 RTX 5060 Laptop 8 GB 上驗收。不同房間的點數和幾何複雜度會影響資源用量。[驗收紀錄](VALIDATION.md)

依用途選一個安裝指令。

| 用途 | 安裝指令 |
| --- | --- |
| 重播原實驗，含 Blender | `bash setup.sh` |
| 跑包內房間的新指令，匯出點雲與 HTML | `bash setup.sh --live --skip-blender` |
| 新指令加 Blender 渲染 | `bash setup.sh --live` |
| 用自有房間從辨識跑到 Blender 渲染 | `bash setup.sh --live --spatiallm` |

從掃描到擺放只需要點雲和 HTML 時，可把 `--skip-blender` 加到最後一列。同一個安裝腳本也可以稍後補裝需要的功能。

安裝器用 Python **3.11** 建立 `.venv`，有裝 SpatialLM 時會再建 `.venv-spatiallm`。下列範例直接指定虛擬環境的 Python 路徑，也可以用 `source .venv/bin/activate` 後執行 `python run.py`。如果系統未提供 `python3.11`，可在啟用有 Python 3.11 的 Conda 環境後執行 `PYTHON311=python bash setup.sh --live --skip-blender`。若已下載模型，可設定 `MINICPM_MODEL_DIR` 指向含 `config.json` 的 MiniCPM5 權重資料夾。已有 SpatialLM 環境和權重時，可傳 `--spatial-python` 與 `--spatial-model` 指向該環境的 Python 及權重路徑。

## 跑第一條中文指令

使用包內的房間、已保存的 SpatialLM 辨識結果與小狗資產。每次執行請把 `--output` 指向一個新資料夾。

```bash
.venv/bin/python run.py live \
  --instruction '可以把狗狗挪到床邊的地上嗎？' \
  --point-cloud-only \
  --output outputs/demo_dog
```

第一次使用包內房間時，程式會從隨包附上的 layout 建立 `outputs/scene_cache/demo`。成功後用瀏覽器開啟 `outputs/demo_dog/01/room_walkthrough.html`。

指令可寫成「把哪個資產，放到哪個參照物的什麼位置」。預設資產有小狗 `dog.ply`、鯊魚 `shark.ply` 和單椅 `single_chair.ply`。如果同類參照物有好幾個，可在指令加上「靠窗」、「靠門」或物件 ID。ID 以這次執行的 `room_inventory.json` 為準，同一房間重新辨識後也可能變動。

| 要求 | 範例 | 幾何條件 |
| --- | --- | --- |
| 旁邊 | 「把狗放到床旁邊」 | 須有可站立的地面與足夠淨空。 |
| 上面 | 「幫我把鯊魚擺到床上」 | 掃描需保留足夠的支撐面點。 |
| 底下 | 「把單椅放到書桌底下」 | 椅子與桌框在俯視下要有足夠重疊，並符合桌下的淨空、地面支撐和避碰條件。 |
| 裡面 | 「把小狗放進櫃子裡」 | 目前入口會回報 `reference_interior_geometry_required`。櫃內擺放需要可驗證的內部幾何。 |

同一行程可重複加 `--instruction`。每條各有一個編號資料夾，成功放進去的物件會留給下一條做碰撞檢查。分開執行時，用 `--resume` 讀取前一條成功結果所在的編號資料夾。

```bash
.venv/bin/python run.py live \
  --resume outputs/demo_dog/01 \
  --instruction '幫我把鯊魚擺到床上。' \
  --point-cloud-only \
  --output outputs/demo_dog_and_shark
```

自有房間續接時，也要傳入同一個 `--cache`。程式會核對房間點雲的 SHA-256 和先前合併檔中的原始房間點，並保留已經放入的物件。

## 使用自己的房間與物件

### 第一次辨識房間

房間請使用有 XYZ 和 RGB 的 `.ply`，座標以公尺為單位、Z 軸朝上。以下指令會辨識場景、建立快取，再根據新指令擺放。將 `--room` 指向實際檔案，並把參照物換成房間裡有的物件。Windows 的 `D:\scans\room.ply` 在 WSL 中可寫成 `/mnt/d/scans/room.ply`。

```bash
.venv/bin/python run.py live \
  --room /你的掃描路徑/room.ply \
  --cache outputs/my_room_cache \
  --instruction '把小狗放到靠窗的床旁邊' \
  --point-cloud-only \
  --output outputs/my_room_first
```

若已有**同一份 PLY** 的 SpatialLM `layout.txt`，上面的指令可再加 `--layout /你的辨識結果/layout.txt`，並指定新的快取路徑，直接轉換該份辨識結果。可使用舊快取時，後續指令只需要傳 `--cache outputs/my_room_cache`，以及新的 `--instruction` 和 `--output`。有 `--resume` 的話，額外給對應上一條的結果路徑。

### 放入自己的物件

把要新增的 RGB PLY 放在一個資產資料夾，使用 `--assets` 指定整個資料夾，並在指令中寫檔名。資料需先轉成物件自己的局部座標，把原點設在你要當成擺放中心的位置，Z 軸朝上，尺寸換算成公尺。自訂物件的尺寸和方向沿用檔案座標。如果是正規化點雲，先量出高度並等比例縮放，例如把小狗調成 0.40 m 高。

```bash
.venv/bin/python run.py live \
  --cache outputs/my_room_cache \
  --assets /你的資產路徑 \
  --instruction '把my_chair.ply放到書桌旁邊' \
  --point-cloud-only \
  --output outputs/my_room_custom_asset
```

`--assets` 指定的目錄是這次可用資產清單。要混用自訂與內建物件時，將已換算成公尺的 canonical PLY 放在同一目錄。可從先前成功的預設 `live` 輸出目錄下的 `canonical/` 複製內建資產。套件附的原始點雲在 `examples/room/points/`，預設執行會另外替它們做方向與尺寸轉換。

### 單獨辨識與轉換

可以先檢查 SpatialLM 的物件框，再決定是否用該 layout 擺放。`convert` 會輸出場景 JSON、地面點雲和依物件框裁切的點雲。

```bash
.venv/bin/python run.py scan \
  --cloud /你的掃描路徑/room.ply \
  --layout outputs/my_room_layout.txt

.venv/bin/python run.py convert \
  --cloud /你的掃描路徑/room.ply \
  --layout outputs/my_room_layout.txt \
  --output outputs/my_room_converted
```

如果已另外量測房間邊界、地面 Z 或室內高度，`convert` 可傳 `--boundary-json`、`--floor-z` 或 `--scene-height`。`--boundary-json` 接受房間 XY 頂點陣列。單獨 `convert` 的輸出適合檢查轉換結果。要建立 `live` 的場景快取，使用前述 `live --room --layout --cache` 的方式。

## 查看 HTML 和匯出結果

用支援 WebGL 的瀏覽器直接開啟 `room_walkthrough.html`。點雲內嵌在檔案中，單獨傳給組員也能離線開啟。從下拉選單可以切換「原始掃描」、「轉換後」與「放入物件後」。

- 點「進入房間」後，用 **WASD** 移動，**Q** 下降、**E** 上升，拖曳滑鼠轉頭。雙擊畫面可鎖定滑鼠，按 **Esc** 解除。
- 點「環繞」回到外部視角。拖曳可旋轉，滑鼠滾輪可縮放，按住 **Shift** 拖曳可平移。
- 也可以用 Rerun 開啟 `room_pointcloud.rrd`，在 `stage` 時間軸選擇要看的階段。

成功的 `live` 執行會在 `--output` 所指的資料夾裡建立 `01/`、`02/` 等結果。

| 檔案 | 用途 |
| --- | --- |
| `01_original.ply` | 原始房間掃描。 |
| `02_converted.ply` | 轉換後的地面與物件裁切點雲，仍用房間的座標。 |
| `03_room_with_objects.ply` | 原始掃描加上本次與先前已確認的物件。 |
| `room_walkthrough.html`、`room_pointcloud.rrd` | 互動檢視。 |
| `3d_cutaway.png`、`top.png` | 點雲剖視與俯視圖。 |
| `04_blender/3d_cutaway.png`、`04_blender/top.png`、`04_blender/scene.blend` | 啟用 Blender 時的網格渲染與場景檔。 |
| `grounding.json`、`inferences.json`、`summary.json` | 目標辨識結果、各輪模型回覆，以及最終位姿與驗證。 |

如需網格渲染，完成 Blender 安裝後執行同一條 `live` 指令，拿掉 `--point-cloud-only`，並換新輸出路徑。可用 `--blender /path/to/blender` 指定既有執行檔，或用 `--samples 8` 試渲染。預設採樣數是 24。自有掃描的表面會由點雲重建，畫面細節取決於掃描覆蓋與品質。

## 重建原本的 Blender 和物理結果

```bash
bash setup.sh
.venv/bin/python run.py replay --output outputs/replay_reference
```

`replay` 使用包內已保存的三件物品位姿重建場景，重跑掃描驗證、Blender Bullet、VHACD／XPBD 與渲染。這個入口可在 CPU 執行。進入 `outputs/replay_reference/viewer/room_walkthrough.html` 看互動場景。渲染在 `refined/04_blender/`，最終合併點雲和驗證在 `refined/06_final/`，入口摘要在 `result.json`。最終成品使用已通過掃描驗證的保存位姿。在 `refined/04_blender/` 和 `refined/05_xpbd/` 也能找到各物理階段的結果與驗證紀錄。

## 驗證和常見問題

新指令的 `live` 流程由 SpatialLM 建立或提供已有的物件清單，MiniCPM5-2B 解析指令並提出位姿，整合層用掃描和物件框驗證。每件物品最多三輪擺放。第一輪提出位姿，第二輪收到上一輪的位姿與驗證結果後嘗試調整。若仍無有效位姿，程式會搜尋通過幾何檢查的候選，交給 MiniCPM5 選擇並重驗。參照物在擺放前選定。每條指令的語意解析最多兩次，批次的 SpatialLM 呼叫次數記在輸出根目錄的 `session.json`。[擺放與驗證程式](Integrate/placement.py)

| 狀態或現象 | 怎麼檢查 |
| --- | --- |
| `unsupported_or_invalid_instruction` | 看編號資料夾中的 `inferences.json` 是否回傳了不支援的類別或選擇條件。若沒有推論紀錄，先核對資產檔名或內建別名。例如「櫥櫃」被解析成 `shelf` 時，可檢查清單裡是否有 `bookcase`，再用「書櫃」或明確的 ID 表達。 |
| `reference_not_found`、`reference_id_not_found` | 看輸出根目錄的 `room_inventory.json`，確認目標類別、ID 和位置。原始點雲看得到物件時，也可能是 SpatialLM 漏框或分錯類。 |
| `ambiguous_reference`、`selector_landmark_not_found` | 看 `summary.json` 的候選 ID。使用有辨識到的門窗、或直接指定確認過的物件 ID。 |
| `reference_interior_geometry_required` | 這份 `live` 的掃描驗證流程要求可檢查的容器內部幾何。 |
| `no_verified_pose` | 依序看 `grounding.json` 的目標、`inferences.json` 的碰撞、淨空、支撐和關係指標。目標框正確時，再檢查資產尺度，以及附近的地面或支撐面是否掃完整。 |
| `render_failed` | 擺放點雲與 HTML 已先匯出。查 `summary.json` 的 `render_error`，若有 `04_blender/render.log`，可查 Blender 詳細訊息。 |
| `CUDA BF16 is required`、CUDA 顯示記憶體不足 | 查看 `nvidia-smi`。檢查 GPU 是否對 WSL 可見，並確認執行 `live` 的是安裝過 CUDA PyTorch 的 `.venv/bin/python`。 |
| NumPy／PyArrow 匯入錯誤、找不到 `.rrd` | 確認每一步使用套件指定的虛擬環境。先跑 `.venv/bin/python -m pip check`，SpatialLM 環境則跑 `.venv-spatiallm/bin/python -m pip check`。如果 `.rrd` 沒有生成，回到匯出指令檢查最早的錯誤。 |

驗證通過代表已選的參照框與掃描點符合程式的幾何門檻。若畫面看起來放錯了，先用 HTML 核對 `grounding.json` 裡的目標 ID，再用 `inferences.json` 檢查姿態和各輪量測。

更多命令參數可用 `.venv/bin/python run.py --help`，或在各子命令後加 `--help`。[快速入口](README.md) · [模型與資料出處](SOURCES.md)
