from __future__ import annotations

import base64
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

import httpx

from app.config import settings

CLOUD_IMAGE_MODELS: list[dict[str, Any]] = [
    {
        "id": "gemini:gemini-2.5-flash-image",
        "provider": "gemini",
        "api_model": "gemini-2.5-flash-image",
        "title": "Gemini 2.5 Flash Image (Nano Banana)",
        "supports_refs": True,
        "max_refs": 4,
    },
    {
        "id": "gemini:gemini-3-pro-image-preview",
        "provider": "gemini",
        "api_model": "gemini-3-pro-image-preview",
        "title": "Gemini 3 Pro Image",
        "supports_refs": True,
        "max_refs": 4,
    },
    {
        "id": "openai:gpt-image-1",
        "provider": "openai",
        "api_model": "gpt-image-1",
        "title": "GPT Image 1",
        "supports_refs": True,
        "max_refs": 4,
    },
    {
        "id": "openai:dall-e-3",
        "provider": "openai",
        "api_model": "dall-e-3",
        "title": "DALL-E 3",
        "supports_refs": False,
        "max_refs": 0,
    },
]

_CLOUD_MODEL_MAP: dict[str, dict[str, Any]] = {m["id"]: m for m in CLOUD_IMAGE_MODELS}


def resolve_cloud_model(model_id: str | None) -> dict[str, Any] | None:
    if not model_id:
        return None
    if model_id in _CLOUD_MODEL_MAP:
        return _CLOUD_MODEL_MAP[model_id]
    for m in CLOUD_IMAGE_MODELS:
        if m["api_model"] == model_id:
            return m
    return None


def _aspect_to_openai_size(aspect: str | None) -> str:
    if aspect in ("wide_sixteen_by_nine", "sixteen_by_nine", "16:9", "four_by_three", "4:3"):
        return "1536x1024"
    if aspect in ("tall_nine_by_sixteen", "nine_by_sixteen", "9:16", "three_by_four", "3:4"):
        return "1024x1536"
    return "1024x1024"


def _ext_for_mime(mime_type: str) -> str:
    lower = (mime_type or "").lower()
    if "jpeg" in lower or "jpg" in lower:
        return "jpg"
    if "webp" in lower:
        return "webp"
    return "png"


async def generate_gemini_image(
    api_key: str,
    api_model: str,
    prompt: str,
    ref_images: list[tuple[bytes, str]] | None = None,
) -> tuple[bytes, str]:
    """Generate or edit an image using Google Gemini generateContent API."""
    if not api_key:
        raise ValueError("Gemini API key is not configured. Set GEMINI_API_KEY in Studio Settings.")

    parts: list[dict[str, Any]] = []
    if ref_images:
        for img_bytes, mime_type in ref_images:
            parts.append(
                {
                    "inlineData": {
                        "mimeType": mime_type or "image/png",
                        "data": base64.b64encode(img_bytes).decode("ascii"),
                    }
                }
            )
    parts.append({"text": prompt or "Redesign this room with modern interior design."})

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{api_model}:generateContent"
    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
    }

    async with httpx.AsyncClient(timeout=180.0) as client:
        resp = await client.post(url, params={"key": api_key}, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"Gemini API error ({resp.status_code}): {resp.text[:500]}")
        data = resp.json()

    for candidate in data.get("candidates") or []:
        content = candidate.get("content") or {}
        for part in content.get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                mime = inline.get("mimeType") or inline.get("mime_type") or "image/png"
                return base64.b64decode(inline["data"]), mime

    raise RuntimeError(f"Gemini did not return an image. Response: {str(data)[:400]}")


async def generate_openai_image(
    api_key: str,
    api_model: str,
    prompt: str,
    ref_images: list[tuple[bytes, str]] | None = None,
    aspect_ratio: str | None = None,
) -> tuple[bytes, str]:
    """Generate or edit an image using OpenAI Images API."""
    if not api_key:
        raise ValueError("OpenAI API key is not configured. Set OPENAI_API_KEY in Studio Settings.")

    headers = {"Authorization": f"Bearer {api_key}"}
    size = _aspect_to_openai_size(aspect_ratio)
    if api_model == "dall-e-3":
        if size == "1536x1024":
            size = "1792x1024"
        elif size == "1024x1536":
            size = "1024x1792"

    async with httpx.AsyncClient(timeout=180.0) as client:
        if ref_images and api_model == "gpt-image-1":
            files = []
            for idx, (img_bytes, mime_type) in enumerate(ref_images):
                ext = _ext_for_mime(mime_type)
                files.append(("image[]", (f"ref_{idx}.{ext}", img_bytes, mime_type or "image/png")))
            form_data = {
                "model": api_model,
                "prompt": prompt or "Redesign this room with modern interior design.",
                "size": size,
            }
            resp = await client.post(
                "https://api.openai.com/v1/images/edits",
                headers=headers,
                data=form_data,
                files=files,
            )
        else:
            payload: dict[str, Any] = {
                "model": api_model,
                "prompt": prompt or "Modern interior design",
                "size": size,
            }
            if api_model == "dall-e-3":
                payload["response_format"] = "b64_json"
            resp = await client.post(
                "https://api.openai.com/v1/images/generations",
                headers=headers,
                json=payload,
            )

        if resp.status_code >= 400:
            raise RuntimeError(f"OpenAI API error ({resp.status_code}): {resp.text[:500]}")
        data = resp.json()

        items = data.get("data") or []
        if not items:
            raise RuntimeError(f"OpenAI returned no images: {str(data)[:400]}")

        first = items[0]
        if first.get("b64_json"):
            return base64.b64decode(first["b64_json"]), "image/png"
        if first.get("url"):
            img_resp = await client.get(first["url"])
            img_resp.raise_for_status()
            ctype = img_resp.headers.get("content-type", "image/png").split(";")[0]
            return img_resp.content, ctype

    raise RuntimeError("OpenAI response did not include image bytes or URL.")


def save_cloud_output(img_bytes: bytes, mime_type: str, prefix: str = "cloud") -> dict[str, Any]:
    out_dir: Path = settings.cloud_outputs_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = _ext_for_mime(mime_type)
    filename = f"{prefix}_{uuid.uuid4().hex[:16]}.{ext}"
    (out_dir / filename).write_bytes(img_bytes)
    qs = urllib.parse.urlencode({"filename": filename, "subfolder": "", "type": "cloud_output"})
    return {
        "node_id": "cloud",
        "filename": filename,
        "subfolder": "",
        "type": "cloud_output",
        "media_kind": "image",
        "url": f"/api/view?{qs}",
    }
