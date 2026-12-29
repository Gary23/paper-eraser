"""Phase 1 repository guardrails for security redlines and cross-end contracts."""

from __future__ import annotations

import ast
import json
import os
import re
import socket
import sys
import unittest
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend/src/paper_eraser"
BACKEND_SRC = ROOT / "backend/src"
ANDROID = ROOT / "android"
ANDROID_MAIN = ANDROID / "app/src/main"
KOTLIN = ANDROID_MAIN / "kotlin/com/papereraser/android/core"
FRONTEND = ROOT / "frontend"

if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from network_guard import install_offline_network_guard  # type: ignore[import-not-found]
from paper_eraser.config import TextInSettings

install_offline_network_guard()

TEXTIN_HOST = re.compile(r"(?<![\w-])api\.textin\.com\.?(?![\w-])", re.IGNORECASE)
TEXTIN_CREDENTIAL = re.compile(
    r"\b(?:TEXTIN_APP_ID|TEXTIN_SECRET_CODE|x-ti-app-id|x-ti-secret-code)\b",
    re.IGNORECASE,
)
# Recognize snake_case and camelCase credential assignments, XML secrets, and private keys.
HARDCODED_CREDENTIAL = re.compile(
    r"""(?:\b\w*(?:textin[_-]?(?:app[_-]?id|secret(?:[_-]?code)?)|"""
    r"""x[-_]?ti[-_]?(?:app[-_]?id|secret[-_]?code)|"""
    r"""api[_-]?key|app[_-]?id|secret[_-]?(?:code|key|token)?|"""
    r"""access[_-]?token|password)["']?\s*[:=]\s*["'][^"'\s]+"""
    r"""|<string\s+name=["'][\w-]*(?:textin|app[_-]?id|api[_-]?key|secret|token|password)[\w-]*["']"""
    r"""\s*>\s*[^<\s]"""
    r"""|-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"""
    r"""|\b(?:AKIA[0-9A-Z]{16}|gh[pousr]_[a-zA-Z0-9]{20,}|sk_live_[a-zA-Z0-9]{12,}))""",
    re.IGNORECASE,
)
SOURCE_COMMENTS = re.compile(
    r'''"""[\s\S]*?"""|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)'''
)
STRING_CONCAT = re.compile(r"""(["'])\s*\+\s*\1""")

API_ENUMS = ("EraseMode", "TaskStatus", "ImageFormat", "BrushToolKind", "AuthRole", "PdfLayoutMode")
EDITOR_ENUMS = (
    "EraseFillStrategy", "ComparisonMode", "GestureArbitrationMode",
    "PortraitBottomBarTab", "CanvasLayerId",
)
API_DTOS = (
    "ClientUploadConstraints", "HealthStatus", "CoordinateSpace",
    "ManualFallback", "EraseTimings", "EraseResponse", "ApiError",
    "AuthUser", "AuthSession", "LoginRequest", "InviteLoginRequest",
)
MISTAKE_DTOS = (
    "MistakeItem", "MistakeListResponse", "MistakeMeta",
    "UpdateMistakeRequest", "ExportMistakePdfRequest", "MistakeDeleteResponse",
)
EXPORT_TARGET_SEMANTIC_MAP = {
    "system_gallery": "MEDIA_STORE_GALLERY",
    "system_share": "SYSTEM_SHARE_SHEET",
    "system_print": "ANDROID_PRINT_MANAGER",
}
FORBIDDEN_HTTP_CALLS = {
    "urllib.request.urlopen",
    "urllib.request.urlretrieve",
    "http.client.HTTPConnection",
    "http.client.HTTPSConnection",
    "requests.get",
    "requests.post",
    "requests.put",
    "requests.patch",
    "requests.delete",
    "requests.head",
    "requests.options",
    "requests.request",
    "requests.Session",
    "httpx.get",
    "httpx.post",
    "httpx.put",
    "httpx.patch",
    "httpx.delete",
    "httpx.head",
    "httpx.options",
    "httpx.request",
    "httpx.stream",
    "httpx.Client",
    "httpx.AsyncClient",
    "urllib3.PoolManager",
    "urllib3.HTTPConnectionPool",
    "urllib3.HTTPSConnectionPool",
    "urllib3.request",
    "aiohttp.ClientSession",
    "aiohttp.request",
}
TS_FIELD_RE = re.compile(r"^(?:readonly\s+)?(?P<name>[a-z][a-z0-9_]*)(?P<opt>\?)?\s*:\s*(?P<type>.+?)\s*;?\s*$")
KT_FIELD_RE = re.compile(
    r'^(?:@SerialName\("(?P<wire>[^"]+)"\)\s*)?(?:val|var)\s+(?P<name>[a-z][A-Za-z0-9]*)\s*:\s*(?P<type>[^=]+?)(?:\s*=\s*(?P<default>.+))?$'
)
KT_BALANCED_ARGS_RE = re.compile(r"\((?:[^()]|\([^()]*\))*\)")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def without_source_comments(source: str) -> str:
    return SOURCE_COMMENTS.sub(
        lambda match: "\n" * match[0].count("\n") if match["comment"] else match[0],
        source,
    )


