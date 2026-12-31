"""
Project Cura - Agent D: Speaker Diarization Refiner.

Refines the raw speaker labels of a transcription using a configurable
Groq LLM (defaulting to settings.LLM_MODEL_REFINER).
Determines clinical roles (Doctor vs Patient) based on the dialogue context.
"""

import logging
from types import SimpleNamespace

from langchain_core.output_parsers import JsonOutputParser
from langchain_core.prompts import ChatPromptTemplate

from app.config import get_settings
from app.core.errors import AppError, LLMInvalidOutput
from app.core.retry import call_llm_with_resilience
from app.llm.provider import GroqProvider, LLMProvider
from app.models.schemas import SpeakerSegment

logger = logging.getLogger(__name__)

REFINER_SYSTEM_PROMPT = """You are a clinical transcription assistant. Your task is to review and correct the speaker labels of a medical consultation transcript.
A simple real-time silence detector has attempted to assign speaker labels ("Doctor" or "Patient") to dialogue turns, but it is frequently wrong and gets them mixed up.

Analyze the clinical context of each turn:
- The speaker asking about symptoms, medical history, performing examinations, explaining diagnoses, prescribing treatments, or giving clinical instructions is the DOCTOR.
- The speaker describing symptoms, answering the doctor's questions, asking about their condition, or explaining their concerns is the PATIENT.

Rules:
1. Every turn MUST be labeled as either "Doctor" or "Patient".
2. Preserve the EXACT text and order of the turns. DO NOT edit or skip the text.
3. Return a JSON object with a single key "speakers" which contains a list of strings ("Doctor" or "Patient") matching the sequence of input turns.

Example:
Input turns:
0. Doctor: "Hello, what brings you in today?"
1. Doctor: "My back is hurting a lot."
2. Patient: "When did it start?"
3. Patient: "About three days ago."

Response:
{{
    "speakers": ["Doctor", "Patient", "Doctor", "Patient"]
}}

Return ONLY the JSON object, no other text."""

REFINER_USER_PROMPT = """Review and correct the speaker labels for these transcript turns:

{turns}

Return the JSON response:"""


class DiarizerRefinerAgent:
    """
    Agent D - Speaker Diarization Refiner.

    Refines speaker labels for a list of SpeakerSegments by analyzing
    the conversation context using Groq.
    """

    def __init__(self, provider: LLMProvider | None = None) -> None:
        """Initialize the Refiner agent with a swappable LLMProvider from settings."""
        settings = get_settings()
        self._provider: LLMProvider = provider if provider is not None else GroqProvider()
        self._model_name = settings.LLM_MODEL_REFINER
        self._max_tokens = 1024
        self._max_retries = settings.LLM_MAX_RETRIES
        self._timeout_seconds = settings.LLM_TIMEOUT_SECONDS
        self._prompt = ChatPromptTemplate.from_messages(
            [
                ("system", REFINER_SYSTEM_PROMPT),
                ("human", REFINER_USER_PROMPT),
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

    async def refine_segments(self, segments: list[SpeakerSegment]) -> list[SpeakerSegment]:
        """Refine speaker labels for dialogue segments; falls back to input labels on error."""
        if not segments:
            return []

        turns_payload = "\n".join(
            f'{idx}. {seg.speaker}: "{seg.text}"' for idx, seg in enumerate(segments)
        )

        async def _invoke() -> list[SpeakerSegment]:
            if self._chain is not self._default_chain and self._chain is not None:
                result = await self._chain.ainvoke({"turns": turns_payload})
            else:
                messages = self._prompt.format_messages(turns=turns_payload)
                result = await self._provider.complete_json(
                    str(messages[0].content),
                    str(messages[1].content),
                    model=self._model_name,
                    max_tokens=self._max_tokens,
                )
            if not isinstance(result, dict):
                raise LLMInvalidOutput("DiarizerRefiner output must be a JSON object")
            speakers = result.get("speakers", [])
            if not isinstance(speakers, list) or len(speakers) != len(segments):
                raise LLMInvalidOutput("Speaker label count mismatch")
            return [
                SpeakerSegment(
                    speaker=speakers[idx],
                    text=seg.text,
                    start_time=seg.start_time,
                    end_time=seg.end_time,
                )
                for idx, seg in enumerate(segments)
            ]

        try:
            refined_segments = await call_llm_with_resilience(
                _invoke,
                attempts=self._max_retries,
                timeout_seconds=self._timeout_seconds,
            )
            logger.info("DiarizerRefiner refined %d segments successfully", len(refined_segments))
            return refined_segments
        except AppError as err:
            logger.error("DiarizerRefiner failed (%s): %s. Using original segments.", err.code, err)
            return segments
