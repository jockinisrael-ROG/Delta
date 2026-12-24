import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router';
import { ChevronDown, ExternalLink, RefreshCw, Search } from 'lucide-react';
import { authHeaders } from '../lib/api';

type ActionRow = {
  ts: number;
  channel: string;
  tool: string;
  args: string;
  result: string;
};

function humanizeTool(name: string): string {
  return (name || 'action')
    .replace(/^desktop_/, 'Desktop · ')
    .replace(/^browser_/, 'Browser · ')
    .replace(/^study_/, 'Study · ')
    .replace(/^ultron_/, '')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function summarizeResult(raw: string): string {
  const s = (raw || '').trim();
  if (!s) return 'Completed.';
  // Summarize tagged context payloads without leaking raw XML or JSON into the ledger row.
  const uiMatch = s.match(/^<ui_context[^>]*>([\s\S]*)/i);
  if (uiMatch) {
    try {
      const inner = uiMatch[1].replace(/<\/ui_context>\s*$/i, '').trim();
      const obj = JSON.parse(inner);
      if (obj && typeof obj === 'object') {
        const title = obj.title || obj.url || obj.browser || 'page';
        return `Inspected ${title}.`;
      }
    } catch {
      const titleM = s.match(/"title"\s*:\s*"([^"]+)"/);
      if (titleM) return `Inspected ${titleM[1]}.`;
      return 'Inspected active browser page.';
    }
  }
  const extMatch = s.match(/^<external_data[^>]*source="([^"]+)"/i);
  if (extMatch) {
    return `Read ${extMatch[1]}.`;
  }
  try {
    const parsed = JSON.parse(s);
    if (typeof parsed === 'object' && parsed !== null) {
      if (typeof parsed.summary === 'string') return parsed.summary;
      if (typeof parsed.message === 'string') return parsed.message;
      if (typeof parsed.error === 'string') return `Could not complete: ${parsed.error}`;
      if (typeof parsed.status === 'string') return `Status: ${parsed.status}`;
      if (parsed.ok === true) return 'Verified.';
      if (parsed.ok === false) return 'Did not succeed.';
    }
  } catch {
    /* plain text */
  }
  const cleaned = s
    .replace(/\b(Do NOT switch windows|STOP repeating|Choose a DIFFERENT tool|Call native_\w+|Only look at the screen when the user asks[^.]*\.)[^.!?\n]*[.!?]?/gi, '')
    .replace(/\s{2,}/g, ' ')
    .trim();
  const out = cleaned || 'Completed.';
  return out.length > 160 ? `${out.slice(0, 157)}…` : out;
}

export function DeltaActivityPage() {
  const [actions, setActions] = useState<ActionRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState('');
  const [channel, setChannel] = useState('all');

  const load = useCallback(() => {
    setLoading(true);
    fetch('/v1/ultron/actions?limit=150', { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setActions(Array.isArray(d?.actions) ? d.actions : []))
      .catch(() => setActions([]))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const channels = useMemo(
    () => ['all', ...Array.from(new Set(actions.map((a) => a.channel || 'voice')))],
    [actions],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return actions.filter((a) => {
      if (channel !== 'all' && (a.channel || 'voice') !== channel) return false;
      if (!q) return true;
      return (
        a.tool.toLowerCase().includes(q) ||
        a.result.toLowerCase().includes(q) ||
        a.channel.toLowerCase().includes(q)
      );
    });
  }, [actions, channel, query]);

  return (
    <div className="dx-page">
      <div className="dx-page-inner">
        <header className="dx-page-head">
          <div>
            <div className="dx-page-kicker">Audit Log</div>
            <h1 className="dx-page-title">Activity</h1>
            <p className="dx-page-sub">Verified desktop, browser, and assistant actions.</p>
          </div>
          <div className="flex items-center gap-2">
            <Link to="/logs" className="dx-action">
              Server logs <ExternalLink size={12} />
            </Link>
            <button type="button" className="dx-action" onClick={load} aria-label="Refresh activity">
              <RefreshCw size={13} />
            </button>
          </div>
        </header>

        <div className="dx-toolbar">
          <div className="dx-tabs">
            {channels.map((ch) => (
              <button
                key={ch}
                type="button"
                className={`dx-tab ${channel === ch ? 'is-active' : ''}`}
                onClick={() => setChannel(ch)}
              >
                {ch === 'all' ? 'All' : ch}
              </button>
            ))}
          </div>
          <div className="flex items-center" style={{ minWidth: 190, paddingBottom: 4 }}>
            <Search size={13} style={{ color: 'var(--dx-text-muted)', marginRight: 8, flexShrink: 0 }} />
            <input
              className="dx-field"
              style={{ borderBottom: 0, padding: '6px 0' }}
              placeholder="Filter actions…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
        </div>

        <section>
          {loading ? (
            <p style={{ fontSize: 13, color: 'var(--dx-text-muted)', padding: '28px 0' }}>Loading log…</p>
          ) : filtered.length === 0 ? (
            <p style={{ fontSize: 13, color: 'var(--dx-text-muted)', padding: '28px 0' }}>
              No matching entries.
            </p>
          ) : (
            <div className="dx-ledger" style={{ borderTop: 0 }}>
              {filtered.map((a, idx) => (
                <article key={`${a.ts}-${a.tool}-${idx}`} className="dx-row dx-row-top">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-baseline gap-3">
                      <span style={{ fontSize: 13.5, fontWeight: 450, color: 'var(--dx-text)' }}>
                        {humanizeTool(a.tool)}
                      </span>
                      <span style={{ fontSize: 10.5, letterSpacing: '0.1em', textTransform: 'uppercase', color: 'var(--dx-text-muted)' }}>
                        {a.channel || 'voice'}
                      </span>
                    </div>
                    <p style={{ fontSize: 13, color: 'var(--dx-text-dim)', margin: '4px 0 0', lineHeight: 1.5 }}>
                      {summarizeResult(a.result)}
                    </p>
                    {(a.args || a.result) && (
                      <details className="dx-details">
                        <summary>
                          <ChevronDown size={11} /> Technical details
                        </summary>
                        <pre className="dx-debug-pre">
                          {`tool: ${a.tool}\nargs: ${a.args || '{}'}\nresult: ${a.result || ''}`}
                        </pre>
                      </details>
                    )}
                  </div>
                  <time
                    style={{
                      fontFamily: 'var(--dx-mono)',
                      fontSize: 11,
                      color: 'var(--dx-text-muted)',
                      flexShrink: 0,
                      paddingTop: 2,
                    }}
                  >
                    {new Date(a.ts * 1000).toLocaleString([], {
                      day: 'numeric',
                      month: 'short',
                      hour: '2-digit',
                      minute: '2-digit',
                    })}
                  </time>
                </article>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