def collapse_concatenated_literals(source: str) -> str:
    collapsed = source
    while True:
        updated = STRING_CONCAT.sub("", collapsed)
        if updated == collapsed:
            return collapsed
        collapsed = updated


def scan_android_source_violations(source: str, *, suffix: str, is_gateway: bool = False, is_readme: bool = False) -> list[str]:
    violations: list[str] = []
    if HARDCODED_CREDENTIAL.search(source) is not None:
        violations.append("Hardcoded credential")

    cleaned = source
    if suffix in {".kt", ".kts", ".java", ".gradle"}:
        cleaned = without_source_comments(cleaned)
    elif suffix == ".xml":
        cleaned = re.sub(r"<!--[\s\S]*?-->", "", cleaned)
    elif is_readme:
        cleaned = re.sub(
            r"^1\. \*\*严禁在 APK / 资源 / BuildConfig / 源码中写入 "
            r"`TEXTIN_APP_ID`、`TEXTIN_SECRET_CODE` 或直连 `api\.textin\.com`\*\*。$",
            "",
            cleaned,
            flags=re.MULTILINE,
        )

    if is_gateway:
        cleaned = re.sub(
            r'(?m)^[ \t]*require\(!normalized\.contains\("api\.textin\.com"\)\) \{[ \t]*$',
            "",
            cleaned,
            count=1,
        )

    normalized = collapse_concatenated_literals(cleaned)
    for label, pattern in (
        ("TextIn host", TEXTIN_HOST),
        ("TextIn credential identifier", TEXTIN_CREDENTIAL),
    ):
        if pattern.search(normalized) is not None:
            violations.append(label)
    return violations


def android_files() -> Iterator[Path]:
    for directory, subdirectories, filenames in os.walk(ANDROID):
        subdirectories[:] = [
            name for name in subdirectories if name not in {".gradle", ".idea", "build"}
        ]
        for filename in filenames:
            if filename != ".DS_Store":
                yield Path(directory) / filename


