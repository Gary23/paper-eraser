#!/usr/bin/env bash
set +x
set -euo pipefail

usage() {
    cat <<'HELP'
用法：scripts/deploy_aliyun.sh --host 用户@主机 [--remote-dir /opt/paper-eraser]
                              [--dry-run] [--init-env-from-local]

--dry-run              仅显示部署步骤，不连接服务器或读取本地凭据
--init-env-from-local  首次部署时，导入本地 TextIn 凭据并生成网关令牌
HELP
}

host=""
remote_dir="/opt/paper-eraser"
dry_run=false
init_env=false
production_env=""
while (($#)); do
    case "$1" in
        --host|--remote-dir)
            if (($# < 2)); then usage >&2; exit 2; fi
            if [[ "$1" == --host ]]; then host=$2; else remote_dir=$2; fi
            shift 2
            ;;
        --dry-run) dry_run=true; shift ;;
        --init-env-from-local) init_env=true; shift ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done

if [[ ! "$host" =~ ^([A-Za-z0-9_][A-Za-z0-9_.-]*@)?[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] ||
   [[ ! "$remote_dir" =~ ^(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+$ ]] ||
   [[ "$remote_dir" == /opt/app || "$remote_dir" == /opt/app/* ]]; then
    usage >&2
    exit 2
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if "$dry_run"; then
    printf '[dry-run] 获取远端部署锁并同步部署文件到 %s:%s\n' "$host" "$remote_dir"
    if "$init_env"; then
        printf '[dry-run] 从生产模板初始化 deploy/.env（仅在文件不存在时写入）\n'
    else
        printf '[dry-run] 检查服务器 deploy/.env\n'
    fi
    printf '[dry-run] 构建并等待容器健康，再校验、重载 Caddy 并检查代理健康端点\n'
    exit 0
fi

# 保持同一 SSH 会话持锁，直至同步、发布和可能的回滚全部完成。
session_dir=$(mktemp -d)
trap 'rm -rf -- "$session_dir"' EXIT
mkfifo "$session_dir/input" "$session_dir/output"
ssh -T -- "$host" "
    set -eu
    umask 077
    exec 9>/opt/app/.paper-eraser-deploy.lock
    flock -xn 9 || { echo '另一个 Paper Eraser 发布正在执行。' >&2; exit 1; }
    test \"\$(realpath -m -- '$remote_dir/deploy')\" = '$remote_dir/deploy'
    mkdir -p -- '$remote_dir/deploy'
    cd -- '$remote_dir'
    if [ -e deploy/.env ] || [ -L deploy/.env ]; then
        echo existing-env
    else
        echo missing-env
    fi
    exec bash -se
" < "$session_dir/input" > "$session_dir/output" &
session_pid=$!
exec 3>"$session_dir/input" 4<"$session_dir/output"

finish_session() {
    local status=$?
    trap - EXIT
    exec 3>&-
    local remote_status=0
    cat <&4 || true
    wait "$session_pid" || remote_status=$?
    rm -rf -- "$session_dir"
    if ((status != 0)); then exit "$status"; fi
    exit "$remote_status"
}
trap finish_session EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if ! IFS= read -r env_status <&4 || [[ "$env_status" != existing-env && "$env_status" != missing-env ]]; then
    echo '无法建立持锁的远端部署会话。' >&2
    exit 1
fi

if "$init_env" && [[ "$env_status" == missing-env ]]; then
    env_python=python3
    if [[ -x .venv/bin/python ]]; then env_python=.venv/bin/python; fi
    production_env=$("$env_python" - <<'PY'
from pathlib import Path
import re
import secrets

from dotenv import dotenv_values

local = dotenv_values(".env", interpolate=False)
template = Path("deploy/.env.production.example").read_text(encoding="utf-8")
for key in ("TEXTIN_APP_ID", "TEXTIN_SECRET_CODE"):
    value = local.get(key)
    if not value or not re.fullmatch(r"[A-Za-z0-9_.+/=-]+", value):
        raise SystemExit(f"{key} 缺失或无法自动导入，请在服务器上填写生产环境文件。")
    template = template.replace(f"{key}=\n", f"{key}={value}\n")
template = template.replace("GATEWAY_ACCESS_TOKEN=\n", f"GATEWAY_ACCESS_TOKEN={secrets.token_hex(32)}\n")
print(template, end="")
PY
    )
fi

rsync -rt --delete --filter='P deploy/.env' --filter='P .env' \
    --include='/deploy/.env.production.example' --exclude='.env' --exclude='.env.*' \
    --exclude='.venv' --exclude='.git' --exclude='tmp' --exclude='android' --exclude='frontend' \
    --exclude='__pycache__' --exclude='*.egg-info' \
    .dockerignore Dockerfile pyproject.toml README.md backend deploy "$host:$remote_dir/"

if [[ -n "${production_env:-}" ]]; then
    cat >&3 <<'INIT'
umask 077
env_temp=$(mktemp deploy/.env.XXXXXX)
trap 'rm -f -- "$env_temp"' EXIT
cat > "$env_temp" <<'PRODUCTION_ENV'
INIT
    printf '%s\n' "$production_env" >&3
    cat >&3 <<'INIT'
PRODUCTION_ENV
ln -T -- "$env_temp" deploy/.env
rm -f -- "$env_temp"
trap - EXIT
INIT
    unset production_env
fi

cat >&3 <<'REMOTE'
set -euo pipefail
if [[ ! -f deploy/.env || -L deploy/.env || "$(stat -c %a deploy/.env)" != 600 ]]; then
    echo '请先在服务器配置权限为 600 的 deploy/.env。' >&2
    exit 1
fi

compose=(docker compose -f deploy/docker-compose.yml)
if ! public_base_url=$("${compose[@]}" config --format json 2>/dev/null | python3 -c '
import json
import sys
from urllib.parse import urlsplit

try:
    env = json.load(sys.stdin)["services"]["paper-eraser-api"]["environment"]
    base = (env.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    url = urlsplit(base)
    ready = (
        env.get("API_ROOT_PATH") == "/paper-eraser"
        and (env.get("APP_ENV") or "").strip().lower() == "production"
        and (env.get("ERASER_PROVIDER") or "").strip().lower() == "textin"
        and all((env.get(key) or "").strip() for key in ("TEXTIN_APP_ID", "TEXTIN_SECRET_CODE"))
        and len((env.get("GATEWAY_ACCESS_TOKEN") or "").strip()) >= 16
        and url.scheme in {"http", "https"}
        and url.hostname
        and url.username is None
        and url.password is None
        and not url.query
        and not url.fragment
        and url.path == "/paper-eraser"
        and not any(char.isspace() for char in base)
    )
except (ValueError, KeyError, TypeError, AttributeError):
    ready = False
if not ready:
    sys.exit(1)
print(base)
'); then
    echo '请检查生产路径、PUBLIC_BASE_URL、TextIn 凭据和 GATEWAY_ACCESS_TOKEN（至少 16 个字符）。' >&2
    exit 1
fi
expected_prefix="$public_base_url/api/v1/artifacts"

caddy_file=/opt/app/Caddyfile
caddy_container=app-caddy-1
caddy_config=/etc/caddy/Caddyfile
if [[ ! -f "$caddy_file" || -L "$caddy_file" || ! -w "$caddy_file" ]]; then
    echo "无法写入 Caddy 配置：$caddy_file" >&2
    exit 1
fi

verify_caddy_mount() {
    local host_inode container_inode
    if ! host_inode=$(stat -c '%d:%i' -- "$caddy_file") ||
        ! container_inode=$(docker exec "$caddy_container" stat -c '%d:%i' "$caddy_config") ||
        [[ "$host_inode" != "$container_inode" ]] ||
        ! docker exec "$caddy_container" cat "$caddy_config" | cmp -s -- "$caddy_file" -; then
        echo 'Caddy 容器中的配置与宿主机不一致，请重建或重启 app-caddy-1 后重试。' >&2
        return 1
    fi
}

verify_caddy_mount
umask 077
snapshot=$(mktemp)
candidate=""
backup=""
modified=false
build_started=false
previous_image=""
current_image=paper-eraser-api:current
rollback_image=paper-eraser-api:previous
cleanup() {
    local status=$?
    trap - EXIT
    if ((status != 0)) && "$modified"; then
        if verify_caddy_mount && cat -- "$backup" > "$caddy_file" &&
            verify_caddy_mount &&
            docker exec "$caddy_container" caddy validate --config "$caddy_config" &&
            verify_caddy_mount &&
            docker exec "$caddy_container" caddy reload --config "$caddy_config"; then
            echo "已恢复 Caddy 备份 ${backup}。" >&2
        else
            echo "Caddy 自动恢复失败，备份位于 ${backup}。" >&2
        fi
    fi
    if ((status != 0)) && "$build_started"; then
        if [[ -n "$previous_image" ]]; then
            if docker tag "$rollback_image" "$current_image" &&
                "${compose[@]}" up -d --no-build --wait --wait-timeout 120; then
                echo '已恢复上一版 Paper Eraser 镜像。' >&2
            else
                echo 'Paper Eraser 镜像自动回滚失败。' >&2
            fi
        elif ! "${compose[@]}" rm -sf paper-eraser-api; then
            echo '未能移除首次发布失败的 Paper Eraser 容器。' >&2
        fi
    fi
    rm -f -- "$snapshot"
    if [[ -n "$candidate" ]]; then rm -f -- "$candidate"; fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
candidate=$(mktemp)
cat -- "$caddy_file" > "$snapshot"

# 只编辑已知站点块，保留块内已有路由和文件其他内容。
site=$(python3 - "$snapshot" "$candidate" <<'PY'
from pathlib import Path
import re
import sys

source, destination = map(Path, sys.argv[1:])
config = source.read_bytes().decode("utf-8")
upstream = "paper-eraser-api:8000"
route = (
    "\thandle_path /paper-eraser/* {\n"
    f"\t\treverse_proxy {upstream}\n"
    "\t}\n"
)
route_pattern = (
    r"(?m)^[ \t]+handle_path[ \t]+/paper-eraser/\*[ \t]+\{[ \t]*\n"
    r"[ \t]+reverse_proxy[ \t]+paper-eraser-api:8000[ \t]*\n[ \t]+\}[ \t]*$"
)
domain = "falimora.cn, www.falimora.cn"
matched_sites = []


def add_route(match):
    opening, body, closing = match.groups()
    commented = opening.startswith("# ")
    prefix = "# " if commented else ""
    if not commented:
        matched_sites.append("https" if opening.startswith(domain) else "http")
    uncommented = "\n".join(line.removeprefix(prefix) for line in body.splitlines())
    matches = list(re.finditer(route_pattern, uncommented))
    if matches:
        if len(matches) == 1 and uncommented.count(upstream) == 1:
            return match[0]
        raise SystemExit("Caddy 站点存在重复的 Paper Eraser 路由。")
    if upstream in body or "/paper-eraser" in body:
        raise SystemExit("Caddy 站点已有自定义 Paper Eraser 路由，请先检查配置。")
    new_route = "".join(prefix + line for line in route.splitlines(keepends=True))
    return opening + new_route + body + closing


config = re.sub(
    rf"(?m)^((?::80|{re.escape(domain)})[ \t]+\{{[ \t]*\n)(.*?)(^\}}[ \t]*$)",
    add_route, config, flags=re.DOTALL,
)
config = re.sub(
    rf"(?m)^(# {re.escape(domain)}[ \t]+\{{[ \t]*\n)"
    r"((?:#[^\n]*\n)*?)(^# \}[ \t]*$)",
    add_route, config,
)
if len(matched_sites) != 1:
    raise SystemExit("Caddyfile 需要包含一个已启用的 :80 或 falimora.cn 站点块。")
destination.write_bytes(config.encode("utf-8"))
print(matched_sites[0])
PY
)

previous_container=$("${compose[@]}" ps -aq paper-eraser-api)
if [[ -n "$previous_container" ]]; then
    previous_image=$(docker inspect --format '{{.Image}}' "$previous_container")
    docker tag "$previous_image" "$rollback_image"
fi
build_started=true
"${compose[@]}" up -d --build --wait --wait-timeout 120

probe_health() {
    if ! curl --fail --silent --show-error --max-time 10 "$@" | python3 -c '
import json
import sys

health = json.load(sys.stdin)
sys.exit(
    health.get("status") != "ok"
    or health.get("provider_name") != "textin"
    or health.get("artifact_url_prefix") != sys.argv[1]
)
' "$expected_prefix"; then
        echo "健康检查失败，预期 TextIn 网关返回产物前缀 ${expected_prefix}。" >&2
        return 1
    fi
}

probe_health http://127.0.0.1:8000/api/v1/health
if ! cmp -s -- "$snapshot" "$caddy_file"; then
    echo 'Caddyfile 在部署期间发生更改，请检查后重试。' >&2
    exit 1
fi
verify_caddy_mount
backup=$(mktemp "${caddy_file}.bak.$(date -u +%Y%m%dT%H%M%SZ).XXXXXX")
cat -- "$snapshot" > "$backup"
echo "Caddy 备份：$backup"
if ! cmp -s -- "$snapshot" "$candidate"; then
    # Caddyfile 是单文件绑定挂载，原地写入以保留 inode。
    modified=true
    cat -- "$candidate" > "$caddy_file"
fi
docker exec "$caddy_container" caddy validate --config "$caddy_config"
verify_caddy_mount
docker exec "$caddy_container" caddy reload --config "$caddy_config"
if [[ "$site" == https ]]; then
    probe_health --resolve falimora.cn:443:127.0.0.1 https://falimora.cn/paper-eraser/api/v1/health
else
    probe_health http://127.0.0.1/paper-eraser/api/v1/health
fi
echo '[ok] Paper Eraser 容器及 Caddy 代理健康检查通过。'
REMOTE
