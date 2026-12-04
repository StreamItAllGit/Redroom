# @module: redroom.web.server
# @purpose: Starlette ASGI server, REST API routes, and SSE event stream for Redroom.
# @depends-on: asyncio, contextlib, json, os, pathlib, secrets, sse_starlette, starlette, redroom.web.orchestrator
# @exports: create_web_app
"""Starlette ASGI server, REST API, and SSE stream for Redroom Web Dashboard."""

import asyncio
import contextlib
import json
import os
import secrets
import subprocess
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from sse_starlette.sse import EventSourceResponse
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from redroom import __version__
from redroom.core.config import RedroomConfig
from redroom.web.auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_DAYS,
    RedroomAuthMiddleware,
    create_session_cookie,
    detect_network_urls,
    disable_tailscale_https,
    enable_tailscale_https,
    ensure_api_token,
    evaluate_request_auth,
    get_or_create_signing_secret,
    hash_pin,
    verify_pin_hash,
)
from redroom.web.daemon import (
    get_windows_autostart_status,
    install_windows_autostart,
    remove_windows_autostart,
)
from redroom.web.icons import ensure_pwa_icons, get_icons_dir, get_static_dir
from redroom.web.media import (
    build_m3u_playlist,
    build_media_info_payload,
    discover_sidecar_subtitles,
    launch_local_media_player,
    read_srt_text_resilient,
    resolve_media_target,
    serve_byte_range_file,
    srt_to_webvtt,
    stream_fmp4_response,
    verify_media_stream_token,
)
from redroom.web.orchestrator import RedroomWebOrchestrator
from redroom.web.qr import generate_qr_svg
from redroom.web.subpath_proxy import (
    build_scoped_manifest_bytes,
    normalize_forwarded_prefix,
    resolve_service_worker_scope,
)
from redroom.web.telemetry import (
    browse_native_os_folder,
    get_drive_strip,
    get_system_metrics,
    get_tool_health,
    list_server_directories,
)


