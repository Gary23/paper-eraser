# 阿里云单机部署

Paper Eraser 使用独立的 Compose 栈，复用 `app_default` 网络和 `app-caddy-1` 的 HTTP 入口。备案前默认通过 SSH 隧道访问 `http://127.0.0.1:8080/paper-eraser`。容器在宿主机仅绑定 `127.0.0.1:8000`。Compose 文件及运行时环境文件分别位于 `/opt/paper-eraser/deploy/docker-compose.yml` 和 `/opt/paper-eraser/deploy/.env`，构建上下文是仓库根目录。

## 部署

服务器需要 Docker、支持 `up --wait` 的 Docker Compose v2，以及 Bash、rsync、Python 3、flock 和 curl。部署账号需要 Docker 权限，以及部署目录和 `/opt/app/Caddyfile` 的写权限。Caddy 与现有服务需已接入 `app_default`。

从仓库根目录预览操作。预览只在本地运行。

```bash
./scripts/deploy_aliyun.sh --host root@47.105.114.38 --dry-run
```

首次部署可通过 `--init-env-from-local` 初始化服务器的环境文件。本机需要安装 python-dotenv，项目的 `.venv` 已包含此依赖。脚本使用生产模板，从根目录 `.env` 导入两项 TextIn 凭据并生成 32 字节随机十六进制网关令牌，再通过 SSH 标准输入传输并以权限 `600` 创建服务器文件。服务器已有环境文件时直接沿用，包括已有令牌。 [生产模板](.env.production.example)

```bash
./scripts/deploy_aliyun.sh --host root@47.105.114.38 --init-env-from-local
```

也可以直接在服务器以 `umask 077` 创建 `/opt/paper-eraser/deploy/.env`，按生产模板填写配置与凭据。生产 TextIn 要求 `GATEWAY_ACCESS_TOKEN` 至少 16 个字符，以及带 `/paper-eraser` 的绝对 `PUBLIC_BASE_URL`。再执行 `chmod 600 /opt/paper-eraser/deploy/.env`。已配置环境文件时，首次或后续发布可直接运行下列命令。通过 `--remote-dir /opt/paper-eraser` 可指定部署目录。

```bash
./scripts/deploy_aliyun.sh --host root@47.105.114.38
```

发布脚本在服务器持有同一个部署锁，覆盖 rsync 同步及清理、构建、健康检查和失败回滚。同步保护仓库根目录及 `deploy/` 下的 `.env`。脚本在构建前保留当前容器使用的镜像，容器或代理的健康检查失败时会恢复上一版镜像，并恢复本次修改过的 Caddyfile。脚本识别启用的 `:80` 或 `falimora.cn, www.falimora.cn` 站点块，并同步更新存在的注释域名块。[Caddy 路由示例](Caddyfile.snippet) 展示现有业务路由与 Paper Eraser 路由的合并方式。修改及重载前会比较宿主机与容器中的 Caddyfile 内容及 inode。若两者不一致，重建或重启 `app-caddy-1`，恢复绑定挂载后再部署。维护期间应避免并行修改同一个 Caddyfile。通过部署脚本或原地写入方式更新文件，避免 rsync 等操作替换 `/opt/app/Caddyfile` 的 inode。

健康检查调用 `GET /api/v1/health`，无需 TextIn 配额，会核对返回的 `artifact_url_prefix`。公开接口文档位于 `/paper-eraser/docs`。擦除、任务查询及产物下载需通过 `X-Paper-Eraser-Token` 或 `Authorization: Bearer` 请求头鉴权。Swagger UI 可通过 **Authorize** 设置令牌。Caddy 会剥离子路径前缀，`API_ROOT_PATH` 为 OpenAPI 提供外部路径，`PUBLIC_BASE_URL` 用于生成客户端可访问的产物 URL。

## 备案前联调

通过 SSH 隧道访问 Caddy 子路径。下列命令在测试客户端运行，`PUBLIC_BASE_URL` 与生产模板一致。

```bash
ssh -N -L 8080:127.0.0.1:80 root@47.105.114.38
```

确需临时公网 HTTP 联调时，在入口限制测试来源 IP，并将 `PUBLIC_BASE_URL` 设置为客户端可访问的地址（例如 `http://47.105.114.38/paper-eraser`）。网关令牌仍为必填。HTTP 会以明文传输令牌和试卷图片，请使用测试数据并在联调完毕后关闭临时公网入口。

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

保持单个 Uvicorn worker。容器内存上限为 768 MiB。生产默认允许 1 个擦除请求在途和 1 个预处理任务并发，产物存储上限为 96 MiB，TTL 为 600 秒。重新创建或重启网关会清空进程内任务和图片产物。修改环境文件后，在部署目录执行 `docker compose -f deploy/docker-compose.yml up -d --wait` 让 Compose 应用新环境。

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
