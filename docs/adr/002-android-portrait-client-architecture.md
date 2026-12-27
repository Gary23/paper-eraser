# ADR-002: 安卓固定竖屏原生客户端架构与跨端契约收敛

* **状态**：Accepted（Phase 1 架构初始化演进，扩展 ADR-001）
* **日期**：2026-12-27
* **关联文档**：
  * [ADR-001: Phase 1 原卷手写擦除系统架构设计](001-phase1-erase-architecture.md)
  * [01-erasure-pipeline-principles.md](../kb/01-erasure-pipeline-principles.md)
  * [03-textin-api-and-security.md](../kb/03-textin-api-and-security.md)
  * [04-roadmap-phase2-dual-mode.md](../kb/04-roadmap-phase2-dual-mode.md)

---

## 1. 背景与决策驱动因素

在 [ADR-001](001-phase1-erase-architecture.md) 建立后端六边形架构与 TextIn 痛点对策后，产品正式目标运行形态明确为 **Android 手机端 App 且锁定固定竖屏（Fixed Portrait）**。初版架构中 `frontend/` 对浏览器 DOM（`HTMLCanvasElement`、`Blob`、`AbortSignal`）存在强绑定，且后端缺少针对移动弱网、绝对产物 URL 与切后台恢复的契约预留，因此需要完成以下架构演进：

1. **端侧拍照与原生导出体验**：试卷拍照需要实时纸张边缘引导（CameraX `ImageAnalysis`）以及系统相册（`MediaStore`）、系统分享（`FileProvider`）和 A4 打印（`PrintManager`）原生能力。
2. **固定竖屏单手交互与窄屏手势**：竖屏窄画布不适合左右分屏对比，需要改用「长按对比（`hold_to_compare`）/ 切换对比（`toggle`）」；同时在精细补擦铅笔小字时，必须支持 **双指缩放/平移 与 单指涂抹的明确手势仲裁**，以及屏幕坐标 ↔ `CanonicalCoordinateSpace` 像素坐标的正逆变换。
3. **移动弱网、手机图片格式与切后台中断**：现代手机常输出 `HEIC` 大图（>10 MB），直接上行耗时长；拍摄上传期间切后台或弱网断连时若无恢复机制，会导致已完成的擦除结果丢失。
4. **固定竖屏不等于免方向校正**：即便 UI 锁定 `portrait`，用户竖持手机拍摄横版试卷或相机传感器写入 EXIF Orientation 标记，仍会导致像素方向偏差，因此「端侧 EXIF 转正 + 后端 Stage 1 方向校正与切边拉平」双重防线必须保留。
5. **移动端安全红线**：Android APK 可被反编译，严禁将 `TEXTIN_APP_ID`、`TEXTIN_SECRET_CODE` 写入 APK、资源或 `BuildConfig`，后端代理网关仍是唯一合法的 TextIn 调用方。

---

## 2. 架构决策

### 决策 1：采用原生 Android（Kotlin + Jetpack Compose + CameraX + Canvas/Skia + MVVM/UDF）作为正式客户端

在仓库根目录新增 `android/` Phase 1 架构骨架（`com.papereraser.android`），按职责严格分层：

* `AndroidManifest.xml` 与 `core/config/PortraitOrientationPolicy.kt`：锁定主 Activity `android:screenOrientation="portrait"`、`resizeableActivity="false"`，显式区分「UI 竖屏锁定」与「试卷像素方向校正」。
* `core/config/GatewayEndpointConfig.kt` 与 `core/network/EraseGatewayApi.kt`：唯一网络边界，仅连接后端 `/api/v1/*`，构造校验显式禁止目标地址指向 `api.textin.com`。
* `core/model/`（`EraseApiModels.kt`、`EditorModels.kt`）：与后端 DTO 1:1 对齐的不可变数据契约，以及 `ViewportTransform`、`BrushStroke`、`ComparisonMode`、`GestureArbitrationMode` 编辑器模型。
* `core/imaging/`：
  * `PreUploadImagePreparer`（Stage 0 端侧预处理：EXIF 转正、HEIC→JPEG 转码、按 `recommendedMaxLongEdgePx` 压缩长边）；
  * `PaperCapturePort`（CameraX 实时纸张边缘引导与拍照占位）；
  * `PaperExportPort`（`MediaStore` 相册 / 系统分享 / `PrintManager` 打印抽象）。
