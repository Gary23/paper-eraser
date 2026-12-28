# Paper Eraser（试卷手写擦除系统）

面向拍照试卷/练习册场景的**手写笔迹擦除应用**，旨在自动去除铅笔、中性笔、红笔批改及背页透印，完整保留印刷体题目、公式与彩色插图，还原可二次练习或打印的洁净空白试卷。

## 当前批次范围（Phase 1）

* **核心引擎**：基于前期 8 张真实小学练习册照片的横向对比实测（TextIn vs 百度智能云 V2 vs 有道智云），选定 **合合信息 TextIn (`handwritten_erase`)** 作为核心擦除引擎。
* **Android 客户端**：Gradle 构建的 Jetpack Compose 固定竖屏应用，支持内测邀请码、管理员登录及本地会话恢复，提供 CameraX 拍照、静态取景对齐框、系统相册选图、按需裁剪旋转、Canvas/Skia 画笔微调与原生导出。
* **后端能力**：FastAPI 网关、TextIn 与 Mock 擦除适配器、带 TTL 的进程内图像产物和任务结果存储、独立 SQLite 轻量管理员/邀请码认证与会话吊销，以及本地 `.env` 加载。
* **暂缓范围（已确认搁置）**：用户实测 Phase 1 单模式原卷擦除效果已满足当前个人使用需求，双模式（Phase 2 `reconstruct`：“题干重构 + 原版配图”）明确暂不启动，仅在架构接口层保留扩展位。

## 知识库导航

项目内的技术调研、实测数据与接口规范统一沉淀在 `docs/kb/`：
* [01-erasure-pipeline-principles.md](docs/kb/01-erasure-pipeline-principles.md) — 去手写技术原理与 Phase 1 处理管线
* [02-vendor-evaluation-textin.md](docs/kb/02-vendor-evaluation-textin.md) — 三家 API 实测对比数据与 TextIn 选型结论
* [03-textin-api-and-security.md](docs/kb/03-textin-api-and-security.md) — TextIn 接口契约与密钥安全规范
* [04-roadmap-phase2-dual-mode.md](docs/kb/04-roadmap-phase2-dual-mode.md) — Phase 2 双模式远期扩展预留（本批次不实现）

## 项目架构与目录说明

本阶段采用 **原生 Android 固定竖屏客户端（Kotlin + Jetpack Compose + CameraX + Android Canvas/Skia + MVVM/UDF） + 后端端口/适配器（Hexagonal）代理网关 + 平台无关 TypeScript 协议/编辑器参考层** 的整体架构，围绕合合信息 TextIn 实测痛点建立独立前置预处理与手动微调兜底契约，并通过 `EraseMode` 策略注册表为 Phase 2 双模式保留扩展接缝。详细决策见 [ADR-001](docs/adr/001-phase1-erase-architecture.md)、[ADR-002](docs/adr/002-android-portrait-client-architecture.md)、[ADR-003](docs/adr/003-manual-crop-and-rotation-contract.md)、[ADR-004](docs/adr/004-aliyun-container-deployment.md)、[ADR-005](docs/adr/005-android-portrait-implementation.md) 与 [ADR-006](docs/adr/006-invite-admin-auth-architecture.md)。

### 客户端形态定位

* **`android/`（正式客户端形态 — Phase 1）**：面向 Android 手机固定竖屏（`android:screenOrientation="portrait"`），负责 CameraX 实机取景和静态纸张对齐框、端侧 EXIF 转正与长边预压缩、Android Canvas/Skia 三层画笔微调（单指涂抹 vs 双指缩放手势仲裁、长按对比）、切后台任务恢复，以及 `MediaStore` / 系统分享 / `PrintManager` 导出。
* **`frontend/`（平台无关 TypeScript 协议与编辑器核心契约参考层）**：已彻底剥离浏览器 DOM（`HTMLCanvasElement` / `Blob` / `AbortSignal`）强耦合，作为跨端 HTTP DTO、坐标系变换与工作区状态机类型校验参考层。
* **`backend/`（唯一 TextIn 安全代理网关与处理编排层）**：封装 TextIn 鉴权与调用、前置方向/切边拉平、临时产物存储与按 `task_id` 的断连恢复契约，**严禁任何客户端直连 TextIn**。

### 核心处理链路（Phase 1：`raw_erase`）

