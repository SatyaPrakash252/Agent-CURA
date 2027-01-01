"""
Project Cura - Audio Storage Service.

Handles persisting recorded audio. Tries Supabase Storage first,
falls back to local file storage.
"""

import io
import logging
import os
import wave

from supabase import Client, create_client

from app.config import DEFAULT_ORG_ID, get_settings
from app.core.errors import DatabaseUnavailable
from app.models.database import save_audio_metadata

logger = logging.getLogger(__name__)

STORAGE_BUCKET = "audio-recordings"
LOCAL_AUDIO_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "audio"
)


def _get_storage_client() -> Client:
    """Create a Supabase Storage client using the server-side service role key."""
    settings = get_settings()
    if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_ROLE_KEY:
        raise RuntimeError("Supabase storage credentials not configured")
    return create_client(settings.SUPABASE_URL, settings.SUPABASE_SERVICE_ROLE_KEY)


def _bytes_to_wav(audio_bytes: bytes, sample_rate: int) -> bytes:
    """Convert raw PCM audio bytes (16-bit signed, mono) to WAV format."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(audio_bytes)
    return buf.getvalue()


def _wav_duration_seconds(wav_bytes: bytes) -> float:
    """Read duration in seconds from a WAV byte stream, returning 0.0 on malformed headers."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            return frames / rate if rate > 0 else 0.0
    except Exception:
        return 0.0


async def save_audio_to_storage(
    session_id: str,
    patient_id: str,
    audio_data: bytes,
    sample_rate: int,
    content_type: str = "audio/pcm",
    org_id: str = DEFAULT_ORG_ID,
) -> str:
    """
    Save audio to storage and record metadata.
    Tries Supabase Storage first, falls back to local disk.
    """
    if not audio_data:
        logger.warning("No audio data to save for session %s", session_id)
        return ""

    try:
        base_type = (content_type or "audio/pcm").split(";")[0].strip().lower()
        if base_type == "audio/webm":
            stored_data = audio_data
            ext = "webm"
            mime = "audio/webm"
            duration_seconds = 0.0
        elif audio_data[:4] == b"RIFF" and audio_data[8:12] == b"WAVE":
            stored_data = audio_data
            ext = "wav"
            mime = "audio/wav"
            duration_seconds = _wav_duration_seconds(audio_data)
        else:
            stored_data = _bytes_to_wav(audio_data, sample_rate)
            ext = "wav"
            mime = "audio/wav"
            num_samples = len(audio_data) // 2
            duration_seconds = num_samples / sample_rate if sample_rate > 0 else 0.0

        file_url = ""

        # Try Supabase Storage
        try:
            file_path = f"{patient_id}/{session_id}.{ext}"
            client = _get_storage_client()
            try:
                client.storage.from_(STORAGE_BUCKET).upload(
                    path=file_path,
                    file=stored_data,
                    file_options={"content-type": mime},
                )
            except Exception as upload_err:
                if "Duplicate" in str(upload_err) or "already exists" in str(upload_err):
                    client.storage.from_(STORAGE_BUCKET).update(
                        path=file_path,
                        file=stored_data,
                        file_options={"content-type": mime},
                    )
                else:
                    raise

            public_url_response = client.storage.from_(STORAGE_BUCKET).get_public_url(file_path)
            file_url = (
                public_url_response
                if isinstance(public_url_response, str)
                else str(public_url_response)
            )
            logger.info(
                "Audio uploaded to Supabase Storage (bucket=%s ext=%s)", STORAGE_BUCKET, ext
            )
        except Exception as e:
            # Fallback: save locally
            logger.warning("Supabase Storage unavailable (%s), saving locally", e)
            os.makedirs(LOCAL_AUDIO_DIR, exist_ok=True)
            local_path = os.path.join(LOCAL_AUDIO_DIR, f"{session_id}.{ext}")
            with open(local_path, "wb") as f:
                f.write(stored_data)
            file_url = f"local://{local_path}"
            logger.info("Audio saved to local fallback storage (ext=%s)", ext)

        # Save metadata
        await save_audio_metadata(session_id, patient_id, file_url, duration_seconds, org_id=org_id)

        logger.info(
            "Audio saved for session %s (%.1fs, %d bytes %s)",
            session_id,
            duration_seconds,
            len(stored_data),
            ext.upper(),
        )
        return file_url

    except DatabaseUnavailable:
        raise
    except Exception as e:
        logger.error("Failed to save audio for session %s: %s", session_id, e)
        return ""
