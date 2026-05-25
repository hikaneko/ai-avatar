import asyncio
import json
import logging
import os
import re
import time

import httpx
import numpy as np
from faster_whisper import WhisperModel
# google.genai must be imported before livekit.plugins.google shadows the 'google' name
from google import genai as _google_genai
from livekit import agents, rtc
from livekit.agents import Agent, AgentSession, JobContext, llm
from livekit.agents.voice.room_io import RoomOptions
from livekit.agents import stt as agents_stt
from livekit.agents.stt import (
    SpeechData,
    SpeechEvent,
    SpeechEventType,
    STTCapabilities,
)
from livekit.agents.types import NOT_GIVEN, APIConnectOptions, NotGiven
from livekit.plugins import google, silero

log = logging.getLogger(__name__)

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
GEMINI_MODEL_NAME = "gemini-2.5-flash"
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:4b")

SYSTEM_PROMPT = """\
You are a friendly AI avatar assistant.
Keep your responses to 1-2 short sentences maximum. Be concise and direct.
CRITICAL: Respond ONLY in the exact same language the user used. \
If the user speaks Japanese, respond entirely in Japanese. \
If the user speaks English, respond entirely in English. \
NEVER mix languages or add translations.
"""

OLLAMA_PROMPT_JA = """\
あなたは親切なAIアバターアシスタントです。
以下の発言に対して、必ず1〜2文以内の簡潔な日本語で答えてください。長い説明は禁止です。
発言: {user_text}
応答（1〜2文のみ）:\
"""

OLLAMA_PROMPT_EN = """\
You are a friendly AI avatar assistant.
Reply in MAXIMUM 2 short sentences. Be concise and direct. Do not elaborate.
Message: {user_text}
Response (1-2 sentences only):\
"""


class FasterWhisperSTT(agents_stt.STT):
    def __init__(self, model_size: str = "large-v3-turbo", device: str = "cuda") -> None:
        super().__init__(
            capabilities=STTCapabilities(streaming=False, interim_results=False)
        )
        log.info("Loading WhisperModel %s on %s...", model_size, device)
        self._model = WhisperModel(model_size, device=device, compute_type="float16")
        log.info("WhisperModel ready")

    async def _recognize_impl(
        self,
        buffer,
        *,
        language=NOT_GIVEN,
        conn_options: APIConnectOptions = None,
    ) -> SpeechEvent:
        frames = buffer if isinstance(buffer, list) else [buffer]
        pcm = b"".join(bytes(f.data) for f in frames)
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        num_ch = frames[0].num_channels if frames else 1
        if num_ch > 1:
            audio = audio.reshape(-1, num_ch).mean(axis=1)
        sr = frames[0].sample_rate if frames else 16000
        if sr != 16000:
            n_out = int(len(audio) * 16000 / sr)
            audio = np.interp(
                np.linspace(0, len(audio) - 1, n_out),
                np.arange(len(audio)),
                audio,
            ).astype(np.float32)
        lang = None if isinstance(language, NotGiven) else language
        loop = asyncio.get_event_loop()
        segments, info = await loop.run_in_executor(
            None,
            lambda: self._model.transcribe(audio, language=lang, beam_size=5),
        )
        text = " ".join(s.text for s in segments).strip()
        detected = info.language or "ja"
        log.info("Transcribed: '%s' (lang=%s)", text, detected)
        return SpeechEvent(
            type=SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[SpeechData(language=detected, text=text, confidence=1.0)],
        )

    async def aclose(self) -> None:
        pass


def _should_use_local(text: str, lang: str, force_mode: str) -> bool:
    if force_mode == "local":
        return True
    if force_mode == "gemini":
        return False
    # auto: length-based routing
    if lang == "ja":
        return len(text) <= 20
    else:
        return len(text.split()) <= 40


async def call_ollama(user_text: str, lang: str) -> str:
    prompt_template = OLLAMA_PROMPT_JA if lang == "ja" else OLLAMA_PROMPT_EN
    prompt = prompt_template.format(user_text=user_text)
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            f"{OLLAMA_BASE_URL}/api/generate",
            json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False, "think": False},
        )
        resp.raise_for_status()
        raw = resp.json().get("response", "")
        # strip <think>...</think> blocks in case thinking leaks through
        return re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()


