# AI Avatar Demo

A real-time conversational AI avatar that runs entirely on a GPU server.
The user speaks into a browser microphone; a 3D avatar responds with synthesized speech and lip-sync animation.

## How It Works

```
Browser microphone
    |  WebRTC (audio)
    v
LiveKit SFU
    |
    v
AI Agent
    |-- Silero VAD  (voice activity detection)
    |-- faster-whisper  (speech-to-text, GPU)
    |-- [short text] --> Ollama / gemma4:e2b  (local LLM, GPU)
    +-- [long text]  --> Google Gemini 2.5 Flash  (external API)
    |
    |  DataChannel  "llm_response"
    v
Renderer (Chrome --headless=new)
    |-- POST /tts --> Kokoro TTS  (speech synthesis, GPU)
    |-- TalkingHead  (3D avatar, WebGL EGL on GPU)
    +-- canvas.captureStream --> LiveKit JS SDK  (video + audio publish)
    |
    |  WebRTC (video + audio)
    v
Browser <video>
```

### LLM Routing

Text length determines which LLM answers:

| Condition | Model | Typical latency |
|-----------|-------|-----------------|
| Japanese <= 20 chars, or English <= 40 words | Ollama / qwen2.5:3b (on-device GPU) | ~300 ms |
| Longer text | Google Gemini 2.5 Flash (API) | ~1-2 s |

The browser lets you override this with **Auto / Local Model / Gemini** buttons.

## GPU Workloads

Every GPU-intensive task runs on the server. The browser only needs to play WebRTC video.

| Service | Task | Framework | Approx. VRAM |
|---------|------|-----------|--------------|
| AI Agent — faster-whisper | Speech-to-text (STT) | CUDA float16 | ~1 GB |
| local-llm — Ollama / qwen2.5:3b | Short conversational replies | CUDA (Dense, 3B) | ~2.0 GB |
| tts-server — Kokoro | Text-to-speech (TTS) | CUDA | ~1.4 GB |
| renderer — Chrome WebGL | 3D avatar rendering | GPU EGL / Vulkan | shared |

Tested on an NVIDIA RTX 4000 Ada (20 GB VRAM). Total peak usage is approximately 5-6 GB.

## Prerequisites

- **GPU server** with an NVIDIA GPU (20 GB VRAM recommended)
- **NVIDIA Driver** 520+ (CUDA 12.1+)
- **Docker CE** with Compose v2
- **NVIDIA Container Toolkit** (`nvidia-ctk runtime configure --runtime=docker`)
- **Google Gemini API key** (free tier works for low volume)
- **LiveKit API key/secret** (generated locally — see Setup)
- An avatar GLB file (see [Avatar Model](#avatar-model))

## Quick Start

### 1. Clone and configure

```bash
git clone https://github.com/hikaneko/ai-avatar.git
cd ai-avatar
cp .env.example .env
# Edit .env — fill in all required values
```

### 2. Generate LiveKit credentials

```bash
docker run --rm livekit/livekit-server:latest generate
# Copy the generated key/secret into .env, then:
cp livekit.yaml.example livekit.yaml
# Edit livekit.yaml — replace <LIVEKIT_API_KEY> and <LIVEKIT_API_SECRET>
```

### 3. Pull the local LLM model

```bash
docker compose run --rm local-llm ollama pull qwen2.5:3b
```

### 4. Place an avatar GLB file

```bash
# Download from Avaturn (https://avaturn.me) or any source compatible with TalkingHead.
# The file must include ARKit blendshapes and Oculus Visemes morph targets.
cp /path/to/your-avatar.glb ./avatar.glb
```

### 5. Start all services

```bash
docker compose up -d
```

Open `https://YOUR_SERVER_IP:3000` in a browser.
Accept the self-signed certificate warning, click **Connect**, and speak.

## Service Map

| Service | Port | Description |
|---------|------|-------------|
| livekit | 7880 TCP (WS), 7881 TCP (TURN), 7882 UDP (RTP/ICE) | WebRTC SFU |
| redis | 6379 | LiveKit state store |
| token-server | 8080 | Issues LiveKit JWT tokens, dispatches AI agent |
| tts-server | 8000 | Kokoro TTS — POST /tts returns WAV + word timings |
| local-llm | 11434 | Ollama — gemma4:e2b for short replies |
| agent | — (host network) | AI agent: VAD + Whisper + LLM routing |
| renderer | — (host network) | Chrome headless + TalkingHead + LiveKit publish |
| frontend | 3000 HTTPS | Vite SPA served by nginx, with LiveKit WSS proxy |

## Configuration

All configuration is in `.env`. Copy `.env.example` and fill in the values.

| Variable | Description |
|----------|-------------|
| `GEMINI_API_KEY` | Google Gemini API key |
| `LIVEKIT_URL` | WebSocket URL of your LiveKit server, e.g. `ws://YOUR_SERVER_IP:7880` |
| `LIVEKIT_API_KEY` | LiveKit API key (generated in step 2) |
| `LIVEKIT_API_SECRET` | LiveKit API secret (generated in step 2) |
| `OLLAMA_BASE_URL` | Ollama API URL, default `http://localhost:11434` |
| `OLLAMA_MODEL` | Ollama model name, default `gemma4:e2b` |

## Avatar Model

The renderer expects `avatar.glb` mounted at the project root (see `docker-compose.yml`).

The GLB must include the following morph targets for lip-sync to work:
- ARKit blendshapes
- Oculus Visemes
- `mouthOpen`, `mouthSmile`, `eyesClosed`, `eyesLookUp`, `eyesLookDown`

[Avaturn](https://avaturn.me) (free tier) exports compatible GLB files.

## Firewall

Open these ports on your GPU server:

| Port | Protocol | Purpose |
|------|----------|---------|
| 3000 | TCP | Frontend HTTPS + LiveKit WSS proxy |
| 7880 | TCP | LiveKit WebSocket (direct access, optional) |
| 7881 | TCP | LiveKit TURN |
| 7882 | UDP | LiveKit RTP/ICE |

## Tech Stack

| Component | License | Role |
|-----------|---------|------|
| [LiveKit](https://livekit.io) | Apache 2.0 | WebRTC SFU (self-hosted) |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | MIT | Speech-to-text |
| [Silero VAD](https://github.com/snakers4/silero-vad) | MIT | Voice activity detection |
| [Ollama](https://ollama.com) | MIT | Local LLM server |
| [qwen2.5:3b](https://qwenlm.github.io/blog/qwen2.5/) | Apache 2.0 | Local conversational model |
| [Kokoro TTS](https://github.com/hexgrad/kokoro) | Apache 2.0 | Text-to-speech |
| [TalkingHead](https://github.com/met4citizen/TalkingHead) | MIT | 3D avatar with lip-sync |
| Google Gemini 2.5 Flash | Commercial API | Long-form conversational replies |

## License

MIT
