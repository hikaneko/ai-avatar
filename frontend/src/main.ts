import {
  Room,
  RoomEvent,
  Track,
  RemoteTrack,
  RemoteTrackPublication,
  RemoteParticipant,
} from 'livekit-client';

// nginx proxies /rtc → LiveKit :7880/rtc (WebSocket upgrade)
const LIVEKIT_URL = `wss://${window.location.host}`;

interface LlmResponse {
  text: string;
  language: string;
  source: 'local' | 'gemini';
  model: string;
  ttft_ms?: number;
}

interface AgentState {
  state: 'thinking' | 'idle';
}

interface AgentError {
  code: number;
  message: string;
}


let room: Room | null = null;
let micOn = true;
let badgeTimer: ReturnType<typeof setTimeout> | null = null;
let errorTimer: ReturnType<typeof setTimeout> | null = null;
let selectedLang: 'ja' | 'en' = 'ja';
let forceMode: 'auto' | 'local' | 'gemini' = 'auto';

const connectBtn = document.getElementById('connect-btn') as HTMLButtonElement;
const micBtn = document.getElementById('mic-btn') as HTMLButtonElement;
const statusEl = document.getElementById('connection-status')!;
const statusDot = document.getElementById('status-dot')!;
const badge = document.getElementById('source-badge')!;
const videoEl = document.getElementById('avatar-video') as HTMLVideoElement;
const audioEl = document.getElementById('avatar-audio') as HTMLAudioElement;
const processingOverlay = document.getElementById('processing-overlay')!;
const processingText = document.getElementById('processing-text')!;
const errorBanner = document.getElementById('error-banner')!;
const errorTextEl = document.getElementById('error-text')!;
const errorDismiss = document.getElementById('error-dismiss')!;

const langJaBtn = document.getElementById('lang-ja') as HTMLButtonElement;
const langEnBtn = document.getElementById('lang-en') as HTMLButtonElement;
const modeAutoBtn = document.getElementById('mode-auto') as HTMLButtonElement;
const modeLocalBtn = document.getElementById('mode-local') as HTMLButtonElement;
const modeGeminiBtn = document.getElementById('mode-gemini') as HTMLButtonElement;

function showError(code: number, message: string): void {
  if (errorTimer) clearTimeout(errorTimer);
  errorTextEl.textContent = `Code: ${code} ${message}`;
  errorBanner.classList.remove('hidden');
  errorTimer = setTimeout(() => errorBanner.classList.add('hidden'), 20000);
}

function showBadge(source: string, model: string, ttftMs: number): void {
  if (badgeTimer) clearTimeout(badgeTimer);
  const timeStr = ttftMs > 0 ? ` ${ttftMs} ms` : '';
  badge.textContent =
    source === 'local'
      ? `Responding ${model} (Local)${timeStr}`
      : `Responding ${model} (Gemini)${timeStr}`;
  badge.className =
    'badge ' + (source === 'local' ? 'badge-local' : 'badge-gemini') + ' visible';
  badgeTimer = setTimeout(() => {
    badge.classList.remove('visible');
  }, 7000);
}

function showProcessingOverlay(): void {
  processingText.textContent = selectedLang === 'ja' ? '回答中...' : 'Thinking...';
  processingOverlay.classList.remove('hidden');
}

function hideProcessingOverlay(): void {
  processingOverlay.classList.add('hidden');
}

function publishControl(): void {
  if (!room) return;
  const payload = new TextEncoder().encode(
    JSON.stringify({ language: selectedLang, force_mode: forceMode }),
  );
  room.localParticipant.publishData(payload, { topic: 'control' });
}

function updateLangUI(): void {
  langJaBtn.classList.toggle('active', selectedLang === 'ja');
  langEnBtn.classList.toggle('active', selectedLang === 'en');
}

function updateModeUI(): void {
  modeAutoBtn.classList.toggle('active', forceMode === 'auto');
  modeLocalBtn.classList.toggle('active', forceMode === 'local');
  modeGeminiBtn.classList.toggle('active', forceMode === 'gemini');
}

