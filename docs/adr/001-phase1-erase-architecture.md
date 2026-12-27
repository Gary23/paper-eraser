# ADR-001: Phase 1 原卷手写擦除系统架构设计

* **状态**：Accepted（Phase 1 架构初始化基线）
* **日期**：2026-12-27
* **关联文档**：
  * [01-erasure-pipeline-principles.md](../kb/01-erasure-pipeline-principles.md)
  * [02-vendor-evaluation-textin.md](../kb/02-vendor-evaluation-textin.md)
  * [03-textin-api-and-security.md](../kb/03-textin-api-and-security.md)
  * [04-roadmap-phase2-dual-mode.md](../kb/04-roadmap-phase2-dual-mode.md)

---

## 1. 背景与决策驱动因素

基于前期 8 张真实小学练习册照片的横向实测（TextIn vs 百度智能云 V2 vs 网易有道智云），项目已选定 **合合信息 TextIn (`handwritten_erase`)** 作为唯一主用擦除引擎（8/8 成功、平均耗时 2598 ms、彩色插图与田字格虚线完整保留、去透印与水印干净）。

同时，实测与安全评审暴露了四项必须由顶层架构直接承接的关键驱动因素：

1. **短板 1（无自动转正与切边）**：TextIn 默认保留手机横拍方向与桌面杂景，必须将图像预处理作为独立前置阶段，且保证预处理结果与擦除结果共享同一坐标系。
2. **短板 2（极端工整小字偶发漏擦 / 框线微痕）**：约 5%~15% 边缘场景需要人工微调兜底，输出契约与前端架构必须原生支持「手动补擦画笔」与「局部原图还原画笔」。
3. **安全与可测性**：`TEXTIN_APP_ID` / `TEXTIN_SECRET_CODE` 严禁下发至前端、写入代码或打印到日志；离线开发与自动化测试必须零付费 API 调用。
4. **Phase 2 演进预留**：当前仅交付 Phase 1 原卷擦除，但需为 Phase 2 双模式（`reconstruct` 题干重构 + 原版配图）预留无侵入式扩展接缝。

---

## 2. 架构决策

### 决策 1：后端采用端口与适配器（Hexagonal / Clean Architecture）分层

后端源码位于 `backend/src/paper_eraser/`，按依赖方向从内向外严格单向依赖：

```text
api (HTTP Gateway 代理边界 & DTO)
  └─> pipeline (处理管线编排 & EraseMode 策略注册表)
        └─> ports (Protocol 接口: ImagePreprocessor / EraserProvider / ArtifactStore)
              └─> domain (纯领域模型、枚举、错误体系，零外部依赖)
adapters (适配器: OpenCVPreprocessor / TextInEraserProvider / Mock / MemoryStore)
  └─> 实现 ports，读取 config (类型安全配置 + 密钥脱敏)
```

* **边界约束**：
  * `domain` 与 `ports` 仅依赖 Python 标准库，确保核心契约不与任何 Web 框架、HTTP 库或 CV 库耦合。
  * 所有外部云接口调用收口于 `adapters/providers/`，由后端 `api` 网关统一对外暴露，**严禁前端直连 TextIn**。

### 决策 2：将 `ImagePreprocessor` 作为独立前置阶段并建立「标准坐标系（CanonicalCoordinateSpace）」

针对实测痛点 1，处理管线强制固定执行顺序：

```text
Raw Upload Image
  ──▶ [Stage 1: ImagePreprocessor]
        1) Orientation Correction（0°/90°/180°/270° 自动转正）
        2) Auto Crop & Perspective Dewarping（纸张边缘检测 + 剔除桌面杂景 + 拉平）
        3) Size & Format Normalization（长边限制、体积压缩与编码归一化）
        输出: preprocessed 图像 + CanonicalCoordinateSpace 元数据
  ──▶ [Stage 2: EraserProvider (TextIn / Mock)]
        输入: 已转正、已切边的 preprocessed 图像字节流
        输出: erased 图像（与 preprocessed 像素级坐标对齐）
  ──▶ [Stage 3: ArtifactStore & ManualFallbackBundle 装配]
        同时保留 preprocessed 与 erased 产物引用，供前端画笔微调与 Phase 2 复用
```

* **默认预处理器**：`OpenCVPreprocessor` 使用 Pillow 与 pillow-heif 解码，限制输入为 4000 万像素。EXIF 转正后，仅当横幅图像中的纵向文字行明显占优时再顺时针旋转 90°。文字行方向无法区分正置与倒置。OpenCV 在缩略图上检测与桌面对比明显的纸张外轮廓，轮廓不确定时保留全幅。领域模型的 `crop_quad` 记录转正后、缩放前的左上、右上、右下、左下四个角，`scale_factor` 表示最终长边相对透视校正后长边的比例。
* **关键设计洞见**：前端「局部还原画笔」必须采样自 **`preprocessed`（已转正切边的原图）**，而不是未裁切的歪斜原始拍摄图。只有这样，擦除层与还原源层才能在 `CanonicalCoordinateSpace` 下实现 1:1 像素对齐，同时也天然满足 Phase 2（`04-roadmap-phase2-dual-mode.md`）对原图、擦除图与版面检测坐标一致的要求。

