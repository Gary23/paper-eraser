# ADR-005: Phase 1 原生 Android 固定竖屏客户端实施方案（Route B）

* **状态**：Accepted（Phase 1 原生 Android 客户端实施基线，扩展并衔接 ADR-002、ADR-003 与 ADR-004）
* **日期**：2026-12-28
* **关联文档**：
  * [ADR-001: Phase 1 原卷手写擦除系统架构设计](001-phase1-erase-architecture.md)
  * [ADR-002: 安卓固定竖屏原生客户端架构与跨端契约收敛](002-android-portrait-client-architecture.md)
  * [ADR-003: 手动裁剪选框与 90° 旋转确认契约](003-manual-crop-and-rotation-contract.md)
  * [ADR-004: 阿里云单机容器化部署与同机多服务共存架构（Route A）](004-aliyun-container-deployment.md)
  * [01-erasure-pipeline-principles.md](../kb/01-erasure-pipeline-principles.md)
  * [02-vendor-evaluation-textin.md](../kb/02-vendor-evaluation-textin.md)
  * [03-textin-api-and-security.md](../kb/03-textin-api-and-security.md)

---

## 1. 背景与决策驱动因素

在完成 Phase 1 后端 FastAPI 网关（`OpenCVPreprocessor` + `TextInEraserProvider` 代理 + `InMemoryArtifactStore`/`InMemoryTaskResultStore` + 令牌鉴权）以及阿里云单机容器化部署基线（[ADR-004](004-aliyun-container-deployment.md)）后，本批次进入 **Route B：落地 `android/` 下的 Phase 1 固定竖屏原生 Android 客户端**，打通「拍照/选图 → Stage 0 预压缩 → 网关擦除 → 三层画笔微调 → 原生导出」端到端闭环。

本实施决策基于以下已验证的本地工具链与架构约束：

1. **工具链与构建基线**：开发机具备 JDK 17（`17.0.11`）、Android SDK（`platforms/android-35`、`build-tools/34.0.0` & `35.0.0`）以及缓存的 Gradle `8.11.1` / AGP `8.7.3`，具备完整构建 APK 与运行离线 JVM 单元测试的条件。此前 [ADR-002](002-android-portrait-client-architecture.md) / [ADR-003](003-manual-crop-and-rotation-contract.md) / [ADR-004](004-aliyun-container-deployment.md) 中暂缓 Gradle wrapper 与 UI 实现的阶段性边界现正式由本 ADR 放开。
2. **极简默认主流程与按需裁切兼得**：根据 [ADR-003](003-manual-crop-and-rotation-contract.md) 的产品共识，常规正拍试卷不应在每次拍照后强制弹出一层裁剪确认页；同时面对无 EXIF 侧拍图或近拍跨页练习册，又需要随时可触发的 90° 旋转与裁剪选框微调入口。
3. **网关令牌鉴权与备案前明文过渡期的安全平衡**：生产网关（[ADR-004](004-aliyun-container-deployment.md)）要求对 `/api/v1/erase`、`/api/v1/tasks/{task_id}` 与 `/api/v1/artifacts/{artifact_id}` 校验 `GATEWAY_ACCESS_TOKEN`，且 `falimora.cn` ICP 备案完成前需支持向 `47.105.114.38` 或本地调试端口联调。客户端既必须把令牌覆盖到所有受保护接口（含图片产物拉取），又绝不可将任何凭据硬编码进源码、XML 或 `BuildConfig`。
4. **跨端契约与离线护栏刚性约束**：`backend/tests/test_harness_guardrails.py` 对 `android/` 实施持续自动化静态校验，包括零 TextIn 主机/凭据扫描、零硬编码密钥扫描、`AndroidManifest.xml` 固定竖屏检查，以及 `EraseApiModels.kt` / `EditorModels.kt` 与 Python/TypeScript 的 1:1 DTO/枚举解析。

---

## 2. 架构决策

### 决策 1：默认一键直达擦除 + 可选裁剪/旋转微调流（对齐 ADR-003）

在固定竖屏 `PortraitWorkspaceUiState` 与 Jetpack Compose 工作区中实现「默认直达、按需微调」的双路径交互：

