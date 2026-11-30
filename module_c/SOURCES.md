# 來源與範圍

- **SpatialLM** 整理自原始碼 commit `8913c44d84a450c53e9340b13317f8cf7144a738`。包含 layout 解析、辨識、原本點雲前處理與官方視覺化。封裝調整為在辨識時才載入並註冊 Transformers 模型，轉換可在 CPU 上單獨使用。保留 [授權原文](pipeline/SpatialLM/LICENSE.txt)。Built with Llama. [SpatialLM 專案](https://github.com/manycore-research/SpatialLM)
- **GALA** 整理自 commit `ab280a08ccffffe14f54e44132dc22d87873071e`。目前只保留 Blender 燈光、地板與場景型別（`scripts/blender_scene_setup.py`、`scripts/visualize_layout.py`、`config/`、`utils/scene_types.py`），供 live 渲染使用；PlacementValidator、Bullet、VHACD／XPBD 物理修正隨原始實驗重建一起移除（可從 git commit `0b47dd9` 取回）。保留 [LICENSE](pipeline/GALA/LICENSE) 與 [NOTICE](pipeline/GALA/NOTICE)。[GALA 專案](https://github.com/xccElephant/GALA)
- **Integrate** 保留官方 layout 到場景座標、點雲裁切、中文語意解析、SpatialLM 快取、參照物選擇、姿態推論與迭代驗證、Poisson／Ball Pivoting 網格重建、渲染和 HTML／RRD 匯出所需程式，以及 llama.cpp 後端（`llm_llamacpp.py`）。
- **模型** 首次安裝下載固定 revision。MiniCPM5-2B 為 `42433e90dad95123ab87729fd7011e7110629556`。SpatialLM1.1-Qwen-0.5B 為 `b3ae9ad7a8689bc130a242c7f922a8cc290c1b59`。[MiniCPM5 模型](https://huggingface.co/openbmb/MiniCPM5-2B) · [SpatialLM 模型](https://huggingface.co/manycore-research/SpatialLM1.1-Qwen-0.5B)
- **案例資料** `examples/room/` 包含 11 月 21 日保存的 SpatialLM layout、三件資產的校正矩陣（`geometry.json`），以及使用者的原始房間、三件資產與 RGB 網格（`points/`、`meshes/`，點雲不進 git）。原始 MiniCPM5（BF16）的兩次逐輪紀錄保存在 `pipeline/tools/fixtures/`，供 llama.cpp 比對。
- **llama.cpp** MiniCPM5-2B 的 GGUF 為官方 [openbmb/MiniCPM5-2B-GGUF](https://huggingface.co/openbmb/MiniCPM5-2B-GGUF)（Q8_0）。
- **第三方下載** Blender 4.5.0 由安裝器下載，模型、虛擬環境、訓練資料、完整研究目錄及其他實驗保留在原本位置。[Blender](https://www.blender.org/download/releases/4-5/) · [PyTorch](https://pytorch.org/get-started/previous-versions/#v280) · [FlashAttention](https://github.com/Dao-AILab/flash-attention/releases/tag/v2.8.3.post2)