```text
Android 固定竖屏拍照 / 相册选图
  ──▶ [Stage 0: Android PreUploadImagePreparer] 依据 /api/v1/health 下发约束
        EXIF 转正 + HEIC→JPEG 转码 + 长边预压缩（降低移动弱网上行耗时）
  ──▶ [Stage 1: Backend ImagePreprocessor] 方向校正 + 自动切边拉平 + 体积归一化
        输出: preprocessed 标准底图 + CanonicalCoordinateSpace（标准坐标系）
  ──▶ [Stage 2: Backend EraserProvider (TextIn / Mock)] 仅由后端网关代理调用
        输出: erased 擦除图（与 preprocessed 1:1 像素对齐），并记录 ephemeral task_id 供切后台恢复
  ──▶ [Stage 3: ManualFallbackBundle] 输出给 Android Canvas/Skia 三层编辑器
        支持「手动补擦画笔 (manual_erase)」「局部还原画笔 (restore_original)」
        双指缩放/单指涂抹仲裁、长按原图对比，并导出至相册/分享/打印
```

### 仓库目录结构

```text
paper-eraser/
├── AGENTS.md                         # AI Agent 工作边界与安全红线（含 Android 端规范）
├── README.md                         # 项目总览、架构与知识库导航
├── .env.example                      # 环境变量模板（含 PUBLIC_BASE_URL，密钥项仅留空占位）
├── .gitignore                        # 忽略 .env、临时产物、运行日志、Android 构建产物与缓存
├── pyproject.toml                    # 后端工程配置与依赖
├── docs/
│   ├── adr/
│   │   ├── 001-phase1-erase-architecture.md          # Phase 1 核心管线与六边形架构决策
│   │   ├── 002-android-portrait-client-architecture.md # 安卓固定竖屏原生客户端演进决策
│   │   ├── 003-manual-crop-and-rotation-contract.md  # 手动裁剪选框与 90° 旋转确认契约
│   │   ├── 004-aliyun-container-deployment.md        # 阿里云单机容器化部署与同机多服务共存决策
│   │   ├── 005-android-portrait-implementation.md    # Phase 1 原生 Android 固定竖屏客户端实施方案
│   │   └── 006-invite-admin-auth-architecture.md     # 轻量级管理员与内测邀请码认证及无缝登录架构决策
│   └── kb/                           # 技术调研、实测报告与接口规范知识库
├── android/                          # Phase 1 原生固定竖屏客户端（Gradle/Kotlin/Compose）
│   ├── README.md                     # Android 架构分层与红线说明
│   └── app/src/main/
│       ├── AndroidManifest.xml       # 固定竖屏声明（android:screenOrientation="portrait"）
│       └── kotlin/com/papereraser/android/
│           ├── core/config/          # 固定竖屏策略与后端网关地址配置（禁止直连 TextIn）
│           ├── core/model/           # 与后端 1:1 对齐的 DTO 及 ViewportTransform / BrushStroke
│           ├── core/network/         # EraseGatewayApi（唯一网络边界，含 task_id 恢复）
│           ├── core/imaging/         # PreUploadImagePreparer / PaperCapturePort / PaperExportPort
│           ├── feature/editor/       # Android Canvas/Skia 三层合成与手势仲裁契约
│           └── feature/workspace/    # 固定竖屏 UDF 状态机（拍前引导/恢复/底部拇指区）
├── backend/
│   ├── src/paper_eraser/
│   │   ├── domain/                   # 纯领域模型（含 HEIC 与 ClientUploadConstraints）、枚举、错误体系
│   │   ├── config/                   # 类型安全配置加载（含 PUBLIC_BASE_URL）与密钥脱敏
│   │   ├── ports/                    # 核心端口 Protocol（Preprocessor / EraserProvider / ArtifactStore / TaskResultStore）
│   │   ├── pipeline/                 # 管线编排（RawEraseStrategy）、模式策略注册表与任务结果查询
│   │   ├── adapters/                 # 预处理、擦除和临时存储适配器
│   │   └── api/                      # FastAPI 网关、路由控制器和响应 DTO
│   └── tests/                        # 离线网关集成、架构契约与管线冒烟测试
└── frontend/                         # 平台无关 TypeScript 协议与固定竖屏编辑器契约参考层（零 DOM 依赖）
    ├── package.json                  # 工程配置与 typecheck 脚本
    ├── tsconfig.json                 # 纯 ES2022 严格 TypeScript 编译检查配置（无 DOM lib）
    └── src/
        ├── contracts/                # 与后端对齐的 API DTO、ViewportTransform 与移动端交互模型
        ├── services/                 # 平台无关后端网关客户端接口与骨架（BinaryPayload）
        ├── editor/                   # 平台无关画笔引擎（坐标正逆变换）与图层合成器契约
        └── state/                    # 固定竖屏工作区状态机契约（含切后台恢复与安全区状态）
```

