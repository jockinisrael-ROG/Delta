import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import {
  authHeaders,
  checkHealth,
  fetchServerInfo,
  synthesizeSpeech,
  transcribeAudio,
} from './api';
import {
  splitStatusFrames,
  type Effort,
  type HudPhase,
} from './orbStates';
import type { OrbMode, OrbSignals } from '../components/delta/DeltaOrbCanvas';
import { VOICE } from '../components/UltronTour';

export type DeltaSettings = {
  ears: 'browser' | 'whisper';
  lang: 'en-IN' | 'en-GB' | 'en-US' | 'hi-IN';
  engine: 'ultron' | 'browser' | 'kokoro';
  browserVoice: string;
  kokoroVoice: string;
  rate: number;
  model: 'ultron-free' | 'qwen3.5:2b';
  replyStyle: 'short' | 'detailed';
  callMe: string;
  creator: string;
  wakeWord: boolean;
  sensitivity: number;
  pauseMs: number;
  bargeIn: boolean;
  orb: OrbMode;
};

export const DELTA_DEFAULTS: DeltaSettings = {
  ears: 'browser',
  lang: 'en-IN',
  engine: 'ultron',
  browserVoice: '',
  kokoroVoice: 'bm_george',
  rate: 1.05,
  model: 'qwen3.5:2b',
  replyStyle: 'short',
  callMe: 'sir',
  creator: '',
  wakeWord: false,
  sensitivity: 3,
  pauseMs: 900,
  bargeIn: true,
  orb: 'neural',
};

export const KOKORO_VOICES = [
  ['bm_george', 'George — British male'],
  ['bm_lewis', 'Lewis — British male'],
  ['bf_emma', 'Emma — British female'],
  ['bf_isabella', 'Isabella — British female'],
  ['am_adam', 'Adam — American male'],
  ['am_michael', 'Michael — American male'],
  ['af_heart', 'Heart — American female'],
  ['af_bella', 'Bella — American female'],
] as const;

export type DeltaToolRun = {
  id: string;
  name: string;
  status: 'running' | 'done' | 'error';
  detail?: string;
  debug?: Record<string, unknown>;
  ts: number;
};

export type DeltaMessage = {
  id: string;
  role: 'user' | 'assistant' | 'error';
  text: string;
  ts: number;
  tools?: DeltaToolRun[];
  speaker?: string;
};

export type DesktopListenerStatus = {
  active: boolean;
  stream_open: boolean;
  state: string;
  machine_state: string;
  engine: string;
  device: string;
  wake_word: string;
  last_confidence: number;
  last_error: string;
};

export type AgentStatusSnapshot = {
  status: string;
  task: string;
  detail: string;
  step: number;
  max_steps: number;
  vision_enabled: boolean;
  control_enabled: boolean;
  capturing: boolean;
  controlling: boolean;
  active_app: string;
  active_title: string;
  bridge_connected: boolean;
  pending_confirm: {
    conversation_id: string;
    kind: string;
    say: string;
    action: string;
  } | null;
  history: Array<{ ts?: number; tool?: string; summary?: string }>;
};

export type BrowserStatusSnapshot = {
  active_browser: string;
  active_app: string;
  current_tab: string;
  current_site: string;
  current_url: string;
  current_query: string;
  active_account: string;
  preferred_account: string;
  preferred_profile: string;
  institution: string;
  account_verified: boolean;
  auth_required: boolean;
  selected_container: string;
  list_items: Array<{ index: number; name: string; url: string }>;
};

export type DeltaSystemStatus = {
  backendOnline: boolean;
  modelName: string;
  listener: DesktopListenerStatus | null;
  agent: AgentStatusSnapshot | null;
  browser: BrowserStatusSnapshot | null;
  voiceEnrolled: boolean;
};

