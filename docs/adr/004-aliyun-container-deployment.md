# ADR-004: 阿里云单机容器化部署与同机多服务共存架构（Route A）

* **状态**：Accepted（Phase 1 容器化与阿里云部署基线，扩展 ADR-001 与 ADR-002）
* **日期**：2026-12-28
* **关联文档**：
  * [ADR-001: Phase 1 原卷手写擦除系统架构设计](001-phase1-erase-architecture.md)
  * [ADR-002: 安卓固定竖屏原生客户端架构与跨端契约收敛](002-android-portrait-client-architecture.md)
  * [ADR-003: 手动裁剪选框与 90° 旋转确认契约](003-manual-crop-and-rotation-contract.md)
  * [03-textin-api-and-security.md](../kb/03-textin-api-and-security.md)
  * [04-roadmap-phase2-dual-mode.md](../kb/04-roadmap-phase2-dual-mode.md)

---

## 1. 背景与决策驱动因素

为尽快在真实移动网络环境下验证 Paper Eraser Phase 1 FastAPI 网关（`OpenCVPreprocessor` + `TextInEraserProvider` 代理 + `InMemoryArtifactStore` / `InMemoryTaskResultStore`），需要将其部署至现有阿里云主机 `47.105.114.38`（Route A）。

基于目标服务器的实测运行基线，架构设计必须严格受以下环境与业务约束驱动：

1. **同机已有业务且资源紧张**：
   * 主机规格为 **Ubuntu 24.04.5 LTS，2C2G 内存 + 2G Swap（`/swapfile`）**，当前可用内存约 **963 MiB**，剩余磁盘约 **28 GiB**。
   * `/opt/app` 已运行独立项目栈并共享 Docker 网络 `app_default`：`app-postgres-1`（PostgreSQL 16，内网 `5432`）、`app-api-1`（Node/Fastify，内网 `3000`）、`app-poetry-api-1`（内网 `3001`，通过 `handle_path /poetry/*` 暴露）以及 `app-caddy-1`（占用宿主机 `80:80`、`443:443`、`443:443/udp`）。
   * 部署 `paper-eraser` 绝不能破坏既有 Node / Postgres / Poetry 服务或引入数据库耦合。
2. **域名备案过渡期要求**：
   * `falimora.cn` 的 ICP 备案尚未完成，因此 `/opt/app/Caddyfile` 当前仅启用 `:80`（用于 IP 访问或 SSH 隧道联调），并将 `# falimora.cn, www.falimora.cn { ... }` 保持注释状态以待备案通过后切换自动 HTTPS。
   * 路由与 URL 生成方案必须在「备案前 IP 子路径」与「备案后 HTTPS 域名子路径（或独立域名）」之间做到纯配置切换、零代码改造。
3. **进程内临时存储与图像解码内存特性**：
   * Phase 1 明确不引入持久化数据库或外部 Redis，图像产物与任务结果保存在进程内 TTL 存储中；同时 OpenCV / Pillow / `pillow-heif` 解码高分辨率试卷图片会带来瞬时内存峰值。
4. **严格密钥边界**：
   * `TEXTIN_APP_ID` 与 `TEXTIN_SECRET_CODE` 属于付费云凭据，严禁进入镜像层、Git 仓库、日志或反向代理响应，且严禁客户端直连 TextIn。

---

## 2. 架构决策

### 决策 1：独立目录部署、复用 `app_default` 网络与最小化 Caddy 接入（Coexistence & Isolation）

* **独立部署目录与独立 Compose 栈**：
  * 将 Paper Eraser 部署至服务器独立目录 `/opt/paper-eraser`（与 `/opt/app` 物理隔离），由独立 `deploy/docker-compose.yml` 管理单服务容器 `paper-eraser-api`。
  * `paper-eraser-api` 容器内部监听 `0.0.0.0:8000`，接入既有外部 Docker 网络 `app_default`（`networks.app_default.external: true`），以便 `app-caddy-1` 通过容器 DNS 名称 `paper-eraser-api:8000` 转发请求。
  * 宿主机端口仅可选绑定环回地址 `127.0.0.1:8000:8000` 用于 SSH 隧道直连调试（如 `ssh -N -L 8000:127.0.0.1:8000 root@47.105.114.38`），**禁止**向公网直接暴露 `0.0.0.0:8000`。
