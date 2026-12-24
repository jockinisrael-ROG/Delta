import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router';
import { Square } from 'lucide-react';
import { authHeaders } from '../../lib/api';
import { useDeltaVoice } from '../../lib/deltaVoiceContext';

type RecentDoc = {
  name: string;
  folder: string;
  ext: string;
};

type ActionRow = {
  ts: number;
  tool: string;
  result: string;
};

function shortActionSummary(tool: string, raw: string): string {
  const s = (raw || '').trim();
  const uiMatch = s.match(/^<ui_context[^>]*>([\s\S]*)/i);
  if (uiMatch) {
    const titleM = s.match(/"title"\s*:\s*"([^"]+)"/);
    return titleM ? `Inspected ${titleM[1]}` : 'Inspected active page';
  }
  const extMatch = s.match(/^<external_data[^>]*source="([^"]+)"/i);
  if (extMatch) return `Read ${extMatch[1]}`;
  const cleaned = s
    .replace(/\b(Do NOT switch windows|STOP repeating|Choose a DIFFERENT tool|Call native_\w+|Only look at the screen when the user asks[^.]*\.)[^.!?\n]*[.!?]?/gi, '')
    .replace(/\s{2,}/g, ' ')
    .trim();
  if (cleaned && cleaned.length <= 72 && !cleaned.startsWith('{')) return cleaned;
  return (tool || 'action').replace(/^native_/, '').replace(/_/g, ' ');
}