def module_bindings(tree: ast.AST) -> dict[str, str]:
    bindings: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                first = alias.name.split(".")[0]
                bindings[alias.asname or first] = alias.name if alias.asname else first
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                bindings[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return bindings


def canonicalize_python_type(annotation: ast.expr) -> tuple[str, bool]:
    text = ast.unparse(annotation)
    nullable = False
    if text.endswith(" | None"):
        nullable = True
        text = text[: -len(" | None")].strip()
    mapping = {
        "int": "int",
        "float": "float",
        "bool": "bool",
        "str": "str",
        "Literal['bearer']": "str",
        "AuthRole": "AuthRole",
        "AuthUserDTO": "AuthUserDTO",
        "tuple[str, ...]": "list[str]",
        "tuple[MistakeItemDTO, ...]": "list[MistakeItemDTO]",
        "PdfLayoutMode": "PdfLayoutMode",
        "ImageFormat": "ImageFormat",
        "NormalizedCropRect": "NormalizedCropRectDTO",
        "ClientUploadConstraintsDTO": "ClientUploadConstraintsDTO",
        "CoordinateSpaceDTO": "CoordinateSpaceDTO",
        "ManualFallbackDTO": "ManualFallbackDTO",
        "EraseTimingsDTO": "EraseTimingsDTO",
    }
    if text in mapping:
        return mapping[text], nullable
    raise ValueError(f"Unsupported Python DTO annotation: {text!r}")


def canonicalize_ts_type(raw_type: str) -> tuple[str, bool]:
    members = {member.strip() for member in raw_type.split("|")}
    nullable = "null" in members
    members.discard("null")
    if members == {"0", "90", "180", "270"}:
        return "right_angle_degrees", nullable
    if len(members) != 1:
        raise ValueError(f"Unsupported TypeScript DTO type: {raw_type!r}")
    text = members.pop()
    if text.startswith("readonly "):
        text = text[len("readonly ") :].strip()
    mapping = {
        "number": "number",
        "boolean": "bool",
        "string": "str",
        "'bearer'": "str",
        "AuthRole": "AuthRole",
        "AuthUserDTO": "AuthUserDTO",
        "ImageFormat[]": "list[ImageFormat]",
        "ImageFormat": "ImageFormat",
        "PdfLayoutMode": "PdfLayoutMode",
        "string[]": "list[str]",
        "MistakeItemDTO[]": "list[MistakeItemDTO]",
        "NormalizedOutputImageFormat[]": "list[ImageFormat]",
        "EraseMode[]": "list[EraseMode]",
        "BrushToolKind[]": "list[BrushToolKind]",
        "EraseMode": "EraseMode",
        "TaskStatus": "TaskStatus",
        "NormalizedCropRectDTO": "NormalizedCropRectDTO",
        "ClientUploadConstraintsDTO": "ClientUploadConstraintsDTO",
        "CoordinateSpaceDTO": "CoordinateSpaceDTO",
        "ManualFallbackDTO": "ManualFallbackDTO",
        "EraseTimingsDTO": "EraseTimingsDTO",
    }
    if text in mapping:
        return mapping[text], nullable
    raise ValueError(f"Unsupported TypeScript DTO type: {raw_type!r}")


def canonicalize_kotlin_type(raw_type: str) -> tuple[str, bool]:
    text = raw_type.strip()
    nullable = text.endswith("?")
    if nullable:
        text = text[:-1].strip()
    mapping = {
        "Int": "int",
        "Long": "int",
        "Float": "float",
        "Double": "float",
        "Boolean": "bool",
        "String": "str",
        "AuthRole": "AuthRole",
        "AuthUserDto": "AuthUserDTO",
        "EraseMode": "EraseMode",
        "TaskStatus": "TaskStatus",
        "List<ImageFormat>": "list[ImageFormat]",
        "ImageFormat": "ImageFormat",
        "PdfLayoutMode": "PdfLayoutMode",
        "List<String>": "list[str]",
        "List<MistakeItemDto>": "list[MistakeItemDTO]",
        "List<EraseMode>": "list[EraseMode]",
        "List<BrushToolKind>": "list[BrushToolKind]",
        "NormalizedCropRectDto": "NormalizedCropRectDTO",
        "ClientUploadConstraintsDto": "ClientUploadConstraintsDTO",
        "CoordinateSpaceDto": "CoordinateSpaceDTO",
        "ManualFallbackDto": "ManualFallbackDTO",
        "EraseTimingsDto": "EraseTimingsDTO",
    }
    if text in mapping:
        return mapping[text], nullable
    raise ValueError(f"Unsupported Kotlin DTO type: {raw_type!r}")


def parse_ts_dto_fields(body: str, dto_name: str) -> dict[str, tuple[str, bool, bool]]:
    fields: dict[str, tuple[str, bool, bool]] = {}
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = TS_FIELD_RE.fullmatch(line)
        if match is None:
            raise ValueError(f"Unparsed TypeScript field in {dto_name}DTO: {line!r}")
        name = match.group("name")
        if name in fields:
            raise ValueError(f"Duplicate TypeScript field {name!r} in {dto_name}DTO")
        field_type, nullable = canonicalize_ts_type(match.group("type"))
        fields[name] = field_type, nullable, match.group("opt") is not None
    if not fields:
        raise ValueError(f"Empty TypeScript DTO: {dto_name}DTO")
    return fields


def split_kotlin_dto_params(body: str) -> list[str]:
    sanitized = KT_BALANCED_ARGS_RE.sub("()", body)
    lines: list[str] = []
    paren_depth = 0
    current: list[str] = []
    for raw_line in sanitized.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        current.append(line)
        paren_depth += line.count("(") - line.count(")")
        if paren_depth <= 0:
            joined = " ".join(current).rstrip(",").strip()
            if joined:
                lines.append(joined)
            current = []
            paren_depth = 0
    if current:
        raise ValueError(f"Unbalanced Kotlin parameter declaration: {' '.join(current)!r}")
    return lines


def parse_kt_dto_fields(body: str, dto_name: str) -> dict[str, tuple[str, bool, str | None]]:
    fields: dict[str, tuple[str, bool, str | None]] = {}
    for entry in split_kotlin_dto_params(body):
        match = KT_FIELD_RE.fullmatch(entry)
        if match is None:
            raise ValueError(f"Unparsed Kotlin field in {dto_name}Dto: {entry!r}")
        wire_name = match.group("wire") or re.sub(
            r"(?<!^)(?=[A-Z])", "_", match.group("name")
        ).lower()
        if wire_name in fields:
            raise ValueError(f"Duplicate Kotlin field {wire_name!r} in {dto_name}Dto")
        fields[wire_name] = (*canonicalize_kotlin_type(match.group("type")), match.group("default"))
    if not fields:
        raise ValueError(f"Empty Kotlin DTO: {dto_name}Dto")
    return fields


def types_compatible(py_type: str, ts_type: str, kt_type: str) -> bool:
    if py_type != kt_type:
        return False
    if py_type == "int":
        return ts_type in {"number", "right_angle_degrees"}
    if py_type == "float":
        return ts_type == "number"
    return ts_type == py_type


def python_field_expected_type(dto_name: str, field_name: str, raw_py_type: str) -> str:
    overrides = {
        ("HealthStatus", "supported_modes"): "list[EraseMode]",
        ("ClientUploadConstraints", "accepted_input_formats"): "list[ImageFormat]",
        ("ClientUploadConstraints", "normalized_output_formats"): "list[ImageFormat]",
        ("ManualFallback", "supported_tools"): "list[BrushToolKind]",
        ("EraseResponse", "mode"): "EraseMode",
        ("EraseResponse", "status"): "TaskStatus",
    }
    return overrides.get((dto_name, field_name), raw_py_type)


class TestSecurityGuardrails(unittest.TestCase):
    def test_android_has_no_textin_endpoint_or_credentials(self) -> None:
        gateway = KOTLIN / "config/GatewayEndpointConfig.kt"
        for path in android_files():
            with self.subTest(path=path.relative_to(ROOT)):
                source = path.read_bytes().decode("utf-8", errors="replace")
                violations = scan_android_source_violations(
                    source,
                    suffix=path.suffix,
                    is_gateway=(path == gateway),
                    is_readme=(path == ANDROID / "README.md"),
                )
                self.assertEqual(
                    violations,
                    [],
                    f"Security violation(s) {violations} in {path.relative_to(ROOT)}",
                )

    def test_android_scanner_catches_evasion_patterns(self) -> None:
        cases = {
            "camelCase appId": 'val textInAppId = "fixture"',
            "trailing dot host": 'const val HOST = "https://api.textin.com."',
            "concatenated host": 'val url = "https://api." + "textin.com/ai"',
            "concatenated header": 'val hdr = "x-ti-" + "secret-code"',
        }
        for label, snippet in cases.items():
            with self.subTest(case=label):
                self.assertTrue(
                    scan_android_source_violations(snippet, suffix=".kt"),
                    f"Expected scanner to flag synthetic case: {label}",
                )

    def test_launcher_activity_is_fixed_portrait(self) -> None:
        android = "{http://schemas.android.com/apk/res/android}"
        manifest = ET.parse(ANDROID_MAIN / "AndroidManifest.xml").getroot()
        activities = {
            activity.get(f"{android}name"): activity
            for activity in manifest.findall("./application/activity")
        }
        launchers = []
        for component in manifest.findall("./application/*"):
            for intent in component.findall("intent-filter"):
                actions = {item.get(f"{android}name") for item in intent.findall("action")}
                categories = {item.get(f"{android}name") for item in intent.findall("category")}
                if (
                    "android.intent.action.MAIN" in actions
                    and "android.intent.category.LAUNCHER" in categories
                ):
                    target = "targetActivity" if component.tag == "activity-alias" else "name"
                    launchers.append(component.get(f"{android}{target}"))
        self.assertTrue(launchers, "No launcher activity found in AndroidManifest.xml")
        for name in launchers:
            with self.subTest(activity=name):
                self.assertIn(name, activities)
                self.assertEqual(activities[name].get(f"{android}screenOrientation"), "portrait")
                self.assertEqual(activities[name].get(f"{android}resizeableActivity"), "false")

    def test_backend_tests_do_not_invoke_live_http_clients(self) -> None:
        self_path = Path(__file__).resolve()
        for path in sorted((ROOT / "backend/tests").rglob("*.py")):
            tree = ast.parse(read(path), filename=str(path.relative_to(ROOT)))
            bindings = module_bindings(tree)
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    for item in node.body:
                        if (
                            path.resolve() == self_path
                            and isinstance(item, ast.FunctionDef)
                            and item.name == "test_runtime_offline_network_guard_blocks_live_endpoints"
                        ):
                            continue
                        self._assert_no_http_calls(item, bindings, path)
                else:
                    self._assert_no_http_calls(node, bindings, path)

    def _assert_no_http_calls(self, node: ast.AST, bindings: dict[str, str], path: Path) -> None:
        for child in ast.walk(node):
            if not isinstance(child, ast.Call):
                continue
            parts = ast.unparse(child.func).split(".")
            parts[0] = bindings.get(parts[0], parts[0])
            qualified = ".".join(parts)
            if qualified == "httpx.AsyncClient":
                keywords = {keyword.arg: keyword.value for keyword in child.keywords}
                transport = keywords.get("transport")
                if (
                    not child.args
                    and keywords.keys() <= {"transport", "base_url"}
                    and isinstance(transport, ast.Call)
                    and isinstance(transport.func, ast.Attribute)
                    and isinstance(transport.func.value, ast.Name)
                    and bindings.get(transport.func.value.id) == "httpx"
                    and transport.func.attr == "ASGITransport"
                ):
                    continue
            self.assertNotIn(
                qualified,
                FORBIDDEN_HTTP_CALLS,
                f"{path.relative_to(ROOT)}:{child.lineno} invokes HTTP client {qualified!r}. "
                "Automated tests must stay offline and use fake transports.",
            )

    def test_runtime_offline_network_guard_blocks_live_endpoints(self) -> None:
        with self.assertRaises(RuntimeError):
            urllib.request.urlopen(TextInSettings().endpoint, timeout=1)
        with self.assertRaises(RuntimeError):
            socket.create_connection(("api.textin.com", 443), timeout=1)

    def test_frontend_lib_excludes_dom(self) -> None:
        options = json.loads(read(FRONTEND / "tsconfig.json"))["compilerOptions"]
        self.assertFalse(
            any(re.fullmatch(r"dom(?:\..+)?", lib, re.IGNORECASE) for lib in options["lib"]),
            "frontend/tsconfig.json must stay free of DOM libraries",
        )

    def test_verify_script_is_executable(self) -> None:
        for name in ("verify.sh", "deploy_aliyun.sh"):
            script = ROOT / "scripts" / name
            self.assertTrue(script.is_file(), f"{name} is missing")
            self.assertTrue(os.access(script, os.X_OK), f"{name} must be executable")

    def test_container_context_excludes_sensitive_and_unneeded_files(self) -> None:
        patterns = set(read(ROOT / ".dockerignore").splitlines())
        required = {".env", ".env.*", "**/.env", "**/.env.*", ".venv/", "tmp/", "android/"}
        self.assertTrue(required <= patterns)
        self.assertFalse(any(pattern.startswith("!") for pattern in patterns))

    def test_container_runs_one_worker_as_non_root(self) -> None:
        dockerfile = read(ROOT / "Dockerfile")
        self.assertEqual(re.findall(r"(?m)^USER (.+)$", dockerfile), ["appuser"])
        command = json.loads(dockerfile.split("\nCMD ", 1)[1])
        self.assertEqual(command.count("--workers"), 1)
        self.assertEqual(command[command.index("--workers") + 1], "1")

    def test_deployment_files_have_no_embedded_credentials(self) -> None:
        deploy = ROOT / "deploy"
        template = deploy / ".env.production.example"
        secret_keys = r"TEXTIN_(?:APP_ID|SECRET_CODE)|GATEWAY_ACCESS_TOKEN|AUTH_JWT_SECRET"
        for env_template in (ROOT / ".env.example", template):
            with self.subTest(template=env_template):
                self.assertCountEqual(
                    re.findall(rf"(?m)^(?:{secret_keys})=.*$", read(env_template)),
                    ["TEXTIN_APP_ID=", "TEXTIN_SECRET_CODE=", "GATEWAY_ACCESS_TOKEN=",
                     "AUTH_JWT_SECRET="],
                )
        for path in deploy.rglob("*"):
            if path.is_file() and (not path.name.startswith(".env") or path == template):
                source = read(path)
                self.assertFalse(HARDCODED_CREDENTIAL.search(source), path.name)
                self.assertFalse(
                    re.search(rf"(?mi)^[ \t]*(?:{secret_keys})[ \t]*=[ \t]*[^\s\n]", source),
                    path.name,
                )


class TestCrossEndContracts(unittest.TestCase):
    def declaration(self, source: str, pattern: str, name: str) -> str:
        match = re.search(pattern, source, re.MULTILINE)
        if match is None:
            self.fail(f"Could not parse {name}")
        return match[1]

    def typescript_values(self, source: str, name: str) -> list[str]:
        union = self.declaration(source, rf"\btype\s+{name}\s*=\s*([^;]+);", name)
        values = [member.strip().strip("\"'") for member in union.strip().lstrip("|").split("|")]
        self.assertTrue(all(re.fullmatch(r"[a-z][a-z0-9_]*", value) for value in values), name)
        return values

    def kotlin_values(self, source: str, name: str, *, explicit: bool) -> list[str]:
        body = self.declaration(
            source, rf"\benum\s+class\s+{name}\b[^\n{{]*\{{([^}}]+)\}}", name,
        )
        values = []
        for line in body.splitlines():
            if not line.strip():
                continue
            pattern = r'\s*[A-Z][A-Z0-9_]*\("([^"]+)"(?:,\s*"[^"]+")*\),?\s*'
            if not explicit:
                pattern = r"\s*([A-Z][A-Z0-9_]*),?\s*"
            match = re.fullmatch(pattern, line)
            if match is None:
                self.fail(f"Could not parse Kotlin enum entry in {name}: {line!r}")
            values.append(match[1] if explicit else match[1].lower())
        self.assertTrue(values, name)
        return values

    def test_api_wire_enums_match_python_typescript_and_kotlin(self) -> None:
        python = ast.parse(read(BACKEND / "domain/enums.py"))
        classes = {node.name: node for node in python.body if isinstance(node, ast.ClassDef)}
        typescript = without_source_comments(
            read(FRONTEND / "src/contracts/erase-api.ts") + "\n"
            + read(FRONTEND / "src/contracts/mistake-api.ts")
        )
        kotlin = without_source_comments(
            read(KOTLIN / "model/EraseApiModels.kt") + "\n"
            + read(KOTLIN / "model/MistakeModels.kt")
        )
        for name in API_ENUMS:
            with self.subTest(enum=name):
                values = [
                    ast.literal_eval(node.value)
                    for node in classes[name].body
                    if isinstance(node, ast.Assign)
                ]
                self.assertTrue(values)
                self.assertCountEqual(self.typescript_values(typescript, name), values)
                self.assertCountEqual(self.kotlin_values(kotlin, name, explicit=True), values)

    def test_normalized_output_image_format_matches_across_ends(self) -> None:
        from paper_eraser.domain.enums import ImageFormat

        py_normalized = sorted(fmt.value for fmt in ImageFormat if fmt.is_normalized_output_format)
        typescript = without_source_comments(read(FRONTEND / "src/contracts/erase-api.ts"))
        ts_normalized = sorted(self.typescript_values(typescript, "NormalizedOutputImageFormat"))
        self.assertEqual(py_normalized, ["jpeg", "png"])
        self.assertEqual(ts_normalized, py_normalized)

        kt_api = without_source_comments(read(KOTLIN / "model/EraseApiModels.kt"))
        kt_default_match = re.search(
            r"val\s+normalizedOutputFormats\s*:\s*List<ImageFormat>\s*=\s*listOf\(([^)]+)\)",
            kt_api,
            re.DOTALL,
        )
        self.assertIsNotNone(kt_default_match)
        assert kt_default_match is not None
        kt_normalized = sorted(
            item.split(".")[-1].strip().lower()
            for item in kt_default_match[1].split(",")
            if item.strip()
        )
        self.assertEqual(kt_normalized, py_normalized)

        kt_editor = without_source_comments(read(KOTLIN / "model/EditorModels.kt"))
        self.assertRegex(
            kt_editor,
            r"require\(format == ImageFormat\.JPEG \|\| format == ImageFormat\.PNG\)",
        )

    def test_editor_enums_and_export_target_match_typescript_and_kotlin(self) -> None:
        typescript = without_source_comments(read(FRONTEND / "src/contracts/canvas-fallback.ts"))
        kotlin = without_source_comments(read(KOTLIN / "model/EditorModels.kt"))
        for name in EDITOR_ENUMS:
            with self.subTest(enum=name):
                self.assertCountEqual(
                    self.kotlin_values(kotlin, name, explicit=False),
                    self.typescript_values(typescript, name),
                )

        ts_targets = self.typescript_values(typescript, "ExportTarget")
        kt_targets = [
            entry.upper()
            for entry in self.kotlin_values(kotlin, "ExportTarget", explicit=False)
        ]
        self.assertCountEqual(ts_targets, list(EXPORT_TARGET_SEMANTIC_MAP.keys()))
        self.assertCountEqual(kt_targets, list(EXPORT_TARGET_SEMANTIC_MAP.values()))

    def test_api_dto_fields_and_types_match_python_typescript_and_kotlin(self) -> None:
        python = ast.parse(read(BACKEND / "api/schemas.py"))
        classes = {node.name: node for node in python.body if isinstance(node, ast.ClassDef)}
        models = ast.parse(read(BACKEND / "domain/models.py"))
        domain_dtos = ("NormalizedCropRect", "PreprocessOptions")
        classes.update({
            f"{node.name}DTO": node
            for node in models.body
            if isinstance(node, ast.ClassDef) and node.name in domain_dtos
        })
        typescript = without_source_comments(
            read(FRONTEND / "src/contracts/erase-api.ts") + "\n"
            + read(FRONTEND / "src/contracts/mistake-api.ts")
        )
        kotlin = without_source_comments(
            read(KOTLIN / "model/EraseApiModels.kt") + "\n"
            + read(KOTLIN / "model/MistakeModels.kt")
        )
        ts_optional_fields = {
            ("ApiError", "provider_request_id"),
            ("InviteLoginRequest", "device_label"),
            ("PreprocessOptions", "max_long_edge_px"),
            ("PreprocessOptions", "manual_rotation_degrees"),
            ("PreprocessOptions", "manual_crop_rect"),
        }

        for name in (*API_DTOS, *domain_dtos, *MISTAKE_DTOS):
            with self.subTest(dto=name):
                ts_body = self.declaration(
                    typescript, rf"\binterface\s+{name}DTO\s*\{{([^}}]+)\}}", name,
                )
                ts_fields = parse_ts_dto_fields(ts_body, name)

                kt_body = self.declaration(
                    kotlin, rf"\bdata\s+class\s+{name}Dto\s*\(([\s\S]*?)^\)", name,
                )
                kt_fields = parse_kt_dto_fields(kt_body, name)

                py_fields = {
                    node.target.id: (*canonicalize_python_type(node.annotation), node.value is not None)
                    for node in classes[f"{name}DTO"].body
                    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                }

                if name == "PreprocessOptions":
                    for field_name in ("max_payload_bytes", "target_format", "jpeg_quality"):
                        py_fields.pop(field_name, None)  # Backend-only configuration
                self.assertEqual(kt_fields.keys(), py_fields.keys())
                self.assertEqual(ts_fields.keys(), py_fields.keys())

                for field_name, (ts_type, ts_nullable, ts_optional) in ts_fields.items():
                    kt_type, kt_nullable, kt_default = kt_fields[field_name]
                    py_raw_type, py_nullable, py_optional = py_fields[field_name]
                    py_type = python_field_expected_type(name, field_name, py_raw_type)

                    self.assertTrue(
                        types_compatible(py_type, ts_type, kt_type),
                        f"Type mismatch in {name}.{field_name}: "
                        f"py={py_type}, ts={ts_type}, kt={kt_type}",
                    )
                    if name == "PreprocessOptions" and field_name == "manual_rotation_degrees":
                        self.assertEqual(ts_type, "right_angle_degrees")
                    if name in MISTAKE_DTOS:
                        self.assertEqual(kt_default, "null" if py_optional else None)
                    self.assertEqual(
                        ts_optional,
                        py_optional if name in MISTAKE_DTOS else (name, field_name) in ts_optional_fields,
                        f"TypeScript optionality mismatch in {name}.{field_name}",
                    )
                    if name == "PreprocessOptions" and field_name == "max_long_edge_px":
                        # Kotlin uses null and TypeScript uses omission for the domain default.
                        self.assertEqual((ts_nullable, kt_nullable, py_nullable), (False, True, False))
                    else:
                        self.assertEqual(
                            (ts_nullable, kt_nullable),
                            (py_nullable, py_nullable),
                            f"Nullability mismatch in {name}.{field_name}",
                        )

    def test_dto_parsers_reject_inline_extra_and_type_drift(self) -> None:
        with self.assertRaises(ValueError):
            parse_ts_dto_fields("  readonly task_id: string; extra: number;", "Fake")
        kt_fields = parse_kt_dto_fields("  val taskId: Long,", "Fake")
        self.assertFalse(types_compatible("str", "str", kt_fields["task_id"][0]))


if __name__ == "__main__":
    unittest.main()
