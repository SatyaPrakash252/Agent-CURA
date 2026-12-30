"""
Additional unit tests for Phase 1 API routes (consultation, patients, FHIR,
database explorer, and WebSocket helpers) to keep app/api/* coverage above 70%.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.core.errors import DatabaseUnavailable
from app.middleware.auth import create_access_token
from app.models.schemas import BillingCode, ConsultationResult, SOAPNote


@pytest.fixture
def api_client(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongTestAdminPassword!99")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "1000")
    get_settings.cache_clear()

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
        patch("app.middleware.auth.bootstrap_admin_user", new_callable=AsyncMock),
        patch("app.models.database.check_db_connection", new_callable=AsyncMock, return_value=True),
    ):
        from app.main import create_app

        with TestClient(create_app()) as client:
            yield client

    get_settings.cache_clear()


def _headers(username: str = "dr_cov", role: str = "doctor") -> dict[str, str]:
    token = create_access_token({"sub": username, "role": role})
    return {"Authorization": f"Bearer {token}"}


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
class TestConsultationRoutes:
    def test_start_consultation(self, mock_get_user, api_client):
        mock_get_user.return_value = {"username": "dr_cov", "role": "doctor", "is_active": True}
        resp = api_client.post(
            "/api/v1/consultation/start",
            headers=_headers(),
            json={"patient_id": "PAT-10", "session_id": ""},
        )
        assert resp.status_code == 200
        assert resp.json()["patient_id"] == "PAT-10"
        assert resp.json()["status"] == "started"
        assert resp.json()["session_id"]

    def test_finalize_empty_transcript_returns_400(self, mock_get_user, api_client):
        mock_get_user.return_value = {"username": "dr_cov", "role": "doctor", "is_active": True}
        resp = api_client.post(
            "/api/v1/consultation/finalize",
            headers=_headers(),
            json={"session_id": "s1", "patient_id": "PAT-1", "transcript": "   "},
        )
        assert resp.status_code == 400

    @patch("app.api.routes_consultation.Orchestrator")
    @patch("app.api.routes_consultation.create_patient", new_callable=AsyncMock)
    @patch("app.api.routes_consultation.get_patient", new_callable=AsyncMock)
    def test_finalize_success_and_error(
        self, mock_get_patient, mock_create_patient, mock_orch_cls, mock_get_user, api_client
    ):
        mock_get_user.return_value = {"username": "dr_cov", "role": "doctor", "is_active": True}
        mock_get_patient.return_value = None
        mock_create_patient.return_value = {"patient_id": "PAT-1"}

        expected = ConsultationResult(
            session_id="s-ok",
            patient_id="PAT-1",
            soap=SOAPNote(subjective="S", objective="O", assessment="A", plan="P"),
            billing_codes=[BillingCode(code="J02.9", description="Acute pharyngitis")],
        )
        orch_instance = MagicMock()
        orch_instance.process_consultation = AsyncMock(return_value=expected)
        mock_orch_cls.return_value = orch_instance

        resp = api_client.post(
            "/api/v1/consultation/finalize",
            headers=_headers(),
            json={"session_id": "s-ok", "patient_id": "PAT-1", "transcript": "Doctor: Hi"},
        )
        assert resp.status_code == 200
        assert resp.json()["session_id"] == "s-ok"
        mock_create_patient.assert_awaited_once()

        orch_instance.process_consultation = AsyncMock(side_effect=RuntimeError("boom"))
        err_resp = api_client.post(
            "/api/v1/consultation/finalize",
            headers=_headers(),
            json={"session_id": "s-fail", "patient_id": "PAT-1", "transcript": "Doctor: Hi"},
        )
        assert err_resp.status_code == 500

    @patch("app.api.routes_consultation.get_consultation", new_callable=AsyncMock)
    def test_get_consultation_and_fhir_branches(self, mock_get_consult, mock_get_user, api_client):
        mock_get_user.return_value = {"username": "dr_cov", "role": "doctor", "is_active": True}

        mock_get_consult.return_value = None
        assert api_client.get("/api/v1/consultation/missing", headers=_headers()).status_code == 404
        assert (
            api_client.get("/api/v1/consultation/missing/fhir", headers=_headers()).status_code
            == 404
        )

        mock_get_consult.return_value = {"session_id": "s-nofhir", "fhir_bundle": None}
        assert (
            api_client.get("/api/v1/consultation/s-nofhir/fhir", headers=_headers()).status_code
            == 404
        )

        mock_get_consult.return_value = {
            "session_id": "s-fhir",
            "fhir_bundle": {"resourceType": "Bundle", "entry": []},
        }
        r = api_client.get("/api/v1/consultation/s-fhir/fhir", headers=_headers())
        assert r.status_code == 200
        assert r.json()["resourceType"] == "Bundle"

    @patch("app.api.routes_consultation.get_recent_consultations", new_callable=AsyncMock)
    def test_consultation_list_pagination_and_db_unavailable_503(
        self, mock_recent, mock_get_user, api_client
    ):
        mock_get_user.return_value = {"username": "dr_cov", "role": "doctor", "is_active": True}

        mock_recent.return_value = [
            {"session_id": "s-2", "created_at": "2026-12-30T10:02:00+00:00"},
            {"session_id": "s-1", "created_at": "2026-12-30T10:01:00+00:00"},
            {"session_id": "s-0", "created_at": "2026-12-30T10:00:00+00:00"},
        ]
        paged = api_client.get("/api/v1/consultation/?limit=2", headers=_headers())
        assert paged.status_code == 200
        assert len(paged.json()) == 2
        assert paged.headers["X-Next-Cursor"] == "2026-12-30T10:01:00+00:00"

        # Exceeding max limit (100) must fail schema validation
        assert (
            api_client.get("/api/v1/consultation/?limit=101", headers=_headers()).status_code == 422
        )

        # Invalid cursor must fail with 400
        mock_recent.side_effect = ValueError("Invalid cursor timestamp")
        assert (
            api_client.get("/api/v1/consultation/?cursor=bad-date", headers=_headers()).status_code
            == 400
        )

        # Unreachable DB must surface as 503 rather than falling back or returning []
        mock_recent.side_effect = DatabaseUnavailable("down")
        unavail = api_client.get("/api/v1/consultation/", headers=_headers())
        assert unavail.status_code == 503
        assert unavail.json()["detail"] == "Database is temporarily unavailable"


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
class TestPatientRoutes:
    @patch("app.api.routes_patients.list_patients", new_callable=AsyncMock)
    def test_list_patients(self, mock_list, mock_get_user, api_client):
        mock_get_user.return_value = {"username": "dr_cov", "role": "doctor", "is_active": True}
        mock_list.return_value = [{"patient_id": "PAT-1", "name": "Synthetic"}]
        resp = api_client.get("/api/v1/patients/?search=Syn&limit=10", headers=_headers())
        assert resp.status_code == 200
        assert len(resp.json()) == 1

    @patch("app.api.routes_patients.get_patient", new_callable=AsyncMock)
    def test_get_patient_found_and_404(self, mock_get, mock_get_user, api_client):
        mock_get_user.return_value = {"username": "dr_cov", "role": "doctor", "is_active": True}
        mock_get.return_value = None
        assert api_client.get("/api/v1/patients/PAT-404", headers=_headers()).status_code == 404

        mock_get.return_value = {"patient_id": "PAT-1"}
        r = api_client.get("/api/v1/patients/PAT-1", headers=_headers())
        assert r.status_code == 200
        assert r.json()["patient_id"] == "PAT-1"

    @patch("app.api.routes_patients.create_patient", new_callable=AsyncMock)
    def test_create_patient_branches(self, mock_create, mock_get_user, api_client):
        mock_get_user.return_value = {"username": "dr_cov", "role": "doctor", "is_active": True}
        empty_resp = api_client.post(
            "/api/v1/patients/", headers=_headers(), json={"patient_id": "  ", "name": "X"}
        )
        assert empty_resp.status_code == 400

        mock_create.return_value = None
        fail_resp = api_client.post(
            "/api/v1/patients/", headers=_headers(), json={"patient_id": "PAT-DUP", "name": "X"}
        )
        assert fail_resp.status_code == 500

        mock_create.return_value = {"patient_id": "PAT-NEW", "name": "Synthetic"}
        ok_resp = api_client.post(
            "/api/v1/patients/",
            headers=_headers(),
            json={"patient_id": "PAT-NEW", "name": "Synthetic"},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["patient_id"] == "PAT-NEW"

    @patch("app.api.routes_patients.get_patient_history", new_callable=AsyncMock)
    def test_patient_history(self, mock_history, mock_get_user, api_client):
        mock_get_user.return_value = {"username": "dr_cov", "role": "doctor", "is_active": True}
        mock_history.return_value = [{"session_id": "s-1"}]
        resp = api_client.get("/api/v1/patients/PAT-1/history", headers=_headers())
        assert resp.status_code == 200
        assert resp.json() == [{"session_id": "s-1"}]


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
class TestFhirRoutes:
    @patch("app.api.routes_fhir.log_audit", new_callable=AsyncMock)
    @patch("app.api.routes_fhir.save_fhir_transmission", new_callable=AsyncMock)
    @patch("app.api.routes_fhir.get_consultation", new_callable=AsyncMock)
    def test_transmit_fhir_branches(
        self, mock_get, mock_save, mock_audit, mock_get_user, api_client
    ):
        mock_get_user.return_value = {"username": "dr_cov", "role": "doctor", "is_active": True}

        mock_get.return_value = None
        assert api_client.post("/api/v1/fhir/transmit/s-404", headers=_headers()).status_code == 404

        mock_get.return_value = {"session_id": "s-no", "fhir_bundle": None}
        assert api_client.post("/api/v1/fhir/transmit/s-no", headers=_headers()).status_code == 404

        mock_get.return_value = {
            "session_id": "s-1",
            "patient_id": "PAT-1",
            "fhir_bundle": {"type": "transaction", "entry": [{"resource": {}}]},
        }
        mock_save.return_value = {"session_id": "s-1"}
        resp = api_client.post("/api/v1/fhir/transmit/s-1", headers=_headers())
        assert resp.status_code == 200
        assert resp.json()["status"] == "transmitted"
        assert resp.json()["resource_count"] == 1
        mock_audit.assert_awaited_once()


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
class TestDatabaseAdminRoutes:
    def test_database_invalid_table_and_postgres_explorer_paths(self, mock_get_user, api_client):
        mock_get_user.return_value = {"username": "admin", "role": "admin", "is_active": True}
        headers = _headers("admin", "admin")

        assert (
            api_client.get("/api/v1/database/tables/not_a_table", headers=headers).status_code
            == 400
        )
        assert (
            api_client.delete("/api/v1/database/tables/not_a_table/1", headers=headers).status_code
            == 400
        )

        with (
            patch(
                "app.api.routes_database.get_table_rows",
                new_callable=AsyncMock,
                return_value=[{"id": 1, "patient_id": "PAT-1"}],
            ),
            patch(
                "app.api.routes_database.delete_table_row_by_id",
                new_callable=AsyncMock,
                side_effect=[True, False],
            ),
        ):
            rows_resp = api_client.get("/api/v1/database/tables/patients", headers=headers)
            assert rows_resp.status_code == 200
            assert len(rows_resp.json()) == 1

            del_ok = api_client.delete("/api/v1/database/tables/patients/1", headers=headers)
            assert del_ok.status_code == 200
            assert del_ok.json()["status"] == "deleted"

            del_missing = api_client.delete("/api/v1/database/tables/patients/99", headers=headers)
            assert del_missing.status_code == 404


class TestWsAudioHelpersAndControls:
    def test_ws_helpers(self):
        import numpy as np

        from app.api.ws_audio import _build_deepgram_url, _detect_speaker, is_ws_open

        assert is_ws_open(None) is False
        assert is_ws_open(MagicMock(closed=False, spec=["closed"])) is True
        assert is_ws_open(MagicMock(closed=True, spec=["closed"])) is False

        url = _build_deepgram_url("hi")
        assert "language=hi" in url
        assert "model=nova-2" in url

        silent = np.zeros(32000, dtype=np.float32)
        assert _detect_speaker(silent, "Patient", 0) == "Doctor"
        assert _detect_speaker(silent, "Doctor", 1) == "Patient"

    @patch("app.api.ws_audio.save_audio_to_storage", new_callable=AsyncMock)
    @patch("app.api.ws_audio.transcribe_audio")
    def test_ws_control_flow_and_whisper_fallback(self, mock_transcribe, mock_save, api_client):
        mock_transcribe.return_value = [{"text": "Patient reports headache"}]
        mock_save.return_value = "https://example.supabase.co/s.wav"
        token = create_access_token({"sub": "dr_ws", "role": "doctor"})

        with api_client.websocket_connect(f"/ws/v1/audio/s-ctrl?token={token}") as ws:
            ws.send_json({"type": "control", "action": "pause"})
            paused = ws.receive_json()
            assert paused["data"]["status"] == "paused"

            # Audio received while paused is ignored
            ws.send_bytes(b"\x01\x02" * 100)

            ws.send_json({"type": "control", "action": "resume"})
            resumed = ws.receive_json()
            assert resumed["data"]["status"] == "recording"

            ws.send_bytes(b"\x01\x02" * 32000)
            transcript = ws.receive_json()
            assert transcript["type"] == "transcript"
            assert transcript["data"]["text"] == "Patient reports headache"

            ws.send_json({"type": "control", "action": "stop", "patient_id": "PAT-1"})
            stopped = ws.receive_json()
            assert stopped["data"]["status"] == "stopped"
            assert stopped["data"]["audio_url"] == "https://example.supabase.co/s.wav"

    def test_ws_deepgram_streaming_forwarding(self, monkeypatch):
        import json

        monkeypatch.setenv("APP_ENV", "test")
        monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
        monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
        monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
        monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-test-key")
        monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
        monkeypatch.setenv("ADMIN_PASSWORD", "StrongTestAdminPassword!99")
        monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
        get_settings.cache_clear()

        fake_dg = MagicMock()
        fake_dg.closed = False
        dg_payload = json.dumps(
            {
                "type": "Results",
                "is_final": True,
                "speech_final": True,
                "channel": {
                    "alternatives": [
                        {
                            "transcript": "Patient has a sore throat",
                            "words": [{"word": "Patient", "speaker": 1}],
                        }
                    ]
                },
            }
        )
        fake_dg.recv = AsyncMock(side_effect=[dg_payload, RuntimeError("dg_eof")])
        fake_dg.send = AsyncMock()
        fake_dg.close = AsyncMock()

        with (
            patch("app.services.transcriber.load_model"),
            patch("app.services.transcriber.is_model_loaded", return_value=True),
            patch("app.middleware.auth.bootstrap_admin_user", new_callable=AsyncMock),
            patch(
                "app.models.database.check_db_connection",
                new_callable=AsyncMock,
                return_value=True,
            ),
            patch(
                "app.api.ws_audio.websockets.connect", new_callable=AsyncMock, return_value=fake_dg
            ),
            patch(
                "app.api.ws_audio.save_audio_to_storage",
                new_callable=AsyncMock,
                return_value="https://example.supabase.co/dg.wav",
            ),
        ):
            from app.main import create_app

            token = create_access_token({"sub": "dr_dg", "role": "doctor"})
            with (
                TestClient(create_app()) as client,
                client.websocket_connect(f"/ws/v1/audio/s-dg?token={token}") as ws,
            ):
                status_msg = ws.receive_json()
                assert status_msg["data"]["status"] == "connected"
                assert status_msg["data"]["stt_engine"] == "deepgram"

                tx_msg = ws.receive_json()
                while tx_msg.get("type") == "ping":
                    tx_msg = ws.receive_json()
                assert tx_msg["type"] == "transcript"
                assert tx_msg["data"]["speaker"] == "Patient"
                assert tx_msg["data"]["text"] == "Patient has a sore throat"

                ws.send_bytes(b"\x01\x02" * 400)
                ws.send_json({"type": "control", "action": "stop", "patient_id": "PAT-DG"})
                stopped = ws.receive_json()
                while stopped.get("type") == "ping":
                    stopped = ws.receive_json()
                assert stopped["data"]["status"] == "stopped"
        get_settings.cache_clear()
