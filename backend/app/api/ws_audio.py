"""
Project Cura - WebSocket Audio & Transcription Endpoints.

Accepts streaming audio over WebSocket, streams directly to Deepgram WebSocket
for instant transcription, and returns real-time transcript updates.
Falls back to local Whisper buffering if Deepgram is unavailable.
"""

import asyncio
import contextlib
import hashlib
import json
import logging
import time
from collections import defaultdict

import httpx
import numpy as np
import websockets
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)

from app.config import DEFAULT_ORG_ID, get_settings
from app.core.errors import QuotaExceeded
from app.middleware.auth import decode_token, get_current_user
from app.middleware.rate_limiter import acquire_ws_slot, enforce_rate_limit, release_ws_slot
from app.services.audio_storage import save_audio_to_storage
from app.services.quota import (
    BYTES_PER_AUDIO_SECOND,
    consume_audio_seconds,
    ensure_audio_quota_available,
)
from app.services.transcriber import transcribe_audio

logger = logging.getLogger(__name__)

router = APIRouter()

# Audio & upload limits
MAX_AUDIO_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
ALLOWED_AUDIO_CONTENT_TYPES = {"audio/wav", "audio/x-wav", "audio/wave", "audio/webm"}
_UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MB

# Retained for backward-compatible test fixture resets; limit enforcement uses rate_limiter.py
_token_rate_windows: dict[str, list[float]] = defaultdict(list)

# Cached Deepgram project IDs keyed by SHA-256 of the API key
_deepgram_project_ids: dict[str, str] = {}

# Audio parameters
SAMPLE_RATE = 16000  # 16kHz
BYTES_PER_SAMPLE = 2  # 16-bit PCM
FALLBACK_BUFFER_SECONDS = 2.0  # Only used if falling back to local Whisper
FALLBACK_BUFFER_BYTES = int(SAMPLE_RATE * FALLBACK_BUFFER_SECONDS * BYTES_PER_SAMPLE)

# Speaker diarization - energy-based (only for fallback)
SILENCE_ENERGY_THRESHOLD = 0.02
SPEAKER_CHANGE_SILENCE_MS = 800

# Deepgram reconnection settings
MAX_DG_RECONNECT_ATTEMPTS = 3
DG_RECONNECT_BASE_DELAY = 1.0  # seconds


@router.get("/api/v1/transcribe/token")
async def get_temp_transcribe_token(user: dict = Depends(get_current_user)) -> dict:
    """
    Generate a restricted, temporary Deepgram API token for direct browser client access.
    Self-destructs automatically in 5 minutes. Never returns the master API key.
    """
    settings = get_settings()
    api_key = (settings.DEEPGRAM_API_KEY or "").strip()
    if not api_key:
        raise HTTPException(status_code=503, detail="Temporary transcription token unavailable")

    username = str(user.get("username") or "unknown")
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    await enforce_rate_limit(
        scope="transcribe_token",
        identity=username,
        limit=settings.RATE_LIMIT_TRANSCRIBE_TOKEN_PER_HOUR,
        window_seconds=3600,
        detail="Temporary transcription token rate limit exceeded (10 per hour).",
    )
    await ensure_audio_quota_available(org_id=org_id)

    headers = {
        "Authorization": f"Token {api_key}",
        "Content-Type": "application/json",
    }
    key_digest = hashlib.sha256(api_key.encode()).hexdigest()

    async with httpx.AsyncClient() as client:
        try:
            project_id = _deepgram_project_ids.get(key_digest)
            if not project_id:
                projects_resp = await client.get(
                    "https://api.deepgram.com/v1/projects",
                    headers=headers,
                    timeout=5.0,
                )
                if projects_resp.status_code != 200:
                    logger.error(
                        "Failed to fetch Deepgram projects: status=%s",
                        projects_resp.status_code,
                    )
                    raise HTTPException(
                        status_code=503,
                        detail="Temporary transcription token unavailable",
                    )

                projects = projects_resp.json().get("projects", [])
                if not projects or not projects[0].get("project_id"):
                    raise HTTPException(
                        status_code=503,
                        detail="Temporary transcription token unavailable",
                    )
                project_id = projects[0]["project_id"]
                _deepgram_project_ids[key_digest] = project_id

            payload = {
                "comment": "Cura Temporary Client Key",
                "scopes": ["usage:write"],
                "time_to_live_in_seconds": 300,
            }
            key_resp = await client.post(
                f"https://api.deepgram.com/v1/projects/{project_id}/keys",
                headers=headers,
                json=payload,
                timeout=5.0,
            )
            if key_resp.status_code not in (200, 201):
                logger.error(
                    "Failed to generate temporary Deepgram key: status=%s",
                    key_resp.status_code,
                )
                raise HTTPException(
                    status_code=503,
                    detail="Temporary transcription token unavailable",
                )

            key_data = key_resp.json()
            scoped_token = key_data.get("key")
            if not scoped_token or scoped_token == api_key:
                raise HTTPException(
                    status_code=503,
                    detail="Temporary transcription token unavailable",
                )

            return {
                "token": scoped_token,
                "project_id": project_id,
            }
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("Could not generate temporary Deepgram key: %s", e)
            raise HTTPException(
                status_code=503,
                detail="Temporary transcription token unavailable",
            ) from e


