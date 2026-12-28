# ADR-003: 手动裁剪选框与 90° 旋转确认契约

* **状态**：Accepted（Phase 1 架构演进，扩展 ADR-001 与 ADR-002）
* **日期**：2026-12-27
* **关联文档**：
  * [ADR-001: Phase 1 原卷手写擦除系统架构设计](001-phase1-erase-architecture.md)
  * [ADR-002: 安卓固定竖屏原生客户端架构与跨端契约收敛](002-android-portrait-client-architecture.md)
  * [01-erasure-pipeline-principles.md](../kb/01-erasure-pipeline-principles.md)
  * [03-textin-api-and-security.md](../kb/03-textin-api-and-security.md)

---

## 1. 背景与决策驱动因素

在真实试卷与练习册照片的离线预处理实测中，完全依赖自动启发式策略（EXIF + 文字行方向检测 + 保守轮廓切边）暴露出两类无法仅靠传统 CV 可靠消除的局限：

1. **无 EXIF 侧拍图像的 90°/270° 方向歧义**：当手机或相册导入的横拍试卷丢失 EXIF Orientation 标记时，仅靠版面投影/文字行方向可以判断图像处于横向排版，但在不引入完整 OCR 语义识别的前提下，存在顺时针 **90°** 与 **270°**（正置 vs 倒置）的固有歧义。
2. **近拍跨页练习册的边界与干扰物问题**：真实拍摄的双页/跨页练习册经常贴近画面四边，或包含手指、桌面横幅/边缘阴影等干扰。为避免误裁切题干，后端 `OpenCVPreprocessor` 采用保守策略，轮廓不确定时直接保留全幅，这导致部分场景仍需用户手动框选目标答题区以获得干净的底图与准确比例。

因此，需要在「拍图/选图」与「上传擦除」之间引入轻量、确定的 **手动旋转 + 裁剪选框确认契约**，并同时支持端侧本地执行与后端显式覆盖。

---

## 2. 架构决策

### 决策 1：在固定竖屏 Android 与工作区状态机中提供可选的 `CROP_ROTATE_REVIEW` 调整能力

在 `capture / gallery pick` 与 `pre-compression / upload` 之间支持**可选的 `crop_rotate_review`（`CROP_ROTATE_REVIEW`）** 阶段——**App 默认主流程允许直接一键擦除（不强制拦截确认），旋转与裁剪选框作为按需触发的可选项**：

```text
Capture / Gallery Pick
  ├──(默认直达)────────────────────────────────────────┐
  └──(可选微调)─▶ [crop_rotate_review / CROP_ROTATE_REVIEW] │
                    - 90° 顺时针旋转按钮（0°→90°→180°→270°） │
                    - 可调节归一化裁剪选框 NormalizedCropRect   │
                    - 重置按钮（恢复 rotation=0° 与全幅选框）  │
  ◀────────────────────────────────────────────────────┘
  ──▶ Pre-compression / Upload（Stage 0 / Stage 1）
  ──▶ Erase & Manual Brush Fallback（Stage 2 / Stage 3）
```

* **`NormalizedCropRect` 契约**：使用与分辨率无关的归一化坐标 `(left, top, right, bottom)`，各分量取值范围为 `[0.0, 1.0]`，且满足 `0.0 <= left < right <= 1.0`、`0.0 <= top < bottom <= 1.0`。
* **坐标系定义**：`NormalizedCropRect` 始终定义在 **应用旋转（`rotation`）之后** 的图像坐标系下，避免旋转与裁剪顺序混淆。
* **状态机对称性**：Android `PortraitWorkspaceUiState` 与平台无关 TypeScript 工作区契约（`frontend/src/state/`）同步预留 `crop_rotate_review` 阶段与重置/旋转/选框调整意图。

### 决策 2：双执行路径——端侧 Stage 0 优先优化 + 后端显式覆盖契约

为兼顾移动弱网流量节省与后端接口的独立完备性（以及多端/脚本直调能力），采用双执行路径设计：

1. **端侧 Stage 0 本地执行（移动端默认推荐路径）**：
   * 移动客户端在 `PreUploadImagePreparer` 中直接于本地完成用户指定的 90° 倍数旋转与 `NormalizedCropRect` 裁剪，再执行长边压缩与 `HEIC → JPEG` 转码。
   * 上传至 `POST /api/v1/erase` 时显式携带 `auto_orient=false`、`auto_crop_dewarp=false`，避免后端重复变换并显著减少移动弱网上行体积与耗时。
2. **后端显式覆盖契约（`PreprocessOptions` / `POST /api/v1/erase`）**：
   * 后端 `PreprocessOptions` 与 `POST /api/v1/erase` 表单参数同时接受显式手动覆盖参数：
     * `manual_rotation_degrees`：可选，`0 | 90 | 180 | 270`（顺时针旋转角度）；
     * `manual_crop_rect`：可选，包含 `left, top, right, bottom` 的归一化 `[0.0, 1.0]` 矩形，基于 **旋转后（post-rotation）** 坐标系解释。
   * **优先级与输出元数据**：显式手动覆盖参数优先级高于自动方向启发式与自动轮廓切边启发式；执行后仍输出与擦除结果 **1:1 像素对齐** 的 `CanonicalCoordinateSpace`（对于轴对齐手动裁剪，记录 `cropped=true, dewarped=false`）。

---

## 3. 影响与权衡

### 正面收益
* **消除无 EXIF 侧拍歧义**：用户单次点击 90° 按钮即可在上传前确定唯一正向，无需在后端引入高延迟、高成本的 OCR 方向分类。
* **保护题干完整性**：面对贴边跨页拍摄或手指遮挡场景，既保留后端自动切边的保守兜底策略，又赋予用户精确框选的能力。
* **端云协作清晰**：端侧本地裁剪节省上行带宽；后端显式参数保证 API 契约自洽，便于非移动端调用与离线测试验证。

### 已知权衡
* **交互简洁性优先**：`CROP_ROTATE_REVIEW` 仅作为可选能力暴露，常规正拍场景默认直接发起擦除，避免每次多出额外确认页面。
* **契约同步要求**：`manual_rotation_degrees`、`manual_crop_rect` / `NormalizedCropRect` 与 `crop_rotate_review` 需在后续实施批次中于后端 Python、参考层 TypeScript 与 Android Kotlin 之间保持 1:1 字段与枚举同步。

---

## 4. Phase 1 明确非目标（Out of Scope）

* 不在本批次引入完整的 Android Jetpack Compose UI 页面、手势拖拽裁剪控件或 Gradle wrapper/构建产物；
* 不引入 Phase 2 双模式（`reconstruct` / OCR 题干重构 + VLM 排版重渲染）；
* 不允许任何客户端直连 TextIn API，后端网关仍为唯一合法代理。
