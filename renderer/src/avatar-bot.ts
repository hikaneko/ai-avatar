import { Room, RoomEvent, LocalVideoTrack, LocalAudioTrack } from 'livekit-client';
import { TalkingHead } from '@met4citizen/talkinghead';

const TTS_URL = 'http://localhost:8000/tts';
const TOKEN_URL = 'http://localhost:8080/token';
const LIVEKIT_URL = 'ws://localhost:7880';
// Served by Vite preview at localhost:3100/avatar.glb (volume-mounted from host)
const AVATAR_URL = '/avatar.glb';

async function main(): Promise<void> {
  const container = document.getElementById('avatar');
  if (!container) throw new Error('Missing #avatar element');

  const head = new TalkingHead(container, {
    cameraView: 'upper',
    cameraDistance: 0,
  });

  await head.showAvatar({ url: AVATAR_URL });
  console.log('TalkingHead avatar loaded');

  // Throttle requestAnimationFrame to 5fps to reduce SwiftShader CPU usage
  const _raf = window.requestAnimationFrame.bind(window);
  let _lastRaf = 0;
  (window as any).requestAnimationFrame = (cb: FrameRequestCallback) => {
    return _raf((t) => {
      if (t - _lastRaf >= 333) { // 3fps = 333ms
        _lastRaf = t;
        cb(t);
      } else {
        (window as any).requestAnimationFrame(cb);
      }
    });
  };

  // --- Video: capture canvas at 5fps ---
  const canvas = container.querySelector('canvas') as HTMLCanvasElement;
  if (!canvas) throw new Error('TalkingHead canvas not found');
  const videoStream = canvas.captureStream(5);

  // --- Audio: tap TalkingHead's reverb node into a MediaStreamDestination ---
  // Audio graph: speechGain → audioReverbNode → audioCtx.destination
  // We add audioDest as a second output of audioReverbNode.
  const audioCtx = (head as any).audioCtx as AudioContext;
  const reverbNode = (head as any).audioReverbNode as AudioNode;
  await audioCtx.resume();
  const audioDest = audioCtx.createMediaStreamDestination();
  reverbNode.connect(audioDest);

  // --- LiveKit: connect as avatar-bot and publish tracks ---
  const resp = await fetch(`${TOKEN_URL}?room=demo&identity=avatar-bot`);
  const { token } = (await resp.json()) as { token: string };

  const room = new Room();
  await room.connect(LIVEKIT_URL, token);
  console.log('LiveKit connected as avatar-bot');

  const videoTrack = new LocalVideoTrack(
    videoStream.getVideoTracks()[0],
    undefined,
    true,
  );
  const audioTrack = new LocalAudioTrack(
    audioDest.stream.getAudioTracks()[0],
    undefined,
    true,
  );

  await room.localParticipant.publishTrack(videoTrack, {
    videoEncoding: { maxBitrate: 600_000, maxFramerate: 10 },
  });
  await room.localParticipant.publishTrack(audioTrack);
  console.log('Tracks published (video + audio)');

  // --- DataChannel: receive llm_response and speak ---
  room.on(RoomEvent.DataReceived, async (payload, _participant, _kind, topic) => {
    if (topic !== 'llm_response') return;
    try {
      const { text, language } = JSON.parse(new TextDecoder().decode(payload)) as {
        text: string;
        language: string;
      };

      const voice = language === 'ja' ? 'jf_alpha' : 'af_heart';
      const ttsResp = await fetch(
        `${TTS_URL}?text=${encodeURIComponent(text)}&language=${language}&voice=${voice}&format=json`,
        { method: 'POST' },
      );
      if (!ttsResp.ok) throw new Error(`TTS error ${ttsResp.status}`);

      const ttsData = await ttsResp.json() as {
        audio: string;
        words: string[];
        phonemes: string[];
        wtimes: number[];
        wdurations: number[];
      };
      const wavBytes = Uint8Array.from(atob(ttsData.audio), c => c.charCodeAt(0));
      const audioBuffer = await audioCtx.decodeAudioData(wavBytes.buffer);
      // Japanese: pass IPA phonemes as words so Finnish lipsync can extract Latin chars (k,o,a,i,n,m,…)
      // English: pass graphemes directly to English lipsync
      const lipsyncLang = language === 'ja' ? 'fi' : 'en';
      const lipsyncWords = language === 'ja' ? ttsData.phonemes : ttsData.words;
      console.log('Speaking:', text.slice(0, 40), '— segments:', ttsData.words.length, 'lipsync:', lipsyncLang);
      await head.speakAudio(
        { audio: audioBuffer, words: lipsyncWords, wtimes: ttsData.wtimes, wdurations: ttsData.wdurations },
        { lipsyncLang },
      );
    } catch (err) {
      console.error('speak failed:', err);
    }
  });

  console.log('AVATAR_READY');
}

main().catch((err) => {
  const msg = err instanceof Error ? `${err.message}\n${err.stack}` : JSON.stringify(err);
  console.error('avatar-bot fatal:', msg);
});
