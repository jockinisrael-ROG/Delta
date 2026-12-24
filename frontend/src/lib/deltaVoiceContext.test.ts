import { describe, expect, it } from 'vitest';
import { DELTA_DEFAULTS, sanitizeAssistantText } from './deltaVoiceContext';

describe('DELTA redesign helpers', () => {
  it('defaults to local qwen3.5:2b and permanently neural orb mode', () => {
    expect(DELTA_DEFAULTS.model).toBe('qwen3.5:2b');
    expect(DELTA_DEFAULTS.orb).toBe('neural');
  });

  it('strips internal reasoning, tool JSON, and legacy branding leaks', () => {
    const raw = [
      '<think>internal chain of thought</think>',
      '<tool_call>{"name":"browser_search"}</tool_call>',
      'STOP repeating browser_search! Choose a DIFFERENT tool right now.',
      '{"query":"CMS EMS provider information 2026"}',
      'I am Ultron, a large language model called Nemotron trained by NVIDIA researchers.',
    ].join('\n');
    const clean = sanitizeAssistantText(raw, 'Alex');
    expect(clean).not.toContain('internal chain of thought');
    expect(clean).not.toContain('browser_search');
    expect(clean).not.toContain('STOP repeating');
    expect(clean).not.toContain('CMS EMS');
    expect(clean).not.toContain('Nemotron');
    expect(clean).not.toContain('NVIDIA');
    expect(clean).toContain('I am DELTA');
    expect(clean).toContain('created by Alex');
  });

  it('preserves ordinary natural-language replies cleanly', () => {
    expect(sanitizeAssistantText('Opened Google Classroom under your Karunya account.')).toBe(
      'Opened Google Classroom under your Karunya account.',
    );
  });
});
