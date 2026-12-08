from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from dotenv import load_dotenv

STUDIO_ROOT = Path(__file__).resolve().parents[2]

# Automatically load .env if present
if (STUDIO_ROOT / ".env").is_file():
    load_dotenv(STUDIO_ROOT / ".env")
else:
    load_dotenv()


def derive_ws_url(http_url: str) -> str:
    url = http_url.rstrip("/")
    if url.startswith("https://"):
        return "wss://" + url[8:] + "/ws"
    elif url.startswith("http://"):
        return "ws://" + url[7:] + "/ws"
    return f"ws://{url}/ws"


@dataclass
class Settings:
    host: str = os.environ.get("STUDIO_HOST", "0.0.0.0")
    port: int = int(os.environ.get("STUDIO_PORT", "8190"))

    comfyui_base_url: str = os.environ.get("STUDIO_COMFYUI_URL", "http://127.0.0.1:8188")
    comfyui_ws_url: str = os.environ.get("STUDIO_COMFYUI_WS_URL") or derive_ws_url(
        os.environ.get("STUDIO_COMFYUI_URL", "http://127.0.0.1:8188")
    )

    comfyui_site_packages: Path = Path(
        os.environ.get(
            "STUDIO_COMFYUI_SITE_PACKAGES",
            "/opt/comfyui/venv/lib/python3.12/site-packages",
        )
    )
    comfyui_root: Path = Path(os.environ.get("STUDIO_COMFYUI_ROOT", "/opt/comfyui/ComfyUI"))
    models_root: Path = Path(os.environ.get("STUDIO_MODELS_ROOT", "/Beta/ComfyUI/models"))
    data_dir: Path = Path(os.environ.get("STUDIO_DATA_DIR", str(STUDIO_ROOT / "data")))
    frontend_dist_dir: Path = Path(
        os.environ.get("STUDIO_FRONTEND_DIST_DIR", str(STUDIO_ROOT / "frontend" / "dist"))
    )

    default_segment_seconds: int = int(os.environ.get("STUDIO_DEFAULT_SEGMENT_SECONDS", "10"))
    cors_origins: list[str] = field(
        default_factory=lambda: [
            o.strip()
            for o in os.environ.get("STUDIO_CORS_ORIGINS", "*").split(",")
            if o.strip()
        ]
    )

    hf_token: str | None = os.environ.get("HF_TOKEN")
    civitai_token: str | None = os.environ.get("CIVITAI_TOKEN")
    gemini_api_key: str | None = os.environ.get("GEMINI_API_KEY")
    openai_api_key: str | None = os.environ.get("OPENAI_API_KEY")

    # Local / Network AI Assistant Engine (Strata / Lemonade / OpenAI compatible)
    ai_engine_provider: str = os.environ.get("STUDIO_AI_ENGINE_PROVIDER", "lemonade")
    ai_engine_url: str = os.environ.get("STUDIO_AI_ENGINE_URL", "http://192.168.1.16:13305/v1")
    ai_engine_model: str = os.environ.get(
        "STUDIO_AI_ENGINE_MODEL", "Qwen3.8-27B-GGUF-Q4_K_M"
    )
    ai_engine_api_key: str | None = (
        os.environ.get("STUDIO_AI_ENGINE_API_KEY") or os.environ.get("STRATA_API_KEY")
    )
    strata_default_url: str = os.environ.get("STRATA_BASE_URL", "http://127.0.0.1:9099/v1")
    strata_default_model: str = os.environ.get("STRATA_MODEL", "auto")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "studio.db"

    @property
    def templates_json_dir(self) -> Path:
        return self.comfyui_site_packages / "comfyui_workflow_templates_json" / "templates"

    @property
    def templates_core_dir(self) -> Path:
        return self.comfyui_site_packages / "comfyui_workflow_templates_core"

    @property
    def comfyui_input_dir(self) -> Path:
        return self.comfyui_root / "input"

    @property
    def cloud_outputs_dir(self) -> Path:
        return self.data_dir / "cloud_outputs"


settings = Settings()


def resolve_ai_engine_config(db: Any) -> dict[str, Any]:
    """Resolve the active AI Assistant Engine (Strata or Lemonade) config from DB + env defaults."""
    raw_provider = db.get_setting("ai_engine_provider") or settings.ai_engine_provider or "lemonade"
    provider = raw_provider.strip().lower()
    if provider not in ("strata", "lemonade"):
        provider = "lemonade"

    default_url = (
        settings.strata_default_url if provider == "strata" else settings.ai_engine_url
    ).rstrip("/")
    default_model = (
        settings.strata_default_model if provider == "strata" else settings.ai_engine_model
    )

    custom_url = db.get_setting("ai_engine_url")
    custom_model = db.get_setting("ai_engine_model")
    api_key = (
        db.get_setting("ai_engine_api_key")
        or db.get_setting("strata_api_key")
        or settings.ai_engine_api_key
        or ""
    ).strip()

    return {
        "provider": provider,
        "default_provider": settings.ai_engine_provider,
        "url": (custom_url or default_url).rstrip("/"),
        "default_url": default_url,
        "is_custom_url": bool(custom_url),
        "model": custom_model or default_model,
        "default_model": default_model,
        "api_key": api_key,
    }
