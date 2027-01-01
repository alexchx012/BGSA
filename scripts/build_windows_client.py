"""Build, inspect, smoke-test, and zip the Windows one-folder client."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / "packaging" / "windows" / "bgsa-workbench.spec"
REQUIRED_NATIVE_MARKERS = ("qwindows.dll",)
FORBIDDEN_NAMES = {".env", "bgsa.db", "credentials.json"}
PRIVATE_KEY_MARKERS = (
    b"-----BEGIN PRIVATE KEY-----",
    b"-----BEGIN RSA PRIVATE KEY-----",
    b"-----BEGIN EC PRIVATE KEY-----",
    b"-----BEGIN OPENSSH PRIVATE KEY-----",
    b"-----BEGIN ENCRYPTED PRIVATE KEY-----",
)


def validated_service_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError("BGSA_SERVICE_URL must be an HTTPS origin without credentials or a path")
    if parsed.hostname.lower() in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("BGSA_SERVICE_URL must use the deployed HTTPS hostname")
    return f"https://{parsed.netloc}"


def release_version() -> str:
    with (ROOT / "pyproject.toml").open("rb") as project_file:
        version = tomllib.load(project_file)["project"]["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError(f"Expected a numeric release version, got {version!r}")
    return version


def verify_bundle(
    bundle_dir: Path,
    expected_service_url: str | None = None,
    expected_version: str | None = None,
) -> None:
    paths = [path for path in bundle_dir.rglob("*") if path.is_file()]
    for path in paths:
        name = path.name.lower()
        if name in FORBIDDEN_NAMES or name.startswith(".env."):
            raise ValueError(f"Sensitive file found in client bundle: {path.relative_to(bundle_dir)}")
        if path.suffix.lower() in {".key", ".p12", ".pfx"}:
            raise ValueError(f"Private key file found in client bundle: {path.relative_to(bundle_dir)}")
        if path.suffix.lower() == ".pem":
            contents = path.read_bytes()
            if any(marker in contents for marker in PRIVATE_KEY_MARKERS):
                raise ValueError(
                    f"Private key material found in client bundle: {path.relative_to(bundle_dir)}"
                )

    executable = bundle_dir / "BGSA.exe"
    if not executable.is_file():
        raise ValueError("PyInstaller executable is missing")
    config_paths = [path for path in paths if path.name == "bgsa-service-config.json"]
    if len(config_paths) != 1:
        raise ValueError("The packaged client configuration is missing or duplicated")
    try:
        config = json.loads(config_paths[0].read_text(encoding="utf-8"))
        service_url = validated_service_url(config["service_url"])
        version = config["version"]
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise ValueError("The packaged client configuration is missing or invalid") from error
    if expected_service_url is not None and service_url != expected_service_url:
        raise ValueError("The packaged service URL does not match the build configuration")
    if expected_version is not None and version != expected_version:
        raise ValueError("The packaged client version does not match the project version")
    if not any(path.suffix.lower() == ".pyd" for path in paths):
        raise ValueError("The client bundle contains no Python extension modules")
    if not any(path.name.lower() == marker for marker in REQUIRED_NATIVE_MARKERS for path in paths):
        raise ValueError("The Qt Windows platform plugin was not bundled")
    if not any("shiboken6" in path.name.lower() and path.suffix.lower() in {".pyd", ".dll"} for path in paths):
        raise ValueError("The Shiboken6 native extension was not bundled")
    if not any("fluentqt" in path.name.lower() and path.suffix.lower() in {".pyd", ".dll"} for path in paths):
        raise ValueError("The Fluent-Qt native extension was not bundled")


def build(output_dir: Path) -> Path:
    if os.name != "nt" or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise RuntimeError("Build this release on Windows x64 to produce a Windows x64 package")
    if sys.version_info[:2] != (3, 13):
        raise RuntimeError("The Windows client must be built with CPython 3.13")

    service_url = validated_service_url(os.environ.get("BGSA_SERVICE_URL", ""))
    version = release_version()
    build_dir = ROOT / "build" / "windows-client"
    bundle_name = f"BGSA-Workbench-v{version}"
    bundle_dir = output_dir / bundle_name
    zip_path = output_dir / f"{bundle_name}-windows-x64.zip"
    config_path = build_dir / "bgsa-service-config.json"

    if not importlib.util.find_spec("PyInstaller"):
        raise RuntimeError("PyInstaller is not installed. Run: uv sync --extra build")
    build_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(bundle_dir, ignore_errors=True)
    zip_path.unlink(missing_ok=True)
    config_path.write_text(
        json.dumps({"service_url": service_url, "version": version}, ensure_ascii=False),
        encoding="utf-8",
    )

    environment = os.environ.copy()
    environment["BGSA_BUILD_CONFIG"] = str(config_path)
    environment["BGSA_CLIENT_VERSION"] = version
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--distpath",
            str(output_dir),
            "--workpath",
            str(build_dir / "pyinstaller"),
            str(SPEC_PATH),
        ],
        cwd=ROOT,
        env=environment,
        check=True,
    )

    verify_bundle(bundle_dir, service_url, version)
    subprocess.run([str(bundle_dir / "BGSA.exe"), "--smoke-test"], check=True, timeout=45)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(bundle_dir.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(output_dir))
    return zip_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    arguments = parser.parse_args()
    try:
        result = build(arguments.output_dir.resolve())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))
    print(f"Built {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
