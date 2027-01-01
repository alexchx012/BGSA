from pathlib import Path

import pytest

from scripts.build_windows_client import validated_service_url, verify_bundle


@pytest.mark.parametrize(
    "service_url",
    [
        "http://bgsa.example.com",
        "https://localhost",
        "https://bgsa.example.com/api",
        "https://user:password@bgsa.example.com",
        "https://bgsa.example.com?token=value",
    ],
)
def test_windows_package_rejects_non_fixed_or_insecure_service_urls(service_url):
    with pytest.raises(ValueError):
        validated_service_url(service_url)


def test_windows_package_normalizes_https_origin():
    assert validated_service_url(" https://bgsa.example.com/ ") == "https://bgsa.example.com"


def test_windows_package_checks_native_qt_files_and_rejects_secrets(tmp_path: Path):
    (tmp_path / "BGSA.exe").write_bytes(b"executable")
    (tmp_path / "bgsa-service-config.json").write_text(
        '{"service_url":"https://bgsa.example.com","version":"0.1.0"}',
        encoding="utf-8",
    )
    (tmp_path / "shiboken6.abi3.pyd").write_bytes(b"extension")
    (tmp_path / "_fluentqt.abi3.pyd").write_bytes(b"fluentqt-extension")
    (tmp_path / "PySide6" / "plugins" / "platforms").mkdir(parents=True)
    (tmp_path / "PySide6" / "plugins" / "platforms" / "qwindows.dll").write_bytes(b"plugin")
    (tmp_path / "cacert.pem").write_bytes(b"-----BEGIN CERTIFICATE-----\npublic root\n")

    verify_bundle(tmp_path)

    (tmp_path / "_fluentqt.abi3.pyd").unlink()
    with pytest.raises(ValueError, match="Fluent-Qt"):
        verify_bundle(tmp_path)
    (tmp_path / "_fluentqt.abi3.pyd").write_bytes(b"fluentqt-extension")

    (tmp_path / "private.pem").write_bytes(b"-----BEGIN PRIVATE KEY-----\nsecret\n")
    with pytest.raises(ValueError, match="Private key"):
        verify_bundle(tmp_path)

    (tmp_path / "private.pem").unlink()
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=never-package-this", encoding="utf-8")
    with pytest.raises(ValueError, match="Sensitive file"):
        verify_bundle(tmp_path)