@router.post("/api/v1/transcribe/upload-audio/{session_id}")
async def upload_consultation_audio(
    session_id: str,
    file: UploadFile = File(...),
    patient_id: str = Form(...),
    user: dict = Depends(get_current_user),
) -> dict:
    """
    HTTP POST upload for full session audio.
    Accepts only audio/wav or audio/webm up to 25 MB.
    """
    base_content_type = (file.content_type or "").split(";")[0].strip().lower()
    if base_content_type not in ALLOWED_AUDIO_CONTENT_TYPES:
        raise HTTPException(
            status_code=415,
            detail="Unsupported media type. Only audio/wav and audio/webm are accepted.",
        )

    chunks: list[bytes] = []
    total_size = 0
    while True:
        chunk = await file.read(_UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > MAX_AUDIO_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail="Audio file exceeds the 25 MB size limit.",
            )
        chunks.append(chunk)

    content = b"".join(chunks)
    logger.info(
        "Received audio upload request for session %s (bytes=%d, content_type=%s, user=%s)",
        session_id,
        total_size,
        base_content_type,
        user.get("username", "unknown"),
    )
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    try:
        file_url = await save_audio_to_storage(
            session_id=session_id,
            patient_id=patient_id,
            audio_data=content,
            sample_rate=SAMPLE_RATE,
            content_type=base_content_type,
            org_id=org_id,
        )
        return {
            "status": "success",
            "audio_url": file_url,
            "session_id": session_id,
        }
    except Exception as e:
        logger.error("[%s] Audio upload failed: %s", session_id, e)
        raise HTTPException(status_code=500, detail=f"Failed to upload audio: {str(e)}") from e


def is_ws_open(ws) -> bool:
    """Check if the WebSocket connection is open across websockets versions."""
    if ws is None:
        return False
    try:
        from websockets import State

        ws_state = getattr(ws, "state", None)
        if isinstance(ws_state, State):
            return ws_state == State.OPEN
    except ImportError:
        pass
    closed = getattr(ws, "closed", None)
    if isinstance(closed, bool):
        return not closed
    return True


def _detect_speaker(
    audio_chunk: np.ndarray,
    prev_speaker: str,
    chunk_index: int,
) -> str:
    """Simple energy-based speaker detection (used only for local Whisper fallback)."""
    if chunk_index == 0:
        return "Doctor"

    frame_size = int(SAMPLE_RATE * 0.05)  # 50ms
    num_frames = len(audio_chunk) // frame_size
    if num_frames < 2:
        return prev_speaker

    frames = audio_chunk[: num_frames * frame_size].reshape(num_frames, frame_size)
    frame_energies = np.sqrt(np.mean(frames**2, axis=1))

    silence_threshold = max(SILENCE_ENERGY_THRESHOLD, np.mean(frame_energies) * 0.15)
    silent_frames = frame_energies < silence_threshold

    max_silence_run = 0
    current_run = 0
    for is_silent in silent_frames:
        if is_silent:
            current_run += 1
            max_silence_run = max(max_silence_run, current_run)
        else:
            current_run = 0

    silence_duration_ms = max_silence_run * 50

    if silence_duration_ms >= SPEAKER_CHANGE_SILENCE_MS:
        return "Patient" if prev_speaker == "Doctor" else "Doctor"

    return prev_speaker


