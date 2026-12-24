import { useEffect, useRef } from 'react';
import { AlertCircle, Check, ChevronDown, Loader2 } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { useDeltaVoice } from '../../lib/deltaVoiceContext';
import { DeltaOrbCanvas } from './DeltaOrbCanvas';

function greetingForNow(callMe: string): string {
  const hr = new Date().getHours();
  const slot = hr < 12 ? 'Good morning' : hr < 17 ? 'Good afternoon' : 'Good evening';
  return callMe ? `${slot}, ${callMe}.` : `${slot}.`;
}

function humanizeToolName(name: string): string {
  const map: Record<string, string> = {
    open_app: 'Launched application',
    close_app: 'Closed application',
    native_open_site: 'Opened website',
    native_browser_search: 'Searched browser',
    native_pick_result: 'Selected item',
    native_browser_read: 'Read active browser page',
    native_browser_action: 'Executed browser action',
    native_browser_tab: 'Managed browser tab',
    native_browser_scroll: 'Scrolled page',
    study_read_pdf: 'Read PDF document',
    study_create_document: 'Created & verified document',
    study_code_project: 'Executed code task',
    read_screen: 'Inspected screen',
    observe_screen: 'Observed active window',
    desktop_click: 'Clicked element',
    desktop_type: 'Typed text',
    desktop_keys: 'Pressed shortcut',
    web_search: 'Web search',
    find_files: 'Searched files',
    list_folder: 'Listed folder',
    open_file: 'Opened file',
  };
  return map[name] || name.replace(/^native_/, '').replace(/_/g, ' ');
}

