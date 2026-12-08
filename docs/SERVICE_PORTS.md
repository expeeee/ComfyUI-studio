# Home-Server Service & Port Routing Guide

Updated: 2026-12-07

## Quick Health Check
Run this anytime to verify all active ports, APIs, and Docker containers:
```bash
python3 /Fast/AI/ComfyUI/studio/scripts/check_services.py
```

---

## 1. Active Services (Ports, Start/Restart & Check Commands)

### Core & Proxies
| Service | Port | How to Start / Restart | How to Check |
| --- | --- | --- | --- |
| **Home-Server (Next.js)** | `3000` | `cd /Fast/AI/devel/Home-Server && sudo npm run build && sudo systemctl restart home-server.service` | `systemctl status home-server.service` / `curl -I http://127.0.0.1:3000` |
| **Media Studio** | `8012` | `sudo systemctl restart media-studio.service` | `systemctl status media-studio.service` |
| **go-IPTV** | `5000` | `sudo systemctl restart go-iptv.service` | `systemctl status go-iptv.service` / `curl -I http://127.0.0.1:5000` |
| **Gluetun VPN (PIA)** | `8003` | `docker restart gluetun` | `curl -s http://127.0.0.1:8003/v1/vpn/status` & `curl -s http://127.0.0.1:8003/v1/publicip/ip` |

### AI & Creative Suite
| Service | Port | How to Start / Restart | How to Check |
| --- | --- | --- | --- |
| **ComfyUI** | `8188` | `sudo systemctl restart comfyui.service` | `systemctl status comfyui.service` / `curl -s http://127.0.0.1:8188/system_stats` |
| **ComfyUI Studio** | `8190` | `systemctl --user restart comfyui-studio.service` (or `/Fast/AI/ComfyUI/studio/start.sh`) | `curl -s http://127.0.0.1:8190/api/health` |
| **Strata AI** | `9099` | `systemctl --user start strata.service` *(uses `~/.local/state/strata/launch/balanced-128k.json`)* or `strata launch` | `systemctl --user status strata.service` / `curl -s -H "Authorization: Bearer $STRATA_API_KEY" http://127.0.0.1:9099/v1/models` |
| **Lemonade Server** | `13305` | `sudo systemctl restart lemond.service` | `systemctl status lemond.service` / `curl -s http://127.0.0.1:13305/v1/models` |
| **Ollama** | `11434` | `sudo systemctl restart ollama` | `curl -s http://127.0.0.1:11434/api/tags` |
| **Hermes WebUI** | `8000` | `sudo systemctl restart hermes-webui.service` | `systemctl status hermes-webui.service` |
| **ArtCraft-2 Studio** | `5173` | Start Vite dev server in `/Fast/AI/devel/Artcraft-2` | `curl -I http://127.0.0.1:5173` |
| **AnythingLLM** | `3001` | `docker restart anythingllm` | `docker ps --filter name=anythingllm` / `curl -I http://127.0.0.1:3001` |

### Media & Assemblrr Stack
| Service | Port | How to Start / Restart | How to Check |
| --- | --- | --- | --- |
| **NuvioArr** | `6262` | Host service | `curl -I http://127.0.0.1:6262` |
| **Seerr** | `5055` | `docker restart seerr seerr-gateway` | `curl -I http://127.0.0.1:5055` |
| **Sonarr** | `8989` | `docker restart sonarr` | `curl -I http://127.0.0.1:8989` |
| **Radarr** | `7878` | `docker restart radarr` | `curl -I http://127.0.0.1:7878` |
| **Prowlarr** | `9696` | `docker restart prowlarr` | `curl -I http://127.0.0.1:9696` |
| **Bazarr** | `6767` | `docker restart bazarr` | `curl -I http://127.0.0.1:6767` |
| **qBittorrent (via Gluetun)** | `8081` | `docker restart qbittorrent` | `curl -I http://127.0.0.1:8081` |
| **SABnzbd** | `8282` | `docker restart sabnzbd` | `curl -I http://127.0.0.1:8282` |
| **Stremio** | `8100` | `docker restart stremio` | `curl -I http://127.0.0.1:8100` |

### Other Web Apps
| Service | Port | How to Start / Restart | How to Check |
| --- | --- | --- | --- |
| **BookOrbit** | `3050` | `docker restart bookorbit` | `curl -I http://127.0.0.1:3050` |
| **TapMap** | `8085` | `docker restart tapmap` | `curl -I http://127.0.0.1:8085` |
| **Chapter** | `3010` | `docker restart chapter-caddy-1 chapter-server-1 chapter-web-1` | `curl -I http://127.0.0.1:3010` |
| **ActualBudget** | `15006` | `docker restart actualbudget` | `curl -I http://127.0.0.1:15006` |

---

## 2. Intentionally Disabled Services
These containers were stopped and set to `--restart=no`, and removed from the Home-Server UI (`apps/page.tsx`, `assemblrr/page.tsx`):
- **Jellyfin** (`jellyfin`, `:8096`) — re-enable anytime with `docker update --restart=unless-stopped jellyfin && docker start jellyfin`
- **OpenShorts** (`openshorts-frontend-1`, `openshorts-backend-1`, `openshorts-renderer-1`, `:5175`)
- **Chapter Kokoro TTS** (`chapter-kokoro-1`)
