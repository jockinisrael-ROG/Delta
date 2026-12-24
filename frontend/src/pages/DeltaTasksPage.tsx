import { useNavigate } from 'react-router';
import { ArrowRight, Check, Loader2, Square } from 'lucide-react';
import { useDeltaVoice } from '../lib/deltaVoiceContext';
import { authHeaders } from '../lib/api';

export function DeltaTasksPage() {
  const navigate = useNavigate();
  const { system, refreshSystem } = useDeltaVoice();
  const agent = system.agent;
  const active = Boolean(agent && (agent.status === 'thinking' || agent.status === 'executing'));
  const pct = agent && agent.max_steps > 0 ? Math.min(100, Math.round((agent.step / Math.max(1, agent.max_steps)) * 100)) : 0;

  const cancelCurrent = async () => {
    await fetch('/v1/ultron/cancel', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ conversation_id: 'voice' }),
    }).catch(() => undefined);
    refreshSystem();
  };

  return (
    <div className="dx-page">
      <div className="dx-page-inner">
        <header className="dx-page-head">
          <div>
            <div className="dx-page-kicker">Execution</div>
            <h1 className="dx-page-title">Tasks</h1>
            <p className="dx-page-sub">Live multi-step desktop progress and execution history.</p>
          </div>
          <div className="flex items-center gap-3">
            {active && (
              <button type="button" className="dx-action dx-action-danger" onClick={() => void cancelCurrent()}>
                <Square size={12} /> Cancel
              </button>
            )}
            <button type="button" className="dx-action" onClick={() => navigate('/agents')}>
              Scheduled agents <ArrowRight size={13} />
            </button>
          </div>
        </header>

        <section className="dx-section">
          <div className="flex items-center justify-between gap-4">
            <div className="min-w-0">
              <div className="flex items-center gap-2 mb-2" style={{ fontSize: 10.5, letterSpacing: '0.14em', textTransform: 'uppercase', color: active ? 'var(--dx-violet-bright)' : 'var(--dx-text-muted)' }}>
                <span className={`dx-dot ${active ? 'violet' : 'ok'}`} />
                {active ? 'Running' : 'Idle'}
              </div>
              <div style={{ fontSize: 20, fontWeight: 400, letterSpacing: '-0.02em', color: 'var(--dx-text)' }}>
                {agent?.task || 'No active task'}
              </div>
              {agent?.detail && (
                <p style={{ fontSize: 13, color: 'var(--dx-text-muted)', marginTop: 6 }}>{agent.detail}</p>
              )}
            </div>
            {active && agent && agent.max_steps > 0 && (
              <div className="flex items-center gap-2 shrink-0" style={{ fontFamily: 'var(--dx-mono)', fontSize: 12, color: 'var(--dx-violet-bright)' }}>
                <Loader2 size={13} className="animate-spin" />
                {agent.step}/{agent.max_steps}
              </div>
            )}
          </div>

          {active && agent && agent.max_steps > 0 && (
            <div style={{ height: 1.5, background: 'var(--dx-line)', width: '100%', overflow: 'hidden' }}>
              <div style={{ height: '100%', width: `${pct}%`, background: 'var(--dx-violet)', transition: 'width 260ms ease' }} />
            </div>
          )}
        </section>

        <section className="dx-section">
          <div className="dx-section-head">
            <h2 className="dx-section-title">Session steps</h2>
            <span style={{ fontFamily: 'var(--dx-mono)', fontSize: 11, color: 'var(--dx-text-muted)' }}>
              {agent?.history?.length || 0}
            </span>
          </div>

          {!agent?.history?.length ? (
            <p style={{ fontSize: 13.5, color: 'var(--dx-text-muted)', padding: '24px 0' }}>
              No steps recorded in this session yet.
            </p>
          ) : (
            <div className="dx-ledger">
              {[...agent.history].reverse().map((h, i) => (
                <div key={i} className="dx-row dx-row-top">
                  <div className="flex items-start gap-3 min-w-0 flex-1">
                    <Check size={14} style={{ color: 'var(--dx-ok)', marginTop: 3, flexShrink: 0 }} />
                    <div className="min-w-0">
                      <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>
                        {(h.tool || 'action').replace(/_/g, ' ')}
                      </div>
                      <div className="truncate" style={{ fontSize: 12.5, color: 'var(--dx-text-muted)', marginTop: 2 }}>
                        {h.summary || 'Completed'}
                      </div>
                    </div>
                  </div>
                  {h.ts && (
                    <time style={{ fontFamily: 'var(--dx-mono)', fontSize: 11, color: 'var(--dx-text-muted)', flexShrink: 0 }}>
                      {new Date(h.ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                    </time>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
