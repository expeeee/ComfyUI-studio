from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.downloads.manager import validate_download_target
from app.main import app


@pytest.mark.asyncio
async def test_health_and_catalog_endpoints():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        h = await client.get("/api/health")
        assert h.status_code == 200
        hdata = h.json()
        assert hdata["comfyui_online"] is True
        assert hdata["disk"]["free_bytes"] > 0

        cat = await client.get("/api/templates", params={"status": "ready"})
        assert cat.status_code == 200
        cdata = cat.json()
        assert cdata["counts"]["total"] >= 650
        assert cdata["counts"]["ready"] >= 1
        ready_ids = [t["id"] for t in cdata["templates"]]
        assert "image_z_image_turbo" in ready_ids


@pytest.mark.asyncio
async def test_template_detail_and_install_flow():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        detail = await client.get("/api/templates/image_z_image_turbo")
        assert detail.status_code == 200
        ddata = detail.json()
        assert ddata["template"]["status"] == "ready"
        assert len(ddata["primary_parameters"]) >= 1
        assert len(ddata["detail_parameters"]) >= 4

        # Check thumbnail endpoint
        thumb = await client.get("/api/templates/image_z_image_turbo/thumbnail")
        assert thumb.status_code == 200
        assert len(thumb.content) > 1000

        # Install template
        inst = await client.post(
            "/api/templates/image_z_image_turbo/install",
            json={"default_overrides": {"57:3.steps": 8}},
        )
        assert inst.status_code == 200
        assert inst.json()["installed"] is True

        # Toggle favorite on, verify favorites_only filter, then toggle off
        fav_on = await client.post(
            "/api/templates/image_z_image_turbo/favorite",
            json={"favorite": True},
        )
        assert fav_on.status_code == 200
        assert fav_on.json()["favorite"] is True

        fav_cat = await client.get("/api/templates", params={"favorites_only": "true"})
        assert fav_cat.status_code == 200
        fav_ids = [t["id"] for t in fav_cat.json()["templates"]]
        assert "image_z_image_turbo" in fav_ids

        fav_off = await client.post(
            "/api/templates/image_z_image_turbo/favorite",
            json={"favorite": False},
        )
        assert fav_off.status_code == 200
        assert fav_off.json()["favorite"] is False


def test_download_policy_blocks_unsafe_paths_and_hosts(tmp_path: Path):
    # Valid HF URL and category passes
    target = validate_download_target(
        "https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/ae.safetensors",
        "vae",
        "ae.safetensors",
        tmp_path,
    )
    assert target == (tmp_path / "vae" / "ae.safetensors").resolve()

    # Reject non-HTTPS
    with pytest.raises(ValueError, match="HTTPS"):
        validate_download_target(
            "http://huggingface.co/model.safetensors",
            "vae",
            "model.safetensors",
            tmp_path,
        )

    # Reject untrusted host
    with pytest.raises(ValueError, match="allowed model provider"):
        validate_download_target(
            "https://evil.example.com/model.safetensors",
            "vae",
            "model.safetensors",
            tmp_path,
        )

    # Reject traversal filename
    with pytest.raises(ValueError, match="Unsafe model filename"):
        validate_download_target(
            "https://huggingface.co/org/repo/resolve/main/model.safetensors",
            "vae",
            "../model.safetensors",
            tmp_path,
        )


@pytest.mark.asyncio
async def test_artcraft_storyteller_and_omnigen_adapter():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Health & Session
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json()["success"] is True
        assert health.json()["studio_bridge"] is True

        sess = await client.get("/v1/session")
        assert sess.status_code == 200
        sdata = sess.json()
        assert sdata["logged_in"] is True
        assert sdata["user"]["core_info"]["username"] == "local_comfyui"

        # 2. Credits & Subscription
        cred = await client.get("/v1/credits/namespace/artcraft")
        assert cred.status_code == 200
        assert cred.json()["sum_total_credits"] == 999999

        sub = await client.get("/v1/subscriptions/namespace/artcraft")
        assert sub.status_code == 200
        assert sub.json()["active_subscription"] is None

        # 3. OmniGen Model Listings across modalities
        img_models = await client.get("/v1/omni_gen/models/image")
        assert img_models.status_code == 200
        im_list = img_models.json()["models"]
        assert len(im_list) >= 1
        im_ids = [m["model"] for m in im_list]
        assert "image_z_image_turbo" in im_ids

        vid_models = await client.get("/v1/omni_gen/models/video")
        assert vid_models.status_code == 200
        assert len(vid_models.json()["models"]) >= 1

        mesh_models = await client.get("/v1/omni_gen/models/mesh")
        assert mesh_models.status_code == 200
        assert len(mesh_models.json()["models"]) >= 1

        # 4. Cost & Jobs Session
        cost = await client.post("/v1/omni_gen/cost/image", json={"model": "image_z_image_turbo"})
        assert cost.status_code == 200
        cdata = cost.json()
        assert cdata["is_free"] is True
        assert cdata["is_unlimited"] is True

        jobs = await client.post("/v1/jobs/session", json={"job_tokens": []})
        assert jobs.status_code == 200
        assert "jobs" in jobs.json()


