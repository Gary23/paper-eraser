#!/usr/bin/env bash
set +x
set -euo pipefail

usage() {
    cat <<'HELP'
用法：scripts/deploy_aliyun.sh --host 用户@主机 [--remote-dir /opt/paper-eraser]
                              [--dry-run] [--init-env-from-local]
                              [--public-base-url URL] [--allow-loopback-public-url]

--dry-run              仅显示部署步骤，不连接服务器或读取本地凭据
--init-env-from-local  首次部署时导入凭据，已有环境文件时补齐缺失的会话签名密钥
--public-base-url      设置客户端可访问的 PUBLIC_BASE_URL，须包含 /paper-eraser
--allow-loopback-public-url  允许隧道或模拟器测试使用回环 PUBLIC_BASE_URL
HELP
}

host=""
remote_dir="/opt/paper-eraser"
dry_run=false
init_env=false
production_env=""
public_base_override=""
allow_loopback=false
while (($#)); do
    case "$1" in
        --host|--remote-dir)
            if (($# < 2)); then usage >&2; exit 2; fi
            if [[ "$1" == --host ]]; then host=$2; else remote_dir=$2; fi
            shift 2
            ;;
        --public-base-url)
            if (($# < 2)) || [[ -z "$2" || "$2" == -* ]]; then usage >&2; exit 2; fi
            public_base_override=$2
            shift 2
            ;;
        --allow-loopback-public-url) allow_loopback=true; shift ;;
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
        printf '[dry-run] 初始化 deploy/.env 或补齐缺失的会话签名密钥\n'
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
for key in ("GATEWAY_ACCESS_TOKEN", "AUTH_JWT_SECRET"):
    template = template.replace(f"{key}=\n", f"{key}={secrets.token_hex(32)}\n")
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

# %q 将参数作为远端 Bash 的字面值传输。
printf 'init_env=%q\npublic_base_override=%q\nallow_loopback=%q\n' \
    "$init_env" "$public_base_override" "$allow_loopback" >&3

cat >&3 <<'REMOTE'
set -euo pipefail
if [[ ! -f deploy/.env || -L deploy/.env || "$(stat -c %a deploy/.env)" != 600 ]]; then
    echo '请先在服务器配置权限为 600 的 deploy/.env。' >&2
    exit 1
fi

compose=(docker compose -f deploy/docker-compose.yml)
# Compose 解析现有 dotenv 文件，迁移仅写入需要更新的字段。
if ! public_base_url=$("${compose[@]}" config --format json 2>/dev/null | python3 -c '
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

override, allow_loopback, init_env = sys.argv[1:]
try:
    env = json.load(sys.stdin)["services"]["paper-eraser-api"]["environment"]
    def value(key):
        return (env.get(key) or "").strip()

    base = (override or value("PUBLIC_BASE_URL")).strip().rstrip("/")
    url = urlsplit(base)
    host = url.hostname
    valid_url = (
        url.scheme in {"http", "https"}
        and host is not None
        and re.fullmatch(r"(?:[A-Za-z0-9._-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]+)?", url.netloc) is not None
        and url.port != 0
        and url.path == "/paper-eraser"
        and "?" not in base
        and "#" not in base
        and not any(char.isspace() for char in base)
    )
except (KeyError, TypeError, ValueError, AttributeError):
    sys.exit("请检查生产 Compose 配置与 PUBLIC_BASE_URL。")

if (
    env.get("API_ROOT_PATH") != "/paper-eraser"
    or value("APP_ENV").lower() != "production"
    or value("ERASER_PROVIDER").lower() != "textin"
    or not all(value(key) for key in ("TEXTIN_APP_ID", "TEXTIN_SECRET_CODE"))
):
    sys.exit("请检查 API_ROOT_PATH、APP_ENV、ERASER_PROVIDER 和 TextIn 凭据。")
if not valid_url:
    sys.exit("PUBLIC_BASE_URL 必须是包含 /paper-eraser 的 HTTP 或 HTTPS URL。")

host = host.rstrip(".")
loopback = host == "localhost" or host.endswith(".localhost") or host == "10.0.2.2"
try:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = ipaddress.IPv4Address(socket.inet_aton(host))
    address = getattr(address, "ipv4_mapped", None) or address
    loopback = loopback or address.is_loopback or str(address) == "10.0.2.2"
except (OSError, ValueError):
    pass
if loopback and allow_loopback != "true":
    sys.exit("PUBLIC_BASE_URL 指向回环或模拟器地址。请设置客户端可访问的地址；隧道或模拟器测试可显式传入 --allow-loopback-public-url。")
if len(value("GATEWAY_ACCESS_TOKEN")) < 16:
    sys.exit("请在服务器 deploy/.env 中配置至少 16 个字符的 GATEWAY_ACCESS_TOKEN。")

updates = {}
if not value("AUTH_JWT_SECRET") and init_env == "true":
    updates["AUTH_JWT_SECRET"] = secrets.token_hex(32)
elif len(value("AUTH_JWT_SECRET")) < 32:
    sys.exit("AUTH_JWT_SECRET 至少需要 32 个字符。缺失时可用 --init-env-from-local 补齐；已有短值请在服务器上修正。")
if override and value("PUBLIC_BASE_URL") != base:
    updates["PUBLIC_BASE_URL"] = base

if updates:
    path = Path("deploy/.env")
    temporary = None
    try:
        previous = path.read_bytes()
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".env.", delete=False) as output:
            temporary = Path(output.name)
            output.write(previous)
            if previous and not previous.endswith(b"\n"):
                output.write(b"\n")
            for key, new_value in updates.items():
                output.write(f"{key}={new_value}\n".encode())
        temporary.replace(path)
    except OSError:
        sys.exit("更新服务器 deploy/.env 失败。")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
print(base)
' "$public_base_override" "$allow_loopback" "$init_env"); then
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
