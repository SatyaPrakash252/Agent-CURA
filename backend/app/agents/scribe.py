"""
Project Cura - Agent A: The Scribe.

Generates SOAP notes from raw consultation transcripts using a configurable
Groq LLM (defaulting to settings.LLM_MODEL_SCRIBE). Handles language detection
and translation to medical English. Never writes error text into SOAP fields.
"""

import logging

from langchain_core.output_parsers import JsonOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_groq import ChatGroq

from app.config import get_settings
from app.core.errors import AppError, LLMInvalidOutput, TranscriptionEmpty
from app.core.retry import call_llm_with_resilience
from app.models.schemas import SOAPNote

logger = logging.getLogger(__name__)

SCRIBE_SYSTEM_PROMPT = """You are a professional medical scribe AI. Your task is to:

1. DETECT the language of the transcript (e.g., English, Hindi, Tamil, Telugu, etc.)
2. If the transcript is NOT in English, TRANSLATE it to medical English while preserving clinical accuracy.
3. Generate a structured SOAP note from the transcript content.

Rules:
- Subjective: Document the patient's reported symptoms, history, and complaints in their own words (translated to English). Include duration, severity, and any relevant context.
- Objective: Document any clinical observations, vital signs, examination findings, or test results mentioned. If none are mentioned, state "No objective findings documented in transcript."
- Assessment: Provide a clinical assessment based on the subjective and objective findings. List differential diagnoses if appropriate.
- Plan: Document the treatment plan, medications prescribed, tests ordered, follow-up instructions, and referrals. Be specific about dosages, frequencies, and timelines when mentioned.

IMPORTANT:
- Do NOT hallucinate or add information not present in the transcript.
- If information is unclear, note it as "unclear from transcript."
- Preserve medical terminology accurately.
- Be concise but thorough.

Return your response as a JSON object with exactly these keys:
{{
    "detected_language": "<language name>",
    "subjective": "<subjective section>",
    "objective": "<objective section>",
    "assessment": "<assessment section>",
    "plan": "<plan section>"
}}

Return ONLY the JSON object, no other text."""

SCRIBE_USER_PROMPT = """Analyze the following medical consultation transcript and generate a SOAP note:

---TRANSCRIPT START---
{transcript}
---TRANSCRIPT END---

Return the JSON response:"""


class ScribeAgent:
    """
    Agent A - The Scribe.

    Processes raw consultation transcripts to produce structured SOAP notes
    with language detection and translation capabilities.
    """

    def __init__(self) -> None:
        """Initialize the Scribe agent with Groq LLM and prompt template."""
        settings = get_settings()
        self._llm = ChatGroq(
            api_key=settings.GROQ_API_KEY,
            model_name=settings.LLM_MODEL_SCRIBE,
            temperature=0.1,
            max_tokens=2048,
            request_timeout=settings.LLM_TIMEOUT_SECONDS,
        )
        self._prompt = ChatPromptTemplate.from_messages(
            [
                ("system", SCRIBE_SYSTEM_PROMPT),
                ("human", SCRIBE_USER_PROMPT),
            ]
        )
        self._parser = JsonOutputParser()
        self._chain = self._prompt | self._llm | self._parser
        self._max_retries = settings.LLM_MAX_RETRIES
        self._timeout_seconds = settings.LLM_TIMEOUT_SECONDS

    async def generate_soap(self, transcript: str) -> dict:
        """
        Generate a SOAP note from a raw transcript.

        Returns {"soap": SOAPNote, "detected_language": str, "error": None} on success,
        or {"soap": None, "detected_language": "unknown", "error": AppError} on failure.
        """
        if not transcript or not transcript.strip():
            logger.warning("Empty transcript provided to Scribe agent")
            return {
                "soap": None,
                "detected_language": "unknown",
                "error": TranscriptionEmpty("Transcript cannot be empty"),
            }

        async def _invoke() -> dict:
            raw = await self._chain.ainvoke({"transcript": transcript})
            if not isinstance(raw, dict):
                raise LLMInvalidOutput("Scribe output must be a JSON object")
            return raw

        try:
            result = await call_llm_with_resilience(
                _invoke,
                attempts=self._max_retries,
                timeout_seconds=self._timeout_seconds,
            )
            soap = SOAPNote(
                subjective=str(result.get("subjective") or ""),
                objective=str(result.get("objective") or ""),
                assessment=str(result.get("assessment") or ""),
                plan=str(result.get("plan") or ""),
            )
            detected_language = str(result.get("detected_language") or "English")
            logger.info("Scribe generated SOAP note (language: %s)", detected_language)
            return {
                "soap": soap,
                "detected_language": detected_language,
                "error": None,
            }
        except AppError as err:
            logger.error("Scribe agent failed (%s): %s", err.code, err)
            return {
                "soap": None,
                "detected_language": "unknown",
                "error": err,
            }