* **零侵入既有业务，仅在 `/opt/app/Caddyfile` 增量添加子路径路由**：
  * 不修改 `/opt/app/docker-compose.yml`，不触碰 `app-postgres-1`、`app-api-1`、`app-poetry-api-1` 的配置、镜像与数据卷，也不连接 `app-postgres-1`。
  * 参照既有 `/poetry/*` 路由约定，仅在 `/opt/app/Caddyfile` 中增量添加：
    ```caddyfile
    handle_path /paper-eraser/* {
        reverse_proxy paper-eraser-api:8000
    }
    ```
  * 备案前写入 `:80` 站点块，同时在注释中的 `falimora.cn, www.falimora.cn` 块内保持同等配置，待 ICP 备案通过后平滑切换 HTTPS。
  * **强制变更安全流程**：修改 `/opt/app/Caddyfile` 前必须先创建带时间戳的本地备份；变更后在 `app-caddy-1` 容器内执行 `caddy validate --config /etc/caddy/Caddyfile` 校验通过后，再执行无中断 `caddy reload`；任一步骤失败必须立即恢复备份。

```text
Internet / Mobile Client
  │  SSH tunnel to HTTP :80 (pre-ICP, /paper-eraser/*)
  │  HTTPS :443 (post-ICP: https://falimora.cn/paper-eraser/*)
  ▼
app-caddy-1 (/opt/app/Caddyfile, network: app_default)
  ├── /poetry/*        ──▶ app-poetry-api-1:3001 (/opt/app)
  ├── /paper-eraser/*  ──(handle_path strip prefix)──▶ paper-eraser-api:8000 (/opt/paper-eraser)
  └── /*               ──▶ app-api-1:3000 (/opt/app, + app-postgres-1:5432)

SSH Debug Tunnel (optional):
  127.0.0.1:8000 (host loopback) ──▶ paper-eraser-api:8000
```

### 决策 2：Phase 1 强制单 Worker 进程模型（Single-Worker Mandate）

容器内 Uvicorn **必须且只能**以单 Worker 模式启动：

```bash
UVICORN_FORWARDED_ALLOW_IPS=127.0.0.1,172.16.0.0/12 \
  uvicorn paper_eraser.api.app:create_app --factory \
  --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers
```

强制 `--workers 1` 由两项硬约束共同决定：

1. **进程内 TTL 存储状态一致性**：
   * `InMemoryArtifactStore` 与 `InMemoryTaskResultStore`（`backend/src/paper_eraser/adapters/storage/memory_store.py`）均为进程内内存字典存储。
   * 若启用多 Worker（`--workers > 1`），操作系统会派生互不共享内存的多个 Python 进程；移动端先 `POST /api/v1/erase` 落在 Worker A，随后 `GET /api/v1/artifacts/{artifact_id}` 或切后台恢复 `GET /api/v1/tasks/{task_id}` 被路由至 Worker B，将直接触发伪 `404`（`ARTIFACT_NOT_FOUND` / `TASK_NOT_FOUND`）。
2. **2C2G 宿主机内存红线**：
   * 宿主机当前可用内存约 963 MiB，且需与 Postgres / Node / Poetry / Caddy 共存。单个 Python + OpenCV + NumPy + Pillow/HEIF 进程在并发解码大图时已具备可观常驻与峰值 RSS；多 Worker 会成倍复制常驻内存并显著增加 OOM Killer 或 Swap 抖动风险。
3. **代理头透传**：
   * 启用 `--proxy-headers`（信任共享 Docker 网络内的转发服务和宿主机环回端口）确保来自 `app-caddy-1` 的客户端转发头（`X-Forwarded-For`、`X-Forwarded-Proto`）正确传递。

### 决策 3：子路径代理、`API_ROOT_PATH` 与 `PUBLIC_BASE_URL` 协同解析及资源限额