### 决策 3：TextIn 适配器契约、容错策略与密钥防护

`TextInEraserProvider` 严格遵循 `docs/kb/03-textin-api-and-security.md`：

* **请求规范**：`POST https://api.textin.com/ai/service/v1/handwritten_erase`，优先采用 `Content-Type: application/octet-stream` 发送预处理后的二进制字节，认证头为 `x-ti-app-id` 与 `x-ti-secret-code`。
* **响应与追踪**：解析 `code`、`duration`、`x_request_id` 与 `result.image`，支持 Base64 数据 URI。每次请求记录提供商、清理后的请求 ID、耗时和尝试次数。成功时记录 TextIn 返回的处理耗时，失败时记录本地测量的耗时。错误消息由适配器生成，避免透传上游响应中的敏感信息。
* **错误分层与重试策略**：
  * `code == 40003`（余额不足）→ `InsufficientBalanceError`（`retryable=False`，快速失败）；
  * 其他 `4xx` 鉴权/参数错误 → `ProviderAuthError` / `ProviderClientError`（`retryable=False`，快速失败）；
  * 网络超时或其他 HTTP 传输错误、HTTP `5xx` 与 TextIn `5xxxx` → `ProviderTransientError`（`retryable=True`，允许有限次指数退避重试）。单次请求默认超时 45 秒。
* **密钥防护**：`TextInSettings.__repr__` 强制对 `app_id` 与 `secret_code` 脱敏为 `***`；API DTO 与异常消息禁止携带密钥。
* **HTTP 客户端生命周期**：服务启动时可向适配器注入共享客户端。适配器自建的客户端由适配器的 `close()` 关闭，注入的客户端由调用方关闭。

### 决策 4：输出契约与前端三层 Canvas 模型支持 Manual Brush Fallback

针对实测痛点 2，后端 `EraseTaskResult` / `EraseResponseDTO` 显式携带 `ManualFallbackBundle`（包含 `erased` 产物引用、`restore_source` 即 `preprocessed` 产物引用、以及 `CanonicalCoordinateSpace` 尺寸元数据）。

前端（`frontend/src/`）围绕 **三层 Canvas 合成架构** 设计数据模型与控制器接口：

1. **Layer 0 — `restoreSourceLayer`**：来自后端的 `preprocessed` 图像（含手写原貌、与擦除层像素对齐），仅作为「局部还原画笔」的像素采样源。
2. **Layer 1 — `erasedBaseLayer`**：来自 TextIn 的擦除结果图，作为默认主视图底图。
3. **Layer 2 — `manualPatchLayer`**：用户人工微调笔迹层，支持两种画笔工具（`BrushToolKind`）：
   * `manual_erase`（手动补擦画笔）：用纸张底色/采样背景覆盖漏擦的工整铅笔小字或框线残影；
   * `restore_original`（局部还原画笔）：从 `restoreSourceLayer` 将被误擦的印刷符号/插图局部还原回来。
4. 配套 `BrushStroke` 坐标模型、撤销/重做历史栈（`HistoryStack`）与最终合成导出接口（`LayerComposer.exportComposite`）。

### 决策 5：通过 `EraseMode` 枚举与策略注册表预留 Phase 2 双模式接缝

* 定义 `EraseMode` 枚举：
  * `RAW_ERASE = "raw_erase"`（Phase 1 唯一激活模式）；
  * `RECONSTRUCT = "reconstruct"`（Phase 2 预留枚举值，当前未注册策略）。
* `ErasePipeline` 通过 `ModeStrategyRegistry` 按 `mode` 分发执行；当请求未启用的模式时抛出 `UnsupportedModeError`。
* 未来进入 Phase 2 时，仅需注册 `ReconstructModeStrategy` 并复用现有 `ImagePreprocessor`、`EraserProvider`（模式 A 清洗底图）与 `ArtifactStore`，无需重构主干管线与 API 外壳。

---

## 3. 影响与权衡

### 正面收益
* **可离线验证**：TextIn HTTP 测试使用 `httpx.MockTransport`，通过 `unittest` 与 `tsc --noEmit` 校验错误映射、重试、主链路流转和跨端契约。
* **解耦清晰**：预处理算法（OpenCV / 端侧模型）与擦除供应商（TextIn / Mock）可独立替换与压测。
* **用户体验闭环**：把实测短板转化为一等公民的架构契约，避免后期返工重构坐标与图层结构。

### 已知权衡
* **临时存储开销**：图像产物与任务结果保存在进程内，默认自写入起存活 30 分钟。存储在访问和写入时清理过期项，也提供 `purge_expired()` 供服务主动清理。进程重启后，历史产物与任务结果需要重新生成。

---

## 4. Phase 1 明确非目标（Out of Scope）

* 不实现用户认证、计费支付、持久化数据库及完整业务 CRUD；
* 不实现 Phase 2 双模式（VLM 题干提取、LaTeX 渲染、PDF 排版生成）；
* 不实现完整前端交互页面与样式系统。