export function DeltaConversationStream() {
  const {
    messages,
    heardLive,
    listening,
    phase,
    settings,
    system,
    toggleMic,
    levelRef,
    signalsRef,
  } = useDeltaVoice();
  const bottomRef = useRef<HTMLDivElement>(null);

  const hasContent = messages.length > 0 || Boolean(heardLive);
  const hasRunningTool = messages.some((m) =>
    Boolean(m.tools?.some((t) => t.status === 'running')),
  );
  const hasRecentError =
    messages.length > 0 && messages[messages.length - 1].role === 'error';

  // Determine fine-grained visual state (strictly purple, never red).
  const visualState =
    phase === 'listening'
      ? heardLive
        ? 'transcribing'
        : 'listening'
      : phase === 'thinking'
        ? hasRunningTool
          ? 'executing'
          : 'thinking'
        : phase === 'speaking'
          ? 'speaking'
          : hasRecentError
            ? 'error'
            : 'idle';

  const statusText =
    visualState === 'listening'
      ? 'Listening…'
      : visualState === 'transcribing'
        ? 'Transcribing speech…'
        : visualState === 'executing'
          ? 'Executing action…'
          : visualState === 'thinking'
            ? 'Thinking…'
            : visualState === 'speaking'
              ? 'Speaking…'
              : visualState === 'error'
                ? 'Ready — last action could not complete'
                : system.listener?.active
                  ? `Say “${system.listener.wake_word || 'Delta'}” or click the core to speak`
                  : 'Click the core to start speaking';

  useEffect(() => {
    if (hasContent) {
      bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
  }, [messages, heardLive, hasContent]);

  return (
    <div className="wb-stage-wrap">
      {/*
        PERMANENTLY MOUNTED MAIN INTELLIGENCE ORB
        Never conditionally unmounted on listening, transcribing, thinking,
        executing, speaking, error, or completed messages.
      */}
      <section
        className={`wb-hero ${hasContent ? 'is-active-chat' : ''} state-${visualState}`}
        aria-label="DELTA intelligence core"
      >
        <div className={`wb-hero-greeting ${hasContent ? 'is-hidden' : ''}`}>
          <h1>{greetingForNow(settings.callMe)}</h1>
          <p>DELTA is standing by for your voice or command.</p>
        </div>

        <button
          type="button"
          className={`wb-hero-orb state-${visualState} ${phase !== 'idle' ? `is-${phase}` : ''}`}
          onClick={toggleMic}
          aria-label={
            listening ? 'Stop listening' : phase === 'idle' ? 'Activate voice' : 'Interrupt DELTA'
          }
          title={statusText}
        >
          <span className="wb-hero-aura" aria-hidden="true" />
          <div className="wb-hero-canvas-wrap">
            <DeltaOrbCanvas
              phase={phase}
              mode={settings.orb}
              levelRef={levelRef}
              signalsRef={signalsRef}
            />
          </div>
        </button>

        <div
          className={`wb-hero-status ${hasContent && phase === 'idle' ? 'is-hidden' : ''}`}
          aria-live="polite"
        >
          <span
            className={`dot ${
              phase !== 'idle'
                ? 'v'
                : visualState === 'error'
                  ? 'w'
                  : system.listener?.active
                    ? 'ok'
                    : 'w'
            }`}
          />
          <span>{statusText}</span>
        </div>
      </section>

      {/* Conversation layer floats cleanly over the permanently visible centered orb */}
      {hasContent && (
        <div className="wb-thread-scroll">
          <div className="wb-thread-inner">
            {messages.map((m) => {
              if (m.role === 'user') {
                return (
                  <article key={m.id} className="wb-msg">
                    <div className="wb-msg-head">
                      <span className="wb-author">You</span>
                      {m.speaker === 'KNOWN_SPEAKER' && (
                        <span className="wb-verified">Voice ID Verified</span>
                      )}
                      {m.speaker === 'UNKNOWN_SPEAKER' && (
                        <span style={{ color: 'var(--wb-warn)' }}>Guest Speaker</span>
                      )}
                      <time className="mono">
                        {new Date(m.ts).toLocaleTimeString([], {
                          hour: '2-digit',
                          minute: '2-digit',
                        })}
                      </time>
                    </div>
                    <div className="wb-msg-user wb-msg-glass">{m.text}</div>
                  </article>
                );
              }

              if (m.role === 'error') {
                return (
                  <article key={m.id} className="wb-msg">
                    <div className="wb-msg-head" style={{ color: 'var(--wb-accent-soft)' }}>
                      <AlertCircle size={13} />
                      <span>DELTA · Notice</span>
                    </div>
                    <div className="wb-msg-err wb-msg-glass">{m.text}</div>
                  </article>
                );
              }

              return (
                <article key={m.id} className="wb-msg">
                  <div className="wb-msg-head">
                    <span className="wb-author is-delta">DELTA</span>
                    <time className="mono">
                      {new Date(m.ts).toLocaleTimeString([], {
                        hour: '2-digit',
                        minute: '2-digit',
                      })}
                    </time>
                    {m.tools && m.tools.length > 0 && (
                      <span className="mono">
                        · {m.tools.length} {m.tools.length === 1 ? 'step' : 'steps'}
                      </span>
                    )}
                  </div>

                  {m.tools && m.tools.length > 0 && (
                    <div className="wb-steps-box wb-msg-glass">
                      {m.tools.map((t) => (
                        <div key={t.id} className="wb-step-row">
                          <span className="wb-step-l">
                            {t.status === 'running' ? (
                              <Loader2
                                size={12}
                                className="animate-spin"
                                style={{ color: 'var(--wb-accent-soft)', flexShrink: 0 }}
                              />
                            ) : t.status === 'error' ? (
                              <AlertCircle
                                size={12}
                                style={{ color: 'var(--wb-warn)', flexShrink: 0 }}
                              />
                            ) : (
                              <Check size={12} style={{ color: 'var(--wb-ok)', flexShrink: 0 }} />
                            )}
                            <span className="truncate">{humanizeToolName(t.name)}</span>
                          </span>
                          {t.detail && (
                            <span
                              className="mono truncate"
                              style={{ fontSize: 11, color: 'var(--wb-muted)' }}
                            >
                              {t.detail}
                            </span>
                          )}
                        </div>
                      ))}
                    </div>
                  )}

                  <div className="wb-msg-delta wb-msg-glass">
                    {m.text ? (
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.text}</ReactMarkdown>
                    ) : (
                      <span
                        className="inline-flex items-center gap-2"
                        style={{ fontSize: 13.5, color: 'var(--wb-muted)' }}
                      >
                        <Loader2
                          size={13}
                          className="animate-spin"
                          style={{ color: 'var(--wb-accent-soft)' }}
                        />
                        {hasRunningTool ? 'Executing…' : 'Thinking…'}
                      </span>
                    )}
                  </div>

                  {m.tools?.some((t) => t.debug) && (
                    <details className="dx-details">
                      <summary>
                        <ChevronDown size={11} /> Technical details
                      </summary>
                      <pre className="dx-debug-pre">
                        {JSON.stringify(
                          m.tools
                            .filter((t) => t.debug)
                            .map((t) => ({ action: humanizeToolName(t.name), info: t.debug })),
                          null,
                          2,
                        )}
                      </pre>
                    </details>
                  )}
                </article>
              );
            })}

            {(listening || heardLive) && heardLive && (
              <article className="wb-msg" style={{ opacity: 0.92 }}>
                <div className="wb-msg-head" style={{ color: 'var(--wb-accent-soft)' }}>
                  <span className="dot v" />
                  <span>Listening (live)</span>
                </div>
                <div className="wb-msg-user wb-msg-glass" style={{ fontStyle: 'italic' }}>
                  “{heardLive}”
                </div>
              </article>
            )}

            <div ref={bottomRef} />
          </div>
        </div>
      )}
    </div>
  );
}
