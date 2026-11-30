# Module B 程式交接說明

這個壓縮包包含「家具圖片 → 3D Mesh → 彩色 PLY 點雲」的完整程式碼，支援：

- SF3D：適合玩偶、軟墊椅及不規則曲面物件。
- 硬表面參數化：以 `build_parametric_furniture.py` 單一入口處理常用規則家具。
- 單一／多物件點雲檢視器，以及與 Module A 合併所需的轉換工具。

## 1. 未包含的資料

為避免壓縮包超過數 GB，以下內容未打包：

- `.venv-sf3d/`、`.venv-hf-auth/`：本機 Python 虛擬環境。
- `third_party/`：Stable Fast 3D 原始碼與下載模型。
- `output/`：測試產生的 GLB、PLY 和預覽圖。
- `__pycache__/`、`.pytest_cache/`：快取檔案。

這些檔案都可以透過安裝腳本或重新執行程式產生。

## 2. 建立環境

需求：Linux、Python 3.10 以上、Git；使用 SF3D CUDA 模式時需要 NVIDIA GPU。

```bash
cd module_b_pointcloud
bash setup_sf3d.sh
```

接著到以下頁面登入 Hugging Face 並接受模型授權：

```text
https://huggingface.co/stabilityai/stable-fast-3d
```

登入本機環境：

```bash
.venv-sf3d/bin/huggingface-cli login
```

請勿將 Hugging Face Token 傳給其他人；每位同學應使用自己的帳號與 Token。

## 3. 執行 SF3D 圖片轉點雲

```bash
.venv-sf3d/bin/python image_to_pointcloud.py /path/to/image.jpg \
  --points 50000 \
  --device cuda
```

若已知真實寬、高、深（公尺），可選填：

```bash
.venv-sf3d/bin/python image_to_pointcloud.py /path/to/image.jpg \
  --points 50000 \
  --device cuda \
  --dimensions-m 0.54 0.71 0.18
```

## 4. 統一硬表面入口

```bash
.venv-sf3d/bin/python build_parametric_furniture.py /path/to/image.jpg \
  --type auto \
  --dimensions-m 0.54 0.71 0.18 \
  --shelf-count 3 \
  --output-dir output/parametric_result
```

目前支援床、衣櫃、層架、桌子、書桌、硬表面椅、書櫃、抽屜櫃、一般櫃、
電視櫃與床頭櫃。若自動選錯，請用 `--type` 明確指定；層板、抽屜與門數量可用
`--shelf-count`、`--drawer-count`、`--door-count` 調整。

## 5. 硬表面內部模板

衣櫃：

```bash
.venv-sf3d/bin/python build_parametric_wardrobe.py /path/to/wardrobe.webp \
  --dimensions-m 1.18 1.76 0.55 \
  --output-dir output/wardrobe_hard_surface
```

床：

```bash
.venv-sf3d/bin/python build_parametric_bed.py /path/to/bed.webp \
  --frame-dimensions-m 1.66 0.68 2.07 \
  --mattress-dimensions-m 1.60 0.20 2.00 \
  --output-dir output/bed_hard_surface
```

層架：

```bash
.venv-sf3d/bin/python build_parametric_shelf.py --help
```

## 6. 開啟點雲檢視器

```bash
python3 -m http.server 8765 --bind 127.0.0.1
```

瀏覽器開啟：

```text
http://localhost:8765/pointcloud_viewer.html
http://localhost:8765/multi_pointcloud_viewer.html
```

## 7. 測試

```bash
.venv-sf3d/bin/python -m unittest -v test_pointcloud_pipeline.py
```

更完整的流程、方法比較與圖片請閱讀 `README.md` 和 `FLOWCHART.md`。