async def _parse_json_body(request: Request) -> dict[str, Any]:
    try:
        raw = await request.body()
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def create_web_app(
    config: RedroomConfig | None = None,
    orchestrator: RedroomWebOrchestrator | None = None,
) -> Starlette:
    """Creates the complete Redroom Web Dashboard Starlette ASGI application."""
    cfg = config or (orchestrator.config if orchestrator else RedroomConfig.load())
    orch = orchestrator or RedroomWebOrchestrator(config=cfg)
    ensure_pwa_icons()
    ensure_api_token(cfg, persist=False)
    signing_secret = get_or_create_signing_secret(cfg)
    static_dir = get_static_dir()
    static_dir.mkdir(parents=True, exist_ok=True)

    @contextlib.asynccontextmanager
    async def _lifespan(_app: Starlette) -> AsyncGenerator[None, None]:
        stop_evt = asyncio.Event()

        async def _telemetry_loop() -> None:
            while not stop_evt.is_set():
                try:
                    await asyncio.sleep(6.0)
                    with orch.sse._lock:
                        has_subs = len(orch.sse._subscribers) > 0
                    if has_subs:
                        metrics = await asyncio.to_thread(get_system_metrics, cfg)
                        orch.sse.publish("telemetry", metrics)
                except asyncio.CancelledError:
                    break
                except Exception:
                    pass

        task = asyncio.create_task(_telemetry_loop())
        try:
            yield
        finally:
            stop_evt.set()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def index_page(_request: Request):
        return FileResponse(
            static_dir / "index.html",
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    async def manifest_route(request: Request):
        prefix = normalize_forwarded_prefix(
            request.headers.get("x-forwarded-prefix") or str(request.scope.get("root_path") or "")
        )
        return Response(
            content=build_scoped_manifest_bytes(static_dir / "manifest.webmanifest", prefix),
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache, must-revalidate"},
        )

    async def sw_route(request: Request):
        return FileResponse(
            static_dir / "sw.js",
            media_type="application/javascript",
            headers={
                "Service-Worker-Allowed": resolve_service_worker_scope(request),
                "Cache-Control": "no-cache, must-revalidate",
            },
        )

    async def favicon_route(_request: Request):
        return FileResponse(get_icons_dir() / "favicon.ico", media_type="image/x-icon")

    async def api_health(_request: Request):
        return JSONResponse(
            {
                "ok": True,
                "app": "redroom",
                "version": __version__,
                "pid": os.getpid(),
                "port": cfg.web_port,
                "watcher_active": orch.watcher_active,
                "scan_running": orch.scan_running,
            }
        )

    async def api_auth_status(request: Request):
        verdict = evaluate_request_auth(request, cfg, signing_secret)
        return JSONResponse({"ok": True, "version": __version__, "auth": verdict})

    async def api_auth_unlock(request: Request):
        body = await _parse_json_body(request)
        pin = str(body.get("pin") or "").strip()
        token = str(body.get("token") or "").strip()

        if token and cfg.api_token and secrets.compare_digest(token, cfg.api_token):
            cookie_val = create_session_cookie(signing_secret)
            resp = JSONResponse({"ok": True, "mode": "session_cookie"})
            resp.set_cookie(
                SESSION_COOKIE_NAME,
                cookie_val,
                max_age=SESSION_TTL_DAYS * 86400,
                httponly=True,
                samesite="lax",
                path="/",
            )
            return resp

        if not (cfg.admin_pin_hash or "").strip():
            return JSONResponse({"ok": True, "mode": "open_network"})

        if not verify_pin_hash(pin, cfg.admin_pin_hash):
            return JSONResponse({"ok": False, "error": "Invalid Admin PIN or password."}, status_code=401)

        cookie_val = create_session_cookie(signing_secret)
        resp = JSONResponse({"ok": True, "mode": "session_cookie"})
        resp.set_cookie(
            SESSION_COOKIE_NAME,
            cookie_val,
            max_age=SESSION_TTL_DAYS * 86400,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return resp

    async def api_auth_logout(_request: Request):
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return resp

    async def api_auth_set_pin(request: Request):
        body = await _parse_json_body(request)
        clear = bool(body.get("clear", False))
        new_pin = str(body.get("pin") or "").strip()
        if clear:
            cfg.admin_pin_hash = ""
            cfg.save()
            orch.log("🔓 Remote Admin PIN cleared (LAN/Tailscale open convenience mode).", level="WARN")
            orch.sse.publish("config_updated", orch.serialize_config())
            return JSONResponse({"ok": True, "pin_configured": False})
        if len(new_pin) < 4:
            return JSONResponse(
                {"ok": False, "error": "Admin PIN/Password must be at least 4 characters."}, status_code=400
            )
        cfg.admin_pin_hash = hash_pin(new_pin)
        cfg.save()
        cookie_val = create_session_cookie(signing_secret)
        orch.log("🔐 Remote Admin PIN/Password updated (PBKDF2-SHA256 100k iterations).")
        orch.sse.publish("config_updated", orch.serialize_config())
        resp = JSONResponse({"ok": True, "pin_configured": True})
        resp.set_cookie(
            SESSION_COOKIE_NAME,
            cookie_val,
            max_age=SESSION_TTL_DAYS * 86400,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return resp

    async def api_auth_rotate_token(_request: Request):
        cfg.api_token = secrets.token_hex(24)
        cfg.save()
        orch.log("🔑 Rotated Redroom Remote API Token.")
        return JSONResponse({"ok": True, "api_token": cfg.api_token})

    async def api_state(request: Request):
        verdict = getattr(request.state, "auth", None) or evaluate_request_auth(request, cfg, signing_secret)
        snap = orch.get_snapshot(include_logs=True)
        telemetry, tools = await asyncio.gather(
            asyncio.to_thread(get_system_metrics, cfg),
            asyncio.to_thread(get_tool_health, cfg),
        )
        return JSONResponse(
            {
                "ok": True,
                **snap,
                "telemetry": telemetry,
                "tools": tools,
                "autostart": get_windows_autostart_status(),
                "auth": verdict,
            }
        )

    async def api_telemetry(_request: Request):
        telemetry, tools = await asyncio.gather(
            asyncio.to_thread(get_system_metrics, cfg),
            asyncio.to_thread(get_tool_health, cfg),
        )
        return JSONResponse(
            {
                "ok": True,
                "app": "redroom",
                "version": __version__,
                "telemetry": telemetry,
                "tools": tools,
            }
        )

    async def api_system_drives(_request: Request):
        from foundation_core.sandbox_seam import resolve_sandbox_environment

        drives = await asyncio.to_thread(get_drive_strip, cfg)
        return JSONResponse(
            {
                "ok": True,
                "status": "ok",
                "sandboxActive": bool(resolve_sandbox_environment().is_sandbox_active),
                "drives": drives,
            }
        )

    async def api_events(request: Request):
        sub = orch.sse.subscribe()
        _loop, queue = sub

        async def _event_gen():
            try:
                yield {"event": "snapshot", "data": json.dumps(orch.get_snapshot(include_logs=True, max_logs=200))}
                idle_ticks = 0
                while True:
                    if getattr(orch, "_is_shutting_down", None) is not None and orch._is_shutting_down.is_set():
                        break
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(queue.get(), timeout=1.0)
                        idle_ticks = 0
                        yield msg
                        if isinstance(msg, dict) and msg.get("event") == "shutdown":
                            break
                    except TimeoutError:
                        if getattr(orch, "_is_shutting_down", None) is not None and orch._is_shutting_down.is_set():
                            break
                        idle_ticks += 1
                        if idle_ticks >= 10:
                            idle_ticks = 0
                            yield {"event": "ping", "data": "{}"}
            finally:
                orch.sse.unsubscribe(sub)

        return EventSourceResponse(_event_gen(), headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    async def api_update_config(request: Request):
        if request.method == "GET":
            return JSONResponse({"ok": True, "config": orch.serialize_config()})
        body = await _parse_json_body(request)
        try:
            updated = await asyncio.to_thread(orch.update_config, body)
        except (ValueError, PermissionError, RuntimeError) as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return JSONResponse({"ok": True, "config": updated})

    async def api_start_scan(_request: Request):
        res = orch.start_scan()
        return JSONResponse(res, status_code=200 if res.get("ok") else 409)

    async def api_cancel_scan(_request: Request):
        res = await asyncio.to_thread(orch.cancel_scan)
        return JSONResponse(res)

    async def api_engine_stop_all(_request: Request):
        res = await asyncio.to_thread(orch.stop_all_activity)
        return JSONResponse({"status": "stopped", "stoppedCount": int(res.get("subprocesses_terminated") or 0), **res})

    async def api_staging_force_clear(_request: Request):
        res = await asyncio.to_thread(orch.force_clear_staging)
        return JSONResponse(res, status_code=200 if res.get("ok") else 400)

    async def api_watcher(request: Request):
        body = await _parse_json_body(request)
        enabled = bool(body.get("enabled", False))
        res = await asyncio.to_thread(orch.set_watcher, enabled)
        return JSONResponse(res)

    async def api_reload_queue(_request: Request):
        count = await asyncio.to_thread(orch.reload_staged_from_disk, True)
        return JSONResponse({"ok": True, "staged_count": count, "queue": orch.serialize_queue()})

    async def api_consult_item(request: Request):
        item_id = request.path_params["item_id"]
        body = await _parse_json_body(request)
        wait_flag = bool(body.get("wait", False))
        force_split = bool(body.get("force_split", False))
        tier4_unleashed = bool(body.get("tier4_unleashed", False))
        force_recheck = bool(body.get("force_recheck", False))
        res = await asyncio.to_thread(
            orch.consult_item,
            item_id,
            wait_flag,
            force_split,
            tier4_unleashed,
            force_recheck,
        )
        return JSONResponse(res, status_code=200 if res.get("ok") else 404)

    async def api_ai_test(_request: Request):
        res = await asyncio.to_thread(orch.test_ai_connection)
        return JSONResponse(res)

    async def api_ai_solve_folder(request: Request):
        body = await _parse_json_body(request)
        wait_flag = bool(body.get("wait", False))
        tier4_unleashed = bool(body.get("tier4_unleashed", False))
        res = await asyncio.to_thread(orch.solve_folder_with_ai, wait_flag, tier4_unleashed)
        return JSONResponse(res, status_code=200 if res.get("ok") else 409)

    async def api_override_item(request: Request):
        item_id = request.path_params["item_id"]
        body = await _parse_json_body(request)
        res = await asyncio.to_thread(orch.manual_override_item, item_id, body)
        return JSONResponse(res, status_code=200 if res.get("ok") else 404)

    async def api_promote_item(request: Request):
        item_id = request.path_params["item_id"]
        body = await _parse_json_body(request)
        force = bool(body.get("force", True))
        conflict_resolution = body.get("conflict_resolution")
        res = await asyncio.to_thread(orch.promote_item, item_id, force, conflict_resolution)
        return JSONResponse(res, status_code=200 if res.get("ok") else 400)

    async def api_resolve_item_conflict(request: Request):
        item_id = request.path_params["item_id"]
        body = await _parse_json_body(request)
        resolution = str(body.get("resolution") or body.get("conflict_resolution") or "")
        promote_now = bool(body.get("promote_now", False))
        res = await asyncio.to_thread(orch.resolve_item_conflict, item_id, resolution, promote_now)
        return JSONResponse(res, status_code=200 if res.get("ok") else 400)

    async def api_remove_item(request: Request):
        item_id = request.path_params["item_id"]
        body = await _parse_json_body(request)
        delete_source = bool(body.get("delete_source", False))
        res = await asyncio.to_thread(orch.remove_item, item_id, delete_source)
        return JSONResponse(res, status_code=200 if res.get("ok") else 404)

    async def api_promote_all(_request: Request):
        res = await asyncio.to_thread(orch.promote_all_verified)
        return JSONResponse(res)

    async def api_tmdb_search(request: Request):
        q = request.query_params.get("q", "")
        media_type = request.query_params.get("type", "tv")
        try:
            season_num = int(request.query_params.get("season", "1") or 1)
        except ValueError:
            season_num = 1
        yr_raw = request.query_params.get("year", "")
        year = int(yr_raw) if (yr_raw and yr_raw.isdigit()) else None
        res = await asyncio.to_thread(orch.search_tmdb_candidates, q, media_type, season_num, year)
        return JSONResponse(res)

    async def api_library(request: Request):
        qp = request.query_params
        try:
            page = max(1, int(qp.get("page", "1") or 1))
        except ValueError:
            page = 1
        try:
            limit = max(1, min(500, int(qp.get("limit", "100") or 100)))
        except ValueError:
            limit = 100
        res = await asyncio.to_thread(
            orch.list_unified_library,
            page,
            limit,
            str(qp.get("category") or "all").strip(),
            str(qp.get("source") or qp.get("source_filter") or "all").strip(),
            str(qp.get("q") or qp.get("query") or "").strip(),
            str(qp.get("sort") or qp.get("sort_by") or "date").strip(),
            str(qp.get("dir") or qp.get("sort_dir") or "desc").strip(),
            str(qp.get("refresh") or "0").strip().lower() in ("1", "true", "yes"),
            str(qp.get("root") or qp.get("library_root") or "all").strip(),
        )
        return JSONResponse(res)

    async def api_history(request: Request):
        try:
            limit = max(1, min(500, int(request.query_params.get("limit", "120") or 120)))
        except ValueError:
            limit = 120
        res = await asyncio.to_thread(orch.list_unified_library, 1, limit, "all", "promoted")
        return JSONResponse(res)

    async def api_clean(request: Request):
        body = await _parse_json_body(request)
        dry_run = bool(body.get("dry_run", False))
        max_age = float(body.get("max_age_hours", 0.0) or 0.0)
        res = await asyncio.to_thread(orch.clean_temp_files, dry_run, max_age)
        return JSONResponse(res)

    async def api_fs_browse(request: Request):
        raw_p = request.query_params.get("path", "")
        listing = await asyncio.to_thread(list_server_directories, raw_p, cfg)
        return JSONResponse({"ok": True, **listing})

    async def api_fs_pick_native(request: Request):
        verdict = getattr(request.state, "auth", None) or evaluate_request_auth(request, cfg, signing_secret)
        if not verdict.get("is_localhost"):
            return JSONResponse(
                {"ok": False, "error": "Native OS dialog is available on localhost only; use Remote Folder Picker."},
                status_code=403,
            )
        body = await _parse_json_body(request)
        initial_dir = str(body.get("initial_dir") or "")
        title = str(body.get("title") or "Select Folder — Redroom")
        selected = await asyncio.to_thread(browse_native_os_folder, initial_dir, title)
        return JSONResponse({"ok": True, "selected": selected or ""})

    async def api_open_logs_folder(request: Request):
        verdict = getattr(request.state, "auth", None) or evaluate_request_auth(request, cfg, signing_secret)
        if not verdict.get("is_localhost") or os.name != "nt":
            return JSONResponse({"ok": False, "error": "Available on local Windows desktop only."}, status_code=403)
        log_dir = Path(cfg.log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer.exe", str(log_dir)])
        return JSONResponse({"ok": True, "path": str(log_dir)})

    async def api_remote_info(_request: Request):
        tok = ensure_api_token(cfg, persist=True)
        net = await asyncio.to_thread(detect_network_urls, cfg.web_port)
        qr_target = net.get("preferred_remote_url") or net.get("localhost_url")
        qr_svg = generate_qr_svg(qr_target)
        return JSONResponse(
            {
                "ok": True,
                "network": net,
                "qr_target": qr_target,
                "qr_svg": qr_svg,
                "pin_configured": bool((cfg.admin_pin_hash or "").strip()),
                "trust_localhost": bool(cfg.trust_localhost),
                "trust_tailscale_headers": bool(cfg.trust_tailscale_headers),
                "api_token": tok,
            }
        )

    async def api_remote_qr(request: Request):
        url = (request.query_params.get("url") or "").strip()
        if not url:
            url = f"http://127.0.0.1:{cfg.web_port}"
        return JSONResponse({"ok": True, "url": url, "qr_svg": generate_qr_svg(url)})

    async def api_remote_tailscale(request: Request):
        body = await _parse_json_body(request)
        enable = bool(body.get("enabled", True))
        if enable:
            ok, msg, st = await asyncio.to_thread(enable_tailscale_https, cfg.web_port)
        else:
            ok, msg, st = await asyncio.to_thread(disable_tailscale_https, cfg.web_port)
        orch.log(f"[Tailscale Serve] {msg}", level="OK" if ok else "WARN")
        return JSONResponse({"ok": ok, "message": msg, "tailscale": st})

    async def api_system_autostart(request: Request):
        body = await _parse_json_body(request)
        enable = bool(body.get("enabled", False))
        if enable:
            res = await asyncio.to_thread(install_windows_autostart)
        else:
            res = await asyncio.to_thread(remove_windows_autostart)
        return JSONResponse(res)

    async def api_system_shutdown(_request: Request):
        asyncio.get_running_loop().call_later(0.15, orch.shutdown_engine)
        return JSONResponse({"ok": True, "shutting_down": True})

    def _enforce_stream_token_folder_scope(request: Request, target_mkv: Path) -> JSONResponse | None:
        verdict = getattr(request.state, "auth", None) or {}
        if verdict.get("mode") == "media_stream_token":
            tok = str(verdict.get("stream_token") or request.query_params.get("st") or "")
            if not verify_media_stream_token(tok, signing_secret, folder_path=target_mkv.parent):
                return JSONResponse(
                    {"ok": False, "error": "Stream token scope does not match requested media folder."},
                    status_code=403,
                )
        return None

    async def api_history_verify(request: Request):
        body = await _parse_json_body(request)
        rel_p = str(body.get("relative_path") or "")
        res = await asyncio.to_thread(orch.verify_promoted_history_item, rel_p)
        return JSONResponse(res, status_code=200 if res.get("ok") else 400)

    async def api_media_info(request: Request):
        item_id = request.query_params.get("item_id", "")
        variant = request.query_params.get("variant", "0")
        history_rel = request.query_params.get("history_rel", "")
        try:
            payload = await asyncio.to_thread(
                build_media_info_payload,
                request,
                orch,
                cfg,
                signing_secret,
                item_id,
                variant,
                history_rel,
            )
            return JSONResponse(payload)
        except FileNotFoundError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except PermissionError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=403)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_media_stream(request: Request):
        item_id = request.query_params.get("item_id", "")
        variant = request.query_params.get("variant", "0")
        history_rel = request.query_params.get("history_rel", "")
        try:
            start_sec = max(0.0, float(request.query_params.get("start", "0") or 0.0))
        except ValueError:
            start_sec = 0.0
        try:
            audio_idx = max(0, int(request.query_params.get("audio_idx", "0") or 0))
        except ValueError:
            audio_idx = 0
        force_tc = request.query_params.get("transcode", "0") == "1"
        try:
            target_mkv, _title, _vars = resolve_media_target(orch, cfg, item_id, variant, history_rel)
        except FileNotFoundError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except (PermissionError, ValueError) as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

        scope_err = _enforce_stream_token_folder_scope(request, target_mkv)
        if scope_err is not None:
            return scope_err
        return await stream_fmp4_response(
            cfg,
            target_mkv,
            start_seconds=start_sec,
            audio_idx=audio_idx,
            force_transcode=force_tc,
        )

    async def api_media_raw(request: Request):
        item_id = request.query_params.get("item_id", "")
        variant = request.query_params.get("variant", "0")
        history_rel = request.query_params.get("history_rel", "")
        try:
            target_mkv, _title, _vars = resolve_media_target(orch, cfg, item_id, variant, history_rel)
        except FileNotFoundError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except (PermissionError, ValueError) as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

        scope_err = _enforce_stream_token_folder_scope(request, target_mkv)
        if scope_err is not None:
            return scope_err
        return await serve_byte_range_file(request, target_mkv, content_type="video/x-matroska")

    async def api_media_subtitles(request: Request):
        item_id = request.query_params.get("item_id", "")
        variant = request.query_params.get("variant", "0")
        history_rel = request.query_params.get("history_rel", "")
        sub_name = (request.query_params.get("name") or "").strip()
        fmt = (request.query_params.get("format") or "vtt").strip().lower()
        try:
            start_sec = max(0.0, float(request.query_params.get("start", "0") or 0.0))
        except ValueError:
            start_sec = 0.0
        try:
            target_mkv, _title, _vars = resolve_media_target(orch, cfg, item_id, variant, history_rel)
        except FileNotFoundError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except (PermissionError, ValueError) as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

        scope_err = _enforce_stream_token_folder_scope(request, target_mkv)
        if scope_err is not None:
            return scope_err

        subs = discover_sidecar_subtitles(target_mkv)
        if not subs:
            return JSONResponse({"ok": False, "error": "No sidecar SRT subtitles found."}, status_code=404)
        chosen = next((s for s in subs if s["filename"].lower() == sub_name.lower()), subs[0]) if sub_name else subs[0]
        srt_path: Path = chosen["path"]
        raw_txt = await asyncio.to_thread(read_srt_text_resilient, srt_path)

        if fmt == "srt":
            safe_fn = srt_path.name.replace('"', "'")
            return PlainTextResponse(
                raw_txt,
                media_type="application/x-subrip; charset=utf-8",
                headers={
                    "Content-Disposition": f'inline; filename="{safe_fn}"',
                    "Cache-Control": "no-store",
                },
            )

        vtt_txt = srt_to_webvtt(raw_txt, offset_seconds=start_sec)
        return PlainTextResponse(
            vtt_txt,
            media_type="text/vtt; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    async def api_media_playlist_m3u(request: Request):
        item_id = request.query_params.get("item_id", "")
        variant = request.query_params.get("variant", "0")
        history_rel = request.query_params.get("history_rel", "")
        active_sub = (request.query_params.get("sub") or "").strip()
        try:
            info = await asyncio.to_thread(
                build_media_info_payload,
                request,
                orch,
                cfg,
                signing_secret,
                item_id,
                variant,
                history_rel,
            )
            target_mkv, _t, _v = resolve_media_target(orch, cfg, item_id, variant, history_rel)
        except FileNotFoundError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except (PermissionError, ValueError) as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

        scope_err = _enforce_stream_token_folder_scope(request, target_mkv)
        if scope_err is not None:
            return scope_err

        subs_list = info.get("subtitles") or []
        sub_url = ""
        if active_sub.lower() != "off" and subs_list:
            matched_sub = next(
                (s for s in subs_list if s["filename"].lower() == active_sub.lower()),
                subs_list[0],
            )
            sub_url = matched_sub.get("srt_url") or ""

        m3u_txt = build_m3u_playlist(
            title=info.get("title") or target_mkv.stem,
            duration_seconds=float(info.get("duration_seconds") or 0.0),
            raw_video_url=info["launch"]["raw_url"],
            subtitle_srt_url=sub_url,
        )
        clean_stem = (
            "".join(c for c in (info.get("title") or "preview") if c.isalnum() or c in " -_()").strip() or "preview"
        )
        return Response(
            content=m3u_txt.encode("utf-8"),
            media_type="audio/x-mpegurl; charset=utf-8",
            headers={
                "Content-Disposition": f'inline; filename="{clean_stem}.m3u"',
                "Cache-Control": "no-store",
            },
        )

    async def api_media_launch_local(request: Request):
        verdict = getattr(request.state, "auth", None) or evaluate_request_auth(request, cfg, signing_secret)
        if not verdict.get("is_localhost"):
            return JSONResponse(
                {
                    "ok": False,
                    "error": (
                        "Local desktop player launch is only valid from localhost; use Mobile/Remote VLC or .m3u "
                        "stream on remote devices."
                    ),
                },
                status_code=403,
            )
        body = await _parse_json_body(request)
        item_id = str(body.get("item_id") or "")
        variant = str(body.get("variant") or "0")
        history_rel = str(body.get("history_rel") or "")
        active_sub = str(body.get("sub") or "")
        start_sec = float(body.get("start_seconds") or 0.0)
        try:
            target_mkv, disp_title, _vars = resolve_media_target(orch, cfg, item_id, variant, history_rel)
            subs = discover_sidecar_subtitles(target_mkv)
            res = await asyncio.to_thread(launch_local_media_player, target_mkv, subs, active_sub, start_sec)
            if res.get("ok"):
                sub_summary = ", ".join(res.get("subtitles_loaded") or []) or "none"
                orch.log(f"🎬 [Viewer] Launched '{disp_title}' in {res.get('player')} (subtitles: {sub_summary}).")
            return JSONResponse(res, status_code=200 if res.get("ok") else 500)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_engine_suspend(request: Request):
        body = await _parse_json_body(request)
        suspend_val = body.get("suspend", None)
        res = await asyncio.to_thread(
            orch.suspend_resume_subprocesses,
            bool(suspend_val) if suspend_val is not None else None,
        )
        return JSONResponse(res)

    async def api_engine_dry_run(request: Request):
        body = await _parse_json_body(request)
        enabled = bool(body.get("enabled", False))
        res = await asyncio.to_thread(orch.set_dry_run_mode, enabled)
        return JSONResponse(res)

    async def api_queue_next(request: Request):
        item_id = request.path_params["item_id"]
        res = await asyncio.to_thread(orch.promote_queue_next, item_id)
        return JSONResponse(res, status_code=200 if res.get("ok") else 404)

    async def api_notifications_get(_request: Request):
        res = await asyncio.to_thread(orch.get_notifications)
        return JSONResponse(res)

    async def api_notifications_post(request: Request):
        body = await _parse_json_body(request)
        res = await asyncio.to_thread(orch.update_notifications, body)
        return JSONResponse(res)

    async def api_notifications_test(_request: Request):
        res = await asyncio.to_thread(orch.test_notification)
        return JSONResponse(res)

    async def api_config_snapshots(request: Request):
        if request.method == "POST":
            body = await _parse_json_body(request)
            reason = str(body.get("reason") or "Manual Snapshot").strip()
            res = await asyncio.to_thread(orch.create_config_snapshot, reason)
            return JSONResponse(res)
        snaps = await asyncio.to_thread(orch.list_config_snapshots)
        return JSONResponse({"ok": True, "snapshots": snaps})

    async def api_config_snapshots_restore(request: Request):
        body = await _parse_json_body(request)
        snap_id = str(body.get("id") or body.get("snapshot_id") or "").strip()
        res = await asyncio.to_thread(orch.restore_config_snapshot, snap_id)
        return JSONResponse(res, status_code=200 if res.get("ok") else 404)

    async def api_config_export(request: Request):
        fmt = (request.query_params.get("format") or "json").strip().lower()
        txt = await asyncio.to_thread(orch.export_config_bundle, fmt)
        ext = "yaml" if fmt in ("yaml", "yml") else "json"
        media_type = "text/yaml; charset=utf-8" if ext == "yaml" else "application/json; charset=utf-8"
        return Response(
            content=txt.encode("utf-8"),
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="redroom-config.{ext}"'},
        )

    async def api_config_import(request: Request):
        body = await _parse_json_body(request)
        raw = body.get("payload") if "payload" in body else body
        try:
            res = await asyncio.to_thread(orch.import_config_bundle, raw)
            return JSONResponse(res)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_scheduler_status(_request: Request):
        res = await asyncio.to_thread(orch.get_scheduler_status)
        return JSONResponse(res)

    async def api_scheduler_update(request: Request):
        body = await _parse_json_body(request)
        res = await asyncio.to_thread(orch.update_schedule, body)
        return JSONResponse(res)

    async def api_scheduler_defer(request: Request):
        body = await _parse_json_body(request)
        try:
            mins = int(body.get("minutes", 60))
        except (TypeError, ValueError):
            mins = 60
        res = await asyncio.to_thread(orch.defer_scheduler, mins)
        return JSONResponse(res)

    async def api_doctor(_request: Request):
        res = await asyncio.to_thread(orch.run_system_doctor)
        return JSONResponse(res)

    async def api_coexistence_status(_request: Request):
        res = await asyncio.to_thread(orch.get_coexistence_status)
        return JSONResponse(res)

    async def api_coexistence_apply(request: Request):
        body = await _parse_json_body(request)
        preset = str(body.get("preset") or "align_housekeeping_media_parity").strip()
        res = await asyncio.to_thread(orch.apply_coexistence_recommendations, preset)
        return JSONResponse(res)

    async def api_system_backup(_request: Request):
        res = await asyncio.to_thread(orch.create_backup_archive)
        return JSONResponse(res)

    async def api_system_diagnostic_bundle(_request: Request):
        bundle_path = await asyncio.to_thread(orch.export_diagnostic_bundle)
        return FileResponse(
            bundle_path,
            media_type="application/zip",
            filename=bundle_path.name,
        )

    async def api_system_dependencies(_request: Request):
        from foundation_core import MODULE_VERSION as fc_ver, SDK_VERSION

        return JSONResponse(
            {
                "ok": True,
                "app": "Redroom",
                "version": __version__,
                "foundationSdk": {"version": SDK_VERSION, "moduleVersion": fc_ver},
                "dependencies": {
                    "foundation_core": fc_ver,
                    "Foundation.Core": SDK_VERSION,
                    "Foundation.Installer": SDK_VERSION,
                    "Foundation.Sidecars": SDK_VERSION,
                    "Foundation.Launcher": SDK_VERSION,
                },
            }
        )

    async def api_media_multipart_normalize(request: Request):
        body = await _parse_json_body(request)
        from redroom.core.multipart import (
            detect_and_normalize_plex_part_filename,
            normalize_multipart_directory,
        )

        dir_str = str(body.get("directory") or body.get("folder") or "").strip()
        path_str = str(body.get("path") or body.get("file_path") or "").strip()
        dry_run = bool(body.get("dry_run", False))
        if path_str:
            info = detect_and_normalize_plex_part_filename(path_str)
            return JSONResponse({"ok": True, "info": info.to_dict() if info else None})
        target_dir = Path(dir_str) if dir_str else Path(cfg.processed_dir)
        res = await asyncio.to_thread(normalize_multipart_directory, target_dir, dry_run=dry_run)
        is_ok = bool(res.get("ok") or res.get("status") == "ok")
        return JSONResponse(
            {"ok": is_ok, "status": "ok" if is_ok else "error", **res}, status_code=200 if is_ok else 400
        )

    async def api_media_multipart_merge(request: Request):
        body = await _parse_json_body(request)
        from redroom.core.multipart import group_multipart_media_files, merge_multipart_media_group

        raw_paths = body.get("part_paths") or body.get("paths") or []
        part_paths = [Path(str(p)) for p in raw_paths if p]
        dry_run = bool(body.get("dry_run", False))
        if not part_paths:
            dir_str = str(body.get("directory") or body.get("folder") or "").strip()
            target_dir = Path(dir_str) if dir_str else Path(cfg.processed_dir)
            groups = (
                {k: v for k, v in group_multipart_media_files(target_dir).items() if len(v) >= 2}
                if target_dir.exists()
                else {}
            )
            if dry_run or not groups:
                return JSONResponse(
                    {"ok": True, "status": "dry_run" if dry_run else "no_groups", "groups_found": len(groups)}
                )
            part_paths = [p.source_path for p in next(iter(groups.values()))]
        delete_parts = bool(body.get("delete_parts", False))
        res = await asyncio.to_thread(
            merge_multipart_media_group,
            part_files_or_dir=part_paths,
            config=cfg,
            delete_source_parts=delete_parts,
        )
        ok = bool(res.get("ok") or res.get("status") in ("merged", "single_part"))
        if ok:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(orch.pipeline.library_index.refresh, True)
        return JSONResponse({"ok": ok, "status": "merged" if ok else "error", **res}, status_code=200 if ok else 400)

    async def api_staging_multipart_stitch(request: Request):
        body = await _parse_json_body(request)
        group_key = str(body.get("group_key") or body.get("item_id") or "").strip()
        res = await asyncio.to_thread(orch.stitch_staged_group, group_key)
        return JSONResponse(res)

    async def api_staging_multipart_mode(request: Request):
        body = await _parse_json_body(request)
        mode = str(body.get("mode") or body.get("multipart_handling_mode") or "merge").strip()
        res = await asyncio.to_thread(orch.set_staging_multipart_mode, mode)
        return JSONResponse(res)

    routes = [
        Route("/", index_page, methods=["GET"]),
        Route("/index.html", index_page, methods=["GET"]),
        Route("/manifest.webmanifest", manifest_route, methods=["GET"]),
        Route("/sw.js", sw_route, methods=["GET"]),
        Route("/favicon.ico", favicon_route, methods=["GET"]),
        Route("/api/health", api_health, methods=["GET"]),
        Route("/api/v1/health", api_health, methods=["GET"]),
        Route("/api/v1/auth/status", api_auth_status, methods=["GET"]),
        Route("/api/v1/auth/unlock", api_auth_unlock, methods=["POST"]),
        Route("/api/v1/auth/logout", api_auth_logout, methods=["POST"]),
        Route("/api/v1/auth/pin", api_auth_set_pin, methods=["POST"]),
        Route("/api/v1/auth/token/rotate", api_auth_rotate_token, methods=["POST"]),
        Route("/api/v1/state", api_state, methods=["GET"]),
        Route("/api/v1/status", api_state, methods=["GET"]),
        Route("/api/v1/telemetry", api_telemetry, methods=["GET"]),
        Route("/api/v1/events", api_events, methods=["GET"]),
        Route("/api/v1/config", api_update_config, methods=["GET", "POST"]),
        Route("/api/v1/config/snapshots", api_config_snapshots, methods=["GET", "POST"]),
        Route("/api/v1/config/snapshots/restore", api_config_snapshots_restore, methods=["POST"]),
        Route("/api/v1/config/export", api_config_export, methods=["GET"]),
        Route("/api/v1/config/import", api_config_import, methods=["POST"]),
        Route("/api/v1/scan", api_start_scan, methods=["POST"]),
        Route("/api/v1/scan/cancel", api_cancel_scan, methods=["POST"]),
        Route("/api/v1/engine/stop_all", api_engine_stop_all, methods=["POST"]),
        Route("/api/v1/jobs/stop-all", api_engine_stop_all, methods=["POST"]),
        Route("/api/v1/engine/suspend", api_engine_suspend, methods=["POST"]),
        Route("/api/v1/engine/dry-run", api_engine_dry_run, methods=["POST"]),
        Route("/api/v1/staging/force_clear", api_staging_force_clear, methods=["POST"]),
        Route("/api/v1/watcher", api_watcher, methods=["POST"]),
        Route("/api/v1/queue/reload", api_reload_queue, methods=["POST"]),
        Route("/api/v1/ai/test", api_ai_test, methods=["POST"]),
        Route("/api/v1/ai/solve-folder", api_ai_solve_folder, methods=["POST"]),
        Route("/api/v1/items/{item_id}/consult", api_consult_item, methods=["POST"]),
        Route("/api/v1/items/{item_id}/override", api_override_item, methods=["POST"]),
        Route("/api/v1/items/{item_id}/promote", api_promote_item, methods=["POST"]),
        Route("/api/v1/items/{item_id}/queue-next", api_queue_next, methods=["POST"]),
        Route("/api/v1/items/{item_id}/resolve-conflict", api_resolve_item_conflict, methods=["POST"]),
        Route("/api/v1/items/{item_id}/remove", api_remove_item, methods=["POST"]),
        Route("/api/v1/promote-all", api_promote_all, methods=["POST"]),
        Route("/api/v1/tmdb/search", api_tmdb_search, methods=["GET"]),
        Route("/api/v1/library", api_library, methods=["GET"]),
        Route("/api/v1/library/verify", api_history_verify, methods=["POST"]),
        Route("/api/v1/history", api_history, methods=["GET"]),
        Route("/api/v1/history/verify", api_history_verify, methods=["POST"]),
        Route("/api/v1/media/info", api_media_info, methods=["GET"]),
        Route("/api/v1/media/stream", api_media_stream, methods=["GET"]),
        Route("/api/v1/media/raw/{filename:path}", api_media_raw, methods=["GET", "HEAD"]),
        Route("/api/v1/media/subtitles", api_media_subtitles, methods=["GET"]),
        Route("/api/v1/media/playlist.m3u", api_media_playlist_m3u, methods=["GET"]),
        Route("/api/v1/media/launch-local", api_media_launch_local, methods=["POST"]),
        Route("/api/v1/media/multipart/normalize", api_media_multipart_normalize, methods=["POST"]),
        Route("/api/v1/media/multipart/merge", api_media_multipart_merge, methods=["POST"]),
        Route("/api/v1/staging/multipart/stitch", api_staging_multipart_stitch, methods=["POST"]),
        Route("/api/v1/staging/multipart/mode", api_staging_multipart_mode, methods=["POST"]),
        Route("/api/v1/system/dependencies", api_system_dependencies, methods=["GET"]),
        Route("/api/v1/clean", api_clean, methods=["POST"]),
        Route("/api/v1/fs/browse", api_fs_browse, methods=["GET"]),
        Route("/api/v1/fs/pick-native", api_fs_pick_native, methods=["POST"]),
        Route("/api/v1/logs/open-folder", api_open_logs_folder, methods=["POST"]),
        Route("/api/v1/remote/info", api_remote_info, methods=["GET"]),
        Route("/api/v1/remote/qr", api_remote_qr, methods=["GET"]),
        Route("/api/v1/remote/tailscale", api_remote_tailscale, methods=["POST"]),
        Route("/api/v1/notifications", api_notifications_get, methods=["GET"]),
        Route("/api/v1/notifications", api_notifications_post, methods=["POST"]),
        Route("/api/v1/notifications/test", api_notifications_test, methods=["POST"]),
        Route("/api/v1/scheduler/status", api_scheduler_status, methods=["GET"]),
        Route("/api/v1/scheduler/update", api_scheduler_update, methods=["POST"]),
        Route("/api/v1/scheduler/defer", api_scheduler_defer, methods=["POST"]),
        Route("/api/v1/doctor", api_doctor, methods=["GET", "POST"]),
        Route("/api/v1/system/doctor/run", api_doctor, methods=["GET", "POST"]),
        Route("/api/v1/system/drives", api_system_drives, methods=["GET"]),
        Route("/api/v1/coexistence/status", api_coexistence_status, methods=["GET"]),
        Route("/api/coexistence/status", api_coexistence_status, methods=["GET"]),
        Route("/api/v1/coexistence/apply-recommendations", api_coexistence_apply, methods=["POST"]),
        Route("/api/coexistence/apply-recommendations", api_coexistence_apply, methods=["POST"]),
        Route("/api/v1/system/backup", api_system_backup, methods=["POST"]),
        Route("/api/v1/system/diagnostic-bundle", api_system_diagnostic_bundle, methods=["GET"]),
        Route("/api/v1/system/autostart", api_system_autostart, methods=["POST"]),
        Route("/api/v1/system/shutdown", api_system_shutdown, methods=["POST"]),
        Route("/api/v1/shutdown", api_system_shutdown, methods=["POST"]),
        Mount("/static", StaticFiles(directory=str(static_dir)), name="static"),
    ]

    class _MediaSafeGZipMiddleware(GZipMiddleware):
        """Skips GZip buffering/compression on SSE event streams, live video streams & HTTP 206 byte-range downloads."""

        async def __call__(self, scope, receive, send):
            if scope.get("type") == "http":
                p = scope.get("path") or ""
                if p.startswith("/api/v1/media/raw/") or p in ("/api/v1/media/stream", "/api/v1/events"):
                    await self.app(scope, receive, send)
                    return
            await super().__call__(scope, receive, send)

    middleware = [
        Middleware(_MediaSafeGZipMiddleware, minimum_size=800),
        Middleware(RedroomAuthMiddleware, config=cfg, signing_secret=signing_secret),
    ]

    app = Starlette(routes=routes, middleware=middleware, lifespan=_lifespan)
    app.state.config = cfg
    app.state.orchestrator = orch
    return app