```text
Capture (CameraX) / Photo Picker
  │
  ├── [默认主路径：Direct Erase]
  │     直接进入 PRE_COMPRESSING → UPLOADING → ERASING
  │     • Stage 0 PreUploadImagePreparer 执行 EXIF 转正 + HEIC→JPEG 转码 + 长边/体积压缩
  │     • 携带 PreprocessOptionsDto(autoOrient = true, autoCropDewarp = true)
  │     • 由后端 Stage 1 OpenCVPreprocessor 执行版面方向校正与自动切边拉平
  │
  └── [可选微调路径：Adjust Crop / Rotate]
        用户点击「调整裁剪/旋转（Adjust Crop / Rotate）」入口（拍前/选图后按需触发，或从编辑/错误态对当前原图重新编辑）
        进入 CROP_ROTATE_REVIEW：
        • 90° 顺时针旋转（0° → 90° → 180° → 270°）
        • 在旋转后坐标系下拖动调整 NormalizedCropRect（[0f, 1f]）
        • 重置（恢复 rotation=0° 与全幅 0..1 选框）
        确认后由 Stage 0 PreUploadImagePreparer 在端侧本地完成 EXIF + 手动旋转 + 归一化裁剪 + 长边压缩，
        上传时显式携带 PreprocessOptionsDto(autoOrient = false, autoCropDewarp = false)
```

* **`PreUploadImagePreparer` 选项推导规则**：
  * 未应用手动调整（`manualRotationDegrees == 0` 且 `cropRect` 为全幅 `(0f, 0f, 1f, 1f)`）时，`recommendedPreprocessOptions` 输出 `autoOrient = true, autoCropDewarp = true`（仍执行端侧 EXIF 转正、HEIC 转码与按 `ClientUploadConstraintsDto` 的长边预压缩）。
  * 应用了手动旋转或非全幅裁剪时，端侧先按 EXIF 转正，再施加 `manualRotationDegrees` 顺时针旋转，随后在**旋转后坐标系**中按 `NormalizedCropRectDto` 裁剪并压缩输出 `JPEG`，同时输出 `recommendedPreprocessOptions = PreprocessOptionsDto(autoOrient = false, autoCropDewarp = false)`，避免后端重复变换并显著降低弱网上行字节数。
* **捕获来源**：
  * **CameraX 实机取景**：绑定后置摄像头预览（`Preview`）、拍照（`ImageCapture`）、闪光灯切换（`FlashMode`）与固定竖屏静态纸张对齐框；无相机权限或无摄像头设备时可无缝降级至相册选图。
    * 相机照片保存在应用的 `cacheDir/captures/`。替换照片或返回拍照页时清理当前照片，进入拍照页或再次拍摄时清理超过 30 分钟的缓存。
  * **Android Photo Picker**：使用 `ActivityResultContracts.PickVisualMedia` 选取系统相册图片（支持 `JPEG` / `PNG` / `WEBP` / `BMP` / `HEIC`），无需宽泛存储权限。

### 决策 2：网关地址、访问令牌与备案前网络安全策略

1. **运行时网关配置与零硬编码红线**：
   * 在应用内提供 **Gateway Settings 底部弹窗（网关设置 Sheet）**，允许用户在运行时配置 `gatewayBaseUrl`（支持带子路径，如 `http://10.0.2.2:8000`、`http://47.105.114.38/paper-eraser` 或备案后的 `https://falimora.cn/paper-eraser`）与可选的 `GATEWAY_ACCESS_TOKEN`（默认脱敏输入显示，可测试 `GET /api/v1/health` 连通性）。
   * 网关地址与访问令牌**仅保存在设备本地应用私有存储**中（`Context.MODE_PRIVATE` 存储，配合 `AndroidManifest.xml` 中 `android:allowBackup="false"` 防止云备份泄漏）。
   * **严格禁止**将 `GATEWAY_ACCESS_TOKEN`、`TEXTIN_APP_ID`、`TEXTIN_SECRET_CODE` 或任何真实/占位密钥硬编码在 `.kt`、`.kts`、`strings.xml`、`AndroidManifest.xml` 或 `BuildConfig` 中；所有源码与资源必须持续通过 `test_harness_guardrails.py` 中的 `HARDCODED_CREDENTIAL` 与 `TEXTIN_*` 扫描。