* **Caddy 剥离前缀 + FastAPI `API_ROOT_PATH`**：
  * Caddy 使用 `handle_path /paper-eraser/*` 在转发前剥离 `/paper-eraser` 前缀，容器内路由保持规范路径（`/api/v1/health`、`/api/v1/erase`、`/api/v1/tasks/{task_id}`、`/api/v1/artifacts/{artifact_id}`、`/docs`、`/openapi.json`），`_GatewayGuardMiddleware` 的请求体大小保护路径（`POST /api/v1/erase`）也与剥离后的路径精确一致。
  * 在 `AppSettings` 中新增可选配置项 `API_ROOT_PATH`（默认空字符串 `""`，本地直连根路径不受影响；Route A 生产环境配置为 `/paper-eraser`），网关在 ASGI 请求中以该配置补全 `root_path`。路由关闭尾斜杠自动重定向，客户端使用规范路径。
  * 配置 `API_ROOT_PATH=/paper-eraser` 后，访问 `/paper-eraser/docs` 时 Swagger UI 会正确请求 `/paper-eraser/openapi.json` 并生成带前缀的试调路径，避免错误请求站点根路径 `/openapi.json`（该路径归属 `/opt/app` 的 `app-api-1`）。
* **`PUBLIC_BASE_URL` 决定客户端产物绝对 URL**：
  * 备案前默认经 SSH 隧道访问 Caddy，配置 `PUBLIC_BASE_URL=http://127.0.0.1:8080/paper-eraser`；备案完成后仅需修改 `.env` 为 `PUBLIC_BASE_URL=https://falimora.cn/paper-eraser`（或未来独立域名）并通过 Compose 更新容器。
  * `AppSettings.build_artifact_url_prefix()` 与 `resolve_artifact_url_prefix()` 据此输出对应入口下的 `/api/v1/artifacts` 绝对 URL，使 `GET /api/v1/health` 的 `artifact_url_prefix` 与 `POST /api/v1/erase` 返回的 `preprocessed`/`erased` 产物 URL 可直接被移动客户端访问下载。
* **2C2G 运行时内存与并发护栏**：
  * 容器 cgroup 内存上限 768 MiB，`/tmp` 上限 64 MiB，包含 multipart 文件落入 tmpfs 的占用。默认上传文件上限 8 MiB，HTTP 请求预算另含 256 KiB 的 multipart 开销。应用读取上传文件时也可能短暂保留多份压缩字节。
  * `MAX_IN_FLIGHT_ERASES` 在鉴权和 Content-Length 校验后、读取请求体前非阻塞获取名额。名额覆盖传输、预处理、TextIn 请求和响应，默认继承预处理并发数。生产将该值和 `PREPROCESS_CONCURRENCY` 均设为 1。已满时立即返回 `503` 和 `Retry-After: 3`。
  * `ARTIFACT_MAX_TOTAL_MB=96` 限制生产进程的缓存图片内容，`ARTIFACT_TTL_SECONDS=600` 控制产物和任务的可用期。容量不足时逐出旧产物，过期记录在读写时清理。96 MiB 缓存与 64 MiB tmpfs 的额度合计 160 MiB，余下 608 MiB 供运行时、图像解码、中间缓冲区、下载中的图片引用和上游响应使用。
  * 单张 4000 万像素的 3 或 4 通道缓冲占约 114 或 153 MiB，解码、旋转和色彩转换可能同时持有多个缓冲。并发护栏限制重叠任务数，单张极端输入仍可能触及 cgroup 上限。实际峰值需在目标机验证。

### 决策 4：网关鉴权、密钥隔离与容器发布

* 生产 TextIn 启动时要求至少 16 字符的 `GATEWAY_ACCESS_TOKEN`。擦除、任务查询、产物下载在读取请求体前校验令牌，接受 `X-Paper-Eraser-Token` 或 `Authorization: Bearer`。健康检查、Swagger UI 与 OpenAPI 可公开访问。首次初始化生成 32 字节随机十六进制令牌，通过 SSH 标准输入交付。
* 备案前优先使用 SSH 隧道。临时公开 HTTP 时限制测试来源并使用测试图片，令牌和图片会以明文传输。备案后启用 HTTPS 并更新 `PUBLIC_BASE_URL`。
* 部署锁覆盖 rsync、镜像构建、Caddy 配置和回滚。发布前保留原容器镜像，检测失败时恢复镜像和本次写入的 Caddyfile。修改及重载前核对容器与宿主机的 Caddyfile 内容及 inode，并原地写入以保留绑定挂载。

