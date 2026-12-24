import { describe, expect, it, vi } from 'vitest';
import { OrbTranscriptStore, tailWords } from './orbTranscript';

describe('OrbTranscriptStore & tailWords', () => {
  it('progressively updates partial user speech without bumping turnKey', () => {
    const store = new OrbTranscriptStore();
    store.setListeningPartial('Open');
    const first = store.getSnapshot();
    expect(first.stage).toBe('listening');
    expect(first.userText).toBe('Open');
    expect(first.userFinal).toBe(false);

    store.setListeningPartial('Open Google Classroom and check');
    const second = store.getSnapshot();
    expect(second.turnKey).toBe(first.turnKey);
    expect(second.userText).toBe('Open Google Classroom and check');
    expect(second.userFinal).toBe(false);
  });

  it('transitions from finalized user speech to DELTA reply and resets cleanly for next turn', () => {
    vi.useFakeTimers();
    const store = new OrbTranscriptStore();
    store.setListeningPartial('What time is it');
    store.setUserFinal('What time is it right now?');
    expect(store.getSnapshot().userFinal).toBe(true);
    expect(store.getSnapshot().stage).toBe('thinking');

    store.setAssistantReply("It's 8:30 PM.", 'speaking');
    const speakingSnap = store.getSnapshot();
    expect(speakingSnap.stage).toBe('speaking');
    expect(speakingSnap.userText).toBe('What time is it right now?');
    expect(speakingSnap.replyText).toBe("It's 8:30 PM.");

    // New utterance clears old reply cleanly so conversations never overlap.
    store.setListeningPartial('Open Notepad');
    const nextSnap = store.getSnapshot();
    expect(nextSnap.turnKey).toBeGreaterThan(speakingSnap.turnKey);
    expect(nextSnap.replyText).toBe('');
    expect(nextSnap.userFinal).toBe(false);
    expect(nextSnap.userText).toBe('Open Notepad');

    // Scheduled reset fades out and clears completely.
    store.scheduleReset(5000);
    vi.advanceTimersByTime(4750);
    expect(store.getSnapshot().fading).toBe(true);
    vi.advanceTimersByTime(300);
    expect(store.getSnapshot().userText).toBe('');
    expect(store.getSnapshot().replyText).toBe('');
    vi.useRealTimers();
  });

  it('syncs desktop presence transcripts across listening, speaking, and idle', () => {
    vi.useFakeTimers();
    const store = new OrbTranscriptStore();
    store.syncDesktopPresence({ seq: 10, role: 'user', stage: 'listening', text: 'Hey open' }, 'hearing');
    expect(store.getSnapshot().stage).toBe('listening');
    expect(store.getSnapshot().userText).toBe('Hey open');

    store.syncDesktopPresence({ seq: 11, role: 'user', stage: 'final', text: 'Open Notepad' }, 'thinking');
    expect(store.getSnapshot().userFinal).toBe(true);

    store.syncDesktopPresence(
      { seq: 12, role: 'ultron', stage: 'speaking', text: 'Opened Notepad.', user_text: 'Open Notepad' },
      'speaking',
    );
    expect(store.getSnapshot().replyText).toBe('Opened Notepad.');
    expect(store.getSnapshot().userText).toBe('Open Notepad');

    store.syncDesktopPresence(null, 'idle');
    vi.advanceTimersByTime(4600);
    expect(store.getSnapshot().replyText).toBe('');
    vi.useRealTimers();
  });

  it('clamps ultra-long strings to the most recent complete words', () => {
    const longSentence =
      'Please open my college portal navigate to robotics and programming inspect the newest assignment PDF and prepare a complete Word document with block diagrams';
    const clamped = tailWords(longSentence, 70);
    expect(clamped.startsWith('…')).toBe(true);
    expect(clamped.endsWith('with block diagrams')).toBe(true);
    expect(clamped.length).toBeLessThanOrEqual(75);
  });
});