class AvatarAgent(Agent):
    def __init__(self) -> None:
        super().__init__(instructions=SYSTEM_PROMPT)
        self._selected_lang: str = "ja"
        self._force_mode: str = "auto"
        self._last_user_text: str = ""
        self._use_local_for_current: bool = False
        self._turn_start_time: float = 0.0
        self._room_ref: rtc.Room | None = None  # Set by entrypoint

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        text = new_message.text_content or ""
        self._last_user_text = text
        self._turn_start_time = time.time()
        log.info("User said: '%.80s' (lang=%s force_mode=%s)", text, self._selected_lang, self._force_mode)

        self._use_local_for_current = bool(text) and _should_use_local(
            text, self._selected_lang, self._force_mode
        )
        log.info("Routing: use_local=%s", self._use_local_for_current)

        if self._room_ref is not None:
            asyncio.create_task(_publish_state(self._room_ref, "thinking"))

        if text and self._room_ref is not None:
            if self._use_local_for_current:
                asyncio.create_task(self._respond_local(text, self._selected_lang))
            else:
                asyncio.create_task(self._respond_gemini(text, self._selected_lang))

        await super().on_user_turn_completed(turn_ctx, new_message)

    async def _respond_local(self, user_text: str, lang: str) -> None:
        try:
            t0 = time.time()
            ollama_text = await call_ollama(user_text, lang)
            ttft_ms = int((time.time() - t0) * 1000)
            if ollama_text and self._room_ref is not None:
                await _publish(self._room_ref, ollama_text, lang, "local", OLLAMA_MODEL, ttft_ms)
        except Exception as e:
            log.warning("Ollama error: %s", e)
        finally:
            if self._room_ref is not None:
                await _publish_state(self._room_ref, "idle")

    async def _respond_gemini(self, user_text: str, lang: str) -> None:
        try:
            t0 = time.time()
            client = _google_genai.Client(api_key=GEMINI_API_KEY)
            resp = await client.aio.models.generate_content(
                model=GEMINI_MODEL_NAME,
                contents=user_text,
                config=_google_genai.types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    thinking_config=_google_genai.types.ThinkingConfig(thinking_budget=0),
                ),
            )
            gemini_text = (resp.text or "").strip()
            ttft_ms = int((time.time() - t0) * 1000)
            log.info("Gemini response: %.60s (%dms)", gemini_text, ttft_ms)
            if gemini_text and self._room_ref is not None:
                await _publish(self._room_ref, gemini_text, lang, "gemini", GEMINI_MODEL_NAME, ttft_ms)
        except Exception as e:
            code = getattr(e, 'status_code', 0) or getattr(e, 'code', 0) or 0
            msg = str(e)[:150]
            log.warning("Gemini error (code=%s): %.100s", code, msg)
            if self._room_ref is not None:
                await _publish_error(self._room_ref, code, msg)
        finally:
            if self._room_ref is not None:
                await _publish_state(self._room_ref, "idle")

    async def llm_node(
        self,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool],
        model_settings,
    ):
        # Both local and gemini routes are handled directly in on_user_turn_completed.
        log.info("llm_node: bypassed (response handled directly)")
        return
        yield  # noqa: makes this an async generator function

    async def handle_control(self, data: bytes) -> None:
        try:
            msg = json.loads(data)
            if "language" in msg:
                self._selected_lang = str(msg["language"])
                log.info("language set to %s", self._selected_lang)
            if "force_mode" in msg:
                self._force_mode = str(msg["force_mode"])
                log.info("force_mode set to %s", self._force_mode)
        except Exception:
            pass


async def _publish(room: rtc.Room, text: str, language: str, source: str, model: str, ttft_ms: int = 0) -> None:
    payload = json.dumps({
        "text": text,
        "language": language,
        "source": source,
        "model": model,
        "ttft_ms": ttft_ms,
    }).encode()
    await room.local_participant.publish_data(payload, topic="llm_response")
    log.info("Published llm_response source=%s ttft=%dms (%.60s)", source, ttft_ms, text)


