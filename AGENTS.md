# AGENTS.md

本文件规定 AI Coding Agent 在 `paper-eraser` 项目中的工作边界、架构准则与安全红线。

## 1. 当前阶段与范围红线（必读）

* **当前阶段：Phase 1 实施批次（后端 FastAPI 网关、容器部署与原生 Android 固定竖屏客户端闭环）**
* **本批次明确允许**：
  * 实现 `backend/` 下的 FastAPI HTTP 网关、`TextInEraserProvider` 的 `httpx` 传输层、带 TTL 的临时产物/任务存储（Artifact/Task storage）、`OpenCVPreprocessor`（方向校正、纸张轮廓裁剪与透视拉平、格式/尺寸归一化、HEIC 转码）、离线视觉预处理对比测试夹具（offline visual preprocessing comparison harness）、`.venv` 依赖安装（`fastapi`、`uvicorn`、`httpx`、`python-multipart`、`opencv-python-headless`、`Pillow`、`numpy`、`pillow-heif`、`ruff`、`mypy`、`pytest`），以及后端离线集成测试。
  * 实现 Phase 1 容器化与阿里云服务器部署产物及配套配置，包括 `Dockerfile`、`.dockerignore`、`deploy/` 编排与反向代理配置模板、`scripts/deploy_aliyun.sh` 部署脚本、生产反向代理子路径 `API_ROOT_PATH` 配置（及 `PREPROCESS_CONCURRENCY` 等运行时资源限制配置），以及相关架构决策与运维部署文档。
  * 实现 `android/` 下的 Phase 1 固定竖屏原生 Android 客户端与构建工程：包括 Gradle 工程与包装器（`android/gradlew`、`gradle/wrapper/`、Kotlin DSL `build.gradle.kts`、`compileSdk 35`）、固定竖屏 Jetpack Compose UI、CameraX 实机取景与系统 Photo Picker 选图、可选裁剪选框与 90° 旋转调整流（`CROP_ROTATE_REVIEW`）、Stage 0 端侧预处理 `PreUploadImagePreparer`、OkHttp `EraseGatewayApi`（携带 `X-Paper-Eraser-Token` / `Authorization: Bearer` 鉴权头）、`ManualFallbackCanvasEngine` 与三层 Android Canvas/Skia 合成器（双指缩放平移 vs 单指画笔仲裁、撤销/重做、长按对比）、`MediaStore` / `FileProvider` / `PrintManager` 导出，以及离线 Android JVM 单元测试。
  * 实现 Phase 1 轻量级管理员账号 + 内测邀请码认证闭环（详见 `docs/adr/006-invite-admin-auth-architecture.md`）：包括基于 Python 标准库 `sqlite3` 的独立隔离认证存储 `AuthStore`（持久化至 Docker 独立数据卷 `/app/data`，管理管理员账号、内测邀请码与会话吊销，严禁耦合宿主机 `/opt/app` 的 `app-postgres-1`）、Python 标准库 `scrypt` 密码哈希与 HS256 签名 Bearer 会话令牌、`/api/v1/auth/*` 认证端点与登录/邀请码接口限流、服务端管理员 CLI（创建/重置管理员、生成/吊销邀请码、禁用账号），以及 Android 固定竖屏 `LoginScreen`、本地持久化会话免重复登录和默认 `https://falimora.cn/paper-eraser` 网关地址（保留低调的开发者/服务器切换次级入口）。
  * 实现账号隔离的错题本及 A4 PDF 导出（详见 `docs/adr/007-mistake-book-and-a4-pdf-architecture.md`），含独立 SQLite 元数据、`/app/data` 下的媒体存储、回收站与彻底删除，以及固定竖屏 Android 裁剪直存、擦除后入库、一栏/两栏 PDF 下载与分享。
* **严格禁止越界**：
  * **不要**在本批次实现“双模式”（Phase 2：`reconstruct` / OCR 题干重构 + VLM 排版重渲染）；双模式属于下一批次需求，仅保留清晰的接口扩展位即可。
  * **不要**在本批次实现开放自助注册（Open Public Self-Registration）或任何支付、订单、订阅等商业化数据库 CRUD；持久化存储仅限于独立的轻量 SQLite 管理员/邀请码认证库、错题库与其媒体目录，严禁扩展为完整用户中心或连接 `/opt/app` 的 `app-postgres-1`。
  * **严禁**向 Git 仓库提交 `local.properties`、`*.apk`、`*.aab`、`*.keystore`、`*.jks`，或将任何硬编码密码、`AUTH_JWT_SECRET`、`GATEWAY_ACCESS_TOKEN` 及 `TEXTIN_*` 密钥写入源码、资源文件（如 `strings.xml`）、`BuildConfig`、容器镜像或 Git 仓库。
* **动手前先读知识库**：修改或新增任何模块前，必须先阅读 `README.md`、`docs/adr/` 与 `docs/kb/` 下的 4 份文档，确保设计与实测结论对齐。

## 2. 已确认的技术选型与痛点对策