2. **`EraseGatewayApi` 唯一网络边界与全链路令牌透传**：
   * 基于 OkHttp 实现 `EraseGatewayApi`，读取 `GatewayEndpointConfig`（保留连接 15s / 读取 60s / 写入 30s 超时策略，以及针对 `api.textin.com` 的构造硬校验）。
   * 当已配置访问令牌时，OkHttp 拦截器在以下受保护端点统一附加 `X-Paper-Eraser-Token: <token>` 请求头（后端网关同时兼容 `Authorization: Bearer <token>`）：
     * `POST /api/v1/erase`（multipart 表单：`file`、`mode`、`task_id`、`auto_orient`、`auto_crop_dewarp`、`normalize_size`、`max_long_edge_px` 等）；
     * `GET /api/v1/tasks/{task_id}`（切后台恢复）；
     * `GET /api/v1/artifacts/{artifact_id}`（拉取 `erasedImageUrl` 与 `restoreSourceImageUrl` 二进制图片）。
   * **关键一致性要求**：无论是 `EraseGatewayApi.downloadArtifact()` 直接拉取 `ByteArray` 解码为编辑器 `Bitmap`，还是后续接入的任何图片加载器（如 Coil `ImageLoader`），均必须复用同一带令牌鉴权的 OkHttpClient（每次请求和重定向均只向同协议、主机和端口及配置子路径下的擦除、任务和产物路由附加令牌），确保受保护产物 URL 不会因缺少认证头而返回 `401`。
   * `GET /api/v1/health` 保持匿名可访问，用于获取后端就绪状态、`artifact_url_prefix` 与 `ClientUploadConstraintsDto`。
3. **最小化明文白名单的 `network_security_config.xml`**：
   * 在 `android/app/src/main/res/xml/network_security_config.xml` 定义网络安全配置，并于 `AndroidManifest.xml` `<application>` 挂载 `android:networkSecurityConfig="@xml/network_security_config"`：
     * 全局基线强制 `<base-config cleartextTrafficPermitted="false" />`，默认禁止一切明文 HTTP。
     * 仅通过 `<domain-config cleartextTrafficPermitted="true">` 为以下明确主机开放临时明文例外：
       * 本地与模拟器调试主机：`127.0.0.1`、`10.0.2.2`、`localhost`；
       * 阿里云备案前临时联调主机：`47.105.114.38`（在 XML 注释中显式标注 **PRE-ICP TEMPORARY — REMOVE ONCE `falimora.cn` HTTPS IS LIVE**）。
     * `falimora.cn` ICP 备案通过并启用 Caddy 自动 HTTPS 后，立即从白名单移除 `47.105.114.38`，保持全生产链路强制 HTTPS。

### 决策 3：三层 Android Canvas/Skia 编辑器、固定竖屏 Chrome 与原生导出

1. **三层像素对齐合成模型（`FallbackLayerComposer`）**：
   * `Layer 0 — RESTORE_SOURCE`：下载自 `fallback.restoreSourceImageUrl` 的 `preprocessed` 标准底图 `Bitmap`，与擦除结果在 `CanonicalCoordinateSpace`（`width × height`）下 1:1 像素对齐。
   * `Layer 1 — ERASED_BASE`：下载自 `fallback.erasedImageUrl` 的 TextIn 擦除结果 `Bitmap`，作为默认主底图。
   * `Layer 2 — MANUAL_PATCH`：按时间顺序维护的 `BrushStroke` 列表与离屏/实时合成路径层，在硬件加速的 Jetpack Compose `Canvas`（底层 Android `Canvas` / Skia）中渲染：
     * **`MANUAL_ERASE`（手动补擦画笔）**：支持 `PAPER_WHITE`（纯白纸底）或 `SAMPLED_PAPER_BG`（在笔迹起点邻域从 `ERASED_BASE` 采样干净纸张底色），以抗锯齿圆头路径（`Paint.Cap.ROUND` / `Paint.Join.ROUND`）覆盖漏擦铅笔小字与淡痕。
     * **`RESTORE_ORIGINAL`（局部还原画笔）**：在 `CanonicalCoordinateSpace` 下为 `RESTORE_SOURCE` `Bitmap` 构造 Skia `BitmapShader`（或离屏遮罩 `PorterDuff.Mode.SRC_IN` 合成），沿画笔路径将 1:1 像素对齐的原始印刷体/插图精确恢复到画布上。
