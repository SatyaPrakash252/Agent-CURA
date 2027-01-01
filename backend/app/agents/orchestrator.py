"""
Project Cura - Multi-Agent Orchestrator.

Coordinates the Scribe, Auditor, and Billing agents in sequence, returning a
typed failure result when Scribe fails rather than writing error messages into
clinical fields.
"""

import logging
import re
import time
from datetime import UTC, datetime
from uuid import uuid4

from app.agents.auditor import AuditorAgent
from app.agents.billing import BillingAgent
from app.agents.diarizer_refiner import DiarizerRefinerAgent
from app.agents.scribe import ScribeAgent
from app.config import DEFAULT_ORG_ID, get_settings
from app.core.errors import (
    DatabaseUnavailable,
    LLMInvalidOutput,
    LLMTimeout,
    TranscriptionEmpty,
    classify_llm_error,
)
from app.llm.provider import LLMProvider, get_llm_provider
from app.services.quota import quota_org_var

try:
    from app.core.logging import bind_log_context, reset_log_context
except ImportError:  # Observability context optional before Phase 7 merges
    bind_log_context = None  # type: ignore[assignment]
    reset_log_context = None  # type: ignore[assignment]
from app.models.schemas import (
    BillingCode,
    ClinicalIntent,
    ConsultationResult,
    FailureReason,
    SafetyFlag,
    SOAPNote,
    SpeakerSegment,
)
from app.services.drug_safety import DRUG_ALIASES, DRUG_INTERACTIONS
from app.services.fhir_bridge import (
    create_bundle,
    create_condition,
    create_encounter,
    create_medication_request,
    create_service_request,
)
from app.services.safety import CuraSafety

logger = logging.getLogger(__name__)


def _map_error_to_failure_reason(err: Exception) -> FailureReason:
    """Map an exception into one of the bounded FailureReason enum values."""
    classified = classify_llm_error(err)
    if isinstance(classified, TranscriptionEmpty):
        return FailureReason.transcription_empty
    if isinstance(classified, LLMTimeout):
        return FailureReason.llm_timeout
    if isinstance(classified, LLMInvalidOutput):
        return FailureReason.invalid_model_output
    return FailureReason.llm_unavailable


