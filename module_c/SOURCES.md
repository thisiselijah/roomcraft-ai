# 來源與範圍

- **SpatialLM** 整理自原始碼 commit `8913c44d84a450c53e9340b13317f8cf7144a738`。包含 layout 解析、辨識、原本點雲前處理與官方視覺化。封裝調整為在辨識時才載入並註冊 Transformers 模型，轉換可在 CPU 上單獨使用。保留 [授權原文](SpatialLM/LICENSE.txt)。Built with Llama. [SpatialLM 專案](https://github.com/manycore-research/SpatialLM)
- **GALA** 整理自 commit `ab280a08ccffffe14f54e44132dc22d87873071e`。包含 PlacementValidator、點雲碰撞驗證、Bullet、VHACD／XPBD 與 Blender 燈光及場景工具。封裝的 agent 入口只匯入 PlacementValidator。保留 [LICENSE](GALA/LICENSE) 與 [NOTICE](GALA/NOTICE)。[GALA 專案](https://github.com/xccElephant/GALA)
- **Integrate** 保留官方 layout 到場景座標、點雲裁切、中文語意解析、SpatialLM 快取、參照物選擇、姿態推論與迭代驗證、Poisson／Ball Pivoting 網格重建、物理後處理、渲染和 HTML／RRD 匯出所需程式。
- **模型** 首次安裝下載固定 revision。MiniCPM5-2B 為 `42433e90dad95123ab87729fd7011e7110629556`。SpatialLM1.1-Qwen-0.5B 為 `b3ae9ad7a8689bc130a242c7f922a8cc290c1b59`。[MiniCPM5 模型](https://huggingface.co/openbmb/MiniCPM5-2B) · [SpatialLM 模型](https://huggingface.co/manycore-research/SpatialLM1.1-Qwen-0.5B)
- **案例資料** `examples/room/` 包含使用者的原始房間及三件資產、11 月 21 日保存的 SpatialLM layout、本次重跑用的幾何數值、原始 MiniCPM5 逐輪紀錄，以及前次由同一批點雲生成的 RGB 網格。轉換後點雲、最終圖、Rerun 和 Blender 專案會由入口重建。
- **第三方下載** Blender 4.5.0 由安裝器下載，模型、虛擬環境、訓練資料、完整研究目錄及其他實驗保留在原本位置。[Blender](https://www.blender.org/download/releases/4-5/) · [PyTorch](https://pytorch.org/get-started/previous-versions/#v280) · [FlashAttention](https://github.com/Dao-AILab/flash-attention/releases/tag/v2.8.3.post2)