* **客户端形态**：正式客户端为 **原生 Android（Kotlin + Jetpack Compose + CameraX + Android Canvas/Skia + MVVM/UDF，固定竖屏 Fixed Portrait）**；`frontend/` 保留为平台无关的 TypeScript 协议与编辑器核心契约参考层（禁止耦合浏览器 DOM）。
* **擦除服务商**：唯一主用 **合合信息 TextIn (`handwritten_erase`)**。
* **必须面向实测短板与移动场景做架构预留**：
  1. TextIn 默认不做纸张切边和自动旋转，且**固定竖屏 App 拍照仍会因横版试卷拍摄或相机传感器产生方向偏差**，因此必须保留 **端侧 EXIF 转正/预压缩（Stage 0）+ 后端独立 Preprocessing（方向校正 / 切边拉平 / 体积归一化，Stage 1）**；
  2. 极端工整铅笔小字偶有漏擦、框线偶有淡痕，因此输出契约和 Android Canvas/Skia 编辑器架构必须预留 **Manual Brush Fallback（手动擦除 / 原图恢复画笔、双指缩放与单指涂抹仲裁、长按对比）** 能力；
  3. 外部服务调用必须通过后端服务层封装，严禁任何客户端（Android App 或其他端）直连 TextIn。

## 3. 安全与密钥规范

* 严禁把 `TEXTIN_APP_ID`、`TEXTIN_SECRET_CODE` 或任何真实密钥写入代码、日志、测试夹具、`.env.example`，以及 **Android APK 源码、`AndroidManifest.xml`、资源文件或 `BuildConfig`**。
* Android 客户端仅允许访问 Paper Eraser 后端代理网关（`/api/v1/*`），严禁在客户端出现直连 `api.textin.com` 的请求或凭据。
* 本地开发通过 `.env` 注入环境变量，`.gitignore` 必须忽略 `.env`、临时图片产物、运行日志及 Android 构建/签名产物（`*.apk`、`*.aab`、`*.keystore`、`local.properties`）。
* 禁止在自动化测试中直接请求真实付费云接口；单元测试和集成测试必须使用 Mock/Fake 适配器。

## 4. 代码与文档质量要求

* 保持模块小而聚焦，接口边界使用清晰的类型定义（Python Type Hints / Kotlin 不可变数据类与接口 / 纯 ES2022 TypeScript Interfaces）。
* 所有架构级决策必须沉淀到 `docs/adr/` 下的架构决策记录（ADR）。
* 完成后务必运行本地静态检查或骨架测试，确保目录、导入与基础契约可正常通过验证。

## 5. T3 Code 可用模型清单与调度原则

在 T3 Code 环境下执行任务或通过 `delegate_task` 派发子任务前，**必须先从下表登记的可用模型白名单中按任务特性择优选择合适模型**；未列出的其他 Provider/模型不得擅自调用。若目标模型不可用，需如实告知用户。

| Provider (`providerInstanceId`) | 用户指定名称 | 实际调用 `model` ID | 适用场景与定位 |
| :--- | :--- | :--- | :--- |
| `antigravity` | `neon` | `gemini-4-neon` | 复杂架构决策、多模块统筹规划、疑难根因定位 |
| `antigravity` | `hydrogen` | `gemini-4-hydrogen` | 主力任务编排、跨端契约收敛、中大型实现与协调 |
| `antigravity` | `helium` | `gemini-helium` | 轻量信息检索、文档整理、快速问答与简单修改 |
| `codex` | `6.3-astra` | `gpt-6.3-astra` | 复杂核心编码（预处理/引擎/手势合成）、深度安全与代码审查 |
| `codex` | `6.2-sol` | `gpt-6.2-sol` | 常规前后端/Android 功能实现、测试与脚本开发 |
| `codex` | `6.1-terra` | `gpt-6.1-terra` | 标准模块迭代、常规 Bug 修复与中等重构 |
| `codex` | `6-luna` | `gpt-6-luna` | 轻量代码补丁、样板代码与简单修复 |
| `deepseek` | `deepseek-flash` | `["deepseek-official","deepseek-flash"]` | 快速文本/契约核查、轻量脚本与高性价比辅助检查 |

* **执行前选型流程**：每次开始新任务或委派子任务前，严格按 `docs/HARNESS.md` 第四节的「Harness 阶段与固定模型映射表」固定派发对应模型与思考等级（`antigravity` 用 `thought_level`，`codex` 用 `reasoningEffort` 且核心任务勿用默认 `low`，`deepseek` 用 `reasoning_effort`），不在运行时临时切换模型。其中 Stage 1 由 `gemini-4-hydrogen`、Stage 2 由 `gemini-4-neon` 负责；Stage 3 按职责固定分工（核心算法/引擎/并发存储由 `gpt-6.3-astra`，后端常规 API 与单测由 `gpt-6.2-sol`，三端契约/文档/Android UI 由 `gemini-4-hydrogen`，轻量补丁由 `gpt-6-luna`）；Stage 4 由主 Agent 或 `deepseek-flash` 执行；Stage 5 独立审查固定由 `gpt-6.3-astra` 负责；Stage 6 由主 Agent 或 `gemini-helium` 负责。
* **正式开发 Harness 流程**：所有新功能或非琐碎修复必须遵循 `docs/HARNESS.md`——在 `docs/features/<NNN-slug>/` 下维护 `requirement.md`、`design.md`（含实施步骤）与 `harness-state.md`（记录每个阶段的步骤、状态、子 Agent 模型、思考等级与输出），严格按实施步骤编码并更新状态，交付前通过 `./scripts/verify.sh`（涉及 Android 时附加 `--android`）。