async function connect(): Promise<void> {
  connectBtn.disabled = true;
  statusEl.textContent = 'Connecting…';

  const identity = `user-${Math.random().toString(36).slice(2, 8)}`;
  const tokenResp = await fetch(
    `/token?room=demo&identity=${encodeURIComponent(identity)}`,
  );
  const { token } = (await tokenResp.json()) as { token: string };

  room = new Room();

  room.on(RoomEvent.ParticipantConnected, (participant: RemoteParticipant) => {
    // Re-send settings when the agent joins so it picks up current language/mode
    if (participant.identity.startsWith('agent-')) {
      publishControl();
    }
  });

  room.on(
    RoomEvent.TrackSubscribed,
    (
      track: RemoteTrack,
      _pub: RemoteTrackPublication,
      participant: RemoteParticipant,
    ) => {
      if (participant.identity !== 'avatar-bot') return;
      if (track.kind === Track.Kind.Video) {
        track.attach(videoEl);
      } else if (track.kind === Track.Kind.Audio) {
        track.attach(audioEl);
      }
    },
  );

  room.on(
    RoomEvent.DataReceived,
    (
      payload: Uint8Array,
      _participant?: RemoteParticipant,
      _kind?: unknown,
      topic?: string,
    ) => {
      if (topic === 'llm_response') {
        try {
          const data = JSON.parse(new TextDecoder().decode(payload)) as LlmResponse;
          showBadge(data.source, data.model, data.ttft_ms ?? 0);
        } catch {
          // ignore malformed payload
        }
      } else if (topic === 'agent_state') {
        try {
          const data = JSON.parse(new TextDecoder().decode(payload)) as AgentState;
          if (data.state === 'thinking') {
            showProcessingOverlay();
            micBtn.disabled = true;
          } else if (data.state === 'idle') {
            hideProcessingOverlay();
            micBtn.disabled = false;
          }
        } catch {
          // ignore malformed payload
        }
      } else if (topic === 'agent_error') {
        try {
          const data = JSON.parse(new TextDecoder().decode(payload)) as AgentError;
          showError(data.code, data.message);
          hideProcessingOverlay();
          micBtn.disabled = false;
        } catch {
          // ignore malformed payload
        }
      }
    },
  );

  room.on(RoomEvent.Disconnected, () => {
    statusEl.textContent = 'Disconnected';
    statusDot.classList.remove('connected');
    connectBtn.textContent = 'Connect';
    connectBtn.classList.remove('disconnect');
    connectBtn.disabled = false;
    connectBtn.onclick = () => connect();
    micBtn.disabled = true;
    hideProcessingOverlay();
    room = null;
  });

  await room.connect(LIVEKIT_URL, token);
  await room.localParticipant.setMicrophoneEnabled(true);
  micOn = true;

  // Send initial language and mode settings to agent
  publishControl();

  statusEl.textContent = 'Connected';
  statusDot.classList.add('connected');
  connectBtn.textContent = 'Disconnect';
  connectBtn.classList.add('disconnect');
  connectBtn.disabled = false;
  connectBtn.onclick = () => disconnect();
  micBtn.disabled = false;
  micBtn.textContent = 'Mute';
}

async function disconnect(): Promise<void> {
  if (room) await room.disconnect();
}

async function toggleMic(): Promise<void> {
  if (!room) return;
  micOn = !micOn;
  await room.localParticipant.setMicrophoneEnabled(micOn);
  micBtn.textContent = micOn ? 'Mute' : 'Unmute';
  micBtn.classList.toggle('muted', !micOn);
}

// Init
errorDismiss.onclick = () => { errorBanner.classList.add('hidden'); if (errorTimer) clearTimeout(errorTimer); };
connectBtn.onclick = () => connect();
micBtn.onclick = () => toggleMic();

langJaBtn.onclick = () => { selectedLang = 'ja'; updateLangUI(); publishControl(); };
langEnBtn.onclick = () => { selectedLang = 'en'; updateLangUI(); publishControl(); };

modeAutoBtn.onclick = () => { forceMode = 'auto'; updateModeUI(); publishControl(); };
modeLocalBtn.onclick = () => { forceMode = 'local'; updateModeUI(); publishControl(); };
modeGeminiBtn.onclick = () => { forceMode = 'gemini'; updateModeUI(); publishControl(); };