@pytest.mark.asyncio
async def test_settings_and_configuration_endpoints():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Initial settings
        s = await client.get("/api/settings")
        assert s.status_code == 200
        sdata = s.json()
        assert "studio_port" in sdata
        assert "comfyui_url" in sdata
        assert "default_segment_seconds" in sdata
        assert sdata["default_segment_seconds"] >= 2

        # Update settings
        up = await client.post(
            "/api/settings",
            json={
                "hf_token": "hf_testdummytoken12345",
                "civitai_token": "civ_testdummytoken67890",
                "comfyui_url": "http://127.0.0.1:8189",
                "default_segment_seconds": 15,
            },
        )
        assert up.status_code == 200
        udata = up.json()
        assert udata["has_hf_token"] is True
        assert udata["has_civitai_token"] is True
        assert udata["comfyui_url"] == "http://127.0.0.1:8189"
        assert udata["is_custom_comfyui_url"] is True
        assert udata["default_segment_seconds"] == 15

        # Reset ComfyUI URL to default
        reset = await client.post(
            "/api/settings",
            json={
                "comfyui_url": udata["default_comfyui_url"],
                "default_segment_seconds": 10,
            },
        )
        assert reset.status_code == 200
        rdata = reset.json()
        assert rdata["is_custom_comfyui_url"] is False
        assert rdata["comfyui_url"] == rdata["default_comfyui_url"]
        assert rdata["default_segment_seconds"] == 10


@pytest.mark.asyncio
async def test_assistant_routing_and_3d_pipeline_graph() -> None:
    from app.assistant.router import build_textured_3d_api_prompt, map_intent_to_template_fields

    # Verify 3D Textured Pipeline graph nodes
    graph = build_textured_3d_api_prompt(
        subject_image_filename="hero_character.png",
        texture_image_filename="gold_armor.png",
        apply_texture=True,
        render_mode="texture",
    )
    assert graph["1"]["class_type"] == "ImageOnlyCheckpointLoader"
    assert graph["12"]["class_type"] == "UnwrapMesh"
    assert graph["13"]["class_type"] == "ApplyTextureToMesh"
    assert graph["14"]["class_type"] == "SaveGLB"
    assert graph["15"]["class_type"] == "RenderMesh"
    assert graph["16"]["class_type"] == "SaveImage"

    # Verify template field mapping
    f_edit = map_intent_to_template_fields(
        "image_qwen_image_edit_2509", "Change shirt to red", "input.png"
    )
    assert f_edit["433:111.prompt"] == "Change shirt to red"
    assert f_edit["78.image"] == "input.png"

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        cat = await client.get("/api/assistant/catalog")
        assert cat.status_code == 200
        assert len(cat.json()["catalog"]) >= 8

        # Test routing for character isolation
        chat_iso = await client.post(
            "/api/assistant/chat",
            json={
                "message": "Isolate the main character in the red jacket and remove the background",
                "canvas_filename": "sample_photo.png",
                "has_mask": False,
                "auto_pilot": False,
            },
        )
        assert chat_iso.status_code == 200
        iso_data = chat_iso.json()
        assert iso_data["plan"]["action"] == "execute"
        assert iso_data["plan"]["template_id"] in (
            "image_qwen_image_2_1_background_removal",
            "image_qwen_image_edit_2509",
        )

        # Test routing for localized mask edit
        chat_mask = await client.post(
            "/api/assistant/chat",
            json={
                "message": "Replace this painted area with golden roses",
                "canvas_filename": "sample_photo.png",
                "has_mask": True,
                "auto_pilot": False,
            },
        )
        assert chat_mask.status_code == 200
        m_data = chat_mask.json()
        assert m_data["plan"]["post_process"] == "feathered_mask_composite"