def _build_deepgram_url(language: str | None) -> str:
    """Build the Deepgram WebSocket URL with low-latency streaming parameters."""
    url = (
        "wss://api.deepgram.com/v1/listen?"
        "model=nova-2&encoding=linear16&sample_rate=16000&channels=1"
        "&punctuate=true&interim_results=true&no_delay=true"
        "&endpointing=150&utterance_end_ms=1000&vad_events=true"
        "&diarize=true"
    )
    if language and language != "auto":
        url += f"&language={language}"
    return url


@router.websocket("/ws/v1/audio/{session_id}")
async def audio_websocket(
    websocket: WebSocket,
    session_id: str,
    language: str | None = None,
    token: str | None = Query(default=None),
) -> None:
    # Authenticate BEFORE calling accept()
    payload = decode_token(token) if token else None
    if not payload or not payload.get("sub") or payload.get("must_change_password"):
        logger.warning("[%s] Rejected unauthenticated WebSocket connection", session_id)
        await websocket.close(code=4401)
        return

    settings = get_settings()
    ws_user = str(payload.get("sub"))
    ws_org_id = str(payload.get("org_id") or DEFAULT_ORG_ID)
    ws_allowed, ws_active, slot_backend = await acquire_ws_slot(
        identity=ws_user,
        limit=settings.WS_MAX_CONCURRENT_PER_USER,
    )
    if not ws_allowed:
        logger.warning(
            "[%s] Rejected WebSocket connection: concurrent limit exceeded (user=%s active=%d max=%d)",
            session_id,
            ws_user,
            ws_active,
            settings.WS_MAX_CONCURRENT_PER_USER,
        )
        await websocket.close(code=4429)
        return

    dg_ws = None
    dg_receive_task = None
    heartbeat_task = None
    unbilled_dg_bytes = 0
    used_deepgram_stream = False
    segment_counter = 0

    try:
        await websocket.accept()
        logger.info("[%s] WebSocket connected (user: %s)", session_id, ws_user)

        dg_api_key = settings.DEEPGRAM_API_KEY
        use_deepgram = bool(dg_api_key and len(dg_api_key.strip()) > 0)

        dg_reconnect_count = 0
        dg_lock = asyncio.Lock()

        async def connect_deepgram() -> bool:
            """Connect (or reconnect) to Deepgram WebSocket. Returns True on success."""
            nonlocal dg_ws, dg_receive_task, used_deepgram_stream

            if not use_deepgram:
                return False
            await ensure_audio_quota_available(org_id=ws_org_id)
            url = _build_deepgram_url(language)
            try:
                headers = {"Authorization": f"Token {dg_api_key}"}
                try:
                    dg_ws = await asyncio.wait_for(
                        websockets.connect(
                            url,
                            additional_headers=headers,
                            ping_interval=20,
                            ping_timeout=10,
                        ),
                        timeout=10.0,
                    )
                except TypeError:
                    dg_ws = await asyncio.wait_for(
                        websockets.connect(
                            url,
                            extra_headers=headers,
                            ping_interval=20,
                            ping_timeout=10,
                        ),
                        timeout=10.0,
                    )
                used_deepgram_stream = True
                logger.info(
                    "[%s] Connected to Deepgram WebSocket (attempt %d)",
                    session_id,
                    dg_reconnect_count + 1,
                )

                if dg_receive_task and not dg_receive_task.done():
                    dg_receive_task.cancel()
                dg_receive_task = asyncio.create_task(receive_deepgram_transcripts())

                with contextlib.suppress(Exception):
                    await websocket.send_json(
                        {
                            "type": "status",
                            "data": {"status": "connected", "stt_engine": "deepgram"},
                        }
                    )

                return True
            except QuotaExceeded:
                raise
            except Exception as e:
                logger.error(
                    "[%s] Deepgram connection failed (attempt %d): %s",
                    session_id,
                    dg_reconnect_count + 1,
                    e,
                )
                dg_ws = None
                return False

        async def reconnect_deepgram() -> bool:
            """Attempt to reconnect to Deepgram with exponential backoff."""
            nonlocal dg_reconnect_count, dg_ws

            async with dg_lock:
                if is_ws_open(dg_ws):
                    return True

                for attempt in range(MAX_DG_RECONNECT_ATTEMPTS):
                    dg_reconnect_count += 1
                    delay = DG_RECONNECT_BASE_DELAY * (2**attempt)
                    logger.info(
                        "[%s] Reconnecting to Deepgram in %.1fs (attempt %d/%d)...",
                        session_id,
                        delay,
                        attempt + 1,
                        MAX_DG_RECONNECT_ATTEMPTS,
                    )

                    with contextlib.suppress(Exception):
                        await websocket.send_json(
                            {
                                "type": "status",
                                "data": {"status": "reconnecting", "attempt": attempt + 1},
                            }
                        )

                    await asyncio.sleep(delay)

                    if await connect_deepgram():
                        return True

                logger.error(
                    "[%s] Deepgram reconnection exhausted. Falling back to local Whisper.",
                    session_id,
                )
                with contextlib.suppress(Exception):
                    await websocket.send_json(
                        {
                            "type": "status",
                            "data": {"status": "fallback", "stt_engine": "whisper"},
                        }
                    )
                return False

        async def send_to_deepgram(data: bytes) -> bool:
            """Send audio data to Deepgram, handling dead sockets gracefully."""
            nonlocal dg_ws

            if not is_ws_open(dg_ws):
                success = await reconnect_deepgram()
                if not success:
                    return False

            try:
                await dg_ws.send(data)
                return True
            except QuotaExceeded:
                raise
            except Exception as e:
                logger.warning(
                    "[%s] Deepgram send failed: %s. Triggering reconnect.", session_id, e
                )
                dg_ws = None
                success = await reconnect_deepgram()
                if success:
                    try:
                        await dg_ws.send(data)
                        return True
                    except Exception:
                        return False
                return False

        all_audio_data = bytearray()
        fallback_buffer = bytearray()
        is_paused = False
        patient_id = "unknown"
        start_time = time.monotonic()
        current_speaker = "Doctor"

        async def receive_deepgram_transcripts():
            """Listen for Deepgram responses and forward them to the frontend."""
            nonlocal segment_counter
            try:
                while is_ws_open(dg_ws):
                    try:
                        res = await asyncio.wait_for(dg_ws.recv(), timeout=30.0)
                    except TimeoutError:
                        try:
                            await dg_ws.send(json.dumps({"type": "KeepAlive"}))
                        except Exception:
                            break
                        continue

                    data = json.loads(res)

                    if data.get("type") == "Results":
                        channel = data.get("channel", {})
                        alternatives = channel.get("alternatives", [])
                        if alternatives:
                            alt = alternatives[0]
                            text = alt.get("transcript", "").strip()
                            if not text:
                                continue

                            speaker_label = "Doctor"
                            words = alt.get("words", [])
                            if words:
                                speaker_counts = {}
                                for w in words:
                                    spk_id = w.get("speaker", 0)
                                    speaker_counts[spk_id] = speaker_counts.get(spk_id, 0) + 1
                                if speaker_counts:
                                    dominant_spk = max(speaker_counts, key=speaker_counts.get)
                                    speaker_label = "Doctor" if dominant_spk == 0 else "Patient"

                            is_final = data.get("is_final", False)
                            speech_final = data.get("speech_final", False)
                            if is_final:
                                segment_counter += 1
                            elapsed = time.monotonic() - start_time

                            response = {
                                "type": "transcript",
                                "data": {
                                    "text": text,
                                    "speaker": speaker_label,
                                    "timestamp": round(elapsed, 2),
                                    "is_final": is_final,
                                    "speech_final": speech_final,
                                },
                            }
                            try:
                                await websocket.send_json(response)
                            except Exception:
                                break

            except websockets.exceptions.ConnectionClosed as e:
                logger.warning(
                    "[%s] Deepgram WebSocket closed: code=%s reason=%s",
                    session_id,
                    e.code,
                    e.reason,
                )
            except Exception as e:
                logger.error("[%s] Deepgram receive error: %s", session_id, e)

            logger.info(
                "[%s] Deepgram receive task ended — will reconnect on next audio chunk",
                session_id,
            )

        if use_deepgram:
            try:
                await connect_deepgram()
            except QuotaExceeded as exc:
                with contextlib.suppress(Exception):
                    await websocket.send_json(
                        {
                            "type": "error",
                            "code": "quota_exceeded",
                            "detail": str(exc),
                            "reset_at": exc.reset_at,
                        }
                    )
                await websocket.close(code=4429)
                return
            if dg_ws is None:
                use_deepgram = False
                logger.warning(
                    "[%s] Initial Deepgram connection failed. Starting in Whisper-only mode.",
                    session_id,
                )

        async def process_fallback_audio():
            """Fallback processing using Local Whisper REST if Deepgram fails."""
            nonlocal segment_counter, current_speaker, fallback_buffer
            if not fallback_buffer:
                return

            chunk_bytes = bytes(fallback_buffer)
            fallback_buffer.clear()

            num_samples = len(chunk_bytes) // BYTES_PER_SAMPLE
            if num_samples == 0:
                return

            audio_array = np.frombuffer(chunk_bytes, dtype=np.int16).astype(np.float32)
            audio_array = audio_array / 32768.0

            current_speaker = _detect_speaker(audio_array, current_speaker, segment_counter)
            lang_code = language if (language and language != "auto") else None

            segments = transcribe_audio(audio_array, language=lang_code)

            for seg in segments:
                text = seg.get("text", "").strip()
                if not text:
                    continue

                lower = text.lower()
                if lower in (
                    "thank you.",
                    "thanks for watching.",
                    "you",
                    "...",
                    "thank you for watching.",
                    "bye.",
                    "subscribe",
                    "thanks.",
                ):
                    continue

                segment_counter += 1
                elapsed = time.monotonic() - start_time
                response = {
                    "type": "transcript",
                    "data": {
                        "text": text,
                        "speaker": current_speaker,
                        "timestamp": round(elapsed, 2),
                        "is_final": True,
                    },
                }
                with contextlib.suppress(Exception):
                    await websocket.send_json(response)

        async def heartbeat() -> None:
            while True:
                try:
                    await asyncio.sleep(15)
                    await websocket.send_json({"type": "ping", "data": {"ts": time.time()}})
                    if is_ws_open(dg_ws):
                        with contextlib.suppress(Exception):
                            await dg_ws.send(json.dumps({"type": "KeepAlive"}))
                except Exception:
                    break

        heartbeat_task = asyncio.create_task(heartbeat())

        while True:
            message = await websocket.receive()

            if message.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect(code=message.get("code", 1000))

            if "bytes" in message and message["bytes"]:
                if is_paused:
                    continue

                raw_bytes = message["bytes"]
                if len(all_audio_data) + len(raw_bytes) > MAX_AUDIO_UPLOAD_BYTES:
                    logger.warning("[%s] WebSocket audio exceeded 25 MB cap", session_id)
                    await websocket.close(code=1009, reason="Audio stream exceeds 25 MB limit")
                    break

                all_audio_data.extend(raw_bytes)

                if use_deepgram:
                    unbilled_dg_bytes += len(raw_bytes)
                    if unbilled_dg_bytes >= BYTES_PER_AUDIO_SECOND:
                        bill_seconds, unbilled_dg_bytes = divmod(
                            unbilled_dg_bytes, BYTES_PER_AUDIO_SECOND
                        )
                        try:
                            await consume_audio_seconds(org_id=ws_org_id, seconds=bill_seconds)
                        except QuotaExceeded as exc:
                            logger.warning(
                                "[%s] Closing Deepgram stream: audio quota exceeded (org=%s)",
                                session_id,
                                ws_org_id,
                            )
                            use_deepgram = False
                            if dg_ws:
                                with contextlib.suppress(Exception):
                                    await dg_ws.close()
                                dg_ws = None
                            with contextlib.suppress(Exception):
                                await websocket.send_json(
                                    {
                                        "type": "error",
                                        "code": "quota_exceeded",
                                        "detail": str(exc),
                                        "reset_at": exc.reset_at,
                                    }
                                )
                            await websocket.close(code=4429)
                            break

                    try:
                        sent = await send_to_deepgram(raw_bytes)
                    except QuotaExceeded as exc:
                        use_deepgram = False
                        with contextlib.suppress(Exception):
                            await websocket.send_json(
                                {
                                    "type": "error",
                                    "code": "quota_exceeded",
                                    "detail": str(exc),
                                    "reset_at": exc.reset_at,
                                }
                            )
                        await websocket.close(code=4429)
                        break

                    if not sent:
                        use_deepgram = False
                        fallback_buffer.extend(raw_bytes)
                        if len(fallback_buffer) >= FALLBACK_BUFFER_BYTES:
                            await process_fallback_audio()
                else:
                    fallback_buffer.extend(raw_bytes)
                    if len(fallback_buffer) >= FALLBACK_BUFFER_BYTES:
                        await process_fallback_audio()

            elif "text" in message and message["text"]:
                try:
                    control = json.loads(message["text"])
                except json.JSONDecodeError:
                    continue

                msg_type = control.get("type", "")
                action = control.get("action", "")

                if msg_type == "control":
                    if action == "pause":
                        is_paused = True
                        await websocket.send_json({"type": "status", "data": {"status": "paused"}})

                    elif action == "resume":
                        is_paused = False
                        await websocket.send_json(
                            {"type": "status", "data": {"status": "recording"}}
                        )

                    elif action == "stop":
                        patient_id = control.get("patient_id", patient_id)

                        if not use_deepgram and len(fallback_buffer) > 0:
                            await process_fallback_audio()

                        if is_ws_open(dg_ws):
                            with contextlib.suppress(Exception):
                                await dg_ws.send(json.dumps({"type": "CloseStream"}))
                                await asyncio.sleep(1.5)

                        if all_audio_data:
                            try:
                                file_url = await save_audio_to_storage(
                                    session_id=session_id,
                                    patient_id=patient_id,
                                    audio_data=bytes(all_audio_data),
                                    sample_rate=SAMPLE_RATE,
                                    org_id=ws_org_id,
                                )
                                await websocket.send_json(
                                    {
                                        "type": "status",
                                        "data": {
                                            "status": "stopped",
                                            "audio_url": file_url,
                                            "segments_transcribed": segment_counter,
                                        },
                                    }
                                )
                            except Exception as e:
                                logger.error("[%s] Failed to save audio: %s", session_id, e)
                                await websocket.send_json(
                                    {
                                        "type": "status",
                                        "data": {
                                            "status": "stopped",
                                            "audio_url": "",
                                            "segments_transcribed": segment_counter,
                                            "error": str(e),
                                        },
                                    }
                                )
                        else:
                            await websocket.send_json(
                                {
                                    "type": "status",
                                    "data": {
                                        "status": "stopped",
                                        "audio_url": "",
                                        "segments_transcribed": segment_counter,
                                    },
                                }
                            )
                        break

                    if "patient_id" in control:
                        patient_id = control["patient_id"]

                elif msg_type == "pong":
                    pass

    except WebSocketDisconnect:
        logger.info("[%s] WebSocket disconnected", session_id)
    except Exception as e:
        logger.error("[%s] WebSocket error: %s", session_id, e)
    finally:
        if used_deepgram_stream and unbilled_dg_bytes > 0:
            with contextlib.suppress(Exception):
                await consume_audio_seconds(org_id=ws_org_id, seconds=1)
        if heartbeat_task is not None:
            heartbeat_task.cancel()
        if dg_receive_task:
            dg_receive_task.cancel()
        if dg_ws:
            with contextlib.suppress(Exception):
                await dg_ws.close()
        await release_ws_slot(identity=ws_user, backend=slot_backend)
        logger.info("[%s] WebSocket session ended (segments: %d)", session_id, segment_counter)