async def _publish_error(room: rtc.Room, code: int, message: str) -> None:
    payload = json.dumps({"code": code, "message": message}).encode()
    await room.local_participant.publish_data(payload, topic="agent_error")
    log.info("Published agent_error code=%s", code)


async def _publish_state(room: rtc.Room, state: str) -> None:
    payload = json.dumps({"state": state}).encode()
    await room.local_participant.publish_data(payload, topic="agent_state")
    log.info("Published agent_state: %s", state)


async def entrypoint(ctx: JobContext) -> None:
    await ctx.connect()
    log.info("Agent connected to room: %s", ctx.room.name)

    agent = AvatarAgent()
    agent._room_ref = ctx.room

    @ctx.room.on("data_received")
    def on_data(data_packet):
        if getattr(data_packet, "topic", None) == "control":
            asyncio.create_task(agent.handle_control(data_packet.data))

    session = AgentSession(
        vad=silero.VAD.load(),
        stt=FasterWhisperSTT(model_size="large-v3-turbo", device="cuda"),
        llm=google.LLM(
            model=GEMINI_MODEL_NAME,
            api_key=GEMINI_API_KEY,
        ),
        tts=None,
    )

    async def _redirect_to_user(identity: str) -> None:
        log.info("_redirect_to_user: started for %s, _room_io=%s, _started=%s",
                 identity, session._room_io, getattr(session, '_started', '?'))
        for i in range(200):  # wait up to 10s
            if session._room_io is not None:
                break
            if i % 20 == 0:
                log.info("_redirect_to_user: waiting... i=%d _room_io=%s", i, session._room_io)
            await asyncio.sleep(0.05)
        else:
            log.warning("_redirect_to_user: RoomIO not ready after 10s, _room_io=%s _started=%s",
                        session._room_io, getattr(session, '_started', '?'))
            return
        await asyncio.sleep(0.5)  # let _init_task finish selecting avatar-bot
        log.info("_redirect_to_user: calling set_participant(%s), _room_io=%s", identity, session._room_io)
        session._room_io.set_participant(identity)
        log.info("_redirect_to_user: done for %s", identity)

    @ctx.room.on("participant_connected")
    def on_participant_connected(participant: rtc.RemoteParticipant) -> None:
        log.info("participant_connected: identity=%s kind=%s", participant.identity, participant.kind)
        if participant.identity.startswith("user-"):
            asyncio.create_task(_redirect_to_user(participant.identity))

    @ctx.room.on("participant_disconnected")
    def on_participant_disconnected(participant: rtc.RemoteParticipant) -> None:
        log.info("participant_disconnected: identity=%s", participant.identity)
        if not participant.identity.startswith("user-"):
            return
        remaining = [
            p for p in ctx.room.remote_participants.values()
            if p.identity.startswith("user-")
        ]
        if not remaining:
            log.info("Last user left. Shutting down agent job.")
            ctx.shutdown()

    async def _redirect_existing_user() -> None:
        """Handle the case where a user is already in the room when this entrypoint runs."""
        for _ in range(50):
            if session._room_io is not None:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.5)
        for p in ctx.room.remote_participants.values():
            if p.identity.startswith("user-"):
                log.info("Redirecting to existing user: %s", p.identity)
                session._room_io.set_participant(p.identity)
                break

    asyncio.create_task(_redirect_existing_user())

    log.info("entrypoint: calling session.start(), _room_io=%s, _started=%s",
             session._room_io, getattr(session, '_started', '?'))
    try:
        await session.start(
            agent=agent,
            room=ctx.room,
            room_options=RoomOptions(audio_output=False),
        )
    except Exception as e:
        log.error("entrypoint: session.start() raised %s: %s", type(e).__name__, e)
        raise
    log.info("entrypoint: session.start() returned, _room_io=%s, _started=%s",
             session._room_io, getattr(session, '_started', '?'))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    agents.cli.run_app(agents.WorkerOptions(entrypoint_fnc=entrypoint))
