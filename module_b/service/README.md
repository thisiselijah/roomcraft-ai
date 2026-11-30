# Module B 服務

把 Module B 的硬表面參數化流程（`../build_parametric_furniture.py`）包成 HTTP API，
供 web-ui 上傳家具照片、產生公尺尺度的點雲。

## 啟動

```bash
cd module_b/service
uv sync                     # 第一次：建立 .venv（Python 3.11）
uv run uvicorn app:app --host 127.0.0.1 --port 8100
```

web-ui 透過 `/api/module-b/*` 轉發到這個服務（預設 `http://127.0.0.1:8100`）。
服務跑在別台機器時，在 `web-ui/.env.local` 設定：

```bash
MODULE_B_URL=http://gpu-host:8100
MODULE_B_TOKEN=...          # 與服務端的 MODULE_B_TOKEN 相同
```

## API

| 方法 | 路徑 | 說明 |
|---|---|---|
| `POST` | `/furniture` | multipart：`image`（PNG/JPEG/WebP，≤ 15 MB）、`width_m`、`height_m`、`depth_m`（床為長度）、`type`（`auto` 或模板名）、`name`、`shelf_count`、`drawer_count`、`door_count`。回傳 `202` 與項目（`status: queued`） |
| `GET` | `/furniture` | 所有項目，新的在前 |
| `GET` | `/furniture/{id}` | 狀態（`queued`/`running`/`succeeded`/`failed`）、選中的模板、零件、`ply`、`aabb_min/max` |
| `GET` | `/furniture/{id}/files/{path}` | 輸出檔（PLY、GLB、JSON、原始照片） |
| `DELETE` | `/furniture/{id}` | 刪除項目與檔案 |
| `GET` | `/templates` | 支援的家具類型 |
| `GET` | `/health` | 健康檢查 |

完整規格：服務啟動後開 `http://127.0.0.1:8100/docs`。

輸出沿用 Module B 原生格式：binary PLY、`module_b_metric_local`（公尺、Y 朝上、
底部在 y = 0），含法向量、RGBA 與每個零件的 `object_id`，另有 `scene_manifest.json`。

## 設定（環境變數）

| 變數 | 預設 | 說明 |
|---|---|---|
| `MODULE_B_DATA_DIR` | `./data` | 項目存放位置（每個項目一個資料夾，重啟後保留） |
| `MODULE_B_PYTHON` | 目前的 Python | 執行 Module B 腳本的直譯器 |
| `MODULE_B_TOKEN` | 無 | 設定後，請求需帶 `Authorization: Bearer <token>` |
| `MODULE_B_TIMEOUT_S` | `300` | 單一工作的逾時秒數 |

工作一次只跑一個，各自在子程序執行；服務重啟時，排隊中的工作會重新排入，
執行到一半的會標成失敗。

## 測試

```bash
uv run pytest -q
```

## 尚未支援

- SF3D 路線（曲面、軟墊家具）：需要 CUDA GPU 與 `.venv-sf3d`，之後在 GPU 機器上加入。
