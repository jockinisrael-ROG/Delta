export type OrbTranscriptStage = 'idle' | 'listening' | 'thinking' | 'speaking';

export type DesktopPresenceTranscript = {
  seq?: number;
  role?: string;
  stage?: string;
  text?: string;
  user_text?: string;
};

export type OrbTranscriptSnapshot = {
  turnKey: number;
  stage: OrbTranscriptStage;
  userText: string;
  userFinal: boolean;
  replyText: string;
  fading: boolean;
};

const EMPTY_SNAPSHOT: OrbTranscriptSnapshot = {
  turnKey: 0,
  stage: 'idle',
  userText: '',
  userFinal: false,
  replyText: '',
  fading: false,
};

/** Keep the most recent readable window inside the circular orb on very long utterances. */
export function tailWords(text: string, maxChars: number): string {
  const clean = text.replace(/\s+/g, ' ').trim();
  if (clean.length <= maxChars) return clean;
  const slice = clean.slice(clean.length - maxChars);
  const firstSpace = slice.indexOf(' ');
  const trimmed = firstSpace > 0 && firstSpace < 24 ? slice.slice(firstSpace + 1) : slice;
  return `…${trimmed}`;
}

export class OrbTranscriptStore {
  private snap: OrbTranscriptSnapshot = EMPTY_SNAPSHOT;
  private listeners = new Set<() => void>();
  private clearTimer: ReturnType<typeof setTimeout> | undefined;
  private fadeTimer: ReturnType<typeof setTimeout> | undefined;
  private lastDesktopSeq = -1;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSnapshot = (): OrbTranscriptSnapshot => this.snap;

  private emit(next: OrbTranscriptSnapshot): void {
    if (
      next.turnKey === this.snap.turnKey &&
      next.stage === this.snap.stage &&
      next.userText === this.snap.userText &&
      next.userFinal === this.snap.userFinal &&
      next.replyText === this.snap.replyText &&
      next.fading === this.snap.fading
    ) {
      return;
    }
    this.snap = next;
    for (const l of this.listeners) l();
  }

  private cancelTimers(): void {
    if (this.clearTimer !== undefined) {
      globalThis.clearTimeout(this.clearTimer);
      this.clearTimer = undefined;
    }
    if (this.fadeTimer !== undefined) {
      globalThis.clearTimeout(this.fadeTimer);
      this.fadeTimer = undefined;
    }
  }

  setListeningPartial(rawText: string): void {
    this.cancelTimers();
    const text = rawText.replace(/\s+/g, ' ').trim();
    // Only bump turnKey when starting a fresh user utterance so interim words never flicker.
    const startingNew =
      this.snap.stage === 'speaking' ||
      this.snap.stage === 'thinking' ||
      this.snap.userFinal ||
      Boolean(this.snap.replyText) ||
      this.snap.fading ||
      (!this.snap.userText && Boolean(text));
    const turnKey = startingNew ? this.snap.turnKey + 1 : this.snap.turnKey;
    if (!text && !startingNew && this.snap.stage === 'listening') return;
    this.emit({
      turnKey,
      stage: text ? 'listening' : 'idle',
      userText: text,
      userFinal: false,
      replyText: '',
      fading: false,
    });
  }

  setUserFinal(rawText: string): void {
    this.cancelTimers();
    const text = rawText.replace(/\s+/g, ' ').trim();
    if (!text) return;
    const startingNew = Boolean(this.snap.replyText) || this.snap.userFinal || this.snap.fading;
    this.emit({
      turnKey: startingNew ? this.snap.turnKey + 1 : Math.max(1, this.snap.turnKey),
      stage: 'thinking',
      userText: text,
      userFinal: true,
      replyText: '',
      fading: false,
    });
  }

  setAssistantReply(rawText: string, stage: 'thinking' | 'speaking' = 'speaking'): void {
    this.cancelTimers();
    const text = rawText.replace(/\s+/g, ' ').trim();
    if (!text) return;
    this.emit({
      ...this.snap,
      stage,
      replyText: text,
      fading: false,
    });
  }

  syncDesktopPresence(tr: DesktopPresenceTranscript | null | undefined, desktopState?: string): void {
    if (!tr || !tr.stage || tr.stage === 'idle') {
      if (this.lastDesktopSeq !== -1 && (desktopState === 'idle' || desktopState === 'paused')) {
        this.lastDesktopSeq = -1;
        this.scheduleReset(4500);
      }
      return;
    }
    const seq = typeof tr.seq === 'number' ? tr.seq : 0;
    const stage = tr.stage === 'listening' || tr.stage === 'hearing'
      ? 'listening'
      : tr.stage === 'speaking'
        ? 'speaking'
        : 'thinking';
    const text = (tr.text || '').replace(/\s+/g, ' ').trim();
    const userText = (tr.user_text || '').replace(/\s+/g, ' ').trim();
    if (seq && seq === this.lastDesktopSeq && this.snap.stage === stage) return;
    this.lastDesktopSeq = seq;
    this.cancelTimers();

    if (tr.role === 'ultron' || stage === 'speaking') {
      const nextUser = userText || this.snap.userText;
      this.emit({
        turnKey: this.snap.turnKey || 1,
        stage: 'speaking',
        userText: nextUser,
        userFinal: Boolean(nextUser),
        replyText: text,
        fading: false,
      });
      return;
    }

    if (tr.stage === 'final') {
      if (text) this.setUserFinal(text);
    } else {
      this.setListeningPartial(text);
    }
  }

  scheduleReset(delayMs = 5200): void {
    if (!this.snap.userText && !this.snap.replyText) return;
    this.cancelTimers();
    if (delayMs <= 0) {
      this.emit({ ...EMPTY_SNAPSHOT, turnKey: this.snap.turnKey });
      return;
    }
    this.fadeTimer = globalThis.setTimeout(() => {
      this.emit({ ...this.snap, stage: 'idle', fading: true });
    }, Math.max(0, delayMs - 320));
    this.clearTimer = globalThis.setTimeout(() => {
      this.emit({ ...EMPTY_SNAPSHOT, turnKey: this.snap.turnKey });
    }, delayMs);
  }

  clearImmediate(): void {
    this.lastDesktopSeq = -1;
    this.scheduleReset(0);
  }
}