* **运行时密钥仅存于服务器 `.env`**：
  * 真实 `TEXTIN_APP_ID`、`TEXTIN_SECRET_CODE` 仅保存在服务器 `/opt/paper-eraser/deploy/.env` 中，文件权限强制为 `chmod 600`，由 Docker Compose `env_file` 在容器运行时注入。
  * 自动化部署脚本（`scripts/deploy_aliyun.sh`）通过 `rsync` 同步代码时必须排除 `.env`，严禁覆盖或回传服务器密钥文件。
* **构建上下文与镜像层零密钥残留**：
  * 仓库根目录提供 `.dockerignore`，强制屏蔽 `.env`、`.env.*`、`.venv/`、`.git/`、`tmp/`、`android/`、`frontend/`、`__pycache__/` 等路径，确保任何本地密钥、虚拟环境或客户端目录都不会进入 Docker 构建上下文与镜像层。
* **最小权限非 Root 容器**：
  * `Dockerfile` 基于精简 Python 3.12 镜像，使用 `opencv-python-headless` 的预编译轮包，并创建专用非 root 运行用户（如 `appuser`）以 `USER appuser` 启动 Uvicorn 进程。
* **全链路零泄密**：
  * `TextInSettings.__repr__` 保持对凭据的 `***` 脱敏；FastAPI 异常处理器与日志不输出任何 `TEXTIN_*` 凭据；Caddy 与 `/api/v1/*` 网关响应不透传上游密钥；客户端仅访问 Paper Eraser 网关路径，禁止直连 `api.textin.com`。

---

## 3. 影响与权衡

### 正面收益
* **低成本快速上线与强隔离**：复用已有阿里云主机和 Caddy 入口，零新增主机费用，且部署目录、容器配置与环境变量与 `/opt/app` 清晰解耦。
* **状态正确性与内存可控**：`--workers 1` + `PREPROCESS_CONCURRENCY=1` + `mem_limit: 768m` + 可调 `ARTIFACT_TTL_SECONDS` 消除了进程内存储跨进程 404 隐患，并通过请求准入、产物容量及容器上限控制资源消耗。
* **备案平滑演进**：通过 `API_ROOT_PATH` 与 `PUBLIC_BASE_URL` 解耦反代前缀，ICP 备案通过后只需启用 Caddy HTTPS 块并更新 `PUBLIC_BASE_URL` 即可切换 HTTPS。

### 已知权衡与后续演进路径
* **单机吞吐上限**：单 Worker + `PREPROCESS_CONCURRENCY=1` 限制了并发预处理吞吐，满足 Phase 1 联调与小规模实测；若未来并发增长，可升级主机规格或引入独立对象存储/Redis 外部状态层后解锁多 Worker 扩展。
* **重启丢失临时产物**：容器重启或重新部署会清空进程内 `InMemoryArtifactStore` 与 `InMemoryTaskResultStore`，进行中的任务需由客户端重新上传。该行为符合 ADR-001 中 Phase 1 的非持久化约定。
* **同机共享资源竞争**：与 Postgres / Node / Poetry 共享 CPU 与内存，需在部署后持续关注 `docker stats` 与宿主机 Swap 使用率。

---

## 4. Phase 1 明确非目标（Out of Scope）

* 不在本批次引入持久化数据库表、用户系统、支付/订单 CRUD，也不复用 `/opt/app` 中的 `app-postgres-1`；
* 不在本批次实现 Phase 2 双模式（`reconstruct` / OCR 题干重构 + VLM 排版重渲染）；
* 不在本批次实现完整 Android Jetpack Compose UI、CameraX 实机取景或 Gradle 构建产物；
* 不在自动化测试或 CI 中直接请求真实付费 TextIn 接口（保持 Mock/离线夹具）。