class Orchestrator:
    """
    Multi-agent coordinator that runs Scribe -> Auditor -> Billing
    in sequence with explicit failure states and timing instrumentation.
    """

    def __init__(self, provider: LLMProvider | None = None) -> None:
        """Initialize the orchestrator with a swappable LLMProvider and the safety service."""
        self._provider = provider if provider is not None else get_llm_provider("groq")
        self._scribe = ScribeAgent(provider=self._provider)
        self._auditor = AuditorAgent(provider=self._provider)
        self._billing = BillingAgent(provider=self._provider)
        self._refiner = DiarizerRefinerAgent(provider=self._provider)
        self._safety = CuraSafety()
        self.last_stage_timings_ms: dict[str, float] = {}

    async def process_consultation(
        self,
        transcript: str,
        patient_id: str,
        session_id: str,
        speaker_segments: list[SpeakerSegment] | None = None,
        org_id: str = DEFAULT_ORG_ID,
        save_to_db: bool = True,
    ) -> ConsultationResult:
        """
        Process a complete consultation through the multi-agent pipeline.

        When the Scribe fails, returns `status="failed"` with `soap=None`, a bounded
        `failure_reason`, and the transcript — never error strings inside clinical notes.
        """
        if not session_id:
            session_id = str(uuid4())

        total_start = time.monotonic()
        segments = speaker_segments or []
        created_at = datetime.now(UTC).isoformat()
        active_org_id = str(org_id or DEFAULT_ORG_ID)
        quota_token = quota_org_var.set(active_org_id)
        ctx_tokens = (
            bind_log_context(
                org_id=active_org_id,
                session_id=session_id,
            )
            if bind_log_context is not None
            else None
        )
        try:
            return await self._run_pipeline(
                transcript=transcript,
                patient_id=patient_id,
                session_id=session_id,
                segments=segments,
                org_id=org_id,
                save_to_db=save_to_db,
                total_start=total_start,
                created_at=created_at,
            )
        finally:
            if reset_log_context is not None and ctx_tokens is not None:
                reset_log_context(ctx_tokens)
            quota_org_var.reset(quota_token)

    async def _run_pipeline(
        self,
        *,
        transcript: str,
        patient_id: str,
        session_id: str,
        segments: list[SpeakerSegment],
        org_id: str,
        save_to_db: bool,
        total_start: float,
        created_at: str,
    ) -> ConsultationResult:

        if not transcript or not transcript.strip():
            failed_result = ConsultationResult(
                session_id=session_id,
                patient_id=patient_id,
                status="failed",
                failure_reason=FailureReason.transcription_empty,
                soap=None,
                speaker_segments=segments,
                raw_transcript=transcript or "",
                redacted_transcript="",
                created_at=created_at,
            )
            if save_to_db:
                from app.models.database import save_consultation

                await save_consultation(session_id, patient_id, failed_result, org_id=org_id)
            return failed_result

        # --- Stage 0: Speaker Diarization Refinement ---
        settings = get_settings()
        has_deepgram = bool(
            settings.DEEPGRAM_API_KEY and len(settings.DEEPGRAM_API_KEY.strip()) > 0
        )

        if segments:
            if has_deepgram:
                logger.info(
                    "[%s] Stage 0: Skipping Speaker Diarization Refinement (Deepgram active)",
                    session_id,
                )
            else:
                try:
                    logger.info(
                        "[%s] Stage 0: Running Speaker Diarization Refinement...", session_id
                    )
                    segments = await self._refiner.refine_segments(segments)
                    transcript = "\n".join(f"{seg.speaker}: {seg.text}" for seg in segments)
                except Exception as exc:
                    logger.error("[%s] Speaker Diarization Refinement failed: %s", session_id, exc)

        redacted_transcript = self._safety.redact_pii(transcript)

        # --- Stage 1: Scribe Agent (SOAP Note Generation) ---
        logger.info("[%s] Stage 1: Running Scribe agent...", session_id)
        stage_start = time.monotonic()
        scribe_error: Exception | None = None
        soap: SOAPNote | None = None
        detected_language = "unknown"

        try:
            scribe_result = await self._scribe.generate_soap(transcript)
            soap = scribe_result.get("soap")
            scribe_error = scribe_result.get("error")
            detected_language = scribe_result.get("detected_language", "unknown")
        except Exception as exc:
            scribe_error = exc

        elapsed = time.monotonic() - stage_start
        scribe_ms = elapsed * 1000.0
        if scribe_error is not None or soap is None:
            reason = _map_error_to_failure_reason(scribe_error or RuntimeError("scribe_failed"))
            logger.error(
                "[%s] Scribe failed after %.2fs (reason=%s): %s",
                session_id,
                elapsed,
                reason.value,
                scribe_error,
            )
            self.last_stage_timings_ms = {
                "scribe": scribe_ms,
                "auditor": 0.0,
                "billing": 0.0,
                "total": (time.monotonic() - total_start) * 1000.0,
            }
            failed_result = ConsultationResult(
                session_id=session_id,
                patient_id=patient_id,
                status="failed",
                failure_reason=reason,
                soap=None,
                billing_codes=[],
                intents=[],
                safety_flags=[],
                speaker_segments=segments,
                raw_transcript=transcript,
                redacted_transcript=redacted_transcript,
                fhir_bundle=None,
                confidence_score=0.0,
                created_at=created_at,
            )
            if save_to_db:
                try:
                    from app.models.database import save_consultation

                    await save_consultation(session_id, patient_id, failed_result, org_id=org_id)
                except DatabaseUnavailable:
                    raise
                except Exception as db_exc:
                    logger.error(
                        "[%s] Failed to persist failed consultation: %s", session_id, db_exc
                    )
            return failed_result

        logger.info(
            "[%s] Scribe completed in %.2fs (language: %s)", session_id, elapsed, detected_language
        )

        billing_codes: list[BillingCode] = []
        intents: list[ClinicalIntent] = []
        safety_flags: list[SafetyFlag] = []
        confidence_score = 0.0
        fhir_bundle: dict | None = None

        # --- Stage 2: Auditor Agent (Clinical Validation) ---
        logger.info("[%s] Stage 2: Running Auditor agent...", session_id)
        stage_start = time.monotonic()
        try:
            auditor_result = await self._auditor.audit_soap(soap, transcript)
            audit_err = auditor_result.get("error")
            if audit_err is not None:
                logger.warning("[%s] Auditor returned error state: %s", session_id, audit_err)
                safety_flags.append(
                    SafetyFlag(
                        level="WARNING",
                        message="Clinical audit could not be completed; manual review recommended.",
                        requires_review=True,
                    )
                )
            else:
                audit_flags = auditor_result.get("safety_flags", [])
                safety_flags.extend(audit_flags)
                confidence_score = auditor_result.get("confidence_score", 50.0)

                corrections = auditor_result.get("corrections", {})
                if isinstance(corrections, dict) and corrections:
                    if corrections.get("subjective"):
                        soap.subjective = corrections["subjective"]
                    if corrections.get("objective"):
                        soap.objective = corrections["objective"]
                    if corrections.get("assessment"):
                        soap.assessment = corrections["assessment"]
                    if corrections.get("plan"):
                        soap.plan = corrections["plan"]
                    logger.info("[%s] Auditor applied corrections to SOAP note", session_id)
        except Exception as exc:
            logger.error(
                "[%s] Auditor failed after %.2fs: %s",
                session_id,
                time.monotonic() - stage_start,
                exc,
            )
            safety_flags.append(
                SafetyFlag(
                    level="WARNING",
                    message="Clinical audit could not be completed; manual review recommended.",
                    requires_review=True,
                )
            )
        auditor_ms = (time.monotonic() - stage_start) * 1000.0

        # --- Stage 3: Billing Agent (Code Extraction) ---
        logger.info("[%s] Stage 3: Running Billing agent...", session_id)
        stage_start = time.monotonic()
        try:
            billing_result = await self._billing.extract_billing(soap)
            if billing_result.get("error") is not None:
                logger.warning(
                    "[%s] Billing returned error state: %s", session_id, billing_result["error"]
                )
            else:
                billing_codes = billing_result.get("billing_codes", [])
                intents = billing_result.get("intents", [])
        except Exception as exc:
            logger.error(
                "[%s] Billing failed after %.2fs: %s",
                session_id,
                time.monotonic() - stage_start,
                exc,
            )
        billing_ms = (time.monotonic() - stage_start) * 1000.0

        # --- Post-processing: Deterministic Clinical & Drug Safety Checks ---
        if soap.plan:
            requires_review, safety_message = self._safety.verify_clinical_safety(soap.plan)
            if requires_review:
                safety_flags.append(
                    SafetyFlag(
                        level="CRITICAL",
                        message=safety_message,
                        requires_review=True,
                    )
                )

        medications = [intent.item for intent in intents if intent.type == "MEDICINE"]
        soap_med_text = f"{soap.subjective}\n{soap.plan}".lower()
        covered_meds = " ".join(m.lower() for m in medications)
        known_drug_terms: dict[str, tuple[str, ...]] = {
            canonical: tuple(aliases) for canonical, aliases in DRUG_ALIASES.items()
        }
        for pair in DRUG_INTERACTIONS:
            for drug_name in pair:
                known_drug_terms.setdefault(drug_name, (drug_name,))

        for canonical, aliases in known_drug_terms.items():
            if canonical in covered_meds or any(alias in covered_meds for alias in aliases):
                continue
            for alias in aliases:
                match = re.search(rf"\b{re.escape(alias)}\b", soap_med_text)
                if match:
                    prefix = soap_med_text[max(0, match.start() - 24) : match.start()]
                    if not any(
                        neg in prefix for neg in ("no ", "not ", "denies ", "avoid ", "allerg")
                    ):
                        medications.append(canonical)
                        break

        if medications:
            existing_messages = {flag.message for flag in safety_flags}
            for alert in self._safety.check_drug_safety(medications):
                if alert["message"] not in existing_messages:
                    existing_messages.add(alert["message"])
                    safety_flags.append(
                        SafetyFlag(
                            level=alert["level"],
                            message=alert["message"],
                            requires_review=alert["requires_review"],
                        )
                    )

        # --- Post-processing: FHIR Bundle ---
        try:
            fhir_resources: list[dict] = [create_encounter(patient_id, session_id, soap)]
            for bc in billing_codes:
                fhir_resources.append(create_condition(patient_id, bc.description, bc.code))
            for intent in intents:
                if intent.type == "LAB":
                    fhir_resources.append(create_service_request(patient_id, intent.item))
                elif intent.type == "MEDICINE":
                    fhir_resources.append(
                        create_medication_request(patient_id, intent.item, intent.item)
                    )
            fhir_bundle = create_bundle(patient_id, session_id, fhir_resources)
        except Exception as exc:
            logger.error("[%s] FHIR bundle creation failed: %s", session_id, exc)
            fhir_bundle = None

        result = ConsultationResult(
            session_id=session_id,
            patient_id=patient_id,
            status="succeeded",
            failure_reason=None,
            soap=soap,
            billing_codes=billing_codes,
            intents=intents,
            safety_flags=safety_flags,
            speaker_segments=segments,
            raw_transcript=transcript,
            redacted_transcript=redacted_transcript,
            fhir_bundle=fhir_bundle,
            confidence_score=confidence_score,
            created_at=created_at,
        )

        if save_to_db:
            try:
                from app.models.database import save_consultation

                await save_consultation(session_id, patient_id, result, org_id=org_id)
            except DatabaseUnavailable:
                raise
            except Exception as exc:
                logger.error("[%s] Failed to save consultation to DB: %s", session_id, exc)

        total_elapsed = time.monotonic() - total_start
        self.last_stage_timings_ms = {
            "scribe": scribe_ms,
            "auditor": auditor_ms,
            "billing": billing_ms,
            "total": total_elapsed * 1000.0,
        }
        logger.info(
            "[%s] Pipeline completed in %.2fs (confidence: %.1f, codes: %d, flags: %d)",
            session_id,
            total_elapsed,
            confidence_score,
            len(billing_codes),
            len(safety_flags),
        )
        return result


def create_orchestrator(
    provider_name: str = "groq",
    *,
    provider: LLMProvider | None = None,
    case_id: str | None = None,
) -> Orchestrator:
    """Factory that builds an Orchestrator wired to the requested LLMProvider."""
    active_provider = (
        provider if provider is not None else get_llm_provider(provider_name, case_id=case_id)
    )
    return Orchestrator(provider=active_provider)
