"""Exercise deployment locally with real rsync and simulated remote services."""

from __future__ import annotations

import os
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE_URL = "https://paper-eraser.example.test/paper-eraser"
ORIGINAL_CADDY = ":80 {\n\treverse_proxy api:3000\n}\n"
ENV_FIXTURE = (
    "APP_ENV=production\nERASER_PROVIDER=textin\nAPI_ROOT_PATH=/paper-eraser\n"
    f"PUBLIC_BASE_URL={BASE_URL}\n"
    "TEXTIN_APP_ID=offline-app\nTEXTIN_SECRET_CODE=offline-secret\n"
    "GATEWAY_ACCESS_TOKEN=offline-gateway-fixture\n"
    f"AUTH_JWT_SECRET={secrets.token_hex(32)}\n"
)

# All subprocesses stay in the fixture. The flock shim locks the inherited
# descriptor, so another process can verify that the SSH session still holds it.
SHIMS = r'''
import fcntl
import json
import os
import sys
from pathlib import Path

name = Path(sys.argv[0]).name
args = sys.argv[1:]
app = Path(os.environ["DEPLOY_TEST_APP"])
mode = os.environ["DEPLOY_TEST_MODE"]
caddy = app / "Caddyfile"
lock = app / ".paper-eraser-deploy.lock"


def record(event):
    with (app / "events").open("a") as log:
        log.write(event + "\n")


def check_lock():
    with lock.open() as fd:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
    raise SystemExit("Remote deployment lock was released too early.")


if name == "ssh":
    os.execvp("bash", ["bash", "-c", args[-1]])
elif name == "flock":
    fcntl.flock(int(args[-1]), fcntl.LOCK_EX | fcntl.LOCK_NB)
    record("locked")
elif name == "realpath":
    print(Path(args[-1]).resolve())
elif name == "stat":
    data = Path(args[-1]).stat()
    print(f"{data.st_dev}:{data.st_ino}" if args[1] == "%d:%i" else f"{data.st_mode & 0o777:o}")
elif name == "ln":
    os.link(args[-2], args[-1])
elif name == "rsync":
    check_lock()
    assert "--delete" in args
    assert "--filter=P deploy/.env" in args
    assert "--filter=P .env" in args
    record("rsync")
    args[-1] = args[-1].split(":", 1)[1]
    os.execv(os.environ["DEPLOY_TEST_RSYNC"], ["rsync", *args])
elif name == "docker":
    check_lock()
    if args[:3] == ["compose", "-f", "deploy/docker-compose.yml"]:
        action = args[3]
        if action == "config":
            env = dict(
                line.split("=", 1)
                for line in Path("deploy/.env").read_text().splitlines()
                if "=" in line and not line.startswith("#")
            )
            print(json.dumps({"services": {"paper-eraser-api": {"environment": env}}}))
        elif action == "ps":
            print("old-container")
        elif action == "up":
            step = "build" if "--build" in args else "restore-image"
            record(step)
            if mode == "build-fails" and step == "build":
                sys.exit(1)
        else:
            sys.exit(f"Unexpected compose command: {action}")
    elif args[0] == "inspect":
        print("sha256:old-image")
    elif args[0] == "tag":
        record(" ".join(args))
    elif args[:3] == ["exec", "app-caddy-1", "stat"]:
        data = (app / "mounted-Caddyfile").stat()
        record("check-inode")
        print(f"{data.st_dev}:{data.st_ino}")
    elif args[:3] == ["exec", "app-caddy-1", "cat"]:
        record("compare-caddy")
        if mode == "stale-content":
            print("different Caddyfile")
        else:
            sys.stdout.buffer.write((app / "mounted-Caddyfile").read_bytes())
    elif args[:3] == ["exec", "app-caddy-1", "caddy"]:
        action = args[3]
        assert caddy.stat().st_ino == (app / "mounted-Caddyfile").stat().st_ino
        record(action)
    else:
        sys.exit(f"Unexpected docker command: {args}")
elif name == "curl":
    check_lock()
    is_proxy = "127.0.0.1/paper-eraser" in args[-1]
    record("proxy-health" if is_proxy else "container-health")
    env = dict(
        line.split("=", 1)
        for line in Path("deploy/.env").read_text().splitlines()
        if "=" in line and not line.startswith("#")
    )
    base_url = env["PUBLIC_BASE_URL"]
    if is_proxy and mode == "bad-prefix":
        base_url = "http://127.0.0.1:8080"
    print(json.dumps({
        "status": "ok", "provider_name": "textin",
        "artifact_url_prefix": f"{base_url}/api/v1/artifacts",
    }))
'''


