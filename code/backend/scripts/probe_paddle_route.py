"""Pinned SSH route probe; sends only GET /health and GET /openapi.json."""
import argparse
import base64
import hashlib
import hmac
import json
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

import httpx
try:
    from parser_tunnel import OcrTunnel
except ModuleNotFoundError:
    from scripts.parser_tunnel import OcrTunnel
from scripts.preflight_parser_config import _read_env_file, inspect_ssh_config


def inspect_http_contract(client, base_url):
    health = client.get(base_url.rstrip("/") + "/health")
    openapi = client.get(base_url.rstrip("/") + "/openapi.json")
    openapi_data = openapi.json() if openapi.status_code == 200 else {}
    analyze = openapi_data.get("paths", {}).get("/analyze", {}) if isinstance(openapi_data, dict) else {}
    return {
        "health_status": health.status_code,
        "openapi_status": openapi.status_code,
        "analyze_path_present": isinstance(analyze, dict) and "post" in analyze,
    }


def _fingerprint(key):
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def probe(args):
    ssh_config = inspect_ssh_config(
        args.ssh_config_env,
        args.expected_ssh_host,
        args.expected_ssh_port,
        args.expected_host_key_sha256,
    )
    report = {
        "schema": "paddle-route-probe/1.0",
        "ssh_pin_matches_local_trusted_reference": ssh_config["host_key_pin_matches_trusted_reference"],
        "ssh_pin_verified_against_live_host": False,
        "resource_host_and_port_match": ssh_config["resource_host_matches_expected"] and ssh_config["resource_port_matches_expected"],
        "direct_tcpip_destination": "127.0.0.1:7888",
        "http_path": "/analyze",
        "http_get": {"health_status": None, "openapi_status": None, "analyze_path_present": False},
        "ocr_post_requests": 0,
        "business_files_opened": 0,
        "model_requests": 0,
    }
    if not all(ssh_config.values()):
        report["status"] = "blocked_local_config"
        return report

    env = _read_env_file(args.ssh_config_env)
    tunnel = None
    try:
        tunnel = OcrTunnel(env["RAG_SSH_RESOURCE_FILE"], env["RAG_SSH_HOST_KEY_SHA256"], remote_port=7888)
        transport = tunnel.client.get_transport()
        actual_pin = _fingerprint(transport.get_remote_server_key())
        report["ssh_pin_verified_against_live_host"] = hmac.compare_digest(
            actual_pin, args.expected_host_key_sha256,
        )
        if not report["ssh_pin_verified_against_live_host"]:
            report["status"] = "blocked_live_host_key_mismatch"
            return report

        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client:
            report["http_get"] = inspect_http_contract(client, tunnel.url)
        route_ok = (
            report["http_get"]["health_status"] == 200
            and report["http_get"]["openapi_status"] == 200
            and report["http_get"]["analyze_path_present"]
        )
        report["status"] = "live_read_only_probe_passed" if route_ok else "live_read_only_probe_failed"
    except Exception as exc:
        report["status"] = "ssh_or_http_error"
        report["error_code"] = "SSH_HOST_KEY_MISMATCH" if "SSH_HOST_KEY_MISMATCH" in str(exc) else "ROUTE_PROBE_FAILED"
    finally:
        if tunnel:
            tunnel.close()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ssh-config-env", required=True)
    parser.add_argument("--expected-ssh-host", required=True)
    parser.add_argument("--expected-ssh-port", type=int, default=22)
    parser.add_argument("--expected-host-key-sha256", required=True)
    args = parser.parse_args()
    report = probe(args)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["status"] == "live_read_only_probe_passed" else 2)


if __name__ == "__main__":
    main()