2. **坐标正逆变换与双指/单指手势仲裁（`ManualFallbackCanvasEngine`）**：
   * 维护 `ViewportTransform(scale, offsetX, offsetY, minScale = 1f, maxScale = 6f)`，提供 `screenToCanonical` 与 `canonicalToScreen` 精确正逆映射，并支持一键 `resetViewportToFitPortrait` 适配竖屏视口。
   * **指针计数 + Touch Slop 仲裁（`GestureArbitrationMode`）**：
     * 检测到 `pointerCount >= 2` 时立即切入 `TWO_FINGER_PAN_ZOOM`，按质心更新双指缩放与平移，并自动取消尚未提交的误触起笔（`cancelActiveStroke()`），确保双指放大检查小字时绝不留下多余涂抹噪点。
     * 仅在单指按下且超过极小确认阈值（或单指持续移动未进入多指）时锁定 `SINGLE_FINGER_BRUSH`，将屏幕采样点转为 `CanonicalCoordinateSpace` 坐标记入当前 `BrushStroke`，抬手提交至 `StrokeHistoryState`（支持无限次或有界 `undo()` / `redo()` 与 `resetAllStrokes()`）。
     * **长按对比（`HOLD_TO_COMPARE`）与切换对比（`TOGGLE`）**：在固定竖屏窄屏下不采用左右分屏；按住对比按钮时将 `gestureMode` 置为 `HOLD_COMPARE`、`isComparingOriginal = true`，全幅切换展示 Layer 0（`RESTORE_SOURCE`），松手立即恢复合成结果。
3. **固定竖屏 Chrome 与原生导出（`PaperExportPort`）**：
   * 主 Activity 维持 `android:screenOrientation="portrait"` 与 `android:resizeableActivity="false"`；Compose 根容器读取系统安全区写入 `SafeAreaInsetsDp`，顶部放置精简操作栏（返回、撤销/重做、重置、网关设置），底部拇指区放置单手工具栏（`PortraitBottomBarTab`：补擦、还原、对比、导出）及画笔粗细滑块。
   * 导出时由 `FallbackLayerComposer.exportFlattenedComposite()` 在后台线程以标准坐标系定位笔迹，并按编辑器位图分辨率离屏合成三层结果（输出 `JPEG` 或 `PNG`），再交由原生 `PaperExportPort` 分发至：
     * `MEDIA_STORE_GALLERY`：通过 `MediaStore.Images.Media` 写入系统相册（`Pictures/PaperEraser`）；
     * `SYSTEM_SHARE_SHEET`：写入应用的 `cacheDir/paper_exports/`，清理超过 15 分钟的分享缓存，再经 `FileProvider` 拉起 `Intent.ACTION_SEND` 系统分享面板；
     * `ANDROID_PRINT_MANAGER`：调用 `PrintManager` / `PrintHelper` 执行 A4 试卷打印。

### 决策 4：切后台生命周期恢复、Gradle 工程规范与契约护栏兼容

1. **`ON_RESUME` 切后台任务恢复**：
   * 发起 `POST /api/v1/erase` 前，客户端生成符合后端校验规则（`^[A-Za-z0-9_-]{1,64}$`）的 `clientTaskId` 并写入 `BackgroundRecoveryState(pendingTaskId = ..., submittedAtEpochMs = ...)`。
   * 当应用在 `UPLOADING` / `ERASING` 阶段收到 `ON_PAUSE` / `ON_STOP` 时，标记 `isAppInBackground = true` 与 `needsRecoveryPollOnResume = true`；回到前台触发 `ON_RESUME`（`PortraitWorkspaceIntent.OnAppResumed`）且仍有未完成 `pendingTaskId` 时，转入 `RECOVERING_TASK` 并轮询 `GET /api/v1/tasks/{task_id}`（携带鉴权头）。
   * 恢复查询使用最多 60 秒的退避窗口。明确的 POST HTTP 错误优先于并发 GET 的结果。收到 `COMPLETED` 后先保留响应，再下载产物。下载或绑定失败时只重试打开结果。断连后重试会先查询原任务，确认 `404 TASK_NOT_FOUND` 后才生成新任务 ID 并重新上传。更换网关时取消旧任务并清空对应状态。
2. **Gradle 构建基线与仓库忽略护栏**：
   * 在 `android/` 初始化 Kotlin DSL 构建脚本（`settings.gradle.kts`、`build.gradle.kts`、`app/build.gradle.kts`、`gradle.properties`）及 Gradle `8.11.1` Wrapper（`gradlew`、`gradle/wrapper/gradle-wrapper.properties`、`gradle/wrapper/gradle-wrapper.jar`），使用 AGP `8.7.3`、`compileSdk = 35`、`targetSdk = 35`、`minSdk = 26`、JDK 17 编译目标。
   * 严禁提交 `android/local.properties`、`*.apk`、`*.aab`、`*.keystore`、`*.jks` 或 `build/` 目录（由 `.gitignore` 与 `scripts/verify.sh` 的 Git 追踪检查双重把关）。
