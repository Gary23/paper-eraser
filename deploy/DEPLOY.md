# 阿里云单机部署

Paper Eraser 使用独立的 Compose 栈，复用 `app_default` 网络和 `app-caddy-1` 的 HTTPS 入口。生产模板的客户端地址为 `https://falimora.cn/paper-eraser`，也可通过 SSH 隧道联调。容器在宿主机仅绑定 `127.0.0.1:8000`。Compose 文件及运行时环境文件分别位于 `/opt/paper-eraser/deploy/docker-compose.yml` 和 `/opt/paper-eraser/deploy/.env`，构建上下文是仓库根目录。

## 部署

服务器需要 Docker、支持 `up --wait` 的 Docker Compose v2，以及 Bash、rsync、Python 3、flock 和 curl。部署账号需要 Docker 权限，以及部署目录和 `/opt/app/Caddyfile` 的写权限。Caddy 与现有服务需已接入 `app_default`。

从仓库根目录预览操作。预览只在本地运行。

```bash
./scripts/deploy_aliyun.sh --host root@47.105.114.38 --dry-run
```

首次部署时，可用 `--init-env-from-local` 从仓库根目录的本地 `.env` 导入两项 TextIn 凭据。脚本使用 [生产模板](.env.production.example)，独立生成 32 字节随机网关令牌及会话签名密钥，通过 SSH 标准输入写入服务器的 `deploy/.env`，文件权限为 `600`。本机需安装 python-dotenv，项目的 `.venv` 已包含此依赖。

```bash
./scripts/deploy_aliyun.sh --host root@47.105.114.38 --init-env-from-local \
  --public-base-url https://falimora.cn/paper-eraser
```

升级已有部署时，同一命令可补齐缺失的 `AUTH_JWT_SECRET`，并按 `--public-base-url` 更新公网地址。已有 TextIn 凭据和网关令牌会继续使用，重复执行相同命令会沿用已配置的签名密钥。也可以在服务器使用 `umask 077` 手工配置 `/opt/paper-eraser/deploy/.env` 并设置权限为 `600`。生产 TextIn 要求 `GATEWAY_ACCESS_TOKEN` 至少 16 个字符，`AUTH_JWT_SECRET` 至少 32 个字符。已有长度不足的值需要在服务器上修正。

`PUBLIC_BASE_URL` 必须是客户端可访问且包含 `/paper-eraser` 的 HTTP 或 HTTPS URL。生产部署默认拒绝回环地址和 Android 模拟器宿主机地址 `10.0.2.2`。通过 SSH 隧道或模拟器联调时，可显式传入 `--allow-loopback-public-url`。

配置齐全后，可直接运行以下命令。通过 `--remote-dir /opt/paper-eraser` 可指定部署目录。

```bash
./scripts/deploy_aliyun.sh --host root@47.105.114.38
```

容器默认只接受来自 `127.0.0.1` 和 Docker 网桥范围 `172.16.0.0/12` 的转发头。可在 `deploy/.env` 中通过 `UVICORN_FORWARDED_ALLOW_IPS` 配置 Caddy 的实际来源 IP 或网段，值为逗号分隔的列表。

发布脚本在服务器持有同一个部署锁，覆盖 rsync 同步及清理、构建、健康检查和失败回滚。同步保护仓库根目录及 `deploy/` 下的 `.env`。脚本在构建前保留当前容器使用的镜像，容器或代理的健康检查失败时会恢复上一版镜像，并恢复本次修改过的 Caddyfile。脚本识别启用的 `:80` 或 `falimora.cn, www.falimora.cn` 站点块，并同步更新存在的注释域名块。[Caddy 路由示例](Caddyfile.snippet) 展示现有业务路由与 Paper Eraser 路由的合并方式。修改及重载前会比较宿主机与容器中的 Caddyfile 内容及 inode。若两者不一致，重建或重启 `app-caddy-1`，恢复绑定挂载后再部署。维护期间应避免并行修改同一个 Caddyfile。通过部署脚本或原地写入方式更新文件，避免 rsync 等操作替换 `/opt/app/Caddyfile` 的 inode。

健康检查调用 `GET /api/v1/health`，无需 TextIn 配额，会核对返回的 `artifact_url_prefix`。公开接口文档位于 `/paper-eraser/docs`。擦除、任务查询及产物下载可使用登录签发的 `Authorization: Bearer` 会话令牌，或通过 `X-Paper-Eraser-Token` / `Authorization: Bearer` 提交运维网关令牌。Swagger UI 可通过 **Authorize** 设置令牌。Caddy 会剥离子路径前缀，`API_ROOT_PATH` 为 OpenAPI 提供外部路径，`PUBLIC_BASE_URL` 用于生成客户端可访问的产物 URL。

## 备案前联调

通过 SSH 隧道访问 Caddy 子路径。下列命令在测试客户端运行。使用隧道地址访问图片产物时，部署时传入 `--public-base-url http://127.0.0.1:8080/paper-eraser --allow-loopback-public-url`。

```bash
ssh -N -L 8080:127.0.0.1:80 root@47.105.114.38
```

确需临时公网 HTTP 联调时，在入口限制测试来源 IP，并将 `PUBLIC_BASE_URL` 设置为客户端可访问的地址（例如 `http://47.105.114.38/paper-eraser`）。网关令牌仍为必填。HTTP 会以明文传输密码、邀请码、令牌和试卷图片，请使用测试数据并在联调完毕后关闭临时公网入口。

## 管理员与邀请码

