import { useState, type FormEvent, type KeyboardEvent } from 'react';
import { useNavigate } from 'react-router';
import { CornerDownLeft, Eye, Mic, MousePointerClick, Paperclip, Square } from 'lucide-react';
import { authHeaders } from '../../lib/api';
import { useDeltaVoice } from '../../lib/deltaVoiceContext';

type Props = {
  placeholder?: string;
  autoFocus?: boolean;
  onSent?: () => void;
};

export function DeltaCommandBar({
  placeholder = 'Ask DELTA to open an app, inspect your screen, manage Classroom, or work on a file…',
  autoFocus = false,
  onSent,
}: Props) {
  const navigate = useNavigate();
  const [draft, setDraft] = useState('');
  const { phase, listening, heardLive, system, sendCommand, toggleMic, stopAll, refreshSystem } =
    useDeltaVoice();
  const busy = phase === 'thinking' || phase === 'speaking';

  const visionOn = Boolean(system.agent?.vision_enabled ?? true);
  const controlOn = Boolean(system.agent?.control_enabled ?? true);

  const toggleSetting = async (key: 'vision_enabled' | 'control_enabled', val: boolean) => {
    await fetch('/v1/ultron/agent/settings', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ [key]: val }),
    }).catch(() => undefined);
    refreshSystem();
  };

  const submit = () => {
    const cmd = draft.trim();
    if (!cmd) return;
    setDraft('');
    sendCommand(cmd);
    onSent?.();
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    submit();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  return (
    <div className="wb-composer-wrap">
      <div className="wb-composer-outer">
        {(listening || heardLive) && (
          <div className="wb-live-bar" aria-live="polite">
            <span className="dot v" />
            <span className="truncate">{heardLive ? `“${heardLive}”` : 'Listening for your voice…'}</span>
          </div>
        )}

        <form onSubmit={onSubmit} className={`wb-composer ${listening ? 'is-listening' : ''}`}>
          <textarea
            className="wb-composer-textarea"
            rows={1}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={placeholder}
            autoFocus={autoFocus}
            aria-label="Command input"
          />

          <div className="wb-composer-bar">
            <div className="wb-composer-tools">
              <button
                type="button"
                className={`wb-tool-toggle ${visionOn ? 'is-on' : ''}`}
                onClick={() => void toggleSetting('vision_enabled', !visionOn)}
                title="Toggle screen vision (OCR & screenshot analysis)"
              >
                <Eye size={12} style={{ color: visionOn ? 'var(--wb-ok)' : 'var(--wb-muted)' }} />
                <span>Vision: {visionOn ? 'On' : 'Off'}</span>
              </button>

              <button
                type="button"
                className={`wb-tool-toggle ${controlOn ? 'is-on' : ''}`}
                onClick={() => void toggleSetting('control_enabled', !controlOn)}
                title="Toggle desktop control (apps, mouse & keyboard)"
              >
                <MousePointerClick
                  size={12}
                  style={{ color: controlOn ? 'var(--wb-ok)' : 'var(--wb-muted)' }}
                />
                <span>Control: {controlOn ? 'On' : 'Off'}</span>
              </button>

              <button
                type="button"
                className="wb-tool-toggle"
                onClick={() => navigate('/documents')}
                title="Browse local documents"
              >
                <Paperclip size={12} />
                <span>Documents</span>
              </button>
            </div>

            <div className="flex items-center gap-2">
              {busy && (
                <button type="button" className="wb-btn" onClick={stopAll} title="Stop response">
                  <Square size={11} /> Stop
                </button>
              )}

              <button
                type="button"
                className={`wb-mic-btn ${listening ? 'is-live' : ''}`}
                onClick={toggleMic}
                aria-label={busy ? 'Interrupt DELTA' : listening ? 'Stop listening' : 'Start listening'}
              >
                <Mic size={13} />
                <span>
                  {listening
                    ? 'Listening…'
                    : `Say “${system.listener?.wake_word || 'Delta'}”`}
                </span>
              </button>

              <button
                type="submit"
                className="wb-send-btn"
                disabled={!draft.trim()}
                aria-label="Send command"
              >
                <span>Send</span>
                <CornerDownLeft size={13} />
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}