type SpeakerInfo = { status: string; score: number | null; known: boolean; reason?: string };
type SpeechRec = {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((e: SpeechRecEvent) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
};
type SpeechRecEvent = {
  resultIndex: number;
  results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>;
};
type Ring = { buf: Float32Array; pos: number; rate: number; stop: () => void };

const SETTINGS_KEY = 'ultron.hud.v1';
const LOCAL_MODEL = 'qwen3.5:2b';
const ONSET_MS = 120;
const MAX_UTTERANCE_MS = 20000;
const HISTORY_LIMIT = 12;
const FOLLOW_UP_MS = 30000;
const THRESHOLDS = [0.035, 0.026, 0.018, 0.012, 0.008];
const STOP_WORDS = /^\s*(ok(ay)?\s+)?((delta|ultron)\s+)?(stop|wait|hold on|enough|quiet|ruko|bas|chup)\b[\s.!,]*(delta|ultron|please)?[\s.!]*$/i;

function uid(): string {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
}

function loadSettings(): DeltaSettings {
  try {
    const raw = JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}');
    const merged = { ...DELTA_DEFAULTS, ...raw };
    if (merged.orb !== 'classic') merged.orb = 'neural';
    return merged;
  } catch {
    return { ...DELTA_DEFAULTS };
  }
}

