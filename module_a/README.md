# Module A：手機影片 → 公尺尺度房間點雲

把繞房間拍攝的一段手機影片，重建成以公尺為單位、Z 軸朝上、地板在 z = 0 的房間點雲。HTTP 服務在伺服器上計算，結果回傳並保存在使用者電腦。

1. **挑選畫面**：從影片取出清晰且不重複的畫面（預設 60 張）。
2. **三維重建**：VGGT 一次推論估計各畫面的相機位姿與深度。
3. **對齊與清理**：RANSAC 找出地板並放平，移除雜點、把牆轉正，再以 TSDF 融合成單一表面。
4. **補洞**：補上未拍到的地板、牆面與家具面，較大的孔洞以 Poisson 平滑補齊；補上的點以 `inferred` 標記（0 量測、1 平面補片、2 平滑補洞）。
5. **尺度與品質**：以地上 A4 紙或手機高度換算公尺，並輸出品質報告。

## 目錄

```
module_a/
├── pipeline/
│   ├── room_recon/        重建流程（pipeline.py 串接各步驟；說明見 room_recon/README.md），tests/ 為單元測試
│   ├── vggt/              VGGT 模型程式（只保留推論所需）
│   └── requirements.txt
├── service/               FastAPI 服務（app.py、test_app.py、requirements.txt）
└── setup/setup_linux.sh   建立 .venv、安裝 CUDA 版 torch、下載 VGGT 權重
```

不進 git：`.venv/`、`service/data/`、`pipeline/weights/`。

## 部署

需要 Linux x86_64 與 NVIDIA GPU（VGGT-1B 的權重約 5 GB，載入後常駐顯示記憶體直到閒置釋放）。

```bash
bash module_a/setup/setup_linux.sh               # TORCH_INDEX 可換 CUDA 版本（預設 cu128）
scripts/dev.sh module-a web                      # 從 repo 根目錄啟動，:8120
```

已有裝好 torch 的環境時，可用 `MODULE_A_PYTHON=<python 路徑> scripts/dev.sh ...` 直接使用。

## 服務

| 方法 | 路徑 | 說明 |
|---|---|---|
| GET | `/health` | 裝置、VGGT 是否已載入、排隊數 |
| POST | `/jobs` | multipart `video`（可加 `phone_height`），回傳 202 與工作 id |
| GET | `/jobs/{id}` | 狀態、目前步驟、進度；完成後含點數、大小、品質與尺度報告 |
| GET | `/jobs/{id}/room.ply` | 重建好的房間 |
| DELETE | `/jobs/{id}` | 取消排隊中的工作，或在下載後刪除結果 |

**隱私與資料流**：伺服器只負責計算，不保存使用者的房間。

1. 瀏覽器上傳影片（不帶原始檔名），伺服器重建；影片與中間檔在工作結束時即刪除。
2. 瀏覽器下載 `room.ply` 存進使用者電腦（瀏覽器的 IndexedDB，也可另存為 .ply、之後再開啟），隨即請伺服器刪除結果；未取回的結果在 `MODULE_A_RESULT_MINUTES` 後自動刪除。
3. 工作只存在記憶體，服務重啟即清空；沒有列出工作的 API，工作 id 為 128 位元亂數，只有送出影片的瀏覽器拿得到結果。
4. 空間理解時，瀏覽器只把房間降到 SpatialLM 的格點解析度（2.5 公分，只含位置與顏色）傳給 Module C 辨識 layout，每個房間一次，layout 存回瀏覽器；之後每次擺放只送指令與已擺放家具的外框。Module C 只暫存這份副本，細節見 `module_c/README.md`。Module B 的合併匯出需要整個房間在伺服器上，因此不提供給使用者自己的房間。

**資源**：工作依序在背景執行緒處理；VGGT 在第一個工作時載入，閒置 `MODULE_A_IDLE_SECONDS` 後釋放，讓出 GPU 給 Module B、C。VGGT 與融合兩個步驟使用 GPU 前會取得與 Module C 共用的鎖（`service/gpu_lock.py`，`GPU_LOCK_FILE`），其餘 CPU 步驟不佔用。顯示記憶體不足時自動以較少畫面重試一次。上傳以串流寫入磁碟。一支 54 秒的影片在 RTX 5060 Ti 上約 1 分 40 秒，主記憶體峰值約 6.5 GB。

| 環境變數 | 預設 | 說明 |
|---|---|---|
| `MODULE_A_DATA_DIR` | `service/data` | 上傳、中間檔與待取回的結果（啟動時清空） |
| `MODULE_A_FRAMES` | 60 | 給 VGGT 的畫面數 |
| `MODULE_A_IDLE_SECONDS` | 300 | 閒置多久釋放 VGGT |
| `MODULE_A_RESULT_MINUTES` | 30 | 結果未被取回時保留多久 |
| `MODULE_A_MAX_UPLOAD_MB` | 1024 | 影片大小上限 |
| `MODULE_A_TOKEN` | — | 設定後需 `Authorization: Bearer <token>` |
| `VGGT_WEIGHTS` | torch hub 快取 | VGGT 權重路徑 |

## 測試

```bash
cd module_a/service && ../.venv/bin/python -m pytest -q test_app.py          # API（不需 GPU）
MODULE_A_TEST_VIDEO=room.mp4 ../.venv/bin/python -m pytest -q test_app.py    # 加上一次真實重建（CUDA）
cd ../pipeline && ../.venv/bin/python -m room_recon.tests.test_quality        # 各步驟的單元測試
```

## 來源

- **VGGT** 取自 [facebookresearch/vggt](https://github.com/facebookresearch/vggt) commit `a288dd0f14786c93483e45524328726ab7b1b4ce` 的 `vggt/` 模型程式，未修改；只保留推論用到的部分（`dependency/` 僅留 `distortion.py`），訓練與展示程式未納入。保留 [授權原文](pipeline/vggt/LICENSE.txt)。權重 VGGT-1B 於首次執行時下載並檢查 SHA256。
