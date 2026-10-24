"""Offline-only parser configuration check. Never connects to SSH, OCR, or models."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.parsing.config import ParserSettings


VISION_KEYS = (
    "PARSER_VISION_BASE_URL",
    "PARSER_VISION_API_KEY",
    "PARSER_VISION_MODEL",
)
RESOURCE_KEYS = ("公网IP", "SSH端口", "用户名", "root初始密码")
HOST_KEY_PATTERN = re.compile(r"^SHA256:[A-Za-z0-9+/]{43}$")


def _read_env_file(path):
    values = {}
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def _read_resource(path):
    values = {}
    for key, value in re.findall(
        r"(?m)^([^\n:=：]+)[:=：]\s*(.*)$",
        Path(path).read_text(encoding="utf-8-sig"),
    ):
        values[key.strip()] = value.strip()
    return values


def inspect_ssh_config(config_path, expected_host, expected_port, expected_pin):
    result = {
        "config_file_present": False,
        "resource_file_present": False,
        "resource_fields_present": False,
        "resource_host_matches_expected": False,
        "resource_port_matches_expected": False,
        "host_key_pin_present": False,
        "host_key_pin_format_valid": False,
        "host_key_pin_matches_trusted_reference": False,
    }
    config_file = Path(config_path)
    if not config_file.is_file():
        return result
    result["config_file_present"] = True

    try:
        env = _read_env_file(config_file)
    except (OSError, UnicodeError):
        return result
    pin = env.get("RAG_SSH_HOST_KEY_SHA256", "")
    result["host_key_pin_present"] = bool(pin)
    result["host_key_pin_format_valid"] = bool(HOST_KEY_PATTERN.fullmatch(pin))
    result["host_key_pin_matches_trusted_reference"] = bool(
        result["host_key_pin_format_valid"]
        and HOST_KEY_PATTERN.fullmatch(expected_pin or "")
        and pin == expected_pin
    )

    resource_name = env.get("RAG_SSH_RESOURCE_FILE", "")
    if not resource_name:
        return result
    resource_file = Path(resource_name)
    if not resource_file.is_absolute():
        resource_file = Path.cwd() / resource_file
    if not resource_file.is_file():
        return result
    result["resource_file_present"] = True
    try:
        resource = _read_resource(resource_file)
    except (OSError, UnicodeError):
        return result

    result["resource_fields_present"] = all(resource.get(key) for key in RESOURCE_KEYS)
    result["resource_host_matches_expected"] = resource.get("公网IP") == expected_host
    try:
        result["resource_port_matches_expected"] = int(resource.get("SSH端口", "")) == int(expected_port)
    except (TypeError, ValueError):
        result["resource_port_matches_expected"] = False
    return result


def inspect_process_settings(settings=None, environ=None):
    env = os.environ if environ is None else environ
    presence = {key: bool(str(env.get(key, "")).strip()) for key in VISION_KEYS}
    settings = settings or ParserSettings(_env_file=None)
    effective = bool(
        settings.vision_base_url.strip()
        and settings.vision_api_key.get_secret_value().strip()
        and settings.vision_model.strip()
    )
    textin_credentials = bool(
        str(env.get("TEXTIN_APP_ID", "")).strip() and str(env.get("TEXTIN_SECRET_CODE", "")).strip()
    )
    provider = settings.ocr_provider
    # TextIn has no Paddle fallback for an authorization failure, so selecting it
    # without a declared data-processing authorization makes every page fail.
    if provider == "textin":
        provider_ready = settings.textin_upload_authorized and textin_credentials
        blocker = (
            "TEXTIN_UPLOAD_NOT_AUTHORIZED" if not settings.textin_upload_authorized
            else "TEXTIN_CREDENTIALS_MISSING" if not textin_credentials
            else None
        )
    else:
        provider_ready = bool(settings.ocr_base_url.strip())
        blocker = None if provider_ready else "PADDLE_BASE_URL_MISSING"
    return {
        "process_variables_present": presence,
        "effective_vision_config_complete": effective,
        "image_input_enabled": settings.vision_image_enabled,
        "ocr_provider": provider,
        "textin_upload_authorized": settings.textin_upload_authorized,
        "textin_credentials_present": textin_credentials,
        "ocr_provider_ready": provider_ready,
        "ocr_provider_blocker": blocker,
    }


def build_report(args):
    ssh = inspect_ssh_config(
        args.ssh_config_env,
        args.expected_ssh_host,
        args.expected_ssh_port,
        args.expected_host_key_sha256,
    )
    semantic = inspect_process_settings()
    # The pinned SSH route only carries the Paddle transport; TextIn never uses it.
    transport_ready = all(ssh.values()) if semantic["ocr_provider"] == "paddle" else True
    ready = (
        semantic["effective_vision_config_complete"]
        and semantic["ocr_provider_ready"]
        and transport_ready
    )
    return {
        "schema": "parser-config-preflight/1.0",
        "status": "local_preflight_passed" if ready else "blocked",
        "network_attempts": 0,
        "business_documents_opened": 0,
        "semantic_config": semantic,
        "ssh_config": ssh,
        "static_route": {
            "selected_provider": semantic["ocr_provider"],
            "ocr_provider": "TextIn xParse SDK" if semantic["ocr_provider"] == "textin" else "PaddleOCR",
            "ssh_transport": "direct-tcpip",
            "ssh_destination": "127.0.0.1:7888",
            "http_path": "/analyze",
        },
        "note": "A ready result checks local configuration only; it does not verify a live server key or send OCR/model requests.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ssh-config-env", required=True)
    parser.add_argument("--expected-ssh-host", required=True)
    parser.add_argument("--expected-ssh-port", type=int, default=22)
    parser.add_argument("--expected-host-key-sha256", required=True)
    args = parser.parse_args()

    report = build_report(args)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["status"] == "local_preflight_passed" else 2)


if __name__ == "__main__":
    main()