export function sanitizeAssistantText(text: string, creator = ''): string {
  const by = creator ? `created by ${creator}` : 'created by my creator';
  return (text || '')
    .replace(/<think>[\s\S]*?(<\/think>|$)/g, '')
    .replace(/<tool_call>[\s\S]*?(<\/tool_call>|$)/g, '')
    .replace(/<\/?(external_data|ui_context)[^>]*>/g, '')
    .replace(
      /\b(STOP repeating|Choose a DIFFERENT tool|Validation failed:|BLOCKED:|INCOMPLETE TASK:|REPAIR & REGENERATE:)[^\n]*/gi,
      '',
    )
    .replace(
      /\{\s*"(?:query|url|url_or_search|target|text|name|format|path|title|action)"\s*:[^}]*\}/g,
      '',
    )
    .replace(/\b(a |an )?(large )?language model (called |named )?Nemotron\b/gi, 'DELTA')
    .replace(/\bNemotron\b/gi, 'DELTA')
    .replace(/\b(a |an )?(large )?language model\b/gi, 'an Artificial Intelligence')
    .replace(
      /\b(trained|created|made|developed|built) by (the )?(researchers |team )?(from |at )?NVIDIA( researchers| team)?/gi,
      by,
    )
    .replace(/\b(created |made |built )?by (your|my|the user's) creator\b/gi, by)
    .replace(/\bbuilt on Ultron\b/gi, by)
    .replace(/\b(I am |My name is )Ultron\b/gi, '$1DELTA')
    .replace(/\s{2,}/g, ' ')
    .trim();
}

function cleanForSpeech(text: string, creator = ''): string {
  return sanitizeAssistantText(text, creator)
    .replace(/[*_#`>~]/g, '')
    .replace(/\[(.*?)\]\(.*?\)/g, '$1')
    .replace(/\s+/g, ' ')
    .trim();
}

function pickBrowserVoice(wanted: string): SpeechSynthesisVoice | undefined {
  if (typeof window === 'undefined' || !('speechSynthesis' in window)) return undefined;
  const list = window.speechSynthesis.getVoices();
  return (
    list.find((v) => v.name === wanted) ||
    list.find((v) => /en-GB/i.test(v.lang) && /natural|neural|online/i.test(v.name)) ||
    list.find((v) => /en-GB/i.test(v.lang)) ||
    list.find((v) => /^en/i.test(v.lang))
  );
}

async function verifySpeakerVoice(ring: Ring, from: number, to: number): Promise<SpeakerInfo | undefined> {
  const n = Math.min(Math.max(0, Math.floor(to - from)), ring.buf.length);
  if (n < ring.rate * 0.8) return undefined;
  const pcm = new Int16Array(n);
  for (let i = 0; i < n; i++) {
    const v = ring.buf[(Math.floor(from) + i) % ring.buf.length];
    pcm[i] = Math.max(-1, Math.min(1, v)) * 32767;
  }
  try {
    const r = await fetch(`/v1/ultron/voice/verify?rate=${ring.rate}`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/octet-stream' }),
      body: pcm,
    });
    if (!r.ok) return undefined;
    return (await r.json()) as SpeakerInfo;
  } catch {
    return undefined;
  }
}

function recordPcm(ctx: AudioContext, stream: MediaStream): Ring {
  const buf = new Float32Array(ctx.sampleRate * 20);
  const src = ctx.createMediaStreamSource(stream);
  const node = ctx.createScriptProcessor(4096, 1, 1);
  const ring: Ring = {
    buf,
    pos: 0,
    rate: ctx.sampleRate,
    stop: () => {
      node.disconnect();
      src.disconnect();
    },
  };
  node.onaudioprocess = (e) => {
    const input = e.inputBuffer.getChannelData(0);
    for (let i = 0; i < input.length; i++) {
      buf[ring.pos % buf.length] = input[i];
      ring.pos += 1;
    }
  };
  src.connect(node);
  node.connect(ctx.destination);
  return ring;
}

type ContextValue = {
  phase: HudPhase;
  listening: boolean;
  heardLive: string;
  messages: DeltaMessage[];
  liveTools: DeltaToolRun[];
  settings: DeltaSettings;
  updateSettings: (patch: Partial<DeltaSettings>) => void;
  resetSettings: () => void;
  voices: SpeechSynthesisVoice[];
  system: DeltaSystemStatus;
  awakeUntil: number;
  voiceTour: number | null;
  openVoiceTour: (step?: number) => void;
  closeVoiceTour: () => void;
  sendCommand: (text: string) => void;
  toggleMic: () => void;
  stopAll: () => void;
  clearConversation: () => void;
  refreshSystem: () => void;
  levelRef: React.MutableRefObject<number>;
  signalsRef: React.MutableRefObject<OrbSignals>;
};

const DeltaVoiceContext = createContext<ContextValue | null>(null);

export function DeltaVoiceProvider({ children }: { children: ReactNode }) {
  const [settings, setSettings] = useState<DeltaSettings>(loadSettings);
  const settingsRef = useRef(settings);
  settingsRef.current = settings;

  const [phase, setPhase] = useState<HudPhase>('idle');
  const phaseRef = useRef<HudPhase>('idle');
  const [listening, setListening] = useState(false);
  const [heardLive, setHeardLive] = useState('');
  const [messages, setMessages] = useState<DeltaMessage[]>([]);
  const [liveTools, setLiveTools] = useState<DeltaToolRun[]>([]);
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [awakeUntil, setAwakeUntil] = useState(0);
  const [voiceTour, setVoiceTour] = useState<number | null>(null);
  const voiceTourRef = useRef<number | null>(null);
  voiceTourRef.current = voiceTour;
  const voiceSetupSeen = useRef(-1);

  const [system, setSystem] = useState<DeltaSystemStatus>({
    backendOnline: true,
    modelName: '',
    listener: null,
    agent: null,
    browser: null,
    voiceEnrolled: false,
  });

  const levelRef = useRef(0);
  const signalsRef = useRef<OrbSignals>({
    effort: 'easy',
    tools: 0,
    wakeAt: -Infinity,
    doneAt: -Infinity,
    errorAt: -Infinity,
  });

  const historyRef = useRef<Array<{ role: 'user' | 'assistant'; content: string }>>([]);
  const abortRef = useRef<AbortController | null>(null);
  const runIdRef = useRef(0);
  const awakeRef = useRef(0);
  const spokenRef = useRef('');
  const spokeAtRef = useRef(0);

  const ctxRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const micAnalyserRef = useRef<AnalyserNode | null>(null);
  const outAnalyserRef = useRef<AnalyserNode | null>(null);
  const pcmRef = useRef<Ring | null>(null);
  const recRef = useRef<SpeechRec | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const rafRef = useRef(0);
  const vadRef = useRef({ floor: 0.01, aboveSince: 0, belowSince: 0, speech: false, speechStart: 0, recStart: 0 });
  const heardRef = useRef<(s: string, sp?: SpeakerInfo) => void>(() => undefined);

  const go = useCallback((p: HudPhase) => {
    phaseRef.current = p;
    setPhase(p);
  }, []);

  const orbBeat = useCallback((beat: 'wakeAt' | 'doneAt' | 'errorAt') => {
    signalsRef.current[beat] = performance.now();
  }, []);

  const updateSettings = useCallback((patch: Partial<DeltaSettings>) => {
    setSettings((prev) => {
      const next = { ...prev, ...patch };
      if (next.orb !== 'classic') next.orb = 'neural';
      try {
        localStorage.setItem(SETTINGS_KEY, JSON.stringify(next));
      } catch {
        // ignore quota errors
      }
      return next;
    });
  }, []);

  const resetSettings = useCallback(() => {
    setSettings({ ...DELTA_DEFAULTS });
    try {
      localStorage.setItem(SETTINGS_KEY, JSON.stringify(DELTA_DEFAULTS));
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    if (typeof window === 'undefined' || !('speechSynthesis' in window)) return;
    const load = () => setVoices(window.speechSynthesis.getVoices());
    load();
    window.speechSynthesis.addEventListener?.('voiceschanged', load);
    return () => window.speechSynthesis.removeEventListener?.('voiceschanged', load);
  }, []);

  const refreshSystem = useCallback(() => {
    if (document.hidden) return;
    const hudListening = streamRef.current || voiceTourRef.current !== null ? 1 : 0;
    void checkHealth()
      .then((ok) => setSystem((s) => ({ ...s, backendOnline: ok })))
      .catch(() => setSystem((s) => ({ ...s, backendOnline: false })));
    void fetchServerInfo()
      .then((info) => setSystem((s) => ({ ...s, modelName: info?.model || s.modelName })))
      .catch(() => undefined);
    void fetch(`/v1/ultron/events?client=hud&listening=${hudListening}`, { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!d) return;
        const at = d.voice_setup_at ?? 0;
        if (voiceSetupSeen.current >= 0 && at > voiceSetupSeen.current) setVoiceTour(VOICE);
        voiceSetupSeen.current = at;
        if ('listener' in d) {
          setSystem((s) => ({ ...s, listener: (d.listener as DesktopListenerStatus | null) ?? null }));
        }
      })
      .catch(() => undefined);
    void fetch('/v1/ultron/agent/state', { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => d && setSystem((s) => ({ ...s, agent: d as AgentStatusSnapshot })))
      .catch(() => undefined);
    void fetch('/v1/ultron/browser/state', { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => d && setSystem((s) => ({ ...s, browser: d as BrowserStatusSnapshot })))
      .catch(() => undefined);
    void fetch('/v1/ultron/voice/status', { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => d && setSystem((s) => ({ ...s, voiceEnrolled: Boolean(d.enrolled) })))
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    refreshSystem();
    const id = setInterval(refreshSystem, 4500);
    const onVis = () => {
      if (!document.hidden) refreshSystem();
    };
    document.addEventListener('visibilitychange', onVis);
    return () => {
      clearInterval(id);
      document.removeEventListener('visibilitychange', onVis);
    };
  }, [refreshSystem]);

  const playUrl = useCallback(async (url: string, runId: number) => {
    const audio = new Audio(url);
    audioRef.current = audio;
    const ctx = ctxRef.current;
    if (ctx) {
      try {
        await ctx.resume();
        const src = ctx.createMediaElementSource(audio);
        const an = outAnalyserRef.current ?? ctx.createAnalyser();
        an.fftSize = 256;
        outAnalyserRef.current = an;
        src.connect(an);
        an.connect(ctx.destination);
      } catch {
        // play plainly if graph attach fails
      }
    }
    await new Promise<void>((resolve) => {
      audio.onended = () => resolve();
      audio.onerror = () => resolve();
      if (runId !== runIdRef.current) return resolve();
      audio.play().catch(() => resolve());
    });
    if (audioRef.current === audio) audioRef.current = null;
    URL.revokeObjectURL(url);
  }, []);

  const playUltronVoice = useCallback(
    async (text: string, runId: number) => {
      const r = await fetch('/v1/ultron/speak', {
        method: 'POST',
        headers: authHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ text }),
      });
      if (!r.ok) throw new Error(`speak ${r.status}`);
      const url = URL.createObjectURL(await r.blob());
      if (runId !== runIdRef.current) return URL.revokeObjectURL(url);
      await playUrl(url, runId);
    },
    [playUrl],
  );

  const playKokoro = useCallback(
    async (text: string, runId: number) => {
      const s = settingsRef.current;
      const blob = await synthesizeSpeech(text, { voiceId: s.kokoroVoice, speed: s.rate });
      const url = URL.createObjectURL(blob);
      if (runId !== runIdRef.current) return URL.revokeObjectURL(url);
      await playUrl(url, runId);
    },
    [playUrl],
  );

  const playBrowser = useCallback((text: string, runId: number) => {
    if (!('speechSynthesis' in window) || runId !== runIdRef.current) return Promise.resolve();
    const s = settingsRef.current;
    return new Promise<void>((resolve) => {
      const u = new SpeechSynthesisUtterance(text);
      const v = pickBrowserVoice(s.browserVoice);
      if (v) {
        u.voice = v;
        u.lang = v.lang;
      }
      u.rate = s.rate;
      u.onend = () => resolve();
      u.onerror = () => resolve();
      window.speechSynthesis.speak(u);
    });
  }, []);

  const interrupt = useCallback(() => {
    runIdRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    try {
      window.speechSynthesis?.cancel();
    } catch {
      // ignore
    }
    audioRef.current?.pause();
    audioRef.current = null;
    signalsRef.current.tools = 0;
    signalsRef.current.effort = 'easy';
    void fetch('/v1/ultron/cancel', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ conversation_id: 'voice' }),
    }).catch(() => undefined);
  }, []);

  const resume = useCallback(() => {
    setHeardLive('');
    go(streamRef.current ? 'listening' : 'idle');
  }, [go]);

  const sendCommand = useCallback(
    async (textRaw: string, speaker?: SpeakerInfo) => {
      const text = textRaw.trim();
      if (!text) return;
      interrupt();
      const runId = ++runIdRef.current;
      const s = settingsRef.current;
      const abort = new AbortController();
      abortRef.current = abort;

      const msgId = uid();
      const userMsg: DeltaMessage = {
        id: uid(),
        role: 'user',
        text,
        ts: Date.now(),
        speaker: speaker?.status,
      };
      const assistantPlaceholder: DeltaMessage = {
        id: msgId,
        role: 'assistant',
        text: '',
        ts: Date.now(),
        tools: [],
      };
      setMessages((prev) => [...prev, userMsg, assistantPlaceholder]);
      setLiveTools([]);
      setHeardLive('');
      historyRef.current.push({ role: 'user', content: text });
      go('thinking');

      let full = '';
      let pending = '';
      const turnTools: DeltaToolRun[] = [];
      let playing = Promise.resolve();

      const speakSentence = (sentence: string) => {
        const clean = cleanForSpeech(sentence, s.creator);
        if (!clean || runId !== runIdRef.current) return;
        playing = playing.then(async () => {
          if (runId !== runIdRef.current) return;
          go('speaking');
          try {
            if (s.engine === 'ultron') await playUltronVoice(clean, runId);
            else if (s.engine === 'kokoro') await playKokoro(clean, runId);
            else await playBrowser(clean, runId);
          } catch {
            await playBrowser(clean, runId);
          }
        });
      };

      const feed = (delta: string) => {
        full += delta;
        pending += delta;
        const shown = sanitizeAssistantText(full, s.creator);
        spokenRef.current = cleanForSpeech(shown, s.creator);
        setMessages((prev) =>
          prev.map((m) => (m.id === msgId ? { ...m, text: shown, tools: [...turnTools] } : m)),
        );
        let match: RegExpMatchArray | null;
        while ((match = pending.match(/^([\s\S]*?[.!?…।])(\s+)/))) {
          speakSentence(match[1]);
          pending = pending.slice(match[0].length);
        }
      };

      try {
        const r = await fetch('/v1/ultron/reply/stream', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({
            conversation_id: 'voice',
            messages: historyRef.current.slice(-HISTORY_LIMIT),
            events: true,
            local_only: s.model === LOCAL_MODEL,
            ...(speaker ? { speaker } : {}),
          }),
          signal: abort.signal,
        });
        if (!r.ok || !r.body) throw new Error(`Backend responded with status ${r.status}`);
        const reader = r.body.getReader();
        const dec = new TextDecoder();
        let partial = '';

        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          const { text: chunk, events, rest } = splitStatusFrames(partial + dec.decode(value, { stream: true }));
          partial = rest;
          for (const ev of events) {
            if (runId !== runIdRef.current) return;
            if (ev.type === 'effort') {
              signalsRef.current.effort = ev.level as Effort;
            } else if (ev.type === 'tool') {
              if (ev.phase === 'start') {
                signalsRef.current.tools += 1;
                const tr: DeltaToolRun = {
                  id: uid(),
                  name: String(ev.name || 'action'),
                  status: 'running',
                  ts: Date.now(),
                };
                turnTools.push(tr);
              } else {
                signalsRef.current.tools = Math.max(0, signalsRef.current.tools - 1);
                const openIdx = [...turnTools].reverse().findIndex((t) => t.name === ev.name && t.status === 'running');
                if (openIdx >= 0) {
                  turnTools[turnTools.length - 1 - openIdx].status = 'done';
                }
              }
              setLiveTools([...turnTools]);
              setMessages((prev) =>
                prev.map((m) => (m.id === msgId ? { ...m, tools: [...turnTools] } : m)),
              );
            } else if (ev.type === 'system' && ev.text) {
              const lastTool = turnTools[turnTools.length - 1];
              if (lastTool) {
                lastTool.detail = String(ev.text);
                if (ev.debug) lastTool.debug = ev.debug;
              }
              setLiveTools([...turnTools]);
              setMessages((prev) =>
                prev.map((m) => (m.id === msgId ? { ...m, tools: [...turnTools] } : m)),
              );
            } else if (ev.type === 'error') {
              orbBeat('errorAt');
            }
          }
          if (chunk) feed(chunk);
        }
      } catch (err) {
        if (runId !== runIdRef.current) return;
        orbBeat('errorAt');
        const msg = err instanceof Error ? err.message : 'Unable to reach DELTA backend.';
        setMessages((prev) =>
          prev.map((m) =>
            m.id === msgId
              ? {
                  ...m,
                  role: 'error',
                  text: full ? sanitizeAssistantText(full, s.creator) : msg,
                  tools: [...turnTools],
                }
              : m,
          ),
        );
      } finally {
        signalsRef.current.tools = 0;
        refreshSystem();
      }

      if (pending.trim()) speakSentence(pending);
      await playing;
      if (runId !== runIdRef.current) return;
      if (full.trim()) {
        orbBeat('doneAt');
        historyRef.current.push({ role: 'assistant', content: sanitizeAssistantText(full) });
      }
      signalsRef.current.effort = 'easy';
      awakeRef.current = Date.now() + FOLLOW_UP_MS;
      spokeAtRef.current = Date.now();
      setAwakeUntil(awakeRef.current);
      abortRef.current = null;
      resume();
    },
    [go, interrupt, orbBeat, playBrowser, playKokoro, playUltronVoice, refreshSystem, resume],
  );

  const handleHeard = useCallback(
    async (raw: string, speaker?: SpeakerInfo) => {
      let said = raw.trim();
      if (phaseRef.current === 'thinking' || phaseRef.current === 'speaking') {
        if (!settingsRef.current.bargeIn) return;
        interrupt();
      }
      if (STOP_WORDS.test(said)) return resume();
      if (said.length < 2 || /^(thank you\.?|you\.?|bye\.?|\.+)$/i.test(said)) return resume();
      if (settingsRef.current.wakeWord) {
        const WAKE = /\b(delta|del ta|deltar|ultron|ultrons|ultran|altron|alltron|all tron|ul tron|ultra on)\b/i;
        const awake = Date.now() < awakeRef.current;
        if (!awake && !WAKE.test(said)) return resume();
        if (!awake) orbBeat('wakeAt');
        said = said.replace(new RegExp(`^.*?${WAKE.source}[,.!?]?\\s*`, 'i'), '') || 'Yes?';
      }
      await sendCommand(said, speaker);
    },
    [interrupt, orbBeat, resume, sendCommand],
  );
  heardRef.current = (s, sp) => void handleHeard(s, sp);

  const stopRecorder = useCallback(async (): Promise<Blob | null> => {
    const rec = recorderRef.current;
    if (!rec || rec.state === 'inactive') return null;
    return new Promise((resolve) => {
      rec.onstop = () => resolve(new Blob(chunksRef.current, { type: rec.mimeType || 'audio/webm' }));
      rec.stop();
    });
  }, []);

  const stopMic = useCallback(() => {
    cancelAnimationFrame(rafRef.current);
    try {
      recRef.current?.abort();
    } catch {
      // ignore
    }
    recRef.current = null;
    try {
      recorderRef.current?.stop();
    } catch {
      // ignore
    }
    recorderRef.current = null;
    pcmRef.current?.stop();
    pcmRef.current = null;
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    micAnalyserRef.current = null;
    setListening(false);
    setHeardLive('');
    if (phaseRef.current === 'listening') go('idle');
    refreshSystem();
  }, [go, refreshSystem]);

  const startMic = useCallback(async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      const ctx = ctxRef.current ?? new AudioContext();
      ctxRef.current = ctx;
      await ctx.resume().catch(() => undefined);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      ctx.createMediaStreamSource(stream).connect(analyser);
      streamRef.current = stream;
      micAnalyserRef.current = analyser;
      pcmRef.current = recordPcm(ctx, stream);
      setListening(true);
      go('listening');
      refreshSystem();

      const s = settingsRef.current;
      const SR = (window as unknown as { SpeechRecognition?: new () => SpeechRec; webkitSpeechRecognition?: new () => SpeechRec })
        .SpeechRecognition ||
        (window as unknown as { webkitSpeechRecognition?: new () => SpeechRec }).webkitSpeechRecognition;

      if (s.ears === 'browser' && SR) {
        const rec = new SR();
        rec.continuous = true;
        rec.interimResults = true;
        rec.lang = s.lang;
        let finalBuf = '';
        let sendTimer: ReturnType<typeof setTimeout> | null = null;
        let startPos = 0;

        rec.onresult = (e) => {
          let interim = '';
          for (let i = e.resultIndex; i < e.results.length; i++) {
            const t = e.results[i][0].transcript;
            if (e.results[i].isFinal) {
              if (!finalBuf && pcmRef.current) startPos = Math.max(0, pcmRef.current.pos - ctx.sampleRate * 4);
              finalBuf += t + ' ';
            } else {
              interim += t;
            }
          }
          const combined = (finalBuf + interim).trim();
          if (combined) setHeardLive(combined);
          if (sendTimer) clearTimeout(sendTimer);
          if (finalBuf.trim()) {
            sendTimer = setTimeout(async () => {
              const phrase = finalBuf.trim();
              finalBuf = '';
              setHeardLive('');
              const ring = pcmRef.current;
              const sp = ring ? await verifySpeakerVoice(ring, startPos, ring.pos) : undefined;
              heardRef.current(phrase, sp);
            }, Math.max(450, settingsRef.current.pauseMs));
          }
        };
        rec.onerror = () => undefined;
        rec.onend = () => {
          if (streamRef.current) {
            try {
              rec.start();
            } catch {
              // ignore
            }
          }
        };
        recRef.current = rec;
        rec.start();
      } else {
        // Local private Whisper VAD loop
        const startRec = () => {
          if (!streamRef.current) return;
          chunksRef.current = [];
          const mr = new MediaRecorder(streamRef.current);
          mr.ondataavailable = (ev) => {
            if (ev.data.size) chunksRef.current.push(ev.data);
          };
          recorderRef.current = mr;
          mr.start();
          vadRef.current.recStart = performance.now();
          vadRef.current.speech = false;
        };
        startRec();

        const data = new Uint8Array(analyser.fftSize);
        const loop = () => {
          if (!streamRef.current) return;
          rafRef.current = requestAnimationFrame(loop);
          analyser.getByteTimeDomainData(data);
          let sum = 0;
          for (let i = 0; i < data.length; i++) {
            const v = (data[i] - 128) / 128;
            sum += v * v;
          }
          const rms = Math.sqrt(sum / data.length);
          levelRef.current = Math.min(1, rms * 6);
          if (phaseRef.current !== 'listening') return;
          const now = performance.now();
          const thresh = THRESHOLDS[Math.max(0, Math.min(4, settingsRef.current.sensitivity - 1))];
          if (rms > thresh) {
            if (!vadRef.current.aboveSince) vadRef.current.aboveSince = now;
            vadRef.current.belowSince = 0;
            if (now - vadRef.current.aboveSince >= ONSET_MS && !vadRef.current.speech) {
              vadRef.current.speech = true;
              vadRef.current.speechStart = now;
            }
          } else {
            vadRef.current.aboveSince = 0;
            if (vadRef.current.speech) {
              if (!vadRef.current.belowSince) vadRef.current.belowSince = now;
              if (now - vadRef.current.belowSince >= settingsRef.current.pauseMs || now - vadRef.current.speechStart >= MAX_UTTERANCE_MS) {
                vadRef.current.speech = false;
                vadRef.current.belowSince = 0;
                void (async () => {
                  go('thinking');
                  const blob = await stopRecorder();
                  if (blob && blob.size >= 2000) {
                    try {
                      const { text } = await transcribeAudio(blob, 'utterance.webm');
                      if (text) heardRef.current(text);
                      else resume();
                    } catch {
                      resume();
                    }
                  } else {
                    resume();
                  }
                  startRec();
                })();
              }
            }
          }
        };
        rafRef.current = requestAnimationFrame(loop);
      }

      // Live audio level meter for orb reactivity
      const meterBuf = new Uint8Array(analyser.fftSize);
      const meter = () => {
        if (!streamRef.current) return;
        const activeAn = phaseRef.current === 'speaking' && outAnalyserRef.current ? outAnalyserRef.current : analyser;
        activeAn.getByteTimeDomainData(meterBuf);
        let sum = 0;
        for (let i = 0; i < meterBuf.length; i++) {
          const v = (meterBuf[i] - 128) / 128;
          sum += v * v;
        }
        levelRef.current = Math.min(1, Math.sqrt(sum / meterBuf.length) * 6.5);
        if (settingsRef.current.ears === 'browser' && SR) {
          rafRef.current = requestAnimationFrame(meter);
        }
      };
      if (settingsRef.current.ears === 'browser' && SR) {
        rafRef.current = requestAnimationFrame(meter);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Microphone access denied.';
      setMessages((prev) => [...prev, { id: uid(), role: 'error', text: msg, ts: Date.now() }]);
      setListening(false);
      go('idle');
    }
  }, [go, refreshSystem, resume, stopRecorder]);

  const toggleMic = useCallback(() => {
    if (phaseRef.current === 'thinking' || phaseRef.current === 'speaking') {
      interrupt();
      resume();
      return;
    }
    if (streamRef.current) stopMic();
    else void startMic();
  }, [interrupt, resume, startMic, stopMic]);

  const stopAll = useCallback(() => {
    interrupt();
    stopMic();
  }, [interrupt, stopMic]);

  const clearConversation = useCallback(() => {
    historyRef.current = [];
    setMessages([]);
    setLiveTools([]);
    setHeardLive('');
  }, []);

  useEffect(() => () => {
    interrupt();
    stopMic();
  }, [interrupt, stopMic]);

  const value = useMemo<ContextValue>(
    () => ({
      phase,
      listening,
      heardLive,
      messages,
      liveTools,
      settings,
      updateSettings,
      resetSettings,
      voices,
      system,
      awakeUntil,
      voiceTour,
      openVoiceTour: (step = 1) => setVoiceTour(step),
      closeVoiceTour: () => setVoiceTour(null),
      sendCommand: (t: string) => void sendCommand(t),
      toggleMic,
      stopAll,
      clearConversation,
      refreshSystem,
      levelRef,
      signalsRef,
    }),
    [
      phase,
      listening,
      heardLive,
      messages,
      liveTools,
      settings,
      updateSettings,
      resetSettings,
      voices,
      system,
      awakeUntil,
      voiceTour,
      sendCommand,
      toggleMic,
      stopAll,
      clearConversation,
      refreshSystem,
    ],
  );

  return <DeltaVoiceContext.Provider value={value}>{children}</DeltaVoiceContext.Provider>;
}

export function useDeltaVoice(): ContextValue {
  const ctx = useContext(DeltaVoiceContext);
  if (!ctx) throw new Error('useDeltaVoice must be used inside DeltaVoiceProvider');
  return ctx;
}