export function DeltaInspector() {
  const navigate = useNavigate();
  const {
    phase,
    settings,
    system,
    refreshSystem,
  } = useDeltaVoice();

  const [recentDocs, setRecentDocs] = useState<RecentDoc[]>([]);
  const [recentActions, setRecentActions] = useState<ActionRow[]>([]);

  useEffect(() => {
    const load = () => {
      if (document.hidden) return;
      fetch('/v1/ultron/workspace/documents?limit=4', { headers: authHeaders() })
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => Array.isArray(d?.documents) && setRecentDocs(d.documents))
        .catch(() => undefined);
      fetch('/v1/ultron/actions?limit=5', { headers: authHeaders() })
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => Array.isArray(d?.actions) && setRecentActions(d.actions))
        .catch(() => undefined);
    };
    load();
    const id = setInterval(load, 8000);
    return () => clearInterval(id);
  }, []);

  const openDoc = async (doc: RecentDoc) => {
    await fetch('/v1/ultron/workspace/open', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ name: doc.name, folder: doc.folder }),
    }).catch(() => undefined);
  };

  const cancelTask = async () => {
    await fetch('/v1/ultron/cancel', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ conversation_id: 'voice' }),
    }).catch(() => undefined);
    refreshSystem();
  };

  const listener = system.listener;
  const agent = system.agent;
  const browser = system.browser;
  const taskRunning = Boolean(agent && (agent.status === 'thinking' || agent.status === 'executing'));
  const pct =
    agent && agent.max_steps > 0
      ? Math.min(100, Math.round((agent.step / Math.max(1, agent.max_steps)) * 100))
      : 0;

  const coreHeadline = {
    idle: listener?.active ? 'Ready & Listening' : 'Standby',
    listening: 'Listening…',
    thinking: 'Processing…',
    speaking: 'Speaking…',
  }[phase];

  const machineBadge =
    phase !== 'idle'
      ? phase.toUpperCase()
      : listener?.machine_state || (system.backendOnline ? 'READY' : 'OFFLINE');

  return (
    <aside className="wb-inspector" aria-label="DELTA inspector">
      {/* 1. Intelligence & Wake-Word Status (no orb — main orb lives in workspace center) */}
      <section className="wb-insp-sec">
        <div className="wb-insp-head">
          <span className="wb-insp-title">Intelligence Status</span>
          <span
            className="mono"
            style={{
              fontSize: 10.5,
              color:
                phase !== 'idle'
                  ? 'var(--wb-accent-soft)'
                  : listener?.active
                    ? 'var(--wb-ok)'
                    : 'var(--wb-muted)',
            }}
          >
            {machineBadge}
          </span>
        </div>

        <div className="wb-kv-list">
          <div className="wb-kv-row">
            <span className="wb-kv-k">State</span>
            <span className="wb-kv-v">{coreHeadline}</span>
          </div>
          <div className="wb-kv-row">
            <span className="wb-kv-k">Wake word</span>
            <span className="wb-kv-v" style={{ color: listener?.active ? 'var(--wb-ok)' : 'var(--wb-muted)' }}>
              {listener?.active ? `Active · “${listener.wake_word || 'Delta'}”` : 'Standby'}
            </span>
          </div>
          <div className="wb-kv-row">
            <span className="wb-kv-k">Microphone</span>
            <span className="wb-kv-v">{listener?.stream_open ? 'MIC LIVE' : 'MIC IDLE'}</span>
          </div>
          <div className="wb-kv-row">
            <span className="wb-kv-k">Speaker ID</span>
            <span className="wb-kv-v">
              {system.voiceEnrolled ? 'Enrolled' : 'Not enrolled'}
            </span>
          </div>
          <div className="wb-kv-row">
            <span className="wb-kv-k">Voice engine</span>
            <span className="wb-kv-v">
              {settings.engine === 'ultron'
                ? 'Neural TTS'
                : settings.engine === 'kokoro'
                  ? 'Kokoro TTS'
                  : 'System voice'}
            </span>
          </div>
          <div className="wb-kv-row">
            <span className="wb-kv-k">STT</span>
            <span className="wb-kv-v">{listener?.engine?.split('/')[0] || 'whisper'}</span>
          </div>
        </div>
      </section>

      {/* 2. Active Queue */}
      <section className="wb-insp-sec">
        <div className="wb-insp-head">
          <span className="wb-insp-title">Active Queue</span>
          {taskRunning ? (
            <button type="button" className="dx-link-btn" onClick={() => void cancelTask()} style={{ color: '#fda4af' }}>
              <Square size={10} /> Stop
            </button>
          ) : (
            <span className="mono" style={{ fontSize: 10.5, color: 'var(--wb-muted)' }}>
              {agent?.history?.length || 0} steps
            </span>
          )}
        </div>

        <div style={{ fontSize: 13, fontWeight: 500, color: 'var(--wb-text)' }}>
          {taskRunning ? agent?.task || 'Running desktop task' : 'No active multi-step task'}
        </div>
        <div style={{ fontSize: 12, color: 'var(--wb-muted)', marginTop: 4, lineHeight: 1.4 }}>
          {agent?.detail || 'Multi-step executions report verified progress here.'}
        </div>
        {taskRunning && (
          <div className="wb-progress">
            <div className="wb-progress-fill" style={{ width: `${Math.max(8, pct)}%` }} />
          </div>
        )}
      </section>

      {/* 3. Desktop & Browser Context */}
      <section className="wb-insp-sec">
        <div className="wb-insp-head">
          <span className="wb-insp-title">Desktop &amp; Browser Context</span>
          <span className={`dot ${browser?.active_browser || agent?.bridge_connected ? 'ok' : 'w'}`} />
        </div>
        <div className="wb-kv-list">
          <div className="wb-kv-row">
            <span className="wb-kv-k">Foreground</span>
            <span className="wb-kv-v">
              {agent?.active_app && !/^python/i.test(agent.active_app)
                ? agent.active_app
                : agent?.bridge_connected
                  ? 'Desktop linked'
                  : 'Offline'}
            </span>
          </div>
          <div className="wb-kv-row">
            <span className="wb-kv-k">Browser</span>
            <span className="wb-kv-v">
              {browser?.active_browser
                ? browser.active_browser === 'msedge'
                  ? 'Microsoft Edge'
                  : 'Google Chrome'
                : 'Not linked'}
            </span>
          </div>
          <div className="wb-kv-row">
            <span className="wb-kv-k">URL</span>
            <span className="wb-kv-v" title={browser?.current_url || ''}>
              {browser?.current_url || browser?.current_site || '—'}
            </span>
          </div>
          <div className="wb-kv-row">
            <span className="wb-kv-k">Account</span>
            <span className="wb-kv-v" title={browser?.preferred_account || ''}>
              {browser?.preferred_account || 'Auto-detect'}
            </span>
          </div>
          <div className="wb-kv-row">
            <span className="wb-kv-k">Policy</span>
            <span className="wb-kv-v" style={{ color: 'var(--wb-ok)' }}>
              {browser?.institution ? 'Institutional locked' : 'Standard'}
            </span>
          </div>
        </div>
      </section>

      {/* 4. Recent Files */}
      <section className="wb-insp-sec">
        <div className="wb-insp-head">
          <span className="wb-insp-title">Recent Files</span>
          <button
            type="button"
            className="dx-link-btn is-violet"
            style={{ fontSize: 11 }}
            onClick={() => navigate('/documents')}
          >
            All →
          </button>
        </div>
        {recentDocs.length === 0 ? (
          <div style={{ fontSize: 12, color: 'var(--wb-muted)' }}>No local documents found.</div>
        ) : (
          <div>
            {recentDocs.map((d) => (
              <button
                key={`${d.folder}/${d.name}`}
                type="button"
                className="wb-file-mini"
                onClick={() => void openDoc(d)}
                title={`Open ${d.name}`}
              >
                <span className="truncate">{d.name}</span>
                <span className="mono" style={{ fontSize: 10.5, color: 'var(--wb-muted)', flexShrink: 0 }}>
                  {d.ext.toUpperCase()}
                </span>
              </button>
            ))}
          </div>
        )}
      </section>

      {/* 5. Activity Feed */}
      <section className="wb-insp-sec">
        <div className="wb-insp-head">
          <span className="wb-insp-title">Activity Feed</span>
          <button
            type="button"
            className="dx-link-btn"
            style={{ fontSize: 11 }}
            onClick={() => navigate('/activity')}
          >
            Log →
          </button>
        </div>
        {recentActions.length === 0 ? (
          <div style={{ fontSize: 12, color: 'var(--wb-muted)' }}>No actions recorded yet.</div>
        ) : (
          <div className="flex flex-col gap-1.5">
            {recentActions.map((a, idx) => (
              <div key={`${a.ts}-${a.tool}-${idx}`} className="wb-act-row">
                <span className="wb-act-t">{shortActionSummary(a.tool, a.result)}</span>
                <time className="wb-act-time">
                  {new Date(a.ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                </time>
              </div>
            ))}
          </div>
        )}
      </section>
    </aside>
  );
}
