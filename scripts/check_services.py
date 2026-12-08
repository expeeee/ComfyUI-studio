#!/usr/bin/env python3
"""Audit all active Home-Server apps, AI engines, proxy backends, and Docker containers."""

from __future__ import annotations

import argparse
import json
import subprocess
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass


@dataclass
class ServiceSpec:
    name: str
    category: str
    url: str
    expected_port: int
    manager: str
    auth_ok: bool = False
    notes: str = ""


DISABLED_CONTAINERS = {
    "jellyfin",
    "openshorts-frontend-1",
    "openshorts-backend-1",
    "openshorts-renderer-1",
    "chapter-kokoro-1",
}

SERVICES: list[ServiceSpec] = [
    # Core Home-Server & Internal Proxies
    ServiceSpec("Home-Server (Next.js)", "Core", "http://127.0.0.1:3000/", 3000, "systemd: home-server.service"),
    ServiceSpec("Media Studio", "Core", "http://127.0.0.1:8012/", 8012, "systemd: media-studio.service", auth_ok=True, notes="Proxied at /api/media/*"),
    ServiceSpec("go-IPTV", "Core", "http://127.0.0.1:5000/", 5000, "systemd: go-iptv.service", notes="Proxied at /api/iptv/*"),
    ServiceSpec("Gluetun VPN API", "Core", "http://127.0.0.1:8003/v1/vpn/status", 8003, "docker: gluetun", notes="Used by /api/vpn/route.ts"),

    # AI & Creative Suite
    ServiceSpec("ComfyUI", "AI", "http://127.0.0.1:8188/system_stats", 8188, "systemd: comfyui.service"),
    ServiceSpec("ComfyUI Studio", "AI", "http://127.0.0.1:8190/api/health", 8190, "user systemd: comfyui-studio.service / start.sh"),
    ServiceSpec("Strata AI", "AI", "http://127.0.0.1:9099/v1/models", 9099, "user systemd: strata.service / strata launch", auth_ok=True, notes="Linked at :9099"),
    ServiceSpec("Lemonade Server", "AI", "http://127.0.0.1:13305/v1/models", 13305, "systemd: lemond.service"),
    ServiceSpec("Ollama", "AI", "http://127.0.0.1:11434/api/tags", 11434, "host service"),
    ServiceSpec("Hermes WebUI", "AI", "http://127.0.0.1:8000/v1/models", 8000, "systemd: hermes-webui.service", auth_ok=True),
    ServiceSpec("ArtCraft-2 Studio", "AI", "http://127.0.0.1:5173/", 5173, "host (Vite)"),
    ServiceSpec("AnythingLLM", "AI", "http://127.0.0.1:3001/", 3001, "docker: anythingllm"),

    # Media & Assemblrr Stack
    ServiceSpec("NuvioArr", "Media", "http://127.0.0.1:6262/", 6262, "host service"),
    ServiceSpec("Seerr", "Media", "http://127.0.0.1:5055/", 5055, "docker: seerr-gateway"),
    ServiceSpec("Sonarr", "Media", "http://127.0.0.1:8989/", 8989, "docker: sonarr"),
    ServiceSpec("Radarr", "Media", "http://127.0.0.1:7878/", 7878, "docker: radarr"),
    ServiceSpec("Prowlarr", "Media", "http://127.0.0.1:9696/", 9696, "docker: prowlarr"),
    ServiceSpec("Bazarr", "Media", "http://127.0.0.1:6767/", 6767, "docker: bazarr"),
    ServiceSpec("qBittorrent (VPN)", "Media", "http://127.0.0.1:8081/", 8081, "docker: gluetun"),
    ServiceSpec("SABnzbd", "Media", "http://127.0.0.1:8282/", 8282, "docker: sabnzbd"),
    ServiceSpec("Stremio", "Media", "http://127.0.0.1:8100/", 8100, "docker: stremio"),

    # Other Web Apps
    ServiceSpec("BookOrbit", "Apps", "http://127.0.0.1:3050/", 3050, "docker: bookorbit"),
    ServiceSpec("TapMap", "Apps", "http://127.0.0.1:8085/", 8085, "docker: tapmap"),
    ServiceSpec("Chapter", "Apps", "http://127.0.0.1:3010/", 3010, "docker: chapter-caddy-1"),
    ServiceSpec("ActualBudget", "Apps", "http://127.0.0.1:15006/", 15006, "docker: actualbudget"),
]


def check_http(spec: ServiceSpec) -> dict:
    status = "DOWN"
    code: int | None = None
    detail = ""
    try:
        req = urllib.request.Request(spec.url, method="GET")
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            code = resp.status
            status = "OK"
    except urllib.error.HTTPError as exc:
        code = exc.code
        if spec.auth_ok and exc.code in (401, 403, 404):
            status = "OK (Auth/API)"
        else:
            status = f"HTTP {exc.code}"
    except Exception as exc:
        detail = type(exc).__name__

    return {**asdict(spec), "status": status, "http_code": code, "detail": detail}


def check_docker_issues() -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    try:
        out = subprocess.check_output(
            ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Status}}"],
            text=True,
            timeout=5,
        )
    except Exception as exc:
        return [{"container": "docker", "status": f"unavailable ({exc})"}]

    for line in out.strip().splitlines():
        if "\t" not in line:
            continue
        name, st = line.split("\t", 1)
        if name in DISABLED_CONTAINERS or "legacy" in name:
            continue
        low = st.lower()
        if "restarting" in low or "exited" in low:
            issues.append({"container": name, "status": st})
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description="Check all active Home-Server services and ports.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args()

    results = [check_http(s) for s in SERVICES]
    docker_issues = check_docker_issues()

    if args.json:
        print(json.dumps({"services": results, "docker_issues": docker_issues}, indent=2))
    else:
        print(f"{'STATUS':<16} {'PORT':<6} {'SERVICE':<24} {'MANAGER':<40} {'NOTES'}")
        print("-" * 115)
        for r in results:
            print(
                f"{r['status']:<16} {r['expected_port']:<6} {r['name']:<24} "
                f"{r['manager']:<40} {r['notes'] or r['detail']}"
            )
        if docker_issues:
            print("\nDocker Containers Needing Attention:")
            for item in docker_issues:
                print(f"  - {item['container']}: {item['status']}")

    has_down = any(r["status"] == "DOWN" for r in results)
    return 1 if has_down or docker_issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