### 本地构建 Android 客户端

使用 JDK 17 和 Android SDK 35，将 `ANDROID_HOME` 指向本机 SDK，运行以下命令构建调试 APK 并执行离线 JVM 测试。

```bash
cd android
./gradlew testDebugUnitTest assembleDebug
```

应用默认连接 `http://47.105.114.38/paper-eraser`。本地开发时可在登录页的「服务器设置」切换到设备可访问的网关，并按需在高级设置中填写运维令牌。调试 APK 输出到 `android/app/build/outputs/apk/debug/`。

### 本地运行网关

在仓库根目录使用 Python 3.11+ 安装依赖并启动网关。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[api,cv,dev]'
.venv/bin/uvicorn paper_eraser.api.app:create_app --factory
```

接口文档位于 `http://127.0.0.1:8000/docs`。`GET /api/v1/health` 返回上传限制和产物 URL 前缀。`POST /api/v1/erase` 使用 multipart `file` 字段上传图片，返回任务和产物 ID。可用 `GET /api/v1/tasks/{task_id}` 恢复已完成任务，并通过 `GET /api/v1/artifacts/{artifact_id}` 下载图片。

网关默认用 OpenCV 和 Pillow 处理 JPEG、PNG、WEBP、BMP、HEIC 图片，输入上限为 4000 万像素。默认按 EXIF 和文字行方向转正，检测到清晰纸张轮廓时切边并校正透视，再按长边和体积限制输出 JPEG。可通过表单字段 `auto_orient`、`auto_crop_dewarp`、`normalize_size` 和 `max_long_edge_px` 调整处理方式。关闭尺寸归一化后仍会转码并检查体积上限。

本地默认使用 Mock。使用 TextIn 时，在本地 `.env` 选择 `ERASER_PROVIDER=textin` 并配置 TextIn 凭据，同时设置运维访问令牌或会话签名密钥以访问业务接口。`PUBLIC_BASE_URL` 可配置为客户端可访问的网关地址。

配置 `AUTH_JWT_SECRET` 后，可通过 `POST /api/v1/auth/login` 或 `POST /api/v1/auth/invite` 获取会话令牌。使用 `Authorization: Bearer` 调用网关及 `GET /api/v1/auth/me`，通过 `POST /api/v1/auth/logout` 吊销当前会话。本地 SQLite 默认位于 `tmp/paper_eraser_auth.db`，可用 `AUTH_DB_PATH` 指定路径。

### 容器部署

阿里云单机部署使用 Docker Compose 和同机 Caddy，对外提供 `/paper-eraser/` 子路径。配置、健康检查、回滚和 HTTPS 切换步骤见 [部署手册](deploy/DEPLOY.md)。

### 离线预处理对比报告

运行以下命令生成 HTML，用浏览器打开即可对比原图、检测到的纸张四角和预处理输出。

```bash
.venv/bin/python scripts/preview_preprocess.py --synthetic
.venv/bin/python scripts/preview_preprocess.py --input-dir /path/to/photos --output tmp/photos-report.html
```

### 本地架构校验命令

安装上述依赖后运行统一校验。需要 PATH 中的 `tsc`，校验全程离线。

```bash
./scripts/verify.sh
```

也可单独运行以下校验。

```bash
# 1. 后端离线集成、架构契约与管线冒烟测试
.venv/bin/python -m unittest discover -s backend/tests -v

# 2. 后端 Python 语法编译检查
python3 -m compileall -q backend/src backend/tests

# 3. 平台无关 TypeScript 契约严格类型检查（纯 ES2022，无 DOM 依赖）
tsc --noEmit -p frontend/tsconfig.json
```

## 仓库规范与 Agent 指引

所有 AI Agent 及开发人员在本仓库工作前，请先阅读 [AGENTS.md](AGENTS.md)。