class TestDeployScript(unittest.TestCase):
    def setUp(self) -> None:
        real_rsync = shutil.which("rsync")
        if real_rsync is None:
            self.skipTest("rsync is required for the offline deployment test.")
        temp_dir = (
            "/tmp"
            if any(part.startswith(".") for part in Path(tempfile.gettempdir()).resolve().parts)
            else None
        )
        temp = tempfile.TemporaryDirectory(dir=temp_dir)
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.app = root / "app"
        self.app.mkdir()
        self.caddy = self.app / "Caddyfile"
        self.caddy.write_text(ORIGINAL_CADDY)
        os.link(self.caddy, self.app / "mounted-Caddyfile")
        self.remote = root / "remote"
        (self.remote / "deploy").mkdir(parents=True)
        (self.remote / "backend").mkdir()
        (self.remote / "backend/stale.py").touch()
        self.remote_env = self.remote / "deploy/.env"
        self.remote_env.write_text(ENV_FIXTURE)
        self.remote_env.chmod(0o600)
        (self.remote / ".env").write_text("remote-only")
        local = root / "local"
        (local / "backend").mkdir(parents=True)
        (local / "scripts").mkdir()
        (local / "deploy").mkdir()
        for name in (".dockerignore", "Dockerfile", "pyproject.toml", "README.md",
                     "deploy/docker-compose.yml", "deploy/.env.production.example"):
            shutil.copyfile(ROOT / name, local / name)
        (local / ".env").write_text(ENV_FIXTURE)
        (local / "deploy/.env").write_text("must not replace the remote file")
        (local / ".venv/bin").mkdir(parents=True)
        python = local / ".venv/bin/python"
        python.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
        python.chmod(0o700)
        self.script = local / "scripts/deploy_aliyun.sh"
        self.script.write_text(
            (ROOT / "scripts/deploy_aliyun.sh").read_text().replace("/opt/app", str(self.app))
        )
        bin_dir = root / "bin"
        bin_dir.mkdir()
        for name in ("ssh", "rsync", "flock", "realpath", "stat", "ln", "docker", "curl"):
            shim = bin_dir / name
            shim.write_text(f"#!{sys.executable}\n" + SHIMS)
            shim.chmod(0o700)
        self.env = os.environ | {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "DEPLOY_TEST_APP": str(self.app),
            "DEPLOY_TEST_RSYNC": real_rsync,
        }

    def deploy(self, mode: str = "", *flags: str, init: bool = False) -> subprocess.CompletedProcess[str]:
        args = ["bash", str(self.script), "--host", "offline.test", "--remote-dir", str(self.remote)]
        if init:
            args.append("--init-env-from-local")
        return subprocess.run(
            args + list(flags), env=self.env | {"DEPLOY_TEST_MODE": mode}, text=True,
            capture_output=True, timeout=20, check=False,
        )

    def events(self) -> list[str]:
        return (self.app / "events").read_text().splitlines()

    def test_lock_covers_rsync_and_publish_and_environment_is_preserved(self) -> None:
        result = self.deploy(init=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.events()[:2], ["locked", "rsync"])
        self.assertFalse((self.remote / "backend/stale.py").exists())
        self.assertEqual(self.remote_env.read_text(), ENV_FIXTURE)
        self.assertEqual((self.remote / ".env").read_text(), "remote-only")
        self.assertIn("handle_path /paper-eraser/*", self.caddy.read_text())
        self.assertEqual(self.events()[-3:], ["compare-caddy", "reload", "proxy-health"])

    def test_initializer_writes_random_secrets_without_printing_them(self) -> None:
        self.remote_env.unlink()
        result = self.deploy(init=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        env = dict(
            line.split("=", 1) for line in self.remote_env.read_text().splitlines()
            if line and not line.startswith("#")
        )
        for key in ("GATEWAY_ACCESS_TOKEN", "AUTH_JWT_SECRET"):
            self.assertRegex(env[key], r"^[0-9a-f]{64}$")
            self.assertNotIn(env[key], result.stdout + result.stderr)
        self.assertNotEqual(env["GATEWAY_ACCESS_TOKEN"], env["AUTH_JWT_SECRET"])
        self.assertEqual(env["PUBLIC_BASE_URL"], "http://47.105.114.38/paper-eraser")
        self.assertEqual(self.remote_env.stat().st_mode & 0o777, 0o600)

    def test_preflight_rejects_missing_or_invalid_auth_or_public_base(self) -> None:
        for key, value in (
            ("GATEWAY_ACCESS_TOKEN", ""),
            ("GATEWAY_ACCESS_TOKEN", "x" * 15),
            ("AUTH_JWT_SECRET", ""),
            ("AUTH_JWT_SECRET", "x" * 31),
            ("PUBLIC_BASE_URL", ""),
        ):
            with self.subTest(key=key, value_length=len(value)):
                self.remote_env.write_text(
                    "\n".join(line for line in ENV_FIXTURE.splitlines() if not line.startswith(key))
                    + f"\n{key}={value}\n"
                )
                result = self.deploy()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(key, result.stderr)
        self.assertNotIn("build", self.events())

    def test_public_preflight_rejects_loopback_and_emulator_by_default(self) -> None:
        for host in ("127.0.0.1", "localhost", "[::1]", "10.0.2.2", "127.1"):
            with self.subTest(host=host):
                loopback = f"http://{host}:8080/paper-eraser"
                self.remote_env.write_text(ENV_FIXTURE.replace(BASE_URL, loopback))
                result = self.deploy()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("--allow-loopback-public-url", result.stderr)
        self.assertNotIn("build", self.events())

    def test_public_preflight_allows_explicit_loopback_override(self) -> None:
        loopback = "http://127.0.0.1:8080/paper-eraser"
        flags = ("--public-base-url", loopback)
        rejected = self.deploy("", *flags)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(self.remote_env.read_text(), ENV_FIXTURE)
        allowed = self.deploy("", *flags, "--allow-loopback-public-url")
        self.assertEqual(allowed.returncode, 0, allowed.stderr)
        self.assertTrue(self.remote_env.read_text().endswith(f"PUBLIC_BASE_URL={loopback}\n"))

    def test_initializer_upgrades_existing_env_idempotently(self) -> None:
        legacy = "".join(
            line for line in ENV_FIXTURE.splitlines(keepends=True)
            if not line.startswith("AUTH_JWT_SECRET=")
        )
        self.remote_env.write_text(legacy.replace(BASE_URL, "http://localhost/paper-eraser"))
        original = self.remote_env.read_text()
        public_url = "https://new.example.test/paper-eraser"
        for attempt in range(2):
            result = self.deploy("", "--public-base-url", public_url, init=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            content = self.remote_env.read_text()
            env = dict(line.split("=", 1) for line in content.splitlines())
            self.assertEqual(env["PUBLIC_BASE_URL"], public_url)
            self.assertRegex(env["AUTH_JWT_SECRET"], r"^[0-9a-f]{64}$")
            for key in ("TEXTIN_APP_ID", "TEXTIN_SECRET_CODE", "GATEWAY_ACCESS_TOKEN", "AUTH_JWT_SECRET"):
                self.assertNotIn(env[key], result.stdout + result.stderr)
            self.assertEqual(self.remote_env.stat().st_mode & 0o777, 0o600)
            if attempt == 0:
                self.assertTrue(content.startswith(original))
                migrated = content
            else:
                self.assertEqual(content, migrated)

    def test_stale_caddy_bind_mount_fails_before_build(self) -> None:
        result = self.deploy("stale-content")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("app-caddy-1", result.stderr)
        self.assertEqual(self.events(), ["locked", "rsync", "check-inode", "compare-caddy"])
        self.assertEqual(self.caddy.read_text(), ORIGINAL_CADDY)

    def test_replaced_caddyfile_with_identical_content_still_fails(self) -> None:
        self.caddy.unlink()
        self.caddy.write_text(ORIGINAL_CADDY)
        result = self.deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("app-caddy-1", result.stderr)
        self.assertEqual(self.events(), ["locked", "rsync", "check-inode"])
        self.assertEqual(self.caddy.read_text(), ORIGINAL_CADDY)

    def test_unhealthy_build_restores_running_image(self) -> None:
        result = self.deploy("build-fails")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.events()[-4:], [
            "tag sha256:old-image paper-eraser-api:previous",
            "build", "tag paper-eraser-api:previous paper-eraser-api:current", "restore-image",
        ])
        self.assertEqual(self.caddy.read_text(), ORIGINAL_CADDY)

    def test_wrong_proxy_prefix_restores_image_and_caddy_backup(self) -> None:
        result = self.deploy("bad-prefix")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.caddy.read_text(), ORIGINAL_CADDY)
        backups = list(self.app.glob("Caddyfile.bak.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), ORIGINAL_CADDY)
        self.assertEqual(self.events()[-6:], [
            "validate", "check-inode", "compare-caddy", "reload",
            "tag paper-eraser-api:previous paper-eraser-api:current", "restore-image",
        ])