在 `/opt/paper-eraser` 下通过容器 CLI 操作认证库。管理员密码默认由终端隐藏输入，自动化也可以使用 `--password-stdin` 从标准输入读取。创建邀请码时输出一次明文，请通过受控渠道分发。

```bash
docker compose -f deploy/docker-compose.yml exec paper-eraser-api python -m paper_eraser.cli.auth create-admin --username admin
docker compose -f deploy/docker-compose.yml exec paper-eraser-api python -m paper_eraser.cli.auth create-invite --label "内测" --max-uses 5 --expires-days 7
docker compose -f deploy/docker-compose.yml exec paper-eraser-api python -m paper_eraser.cli.auth list-invites
```

使用 `list-users` 查看账号；`reset-password --username` 重置管理员密码，`disable-user --username` 禁用账号，两者都会立即使该账号的既有会话失效。使用 `revoke-invite --id` 停止邀请码后续兑换。会话默认有效期为七天，登录与邀请码兑换共用按来源 IP 计算的滑动窗口，默认每 60 秒最多 10 次。

## 错题本存储与 PDF 导出

生产环境的 `/api/v1/mistakes` 及其子路径均需鉴权。每个登录账号拥有独立的错题本，运维令牌只能访问运维账号自己的错题。图片链接使用包含代理子路径的 `PUBLIC_BASE_URL`。

Compose 将命名卷 `paper_eraser_data` 挂载到 `/app/data`。错题元数据和认证信息分库存储。备份时先停止网关写入，再一并备份整个卷，恢复时保留 `appuser` 的读写权限。回收站内的图片仍占用配额，彻底删除会同时清理记录和图片。

| 环境变量 | 容器默认值 | 说明 |
| --- | --- | --- |
| `MISTAKE_DB_PATH` | `/app/data/paper_eraser_mistakes.db` | 错题 SQLite 文件，路径不能为空 |
| `MISTAKE_MEDIA_DIR` | `/app/data/mistakes_media` | 归一化图片目录，路径不能为空 |
| `MISTAKE_MAX_ITEMS_PER_USER` | `500` | 每账号题数上限，含回收站，最小 10 |
| `MISTAKE_MAX_MEDIA_TOTAL_MB` | `1024` | 全库图片软配额，单位 MiB，最小 32 |
| `MISTAKE_PDF_MAX_ITEMS` | `50` | 每次导出题数上限，可设为 1 至 100 |
| `MISTAKE_PDF_FONT_PATH` | 空 | 自动探测中文字体，也可指定容器内可读的 TTF 或 TTC 绝对路径 |

镜像包含文泉驿微米黑。网关串行生成一栏或两栏 A4 PDF，找不到可用中文字体时使用英文页眉与页码。导出文件直接返回客户端，不占用错题图片配额。

## 运维与回滚

在服务器上执行以下命令查看服务状态。

```bash
cd /opt/paper-eraser
docker compose -f deploy/docker-compose.yml ps
docker compose -f deploy/docker-compose.yml logs --tail=100 paper-eraser-api
docker stats --no-stream paper-eraser-api
curl -fsS http://127.0.0.1:8000/api/v1/health
curl -fsS http://127.0.0.1/paper-eraser/api/v1/health
```

保持单个 Uvicorn worker。容器内存上限为 768 MiB。生产默认允许 1 个擦除请求在途和 1 个预处理任务并发，产物存储上限为 96 MiB，TTL 为 600 秒。重新创建或重启网关会清空进程内任务和图片产物。账号、邀请码及会话保存在独立的 `paper_eraser_data` 命名卷中。修改环境文件后，在部署目录执行 `docker compose -f deploy/docker-compose.yml up -d --wait` 让 Compose 应用新环境。

自动回滚复用当前 Compose 和环境文件。需要连同部署配置回退时，可在本地切到已验证的交付版本，再用同一部署命令发布。若需要撤下服务，先从 Caddyfile 移除 Paper Eraser 路由并校验、重载 Caddy，再运行 `docker compose -f deploy/docker-compose.yml down`。外部网络由既有服务管理。

若要恢复 Caddy 配置，先检查备份与现有文件的差异，避免覆盖部署后新增的其他业务配置。将下列路径替换为要恢复的实际备份路径。使用重定向写入，以保留单文件绑定挂载的 inode。

```bash
cat /opt/app/Caddyfile.bak.实际备份后缀 > /opt/app/Caddyfile
docker exec app-caddy-1 caddy validate --config /etc/caddy/Caddyfile &&
  (docker exec app-caddy-1 cat /etc/caddy/Caddyfile | cmp -s /opt/app/Caddyfile -) &&
  docker exec app-caddy-1 caddy reload --config /etc/caddy/Caddyfile
```

## ICP 备案完成后启用 HTTPS

确认 `falimora.cn` 与 `www.falimora.cn` 的 DNS 指向服务器，且公网可达 80 和 443 端口。备份 Caddyfile 后，启用域名站点块并移除原 `:80` 站点块。保留站点中的 `/poetry/*`、`/paper-eraser/*` 和默认后端路由。校验并重载 Caddy，失败时恢复备份。

将 `deploy/.env` 中的 `PUBLIC_BASE_URL` 更新为 `https://falimora.cn/paper-eraser`，保留 `API_ROOT_PATH=/paper-eraser`，再执行 `docker compose -f deploy/docker-compose.yml up -d --wait`。随后检查 HTTPS 健康端点和 Swagger UI，并确认健康响应中的 `artifact_url_prefix` 以 HTTPS 地址开头。

```bash
curl -fsS https://falimora.cn/paper-eraser/api/v1/health
```
