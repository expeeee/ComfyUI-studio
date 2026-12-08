from __future__ import annotations

import asyncio
import base64
import datetime as dt
import random
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile

from app.cloud_providers import (
    CLOUD_IMAGE_MODELS,
    generate_gemini_image,
    generate_openai_image,
    resolve_cloud_model,
    save_cloud_output,
)
from app.comfy.client import ComfyUIClient
from app.config import settings
from app.db import StudioDatabase
from app.runs.tracker import RunExecutionTracker
from app.templates.compiler import compile_workflow_to_api_prompt
from app.templates.inspector import TemplateCatalogInspector, TemplateSummary
from app.templates.parameters import extract_template_parameters


def _iso_from_ts(ts: float | None = None) -> str:
    val = ts if ts is not None else dt.datetime.now(dt.timezone.utc).timestamp()
    return (
        dt.datetime.fromtimestamp(val, tz=dt.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _aspect_and_res_to_size(aspect: str | None, resolution: str | None) -> tuple[int, int]:
    base = 1024 if resolution in ("ten_eighty_p", "two_k", "four_k", "high", "large") else 1024
    if aspect in ("wide_sixteen_by_nine", "sixteen_by_nine", "16:9"):
        return base, (int(base * 9 / 16) // 16) * 16
    if aspect in ("tall_nine_by_sixteen", "nine_by_sixteen", "9:16"):
        return (int(base * 9 / 16) // 16) * 16, base
    if aspect in ("four_by_three", "4:3"):
        return base, (int(base * 3 / 4) // 16) * 16
    if aspect in ("three_by_four", "3:4"):
        return (int(base * 3 / 4) // 16) * 16, base
    return base, base


def _ext_to_media_type(filename: str, media_kind: str) -> tuple[str, str]:
    ext = Path(filename).suffix.lower().lstrip(".")
    if media_kind == "video" or ext in ("mp4", "webm", "mov"):
        return "video", ext if ext in ("mp4", "webm", "mov") else "mp4"
    if media_kind == "audio" or ext in ("mp3", "wav", "ogg", "flac", "m4a"):
        return "audio", ext if ext in ("mp3", "wav", "ogg", "flac", "m4a") else "mp3"
    if media_kind == "3d" or ext in ("glb", "gltf", "obj", "fbx", "ply", "spz"):
        if ext in ("ply", "spz"):
            return "splat", ext
        return "mesh", ext if ext in ("glb", "gltf", "obj", "fbx") else "glb"
    return "image", "jpg" if ext == "jpeg" else (ext if ext in ("png", "jpg", "webp", "gif") else "png")


def _session_user_payload() -> dict[str, Any]:
    core_info = {
        "user_token": "u_local_comfyui_studio",
        "username": "local_comfyui",
        "display_name": "Local ComfyUI Studio",
        "gravatar_hash": "00000000000000000000000000000000",
        "default_avatar": {"image_index": 0, "color_index": 0},
    }
    return {
        "core_info": core_info,
        "user_token": "u_local_comfyui_studio",
        "username": "local_comfyui",
        "display_name": "Local ComfyUI Studio",
        "email_gravatar_hash": "00000000000000000000000000000000",
        "onboarding": {
            "email_not_set": False,
            "email_not_confirmed": False,
            "password_not_set": False,
            "username_not_customized": False,
        },
        "can_access_studio": True,
        "maybe_feature_flags": [],
        "fakeyou_plan": "pro",
        "storyteller_stream_plan": "pro",
        "can_use_tts": True,
        "can_use_w2l": True,
        "can_delete_own_tts_results": True,
        "can_delete_own_w2l_results": True,
        "can_delete_own_account": False,
        "can_upload_tts_models": False,
        "can_upload_w2l_templates": False,
        "can_delete_own_tts_models": False,
        "can_delete_own_w2l_templates": False,
        "can_approve_w2l_templates": False,
        "can_edit_other_users_profiles": False,
        "can_edit_other_users_tts_models": False,
        "can_edit_other_users_w2l_templates": False,
        "can_delete_other_users_tts_models": False,
        "can_delete_other_users_tts_results": False,
        "can_delete_other_users_w2l_templates": False,
        "can_delete_other_users_w2l_results": False,
        "can_ban_users": False,
        "can_delete_users": False,
    }


def create_artcraft_router(
    db: StudioDatabase,
    comfy_client: ComfyUIClient,
    inspector: TemplateCatalogInspector,
    run_tracker: RunExecutionTracker,
) -> APIRouter:
    router = APIRouter(tags=["artcraft-compat"])

    def _public_base(request: Request) -> str:
        host = request.headers.get("host") or f"127.0.0.1:{settings.port}"
        scheme = request.url.scheme or "http"
        return f"{scheme}://{host}"

    def _build_media_file_info(rec: dict[str, Any], base_url: str) -> dict[str, Any]:
        mclass = rec.get("media_class") or "image"
        mtype = rec.get("media_type") or "png"
        raw_filename = Path(rec["filename"]).name
        if "." not in raw_filename:
            raw_filename = f"{raw_filename}.{mtype}"
        safe_url_name = urllib.parse.quote(raw_filename)
        cdn_url = f"{base_url}/v1/media_cdn/{rec['token']}/{safe_url_name}"
        iso_ts = _iso_from_ts(rec.get("created_at"))
        is_upload = bool(rec.get("is_user_upload"))

        video_previews = None
        if mclass == "video":
            video_previews = {
                "still": cdn_url,
                "animated": cdn_url,
                "still_thumbnail_template": cdn_url,
                "animated_thumbnail_template": cdn_url,
            }

        return {
            "token": rec["token"],
            "media_class": mclass,
            "media_type": mtype,
            "origin_category": "upload" if is_upload else "generation",
            "maybe_engine_category": "object" if mclass in ("mesh", "splat") else None,
            "maybe_animation_type": None,
            "maybe_batch_token": None,
            "maybe_scene_source_media_file_token": None,
            "public_bucket_url": cdn_url,
            "media_links": {
                "cdn_url": cdn_url,
                "thumbnail_template": cdn_url if mclass == "image" else None,
                "maybe_thumbnail_template": cdn_url if mclass == "image" else None,
                "maybe_video_previews": video_previews,
            },
            "cover_image": {
                "maybe_links": None,
                "default_cover": {"image_index": 0, "color_index": 0},
            },
            "maybe_model_weight_info": None,
            "maybe_creator_user": {
                "user_token": "u_local_comfyui_studio",
                "username": "local_comfyui",
                "display_name": "Local ComfyUI Studio",
                "gravatar_hash": "00000000000000000000000000000000",
                "default_avatar": {"image_index": 0, "color_index": 0},
            },
            "creator_set_visibility": "private",
            "is_user_upload": is_upload,
            "is_intermediate_system_file": False,
            "maybe_title": rec.get("title") or rec["filename"],
            "maybe_text_transcript": None,
            "maybe_style_name": None,
            "used_face_detailer": False,
            "used_upscaler": False,
            "maybe_prompt_token": None,
            "maybe_original_filename": rec["filename"],
            "maybe_duration_millis": None,
            "is_emulated_media_file": False,
            "is_featured": False,
            "stats": {"positive_rating_count": 0, "bookmark_count": 0},
            "created_at": iso_ts,
            "updated_at": iso_ts,
            "maybe_moderator_fields": None,
        }

    @router.get("/v1/media_cdn/{token}")
    @router.get("/v1/media_cdn/{token}/{filename:path}")
    async def v1_serve_media_cdn(token: str, filename: str = "") -> Response:
        clean_token = token.split("?")[0]
        rec = db.get_artcraft_media(clean_token)
        if not rec:
            for r in db.list_runs(limit=100):
                if r.get("status") == "completed":
                    cand = _ensure_run_media_registered(r)
                    if cand and cand.get("token") == clean_token:
                        rec = cand
                        break
        if not rec:
            raise HTTPException(status_code=404, detail=f"Media token not found: {clean_token}")
        try:
            if rec.get("folder_type") == "cloud_output":
                local_file = settings.cloud_outputs_dir / Path(rec["filename"]).name
                if not local_file.is_file():
                    raise FileNotFoundError(f"Cloud output not found: {local_file.name}")
                content = local_file.read_bytes()
                content_type = ""
            else:
                content, content_type = await comfy_client.fetch_view(
                    filename=rec["filename"],
                    subfolder=rec.get("subfolder") or "",
                    folder_type=rec.get("folder_type") or "output",
                )
            mtype = rec.get("media_type") or "png"
            mclass = rec.get("media_class") or "image"
            if not content_type or content_type == "application/octet-stream":
                if mclass == "image":
                    content_type = "image/jpeg" if mtype in ("jpg", "jpeg") else f"image/{mtype}"
                elif mclass == "video":
                    content_type = f"video/{mtype}"
                elif mclass == "audio":
                    content_type = f"audio/{mtype}"
                elif mtype == "glb":
                    content_type = "model/gltf-binary"
            return Response(
                content=content,
                media_type=content_type,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Cross-Origin-Resource-Policy": "cross-origin",
                    "Cache-Control": "public, max-age=3600",
                },
            )
        except Exception as exc:
            raise HTTPException(status_code=404, detail=f"Media file unavailable: {exc}") from exc

    async def _list_candidate_templates() -> tuple[list[TemplateSummary], dict[str, Any]]:
        obj_info: dict[str, Any] = {}
        try:
            obj_info = await comfy_client.get_object_info()
        except Exception:
            pass
        available_nodes = set(obj_info.keys()) if obj_info else None
        all_templates = inspector.list_templates(
            available_nodes=available_nodes,
            installed_ids=db.list_installed_ids(),
            favorite_ids=db.list_favorite_ids(),
        )
        # Surface Ready and Favorited local templates, sorted with Favorites first
        candidates = [
            t
            for t in all_templates
            if t.open_source and (t.status == "ready" or t.favorite or t.installed)
        ]
        candidates.sort(
            key=lambda t: (
                0 if t.favorite else 1,
                0 if t.status == "ready" else 1,
                0 if t.installed else 1,
                -t.usage,
            )
        )
        return candidates, obj_info

    @router.get("/health")
    async def bridge_health() -> dict[str, Any]:
        return {
            "success": True,
            "comfy": comfy_client.base_url,
            "workflow_loaded": True,
            "studio_bridge": True,
        }

    # --- Session, Login & Credits ---
    @router.get("/v1/session")
    @router.post("/v1/session")
    async def v1_session(response: Response) -> dict[str, Any]:
        signed = "local-comfyui-session"
        response.set_cookie(
            key="session",
            value=signed,
            path="/",
            httponly=True,
            samesite="lax",
        )
        return {
            "success": True,
            "logged_in": True,
            "user": _session_user_payload(),
        }

    @router.post("/v1/login")
    @router.post("/v1/create_account")
    async def v1_login(response: Response) -> dict[str, Any]:
        signed = "local-comfyui-session"
        response.set_cookie(
            key="session",
            value=signed,
            path="/",
            httponly=True,
            samesite="lax",
        )
        return {"success": True, "signed_session": signed}

    @router.post("/v1/login_challenges/create")
    async def v1_login_challenge_create() -> dict[str, Any]:
        exp = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=15)
        token_43 = (uuid.uuid4().hex + uuid.uuid4().hex)[:43]
        approval_43 = (uuid.uuid4().hex + uuid.uuid4().hex)[:43]
        return {
            "success": True,
            "device_token": token_43,
            "verification_url": f"http://localhost:4200/login/desktop#approval_token={approval_43}",
            "confirmation_code": "LOCAL-AI",
            "expires_at": exp.isoformat().replace("+00:00", "Z"),
            "poll_interval_seconds": 1,
        }

    @router.post("/v1/login_challenges/poll")
    async def v1_login_challenge_poll(response: Response) -> dict[str, Any]:
        signed = "local-comfyui-session"
        response.set_cookie(
            key="session",
            value=signed,
            path="/",
            httponly=True,
            samesite="lax",
        )
        return {
            "success": True,
            "status": "redeemed",
            "maybe_failure_type": None,
            "maybe_signed_session": signed,
        }

    @router.get("/v1/credits")
    @router.get("/v1/billing/credits")
    @router.get("/v1/credits/namespace/{namespace}")
    async def v1_credits(namespace: str = "artcraft") -> dict[str, Any]:
        return {
            "success": True,
            "free_credits": 999999,
            "monthly_credits": 0,
            "banked_credits": 0,
            "sum_total_credits": 999999,
        }

    @router.get("/v1/subscription")
    @router.get("/v1/billing/subscription")
    @router.get("/v1/subscriptions/namespace/{namespace}")
    async def v1_subscription(namespace: str = "artcraft") -> dict[str, Any]:
        return {
            "success": True,
            "active_subscription": None,
            "subscription": None,
            "plan": "local",
        }

    @router.get("/v1/billing/active_subscriptions")
    async def v1_active_subscriptions() -> dict[str, Any]:
        return {
            "success": True,
            "active_subscriptions": [],
            "maybe_loyalty_program": "contributor",
        }

    @router.post("/v1/user/logout")
    @router.post("/v1/logout")
    async def v1_logout() -> dict[str, Any]:
        return {"success": True}

    @router.post("/v1/analytics/{rest:path}")
    async def v1_analytics(rest: str) -> dict[str, Any]:
        return {"success": True}

    # --- OmniGen Model Listings ---
    @router.get("/v1/omni_gen/models/image")
    async def v1_omni_models_image() -> dict[str, Any]:
        candidates, obj_info = await _list_candidate_templates()
        image_templates = [
            t
            for t in candidates
            if t.media_type == "image" and not t.id.endswith("background_removal")
        ]
        if not image_templates:
            image_templates = [inspector.get_template("image_z_image_turbo")]

        models: list[dict[str, Any]] = []
        provider_models: list[dict[str, Any]] = []

        for cm in CLOUD_IMAGE_MODELS:
            entry = {
                "model": cm["id"],
                "model_creator": cm["provider"],
                "full_name": f"☁ {cm['title']} [{cm['provider'].title()}]",
                "text_prompt_supported": True,
                "text_prompt_max_length": 4000,
                "negative_text_prompt_supported": False,
                "negative_text_prompt_max_length": 0,
                "image_refs_supported": cm["supports_refs"],
                "image_refs_max": cm["max_refs"],
                "aspect_ratio_options": [
                    "square",
                    "wide_sixteen_by_nine",
                    "tall_nine_by_sixteen",
                    "four_by_three",
                    "three_by_four",
                ],
                "aspect_ratio_default": "square",
                "resolution_options": ["seven_twenty_p", "ten_eighty_p"],
                "resolution_default": "ten_eighty_p",
                "quality_options": ["standard"],
                "default_quality": "standard",
                "batch_size_min": 1,
                "batch_size_max": 1,
                "batch_size_options": [1],
                "batch_size_default": 1,
                "is_disabled": False,
            }
            models.append(entry)
            provider_models.append({"model": cm["id"]})

        for t in image_templates[:40]:
            try:
                wf, _ = inspector.load_workflow_json(t.id)
                params = extract_template_parameters(wf, obj_info)
            except Exception:
                params = []
            img_inputs = [p for p in params if p.param_type == "image"]
            prefix = "★ " if t.favorite else ("✓ " if t.status == "ready" else "")
            entry = {
                "model": t.id,
                "model_creator": "artcraft",
                "full_name": f"{prefix}{t.title} [ComfyUI]",
                "text_prompt_supported": True,
                "text_prompt_max_length": 4000,
                "negative_text_prompt_supported": True,
                "negative_text_prompt_max_length": 2000,
                "image_refs_supported": len(img_inputs) > 0,
                "image_refs_max": max(1, len(img_inputs)) if img_inputs else 0,
                "aspect_ratio_options": [
                    "square",
                    "wide_sixteen_by_nine",
                    "tall_nine_by_sixteen",
                    "four_by_three",
                    "three_by_four",
                ],
                "aspect_ratio_default": "square",
                "resolution_options": ["seven_twenty_p", "ten_eighty_p"],
                "resolution_default": "ten_eighty_p",
                "quality_options": ["standard"],
                "default_quality": "standard",
                "batch_size_min": 1,
                "batch_size_max": 1,
                "batch_size_options": [1],
                "batch_size_default": 1,
                "is_disabled": False,
            }
            models.append(entry)
            provider_models.append({"model": t.id})

        return {
            "success": True,
            "models": models,
            "providers": [{"provider": "artcraft", "models": provider_models}],
        }

    @router.get("/v1/omni_gen/models/video")
    async def v1_omni_models_video() -> dict[str, Any]:
        candidates, obj_info = await _list_candidate_templates()
        video_templates = [t for t in candidates if t.media_type == "video"]
        if not video_templates:
            for fallback_id in ("video_wan2_2_14B_i2v", "utility-gan_upscaler"):
                try:
                    video_templates.append(inspector.get_template(fallback_id))
                except Exception:
                    pass

        models: list[dict[str, Any]] = []
        provider_models: list[dict[str, Any]] = []

        for t in video_templates[:40]:
            try:
                wf, _ = inspector.load_workflow_json(t.id)
                params = extract_template_parameters(wf, obj_info)
            except Exception:
                params = []
            img_inputs = [p for p in params if p.param_type == "image"]
            vid_inputs = [p for p in params if p.param_type == "video"]
            prefix = "★ " if t.favorite else ("✓ " if t.status == "ready" else "")
            entry = {
                "model": t.id,
                "model_creator": "artcraft",
                "full_name": f"{prefix}{t.title} [ComfyUI]",
                "extra_info": t.description,
                "extra_info_short": "Local ComfyUI",
                "text_to_video_supported": len(img_inputs) == 0 and len(vid_inputs) == 0,
                "text_prompt_supported": True,
                "text_prompt_max_length": 4000,
                "negative_text_prompt_supported": True,
                "negative_text_prompt_max_length": 2000,
                "starting_keyframe_supported": len(img_inputs) > 0,
                "starting_keyframe_required": False,
                "ending_keyframe_supported": len(img_inputs) > 1,
                "image_references_supported": len(img_inputs) > 0,
                "image_references_max": len(img_inputs),
                "video_references_supported": len(vid_inputs) > 0,
                "video_references_max": len(vid_inputs),
                "aspect_ratio_options": [
                    "wide_sixteen_by_nine",
                    "tall_nine_by_sixteen",
                    "square",
                ],
                "aspect_ratio_default": "wide_sixteen_by_nine",
                "resolution_options": ["seven_twenty_p", "ten_eighty_p"],
                "resolution_default": "seven_twenty_p",
                "quality_options": ["standard"],
                "default_quality": "standard",
                "duration_seconds_options": [5],
                "duration_seconds_default": 5,
                "batch_size_min": 1,
                "batch_size_max": 1,
                "batch_size_options": [1],
                "batch_size_default": 1,
                "is_disabled": False,
            }
            models.append(entry)
            provider_models.append({"model": t.id})

        return {
            "success": True,
            "models": models,
            "providers": [{"provider": "artcraft", "models": provider_models}],
        }

    @router.get("/v1/omni_gen/models/mesh")
    async def v1_omni_models_mesh() -> dict[str, Any]:
        candidates, _ = await _list_candidate_templates()
        mesh_templates = [
            t
            for t in candidates
            if t.media_type == "3d" and "splat" not in t.id.lower()
        ]
        if not mesh_templates:
            try:
                mesh_templates.append(inspector.get_template("3d_hunyuan3d-v2.1"))
            except Exception:
                pass

        models: list[dict[str, Any]] = []
        provider_models: list[dict[str, Any]] = []
        for t in mesh_templates[:20]:
            prefix = "★ " if t.favorite else ("✓ " if t.status == "ready" else "")
            models.append(
                {
                    "model": t.id,
                    "model_creator": "tencent",
                    "full_name": f"{prefix}{t.title} [ComfyUI]",
                    "extra_info": t.description,
                    "extra_info_short": "Local ComfyUI 3D",
                    "text_prompt_supported": False,
                    "image_input_supported": True,
                    "sketch_input_supported": False,
                    "multi_view_supported": "multiview" in t.id.lower(),
                    "mesh_input_supported": False,
                    "pbr_supported": True,
                    "is_disabled": False,
                }
            )
            provider_models.append({"model": t.id})

        return {
            "success": True,
            "models": models,
            "providers": [{"provider": "artcraft", "models": provider_models}],
        }

    @router.get("/v1/omni_gen/models/splat")
    async def v1_omni_models_splat() -> dict[str, Any]:
        candidates, _ = await _list_candidate_templates()
        splat_templates = [
            t for t in candidates if t.media_type == "3d" and "splat" in t.id.lower()
        ]
        models: list[dict[str, Any]] = []
        provider_models: list[dict[str, Any]] = []
        for t in splat_templates[:15]:
            prefix = "★ " if t.favorite else ("✓ " if t.status == "ready" else "")
            models.append(
                {
                    "model": t.id,
                    "model_creator": "tripo",
                    "full_name": f"{prefix}{t.title} [ComfyUI]",
                    "text_prompt_supported": False,
                    "image_refs_supported": True,
                    "image_refs_max": 1,
                    "is_disabled": False,
                }
            )
            provider_models.append({"model": t.id})
        return {
            "success": True,
            "models": models,
            "providers": [{"provider": "artcraft", "models": provider_models}],
        }

    @router.get("/v1/omni_gen/models/audio")
    async def v1_omni_models_audio() -> dict[str, Any]:
        candidates, _ = await _list_candidate_templates()
        audio_templates = [t for t in candidates if t.media_type == "audio"]
        models: list[dict[str, Any]] = []
        for t in audio_templates[:20]:
            prefix = "★ " if t.favorite else ("✓ " if t.status == "ready" else "")
            models.append(
                {
                    "model": t.id,
                    "model_creator": "artcraft",
                    "full_name": f"{prefix}{t.title} [ComfyUI]",
                    "text_prompt_supported": True,
                    "is_disabled": False,
                }
            )
        return {"success": True, "models": models}

    # --- OmniGen Cost Estimation ---
    @router.post("/v1/omni_gen/cost/{modality}")
    async def v1_omni_cost(modality: str) -> dict[str, Any]:
        return {
            "success": True,
            "cost_in_credits": 0,
            "cost_in_usd_cents": 0,
            "is_free": True,
            "is_unlimited": True,
            "is_rate_limited": False,
            "has_watermark": False,
            "failures_are_refunded": True,
        }

    # --- Media File Uploads from ArtCraft Canvas / References ---
    @router.post("/v1/image_studio/scene_snapshot")
    @router.post("/v1/media_files/upload")
    @router.post("/v1/media_files/upload/{subpath:path}")
    async def v1_upload_media_file(
        request: Request,
        subpath: str = "",
        file: UploadFile | None = File(default=None),
    ) -> dict[str, Any]:
        media_token = f"m_{uuid.uuid4().hex[:24]}"
        upload_obj: UploadFile | None = file
        title_override: str | None = None
        if upload_obj is None:
            try:
                form = await request.form()
                title_val = form.get("maybe_title")
                if isinstance(title_val, str) and title_val:
                    title_override = title_val
                for field_key in ("file", "snapshot", "screenshot", "video", "image", "asset"):
                    cand = form.get(field_key)
                    if hasattr(cand, "read"):
                        upload_obj = cand  # type: ignore[assignment]
                        break
                if upload_obj is None:
                    for val in form.values():
                        if hasattr(val, "read"):
                            upload_obj = val  # type: ignore[assignment]
                            break
            except Exception:
                pass

        if upload_obj is not None:
            raw_name = Path(getattr(upload_obj, "filename", "") or "upload.png").name
            ctype = (getattr(upload_obj, "content_type", "") or "image/png").lower()
            ext_by_mime = {
                "image/png": ".png",
                "image/jpeg": ".jpg",
                "image/jpg": ".jpg",
                "image/webp": ".webp",
                "image/gif": ".gif",
                "video/mp4": ".mp4",
                "video/webm": ".webm",
                "video/quicktime": ".mov",
                "audio/mpeg": ".mp3",
                "audio/wav": ".wav",
                "model/gltf-binary": ".glb",
            }
            if "." not in raw_name:
                ext = ext_by_mime.get(ctype) or (
                    ".mp4" if "video" in subpath else (".mp3" if "audio" in subpath else ".png")
                )
                raw_name = f"{raw_name}{ext}"
            safe_name = f"artcraft_{media_token}_{raw_name}"
            content = await upload_obj.read()
            if content:
                res = await comfy_client.upload_image(
                    filename=safe_name,
                    content=content,
                    content_type=ctype or "image/png",
                )
                saved_name = res.get("name", safe_name)
                default_kind = "video" if "video" in subpath else ("audio" if "audio" in subpath else "image")
                mclass, mtype = _ext_to_media_type(saved_name, default_kind)
                db.save_artcraft_media(
                    token=media_token,
                    filename=saved_name,
                    subfolder=res.get("subfolder", ""),
                    folder_type=res.get("type", "input"),
                    media_class=mclass,
                    media_type=mtype,
                    title=title_override or raw_name,
                    is_user_upload=True,
                )
        return {
            "success": True,
            "media_file_token": media_token,
            "snapshot_media_token": media_token,
        }

    # --- OmniGen Generation Execution ---
    async def _resolve_template_id(
        requested_model: str | None,
        modality: str,
        has_image_refs: bool = False,
        remove_background: bool = False,
        obj_info: dict[str, Any] | None = None,
    ) -> str:
        target_media = "3d" if modality in ("mesh", "splat") else modality

        if remove_background or requested_model in (
            "remove_background",
            "birefnet",
            "qwen_bg_removal",
            "image_qwen_image_2_1_background_removal",
        ):
            for bg_id in (
                "image_qwen_image_2_1_background_removal",
                "image_qwen_image_2_1_image_edit",
                "image_qwen_image_edit_2509",
            ):
                try:
                    inspector.get_template(bg_id)
                    return bg_id
                except KeyError:
                    pass

        # If image references are provided for image modality (edit/inpaint/angles),
        # ensure we use a template that actually accepts image inputs.
        if modality == "image" and has_image_refs:
            if requested_model:
                try:
                    t = inspector.get_template(
                        requested_model,
                        installed_ids=db.list_installed_ids(),
                        favorite_ids=db.list_favorite_ids(),
                    )
                    if t.media_type == "image" and not requested_model.endswith("background_removal"):
                        wf, _ = inspector.load_workflow_json(requested_model)
                        params = extract_template_parameters(wf, obj_info or {})
                        if any(p.param_type == "image" for p in params):
                            return requested_model
                except Exception:
                    pass

            for edit_id in (
                "image_qwen_image_2_1_image_edit",
                "image_qwen_image_edit_2509",
                "image_flux_kontext_dev",
            ):
                try:
                    t = inspector.get_template(
                        edit_id,
                        installed_ids=db.list_installed_ids(),
                        favorite_ids=db.list_favorite_ids(),
                    )
                    if t.status == "ready" or t.installed or t.favorite:
                        return edit_id
                except KeyError:
                    pass
            try:
                inspector.get_template("image_qwen_image_2_1_image_edit")
                return "image_qwen_image_2_1_image_edit"
            except KeyError:
                pass

        if requested_model:
            try:
                t = inspector.get_template(
                    requested_model,
                    installed_ids=db.list_installed_ids(),
                    favorite_ids=db.list_favorite_ids(),
                )
                if t.media_type == target_media:
                    if modality == "image" and not has_image_refs and requested_model.endswith("background_removal"):
                        pass
                    else:
                        return requested_model
            except KeyError:
                pass

        # Map ArtCraft built-in canonical model names or empty model to best local template
        candidates, _ = await _list_candidate_templates()
        matching = [t for t in candidates if t.media_type == target_media and t.status == "ready"]
        if modality == "image" and not has_image_refs:
            t2i_pref = [t for t in matching if t.id in ("image_z_image_turbo", "image_krea2_turbo_t2i")]
            if t2i_pref:
                return t2i_pref[0].id
        if matching:
            return matching[0].id
        fallbacks = {
            "image": "image_z_image_turbo",
            "video": "video_wan2_2_14B_i2v",
            "mesh": "3d_hunyuan3d-v2.1",
            "splat": "3d_triposplat_image_to_gaussian_splat",
            "audio": "audio_ace_step_1_t2a_song",
        }
        return fallbacks.get(modality, "image_z_image_turbo")

    @router.post("/v1/omni_gen/generate/{modality}")
    async def v1_omni_generate(modality: str, request: Request) -> dict[str, Any]:
        body: dict[str, Any] = await request.json()
        requested_model = body.get("model")

        # Gather uploaded reference images / keyframes / videos from ArtCraft
        img_tokens: list[str] = []
        for field_name in (
            "image_media_tokens",
            "reference_image_media_tokens",
        ):
            val = body.get(field_name)
            if isinstance(val, list):
                img_tokens.extend(str(x) for x in val if x)
        for single_field in (
            "start_frame_image_media_token",
            "front_image_media_token",
            "image_media_token",
            "scene_image_media_token",
            "canvas_image_media_token",
        ):
            val = body.get(single_field)
            if isinstance(val, str) and val:
                img_tokens.insert(0, val)

        is_bg_removal = bool(body.get("remove_background"))

        cloud_model = resolve_cloud_model(requested_model) if modality == "image" else None
        if cloud_model is not None:
            prompt_text = body.get("prompt") or ""
            if is_bg_removal and not prompt_text:
                prompt_text = "Remove the background cleanly and isolate the main subject."
            aspect_ratio = body.get("aspect_ratio")
            run_id = f"run-{uuid.uuid4().hex[:12]}"
            db.create_run(
                {
                    "id": run_id,
                    "template_id": cloud_model["id"],
                    "template_title": cloud_model["title"],
                    "status": "running",
                    "progress_step": 1,
                    "progress_total": 2,
                    "current_node": f"{cloud_model['provider']}:{cloud_model['api_model']}",
                    "fields": {"prompt": prompt_text, "ref_tokens": img_tokens},
                    "api_prompt": {},
                    "outputs": [],
                    "created_at": time.time(),
                }
            )

            async def _run_cloud_job() -> None:
                try:
                    ref_images: list[tuple[bytes, str]] = []
                    for tok in img_tokens[: cloud_model["max_refs"] or 4]:
                        media_rec = db.get_artcraft_media(tok)
                        if not media_rec or not media_rec.get("filename"):
                            continue
                        if media_rec.get("folder_type") == "cloud_output":
                            fpath = settings.cloud_outputs_dir / Path(media_rec["filename"]).name
                            if fpath.is_file():
                                mtype = media_rec.get("media_type") or "png"
                                ref_images.append((fpath.read_bytes(), f"image/{'jpeg' if mtype == 'jpg' else mtype}"))
                        else:
                            img_bytes, ctype = await comfy_client.fetch_view(
                                filename=media_rec["filename"],
                                subfolder=media_rec.get("subfolder") or "",
                                folder_type=media_rec.get("folder_type") or "input",
                            )
                            ref_images.append((img_bytes, ctype or "image/png"))

                    if cloud_model["provider"] == "gemini":
                        api_key = db.get_setting("gemini_api_key") or settings.gemini_api_key or ""
                        out_bytes, out_mime = await generate_gemini_image(
                            api_key=api_key,
                            api_model=cloud_model["api_model"],
                            prompt=prompt_text,
                            ref_images=ref_images,
                        )
                    else:
                        api_key = db.get_setting("openai_api_key") or settings.openai_api_key or ""
                        out_bytes, out_mime = await generate_openai_image(
                            api_key=api_key,
                            api_model=cloud_model["api_model"],
                            prompt=prompt_text,
                            ref_images=ref_images,
                            aspect_ratio=aspect_ratio,
                        )

                    output_item = save_cloud_output(out_bytes, out_mime, prefix=cloud_model["provider"])
                    db.update_run(
                        run_id,
                        status="completed",
                        progress_step=2,
                        progress_total=2,
                        outputs=[output_item],
                        completed_at=time.time(),
                    )
                except Exception as exc:
                    db.update_run(
                        run_id,
                        status="failed",
                        error=str(exc),
                        completed_at=time.time(),
                    )

            asyncio.create_task(_run_cloud_job())
            return {
                "success": True,
                "inference_job_token": run_id,
                "all_job_tokens": [run_id],
            }

        has_angle_adjust = any(
            body.get(k) is not None and body.get(k) is not False
            for k in (
                "adjust_horizontal_angle",
                "adjust_vertical_angle",
                "adjust_zoom",
                "horizontal_angle",
                "vertical_angle",
                "zoom",
            )
        )

        obj_info = await comfy_client.get_object_info()
        template_id = await _resolve_template_id(
            requested_model,
            modality,
            has_image_refs=bool(img_tokens or has_angle_adjust),
            remove_background=is_bg_removal,
            obj_info=obj_info,
        )

        summary = inspector.get_template(
            template_id,
            available_nodes=set(obj_info.keys()),
            installed_ids=db.list_installed_ids(),
            favorite_ids=db.list_favorite_ids(),
        )
        workflow, sha = inspector.load_workflow_json(template_id)

        if summary.io_inputs:
            await asyncio.to_thread(inspector.stage_sample_inputs, template_id, summary.io_inputs)

        parameters = extract_template_parameters(workflow, obj_info)
        overrides: dict[str, Any] = {}

        # 1. Map positive and negative prompts (including camera angle instructions if present)
        prompt_text = body.get("prompt") or ""
        if has_angle_adjust:
            angle_parts: list[str] = []
            h_val = body.get("horizontal_angle")
            if h_val is None and not isinstance(body.get("adjust_horizontal_angle"), bool):
                h_val = body.get("adjust_horizontal_angle")
            v_val = body.get("vertical_angle")
            if v_val is None and not isinstance(body.get("adjust_vertical_angle"), bool):
                v_val = body.get("adjust_vertical_angle")
            z_val = body.get("zoom")
            if z_val is None and not isinstance(body.get("adjust_zoom"), bool):
                z_val = body.get("adjust_zoom")

            if h_val is not None or body.get("adjust_horizontal_angle"):
                angle_parts.append(f"horizontal camera angle {h_val or 0} degrees")
            if v_val is not None or body.get("adjust_vertical_angle"):
                angle_parts.append(f"vertical camera angle {v_val or 0} degrees")
            if z_val is not None or body.get("adjust_zoom"):
                angle_parts.append(f"camera zoom {z_val if z_val is not None else 5}")
            if angle_parts:
                angle_instruction = (
                    "Render the subject from "
                    + ", ".join(angle_parts)
                    + ", preserving identity and lighting."
                )
                prompt_text = f"{prompt_text}. {angle_instruction}".strip(". ")
        elif is_bg_removal and not prompt_text:
            prompt_text = "Remove the background cleanly and isolate the main subject."

        neg_text = body.get("negative_prompt")
        multiline_params = [p for p in parameters if p.param_type == "multiline"]
        pos_params = [p for p in multiline_params if "negative" not in p.label.lower()]
        neg_params = [p for p in multiline_params if "negative" in p.label.lower()]

        if prompt_text and pos_params:
            overrides[pos_params[0].key] = prompt_text
        if neg_text and neg_params:
            overrides[neg_params[0].key] = neg_text

        # 2. Map resolution & aspect ratio
        if body.get("aspect_ratio") or body.get("resolution"):
            w, h = _aspect_and_res_to_size(body.get("aspect_ratio"), body.get("resolution"))
            for p in parameters:
                if p.input_name == "width":
                    overrides[p.key] = w
                elif p.input_name == "height":
                    overrides[p.key] = h

        # 3. Randomize seed unless provided
        seed_val = body.get("seed") or random.randint(1, 999_999_999_999)
        for p in parameters:
            if p.input_name in ("seed", "noise_seed"):
                overrides[p.key] = int(seed_val)

        # 4. Map uploaded reference images / keyframes / videos from ArtCraft
        image_params = [p for p in parameters if p.param_type == "image"]
        for idx, tok in enumerate(img_tokens):
            if idx >= len(image_params):
                break
            media_rec = db.get_artcraft_media(tok)
            if media_rec and media_rec.get("filename"):
                overrides[image_params[idx].key] = media_rec["filename"]

        vid_tokens = body.get("reference_video_media_tokens") or []
        video_params = [p for p in parameters if p.param_type == "video"]
        if isinstance(vid_tokens, list):
            for idx, tok in enumerate(vid_tokens):
                if idx >= len(video_params):
                    break
                media_rec = db.get_artcraft_media(str(tok))
                if media_rec and media_rec.get("filename"):
                    overrides[video_params[idx].key] = media_rec["filename"]

        api_prompt = compile_workflow_to_api_prompt(
            workflow, obj_info, field_overrides=overrides
        )
        run_record = await run_tracker.start_run(
            template_id=template_id,
            template_title=summary.title,
            fields=overrides,
            api_prompt=api_prompt,
        )
        job_token = run_record["id"]
        return {
            "success": True,
            "inference_job_token": job_token,
            "all_job_tokens": [job_token],
        }

    # --- Session Jobs Polling & Media Files ---
    def _ensure_run_media_registered(run_rec: dict[str, Any]) -> dict[str, Any] | None:
        outputs = run_rec.get("outputs") or []
        if not outputs:
            return None
        first = outputs[0]
        media_token = f"m_{run_rec['id'].replace('run-', '')}"
        existing = db.get_artcraft_media(media_token)
        if existing:
            return existing
        mclass, mtype = _ext_to_media_type(
            first.get("filename", "output.png"),
            first.get("media_kind", "image"),
        )
        prompt_title = next(
            (str(v) for v in (run_rec.get("fields") or {}).values() if isinstance(v, str) and len(v) > 3),
            run_rec.get("template_title") or "ComfyUI Generation",
        )
        return db.save_artcraft_media(
            token=media_token,
            filename=first.get("filename", ""),
            subfolder=first.get("subfolder", ""),
            folder_type=first.get("type", "output"),
            media_class=mclass,
            media_type=mtype,
            title=prompt_title[:200],
            model_id=run_rec.get("template_id") or "",
            run_id=run_rec["id"],
            is_user_upload=False,
            created_at=run_rec.get("completed_at") or run_rec.get("created_at"),
        )

    @router.get("/v1/jobs/session")
    @router.post("/v1/jobs/session")
    async def v1_jobs_session(request: Request) -> dict[str, Any]:
        base_url = _public_base(request)
        runs = db.list_runs(limit=50)
        jobs: list[dict[str, Any]] = []

        for r in runs:
            run_tracker.ensure_monitoring(r)
            st = r["status"]
            if st == "completed":
                art_status = "complete_success"
                pct = 100
            elif st in ("failed", "cancelled"):
                art_status = "failed" if st == "failed" else "dead"
                pct = 100
            elif st == "running":
                art_status = "started"
                total = int(r.get("progress_total") or 0)
                step = int(r.get("progress_step") or 0)
                pct = min(99, max(5, round((step / total) * 100))) if total > 0 else 25
            else:
                art_status = "pending"
                pct = 2

            tid = r.get("template_id") or ""
            if tid.startswith("video_") or "video" in tid:
                inf_cat = "video_generation"
            elif tid.startswith("3d_"):
                inf_cat = "splat_generation" if "splat" in tid else "object_generation"
            elif tid.startswith("audio_"):
                inf_cat = "audio_generation"
            else:
                inf_cat = "image_generation"

            maybe_result = None
            if st == "completed":
                media_rec = _ensure_run_media_registered(r)
                if media_rec:
                    m_info = _build_media_file_info(media_rec, base_url)
                    maybe_result = {
                        "entity_type": "media_file",
                        "entity_token": media_rec["token"],
                        "maybe_batch_token": None,
                        "maybe_public_bucket_media_path": None,
                        "media_links": m_info["media_links"],
                        "maybe_successfully_completed_at": _iso_from_ts(
                            r.get("completed_at") or r.get("created_at")
                        ),
                    }

            created_iso = _iso_from_ts(r.get("created_at"))
            updated_iso = _iso_from_ts(r.get("completed_at") or r.get("created_at"))

            jobs.append(
                {
                    "job_token": r["id"],
                    "request": {
                        "inference_category": inf_cat,
                        "maybe_prompt_token": None,
                        "maybe_model_type": tid,
                        "maybe_model_token": None,
                        "maybe_model_title": r.get("template_title"),
                        "maybe_raw_inference_text": None,
                        "maybe_style_name": None,
                        "maybe_live_portrait_details": None,
                        "maybe_lipsync_details": None,
                    },
                    "status": {
                        "status": art_status,
                        "maybe_extra_status_description": r.get("current_node"),
                        "maybe_assigned_worker": "local-comfyui",
                        "maybe_assigned_cluster": "local",
                        "maybe_first_started_at": created_iso,
                        "maybe_current_execution_duration_seconds": 1,
                        "attempt_count": 1,
                        "requires_keepalive": False,
                        "maybe_failure_category": None,
                        "maybe_failure_category_updated": "unknown"
                        if art_status in ("failed", "dead")
                        else None,
                        "maybe_failure_message": r.get("error"),
                        "progress_percentage": pct,
                    },
                    "maybe_result": maybe_result,
                    "created_at": created_iso,
                    "updated_at": updated_iso,
                }
            )

        return {"success": True, "jobs": jobs}

    @router.get("/v1/jobs/batch")
    async def v1_jobs_batch(request: Request) -> dict[str, Any]:
        sess = await v1_jobs_session(request)
        return {"success": True, "job_states": sess.get("jobs", [])}

    @router.get("/v1/jobs/job/{job_token}")
    async def v1_get_job(job_token: str, request: Request) -> dict[str, Any]:
        sess = await v1_jobs_session(request)
        for j in sess.get("jobs", []):
            if j.get("job_token") == job_token:
                return {"success": True, "state": j}
        raise HTTPException(status_code=404, detail=f"Job not found: {job_token}")

    @router.delete("/v1/jobs/job/{job_token}")
    async def v1_delete_job(job_token: str) -> dict[str, Any]:
        await run_tracker.cancel_run(job_token)
        return {"success": True}

    @router.get("/v1/media_files/file/{media_token}")
    async def v1_get_media_file(media_token: str, request: Request) -> dict[str, Any]:
        base_url = _public_base(request)
        rec = db.get_artcraft_media(media_token)
        if not rec:
            # Check if it corresponds to a completed run
            for r in db.list_runs(limit=100):
                if f"m_{r['id'].replace('run-', '')}" == media_token:
                    rec = _ensure_run_media_registered(r)
                    break
        if not rec:
            raise HTTPException(status_code=404, detail="Media file not found")
        return {
            "success": True,
            "media_file": _build_media_file_info(rec, base_url),
        }

    @router.delete("/v1/media_files/file/{media_token}")
    async def v1_delete_media_file(media_token: str) -> dict[str, Any]:
        rec = db.get_artcraft_media(media_token)
        if rec and rec.get("run_id"):
            await run_tracker.delete_run(rec["run_id"])
        return {"success": True}

    @router.get("/v1/media_files/list")
    @router.get("/v1/media_files/list/user/{user_token}")
    async def v1_list_user_media_files(
        request: Request, user_token: str = "u_local_comfyui_studio"
    ) -> dict[str, Any]:
        base_url = _public_base(request)
        for r in db.list_runs(limit=50):
            if r.get("status") == "completed":
                _ensure_run_media_registered(r)
        records = db.list_artcraft_media(limit=200)
        q_classes = request.query_params.get("filter_media_classes")
        allowed_classes = (
            {c.strip().lower() for c in q_classes.split(",") if c.strip()}
            if q_classes
            else None
        )
        uploads_only = request.query_params.get("user_uploads_only") == "true"

        results = []
        for rec in records:
            if uploads_only and not rec.get("is_user_upload"):
                continue
            mclass = (rec.get("media_class") or "image").lower()
            if allowed_classes and mclass not in allowed_classes:
                continue
            results.append(_build_media_file_info(rec, base_url))

        return {
            "success": True,
            "results": results,
            "media_files": results,
            "pagination": {"current": 0, "total_page_count": 1},
        }

    @router.post("/v1/media_files/{rest:path}")
    async def v1_media_files_post_stub(rest: str = "") -> dict[str, Any]:
        return {"success": True}

    # --- Local Stubs for Prompts, Projects, Folders, Characters, Tags, Bookmarks & Segmentation ---
    @router.get("/v1/prompts/{rest:path}")
    @router.post("/v1/prompts/{rest:path}")
    async def v1_prompts_stub(rest: str = "") -> dict[str, Any]:
        return {
            "success": True,
            "prompts": [],
            "results": [],
            "prompt_token": f"p_{uuid.uuid4().hex[:20]}",
            "pagination": {"current": 1, "total_page_count": 1},
        }

    @router.get("/v1/projects/{rest:path}")
    @router.post("/v1/projects/{rest:path}")
    async def v1_projects_stub(rest: str = "") -> dict[str, Any]:
        return {
            "success": True,
            "projects": [],
            "results": [],
            "project_token": f"proj_{uuid.uuid4().hex[:20]}",
            "pagination": {"current": 1, "total_page_count": 1},
        }

    @router.get("/v1/folders/{rest:path}")
    @router.post("/v1/folders/{rest:path}")
    async def v1_folders_stub(rest: str = "") -> dict[str, Any]:
        return {
            "success": True,
            "folders": [],
            "results": [],
            "pagination": {"current": 1, "total_page_count": 1},
        }

    @router.get("/v1/characters/{rest:path}")
    @router.post("/v1/characters/{rest:path}")
    async def v1_characters_stub(rest: str = "") -> dict[str, Any]:
        return {
            "success": True,
            "characters": [],
            "results": [],
            "pagination": {"current": 1, "total_page_count": 1},
        }

    @router.get("/v1/tags/{rest:path}")
    @router.post("/v1/tags/{rest:path}")
    async def v1_tags_stub(rest: str = "") -> dict[str, Any]:
        return {
            "success": True,
            "tags": [],
            "results": [],
        }

    @router.get("/v1/bookmarks/{rest:path}")
    @router.post("/v1/bookmarks/{rest:path}")
    async def v1_bookmarks_stub(rest: str = "") -> dict[str, Any]:
        return {
            "success": True,
            "bookmarks": [],
            "results": [],
            "pagination": {"current": 1, "total_page_count": 1},
        }

    @router.post("/v1/segmentation/{rest:path}")
    async def v1_segmentation_stub(rest: str = "") -> dict[str, Any]:
        return {"success": True, "masks": []}

    @router.post("/v1/cad/pdf_to_dxf")
    async def v1_cad_pdf_to_dxf(
        file: UploadFile = File(...),
        page: int = 0,
    ) -> dict[str, Any]:
        """Extract vector geometry and text from a PDF page into an R2000 DXF file."""
        import base64
        import io
        import ezdxf
        import pymupdf

        raw_bytes = await file.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Empty PDF file")

        try:
            doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid PDF file: {exc}") from exc

        try:
            page_count = len(doc)
            if page_count == 0:
                raise HTTPException(status_code=400, detail="PDF has no pages")

            page_idx = max(0, min(page, page_count - 1))
            pdf_page = doc[page_idx]
            page_h = float(pdf_page.rect.height)

            dxf_doc = ezdxf.new("R2000")
            if "PDF_VECTORS" not in dxf_doc.layers:
                dxf_doc.layers.add("PDF_VECTORS", color=7)
            if "PDF_TEXT" not in dxf_doc.layers:
                dxf_doc.layers.add("PDF_TEXT", color=3)
            msp = dxf_doc.modelspace()

            vector_count = 0
            text_count = 0

            def _pt(p: Any) -> tuple[float, float]:
                return (float(p.x), page_h - float(p.y))

            def _cubic_pts(p0: Any, p1: Any, p2: Any, p3: Any, steps: int = 12) -> list[tuple[float, float]]:
                pts: list[tuple[float, float]] = []
                for i in range(steps + 1):
                    t = i / steps
                    mt = 1.0 - t
                    x = (mt**3) * p0.x + 3 * (mt**2) * t * p1.x + 3 * mt * (t**2) * p2.x + (t**3) * p3.x
                    y = (mt**3) * p0.y + 3 * (mt**2) * t * p1.y + 3 * mt * (t**2) * p2.y + (t**3) * p3.y
                    pts.append((float(x), page_h - float(y)))
                return pts

            for drawing in pdf_page.get_drawings():
                stroke = drawing.get("color")
                attribs: dict[str, Any] = {"layer": "PDF_VECTORS"}
                if isinstance(stroke, (tuple, list)) and len(stroke) >= 3:
                    r, g, b = (
                        max(0, min(255, int(stroke[0] * 255))),
                        max(0, min(255, int(stroke[1] * 255))),
                        max(0, min(255, int(stroke[2] * 255))),
                    )
                    attribs["true_color"] = ezdxf.rgb2int((r, g, b))

                for item in drawing.get("items", []):
                    kind = item[0]
                    if kind == "l":
                        msp.add_line(_pt(item[1]), _pt(item[2]), dxfattribs=attribs)
                        vector_count += 1
                    elif kind == "re":
                        rect = item[1]
                        corners = [
                            (float(rect.x0), page_h - float(rect.y0)),
                            (float(rect.x1), page_h - float(rect.y0)),
                            (float(rect.x1), page_h - float(rect.y1)),
                            (float(rect.x0), page_h - float(rect.y1)),
                        ]
                        msp.add_lwpolyline(corners, close=True, dxfattribs=attribs)
                        vector_count += 1
                    elif kind == "qu":
                        quad = item[1]
                        corners = [_pt(quad.ul), _pt(quad.ur), _pt(quad.lr), _pt(quad.ll)]
                        msp.add_lwpolyline(corners, close=True, dxfattribs=attribs)
                        vector_count += 1
                    elif kind == "c":
                        pts = _cubic_pts(item[1], item[2], item[3], item[4])
                        msp.add_lwpolyline(pts, dxfattribs=attribs)
                        vector_count += 1

            text_dict = pdf_page.get_text("dict")
            for block in text_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        txt = (span.get("text") or "").strip()
                        if not txt:
                            continue
                        origin = span.get("origin") or (0.0, 0.0)
                        size = max(1.0, float(span.get("size") or 8.0) * 0.75)
                        msp.add_text(
                            txt,
                            height=size,
                            dxfattribs={
                                "layer": "PDF_TEXT",
                                "insert": (float(origin[0]), page_h - float(origin[1])),
                            },
                        )
                        text_count += 1

            buf = io.StringIO()
            dxf_doc.write(buf)
            dxf_bytes = buf.getvalue().encode("utf-8")
            stem = Path(file.filename or "schematic.pdf").stem
            out_name = f"{stem}_p{page_idx + 1}.dxf"
            return {
                "success": True,
                "filename": out_name,
                "page_count": page_count,
                "page_index": page_idx,
                "vector_entities": vector_count,
                "text_entities": text_count,
                "is_raster_only": vector_count == 0,
                "dxf_base64": base64.b64encode(dxf_bytes).decode("ascii"),
            }
        finally:
            doc.close()

    @router.get("/api/cloud/models")
    async def api_cloud_models() -> dict[str, Any]:
        gem = db.get_setting("gemini_api_key") or settings.gemini_api_key or ""
        oai = db.get_setting("openai_api_key") or settings.openai_api_key or ""
        return {
            "models": CLOUD_IMAGE_MODELS,
            "configured": {
                "gemini": bool(gem),
                "openai": bool(oai),
                "comfyui": True,
            },
        }

    @router.post("/api/cloud/generate")
    async def api_cloud_generate(request: Request) -> dict[str, Any]:
        body: dict[str, Any] = await request.json()
        model_id = body.get("model") or "gemini:gemini-2.5-flash-image"
        prompt = (body.get("prompt") or "").strip()
        aspect_ratio = body.get("aspect_ratio")
        image_b64 = body.get("image_base64")
        image_mime = body.get("image_mime") or "image/png"

        ref_images: list[tuple[bytes, str]] = []
        if isinstance(image_b64, str) and image_b64:
            raw_b64 = image_b64.split(",", 1)[-1]
            ref_images.append((base64.b64decode(raw_b64), image_mime))

        cloud_model = resolve_cloud_model(model_id)
        if cloud_model is not None:
            if cloud_model["provider"] == "gemini":
                api_key = db.get_setting("gemini_api_key") or settings.gemini_api_key or ""
                out_bytes, out_mime = await generate_gemini_image(
                    api_key=api_key,
                    api_model=cloud_model["api_model"],
                    prompt=prompt,
                    ref_images=ref_images,
                )
            else:
                api_key = db.get_setting("openai_api_key") or settings.openai_api_key or ""
                out_bytes, out_mime = await generate_openai_image(
                    api_key=api_key,
                    api_model=cloud_model["api_model"],
                    prompt=prompt,
                    ref_images=ref_images,
                    aspect_ratio=aspect_ratio,
                )
            output_item = save_cloud_output(out_bytes, out_mime, prefix=cloud_model["provider"])
            return {
                "success": True,
                "provider": cloud_model["provider"],
                "model": cloud_model["id"],
                "filename": output_item["filename"],
                "url": output_item["url"],
                "image_base64": base64.b64encode(out_bytes).decode("ascii"),
                "mime_type": out_mime,
            }

        # Fallback: run a local ComfyUI template
        from app.assistant.router import apply_vram_optimizations, map_intent_to_template_fields

        obj_info = await comfy_client.get_object_info()
        template_id = await _resolve_template_id(
            model_id if model_id != "comfyui" else None,
            "image",
            has_image_refs=bool(ref_images),
            remove_background=False,
            obj_info=obj_info,
        )
        workflow, _ = inspector.load_workflow_json(template_id)
        parameters = extract_template_parameters(workflow, obj_info)

        uploaded_name: str | None = None
        if ref_images:
            up_name = f"re_studio_{uuid.uuid4().hex[:12]}.png"
            res = await comfy_client.upload_image(
                filename=up_name,
                content=ref_images[0][0],
                content_type=ref_images[0][1],
            )
            uploaded_name = res.get("name", up_name)

        overrides: dict[str, Any] = map_intent_to_template_fields(
            template_id=template_id,
            prompt=prompt,
            image_filename=uploaded_name,
            workflow=workflow,
            obj_info=obj_info,
        )
        if prompt and not any("prompt" in k or "text" in k or "on_false" in k or "value" in k for k in overrides):
            multiline_params = [p for p in parameters if p.param_type == "multiline" and "negative" not in p.label.lower()]
            if multiline_params:
                overrides[multiline_params[0].key] = prompt
        if uploaded_name and not any(k.endswith(".image") for k in overrides):
            img_params = [p for p in parameters if p.param_type == "image"]
            for ip in img_params:
                overrides[ip.key] = uploaded_name
        for p in parameters:
            if p.input_name in ("seed", "noise_seed") and p.key not in overrides:
                overrides[p.key] = random.randint(1, 999_999_999_999)

        api_prompt = compile_workflow_to_api_prompt(workflow, obj_info, field_overrides=overrides)
        apply_vram_optimizations(api_prompt, available_nodes=set(obj_info.keys()) if obj_info else None)
        run_record = await run_tracker.start_run(
            template_id=template_id,
            template_title=template_id,
            fields=overrides,
            api_prompt=api_prompt,
        )
        run_id = run_record["id"]
        for _ in range(180):
            await asyncio.sleep(1.0)
            cur = db.get_run(run_id)
            if not cur:
                break
            if cur.get("status") == "completed":
                outs = cur.get("outputs") or []
                if not outs:
                    raise HTTPException(status_code=500, detail="ComfyUI completed without image outputs")
                first = outs[0]
                img_bytes, ctype = await comfy_client.fetch_view(
                    filename=first["filename"],
                    subfolder=first.get("subfolder") or "",
                    folder_type=first.get("type") or "output",
                )
                return {
                    "success": True,
                    "provider": "comfyui",
                    "model": template_id,
                    "filename": first["filename"],
                    "url": first["url"],
                    "image_base64": base64.b64encode(img_bytes).decode("ascii"),
                    "mime_type": ctype or "image/png",
                }
            if cur.get("status") in ("failed", "cancelled"):
                raise HTTPException(status_code=500, detail=cur.get("error") or "ComfyUI job failed")
        raise HTTPException(status_code=504, detail="ComfyUI generation timed out")

    return router
