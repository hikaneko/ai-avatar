import base64
import io
import logging
import numpy as np
import soundfile as sf
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from kokoro import KPipeline

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["POST", "GET"],
    allow_headers=["*"],
)

_pipelines: dict = {}


def _get_pipeline(language: str) -> KPipeline:
    lang_code = "j" if language == "ja" else "a"
    if lang_code not in _pipelines:
        log.info("Loading Kokoro pipeline for lang_code=%s", lang_code)
        _pipelines[lang_code] = KPipeline(lang_code=lang_code)
    return _pipelines[lang_code]


@app.on_event("startup")
async def startup():
    for lang in ("ja", "en"):
        try:
            _get_pipeline(lang)
            log.info("Kokoro pipeline ready: %s", lang)
        except Exception as e:
            log.warning("Kokoro pipeline warm-up failed for %s: %s", lang, e)


@app.post("/tts")
async def synthesize(text: str, language: str = "ja", voice: str = "jf_alpha", format: str = "wav"):
    if not text.strip():
        raise HTTPException(status_code=400, detail="text must not be empty")
    try:
        pipeline = _get_pipeline(language)
        audio_chunks = []
        words = []
        phonemes = []
        wtimes = []
        wdurations = []
        current_time = 0.0

        for result in pipeline(text, voice=voice):
            audio = result.audio
            if audio is None:
                continue
            audio_np = audio.cpu().float().numpy()
            duration_ms = len(audio_np) / 24000.0 * 1000
            if result.graphemes and result.graphemes.strip():
                words.append(result.graphemes.strip())
                phonemes.append(result.phonemes.strip() if result.phonemes else result.graphemes.strip())
                wtimes.append(current_time)
                wdurations.append(duration_ms)
            current_time += duration_ms
            audio_chunks.append(audio_np)

        if not audio_chunks:
            raise HTTPException(status_code=500, detail="TTS produced no audio")

        combined = np.concatenate(audio_chunks)
        buf = io.BytesIO()
        sf.write(buf, combined, 24000, format="WAV")
        wav_bytes = buf.getvalue()

        if format == "json":
            return {
                "audio": base64.b64encode(wav_bytes).decode(),
                "words": words,
                "phonemes": phonemes,
                "wtimes": wtimes,
                "wdurations": wdurations,
            }

        return Response(content=wav_bytes, media_type="audio/wav")
    except HTTPException:
        raise
    except Exception as e:
        log.exception("TTS synthesis failed")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/health")
async def health():
    return {"status": "ok", "pipelines_loaded": list(_pipelines.keys())}
