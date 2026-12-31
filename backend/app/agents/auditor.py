"""
Project Cura - Agent B: The Clinical Auditor.

Audits SOAP notes for clinical accuracy, safety, and completeness.
Uses a configurable Groq LLM (defaulting to settings.LLM_MODEL_AUDITOR).
"""

import logging
from types import SimpleNamespace

from langchain_core.output_parsers import JsonOutputParser
from langchain_core.prompts import ChatPromptTemplate

from app.config import get_settings
from app.core.errors import AppError, LLMInvalidOutput, TranscriptionEmpty
from app.core.retry import call_llm_with_resilience
from app.llm.provider import GroqProvider, LLMProvider
from app.models.schemas import SafetyFlag, SOAPNote

logger = logging.getLogger(__name__)

AUDITOR_SYSTEM_PROMPT = """You are a clinical documentation auditor AI. Your task is to review a SOAP note against the original transcript for accuracy, completeness, and safety.

Perform these checks:
1. COMPLETENESS: Does the Plan address ALL symptoms mentioned in the Subjective section?
2. CONSISTENCY: Are the Assessment and Plan consistent with the Objective findings?
3. HALLUCINATION CHECK: Are there any medications, diagnoses, or procedures in the SOAP note that were NOT mentioned or implied in the transcript?
4. SAFETY: Are there any potentially dangerous omissions (e.g., allergies mentioned but not documented, critical symptoms without follow-up)?
5. OBJECTIVE FINDINGS: Does the Objective section contain actual clinical findings, or is it empty/vague?

For each issue found, create a safety flag with:
- level: "INFO" (minor suggestion), "WARNING" (should be reviewed), or "CRITICAL" (must be reviewed before finalizing)
- message: Clear description of the issue
- requires_review: true if a physician must review, false otherwise

Also provide:
- confidence_score: 0-100 indicating overall documentation quality
- corrections: Any suggested corrections to the SOAP note (provide corrected text for each section that needs changes, or null if no changes needed)

Return your response as a JSON object:
{{
    "safety_flags": [
        {{"level": "WARNING", "message": "...", "requires_review": true}},
        ...
    ],
    "confidence_score": 85,
    "corrections": {{
        "subjective": null,
        "objective": null,
        "assessment": null,
        "plan": "corrected plan text or null"
    }}
}}

Return ONLY the JSON object, no other text."""

AUDITOR_USER_PROMPT = """Review the following SOAP note against the original transcript:

---SOAP NOTE---
Subjective: {subjective}

Objective: {objective}

Assessment: {assessment}

Plan: {plan}
---END SOAP NOTE---

---ORIGINAL TRANSCRIPT---
{transcript}
---END TRANSCRIPT---

Return the JSON audit result:"""


class AuditorAgent:
    """
    Agent B - The Clinical Auditor.

    Reviews SOAP notes for clinical accuracy, completeness, and safety
    by cross-referencing against the original transcript.
    """

    def __init__(self, provider: LLMProvider | None = None) -> None:
        """Initialize the Auditor agent with a swappable LLMProvider from settings."""
        settings = get_settings()
        self._provider: LLMProvider = provider if provider is not None else GroqProvider()
        self._model_name = settings.LLM_MODEL_AUDITOR
        self._max_tokens = 1536
        self._max_retries = settings.LLM_MAX_RETRIES
        self._timeout_seconds = settings.LLM_TIMEOUT_SECONDS
        self._prompt = ChatPromptTemplate.from_messages(
            [
                ("system", AUDITOR_SYSTEM_PROMPT),
                ("human", AUDITOR_USER_PROMPT),
            ]
        )
        self._parser = JsonOutputParser()
        if isinstance(self._provider, GroqProvider):
            self._llm = self._provider.build_llm(
                model=self._model_name,
                max_tokens=self._max_tokens,
                temperature=0.0,
                timeout_seconds=self._timeout_seconds,
            )
            self._default_chain = self._prompt | self._llm | self._parser
        else:
            self._llm = SimpleNamespace(
                model_name=self._model_name,
                request_timeout=self._timeout_seconds,
            )
            self._default_chain = None
        self._chain = self._default_chain

    async def audit_soap(self, soap: SOAPNote, transcript: str) -> dict:
        """
        Audit a SOAP note against the original transcript.

        Never injects upstream exception text into clinical fields.
        """
        if not transcript or not transcript.strip():
            logger.warning("Empty transcript provided to Auditor agent")
            return {
                "safety_flags": [],
                "confidence_score": 0.0,
                "corrections": {},
                "error": TranscriptionEmpty("No transcript available for audit comparison"),
            }

        async def _invoke() -> dict:
            if self._chain is not self._default_chain and self._chain is not None:
                raw = await self._chain.ainvoke(
                    {
                        "subjective": soap.subjective,
                        "objective": soap.objective,
                        "assessment": soap.assessment,
                        "plan": soap.plan,
                        "transcript": transcript,
                    }
                )
            else:
                messages = self._prompt.format_messages(
                    subjective=soap.subjective,
                    objective=soap.objective,
                    assessment=soap.assessment,
                    plan=soap.plan,
                    transcript=transcript,
                )
                raw = await self._provider.complete_json(
                    str(messages[0].content),
                    str(messages[1].content),
                    model=self._model_name,
                    max_tokens=self._max_tokens,
                )
            if not isinstance(raw, dict):
                raise LLMInvalidOutput("Auditor output must be a JSON object")
            return raw

        try:
            result = await call_llm_with_resilience(
                _invoke,
                attempts=self._max_retries,
                timeout_seconds=self._timeout_seconds,
            )

            raw_flags = result.get("safety_flags", [])
            safety_flags: list[SafetyFlag] = []
            for flag_data in raw_flags:
                if isinstance(flag_data, dict):
                    safety_flags.append(
                        SafetyFlag(
                            level=flag_data.get("level", "INFO"),
                            message=flag_data.get("message", ""),
                            requires_review=flag_data.get("requires_review", False),
                        )
                    )

            confidence_score = float(result.get("confidence_score", 50.0))
            confidence_score = max(0.0, min(100.0, confidence_score))

            corrections = result.get("corrections", {})
            if not isinstance(corrections, dict):
                corrections = {}

            logger.info(
                "Auditor completed: confidence=%.1f, flags=%d",
                confidence_score,
                len(safety_flags),
            )
            return {
                "safety_flags": safety_flags,
                "confidence_score": confidence_score,
                "corrections": corrections,
                "error": None,
            }
        except AppError as err:
            logger.error("Auditor agent failed (%s): %s", err.code, err)
            return {
                "safety_flags": [],
                "confidence_score": 0.0,
                "corrections": {},
                "error": err,
            }
