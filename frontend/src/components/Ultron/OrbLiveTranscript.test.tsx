import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { OrbLiveTranscript } from './OrbLiveTranscript';
import { OrbTranscriptStore } from '../../lib/orbTranscript';

describe('OrbLiveTranscript', () => {
  it('renders transparent in-orb markup for partial speech, finalized speech, and DELTA reply', () => {
    const store = new OrbTranscriptStore();

    const emptyHtml = renderToStaticMarkup(<OrbLiveTranscript store={store} />);
    expect(emptyHtml).toContain('jv-orb-tr-empty');

    store.setListeningPartial('Open Notepad and');
    const partialHtml = renderToStaticMarkup(<OrbLiveTranscript store={store} />);
    expect(partialHtml).toContain('You · Listening');
    expect(partialHtml).toContain('Open Notepad and');
    expect(partialHtml).toContain('is-partial');

    store.setUserFinal('Open Notepad and type hello world');
    const finalHtml = renderToStaticMarkup(<OrbLiveTranscript store={store} />);
    expect(finalHtml).toContain('>You<');
    expect(finalHtml).toContain('Open Notepad and type hello world');
    expect(finalHtml).toContain('is-final');

    store.setAssistantReply('Opened Notepad and typed hello world.', 'speaking');
    const replyHtml = renderToStaticMarkup(<OrbLiveTranscript store={store} />);
    expect(replyHtml).toContain('>DELTA<');
    expect(replyHtml).toContain('Opened Notepad and typed hello world.');
    expect(replyHtml).toContain('You: Open Notepad and type hello world');
  });

  it('notifies only direct subscribers and switches density classes for long sentences', () => {
    const store = new OrbTranscriptStore();
    const listener = vi.fn();
    const unsub = store.subscribe(listener);

    store.setAssistantReply(
      'This is a deliberately detailed multi-clause explanation covering robotics actuators, PID feedback loops, sensor calibration, and kinematics inside one concise response.',
      'speaking',
    );
    expect(listener).toHaveBeenCalledTimes(1);
    const denseHtml = renderToStaticMarkup(<OrbLiveTranscript store={store} />);
    expect(denseHtml).toContain('is-dense');
    unsub();
  });
});