@pytest.mark.asyncio
async def test_strata_lemonade_settings_and_blank_canvas_chat() -> None:
    import httpx
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Switch to Strata with sk-strata-... key
        upd = await client.post(
            "/api/settings",
            json={
                "ai_engine_provider": "strata",
                "ai_engine_url": "http://127.0.0.1:9099/v1",
                "ai_engine_model": "auto",
                "ai_engine_api_key": "sk-strata-testkey1234567890",
            },
        )
        assert upd.status_code == 200
        s = upd.json()
        assert s["ai_engine_provider"] == "strata"
        assert s["has_ai_engine_api_key"] is True
        assert s["ai_engine_api_key_masked"].startswith("sk-strat")
        assert s["ai_engine_api_key_masked"].endswith("7890")

        # Blank-canvas text prompt should route to text-to-image
        blank_chat = await client.post(
            "/api/assistant/chat",
            json={
                "message": "A sunlit modern organic living room with oak floors",
                "auto_pilot": False,
            },
        )
        assert blank_chat.status_code == 200
        b_data = blank_chat.json()
        assert b_data["ai_engine_provider"] == "strata"
        assert b_data["plan"]["action"] == "execute"
        assert b_data["plan"]["template_id"] in ("image_z_image_turbo", "image_krea2_turbo_t2i")
        assert b_data["plan"]["post_process"] == "replace_canvas"
        assert b_data["memory_plan"] is not None
        assert b_data["memory_plan"]["strategy"] in (
            "full_vram",
            "hybrid_vram_ram_offload",
            "missing_models",
            "insufficient_memory",
        )
        assert b_data["memory_plan"]["ram_total_gb"] > 0

        # Verify warm-model preference in deterministic_route
        from app.assistant.router import deterministic_route

        warm_t2i = deterministic_route(
            "Generate a futuristic city",
            has_image=False,
            has_mask=False,
            warm_template_id="image_krea2_turbo_t2i",
        )
        assert warm_t2i["template_id"] == "image_krea2_turbo_t2i"
        assert isinstance(b_data.get("alternatives"), list)
        assert len(b_data["alternatives"]) >= 1

        # Verify reliability-based routing avoids failed templates in favor of working ones
        rel_edit = deterministic_route(
            "Make the sky sunset orange",
            has_image=True,
            has_mask=False,
            reliability={
                "image_qwen_image_edit_2509": {"completed": 0, "failed": 2, "last_status": "failed"},
                "image_qwen_image_2_1_image_edit": {"completed": 3, "failed": 0, "last_status": "completed"},
            },
        )
        assert rel_edit["template_id"] == "image_qwen_image_2_1_image_edit"

        # Verify VAEDecode -> VAEDecodeTiled VRAM optimization
        from app.assistant.router import apply_vram_optimizations

        sample_graph = {
            "433:8": {"class_type": "VAEDecode", "inputs": {"samples": ["433:3", 0], "vae": ["433:39", 0]}}
        }
        apply_vram_optimizations(sample_graph, available_nodes={"VAEDecodeTiled"})
        assert sample_graph["433:8"]["class_type"] == "VAEDecodeTiled"
        assert sample_graph["433:8"]["inputs"]["tile_size"] == 384

        # Verify categorized model priorities GET / POST
        prio_get = await client.get("/api/assistant/priorities")
        assert prio_get.status_code == 200
        cats = prio_get.json()["categories"]
        cat_ids = {c["category"] for c in cats}
        assert {"image_edit", "text_to_image", "image_to_video", "text_to_video"}.issubset(cat_ids)

        prio_post = await client.post(
            "/api/assistant/priorities",
            json={"priorities": {"text_to_image": ["image_krea2_turbo_t2i", "image_z_image_turbo"]}},
        )
        assert prio_post.status_code == 200
        assert prio_post.json()["priorities"]["text_to_image"][0] == "image_krea2_turbo_t2i"

        # Reset priorities back to defaults
        await client.post("/api/assistant/priorities", json={"priorities": {}})

        # Switch back to Lemonade
        upd2 = await client.post(
            "/api/settings",
            json={
                "ai_engine_provider": "lemonade",
                "ai_engine_url": "",
                "ai_engine_model": "",
                "ai_engine_api_key": "",
            },
        )
        assert upd2.status_code == 200
        assert upd2.json()["ai_engine_provider"] == "lemonade"