* `feature/editor/`：`ManualFallbackCanvasEngine` 与 `FallbackLayerComposer`，承接 Android `Canvas`/Skia 三层合成（`restore_source` / `erased_base` / `manual_patch`）与手势仲裁。
* `feature/workspace/`：`PortraitWorkspaceUiState` 与 `PortraitWorkspaceContract`（UDF `Intent` / `Effect` / `StateHolder`），覆盖拍前引导、端侧预压缩上传、切后台恢复及底部拇指区工具栏 + 安全区（`SafeAreaInsetsDp`）。

### 决策 2：保留 `frontend/` 并演进为平台无关的 TypeScript 协议与编辑器核心契约参考层

* 移除 `frontend/tsconfig.json` 中的 `"DOM"` 编译库依赖（仅保留 `"ES2022"`），通过编译器强制保证零浏览器 DOM 耦合。
* 在 `frontend/src/` 中以 `CanvasSurface`、`BinaryPayload`、`ExportedAsset`、`CancellationSignal`、`PaperExportPort` 替代 `HTMLCanvasElement`、`Blob`、`AbortSignal`。
* 补齐与 Android 端对称的 `ViewportTransform`、`CoordinateTransformer`、`ComparisonMode`（`hold_to_compare` / `toggle`）、`GestureArbitrationMode`、`PortraitLayoutState` 与 `BackgroundRecoveryState`。

### 决策 3：后端网关契约面向移动端做最小必要扩展（不引入数据库）

在严格保持 `backend/src/paper_eraser/domain` 与 `ports` 零第三方依赖的前提下：

1. **绝对产物 URL 解析**：`AppSettings` 新增 `public_base_url`（对应 `.env.example` 中的 `PUBLIC_BASE_URL=`）。配置后 `EraseGatewayController` 返回完整绝对 `artifact_url_prefix`（如 `https://api.example.com/api/v1/artifacts`），未配置时保持向后兼容的相对路径 `/api/v1/artifacts`。
2. **手机图片格式与上传约束下发**：`ImageFormat` 补充 `HEIC` 作为输入格式，同时显式限定归一化输出仍为 `JPEG`/`PNG`；新增 `ClientUploadConstraints` / `ClientUploadConstraintsDTO` 并随 `GET /api/v1/health`（`HealthStatusDTO`）下发 `max_upload_bytes`、`recommended_max_long_edge_px`、`accepted_input_formats` 等参数，指导 Android `PreUploadImagePreparer`。
3. **切后台/弱网断连恢复接缝**：在 `ports/artifact_store.py` 新增轻量 `TaskResultStore` 协议，在 `adapters/storage/memory_store.py` 提供 `InMemoryTaskResultStore` 内存桩，在 `ErasePipeline` 与 `EraseGatewayController` 暴露 `GET /api/v1/tasks/{task_id}`（`get_task`）及可选客户端预生成 `task_id` 上传契约。手机上传期间切后台后，回到前台可凭 `pendingTaskId` 恢复编辑态，无需在 Phase 1 引入真实数据库。

---

## 3. 影响与权衡

### 正面收益
* **原生体验与性能**：CameraX 实时取景引导与 Android Canvas/Skia 硬件加速合成更适合高分辨率试卷双指缩放与细腻涂抹。
* **跨端协议单一事实源**：后端 Python DTO、`frontend/` 纯 ES2022 TypeScript 契约与 `android/` Kotlin 数据模型严格 1:1 对齐，未来如需补充 Web/桌面端或跨端校验工具时无需重写协议。
* **弱网与生命周期鲁棒性**：Stage 0 端侧压缩显著降低移动上行耗时，`GET /api/v1/tasks/{task_id}` 避免切后台丢任务。

### 已知权衡
* **多端契约维护成本**：同时维护 Python、TypeScript、Kotlin 三套数据契约，需在 PR 评审中确保字段命名（snake_case 线协议）与枚举值同步。
* **当前本地环境无 Android SDK / `kotlinc` 时需靠人工与契约对齐审查**：Phase 1 故意不引入重型 Gradle wrapper 二进制与 Android SDK 构建产物，待进入 Android 实施阶段再初始化 Gradle 工程并接入 CI。

---

## 4. Phase 1 明确非目标（Out of Scope）

* 不在仓库引入 Gradle wrapper 二进制（`gradlew` / `gradle-wrapper.jar`）或生成完整 Android Studio 工程产物；
* 不实现完整 Jetpack Compose UI 页面、CameraX 实机取景逻辑、OkHttp/Retrofit 真实传输或 Skia 渲染代码；
* 不引入 Room/SQLite 业务数据库、用户体系、支付或 Phase 2 双模式（`reconstruct`）。