3. **严格保持 `backend/tests/test_harness_guardrails.py` 兼容**：
   * `EraseApiModels.kt` 的所有 DTO（`ClientUploadConstraintsDto`、`HealthStatusDto`、`NormalizedCropRectDto`、`PreprocessOptionsDto`、`CoordinateSpaceDto`、`ManualFallbackDto`、`EraseTimingsDto`、`EraseResponseDto`、`ApiErrorDto`）与 API 枚举（`EraseMode`、`TaskStatus`、`ImageFormat`、`BrushToolKind`）必须持续满足 `test_harness_guardrails.py` 的正则与类型解析：
     * 每个 DTO 字段保持单行 `val`（或单行 `@SerialName("wire_name") val`）格式，枚举成员保持 `NAME("wire")` 声明；JSON 编解码优先放在独立的 `core/network/` 序列化适配层（如 `org.json` / 独立 Wire DTO 映射），或在严格验证单行格式通过 `./scripts/verify.sh` 后使用，避免因多行注解破坏跨端 DTO 解析器。
   * `EditorModels.kt` 保持既有枚举集合与 `require(format == ImageFormat.JPEG || format == ImageFormat.PNG)` 校验。
   * `GatewayEndpointConfig.kt` 必须原样保留 `require(!normalized.contains("api.textin.com")) {` 校验行以匹配安全扫描白名单。
   * Android JVM 单元测试（`android/app/src/test/`）全程离线执行，覆盖 `ViewportTransform` 坐标变换、`ManualFallbackCanvasEngine` 手势仲裁与撤销/重做、`PreUploadImagePreparer` 旋转/裁剪选项推导、`EraseGatewayApi` 请求头/错误映射（使用本地 Fake/Mock 传输）及 `PortraitWorkspace` 状态机切后台恢复逻辑，禁止请求真实网络或付费 TextIn 接口。

---

## 3. 影响与权衡

### 正面收益
* **默认一步出图，复杂场景可兜底**：常规试卷无需多余弹窗即可一键擦除，侧拍或跨页图又可通过 `CROP_ROTATE_REVIEW` 精确控制朝向与边界，兼顾效率与准确率。
* **端云安全边界清晰**：令牌运行时配置 + 私有存储 + 同源拦截器透传 + 全局默认禁用明文（仅限显式开发/备案前主机例外），兼顾联调便利性与 APK 反编译防护。
* **与既有契约护栏零冲突**：在既有 `android/` 分层骨架与 `test_harness_guardrails.py` 基础上直接增量实现，无需破坏后端 Python 与 `frontend/` TypeScript 契约的单一事实源。

### 已知权衡与后续清理项
* **备案前明文例外为临时妥协**：`network_security_config.xml` 中针对 `47.105.114.38` 的明文例外仅用于 ICP 备案过渡期测试（且令牌与测试图片在公网 HTTP 下为明文传输）；备案通过后必须尽快删除该域名条目并切换至 `https://falimora.cn/paper-eraser`。
* **大分辨率 Bitmap 内存管理**：同时持有 `RESTORE_SOURCE` 与 `ERASED_BASE` 两张标准坐标系高分辨率 `Bitmap` 会占用可观原生堆内存，JSON 与图像响应体分别限制为 2 MiB 与 24 MiB。编辑器逐张探测尺寸并按需降采样至最多 900 万像素，笔迹仍以标准坐标系定位。更换纸张及关闭页面时释放位图。

---

## 4. Phase 1 明确非目标（Out of Scope）

* 不实现 Phase 2 双模式（`reconstruct` / OCR 题干重构 + VLM 排版重渲染），工作区继续锁定 `EraseMode.RAW_ERASE`；
* 不引入本地 Room/SQLite 业务数据库、用户登录体系、云同步或支付/订单模块；
* 不在任何自动化测试中直连线上网关或真实付费 TextIn API，也不提交签名密钥库（`*.keystore`）、构建产物（`*.apk` / `*.aab`）或 `local.properties`。
