import { useCallback, useEffect, useState } from 'react';
import { RefreshCw, Search } from 'lucide-react';
import {
  getMemoryConfig,
  getMemoryStats,
  indexMemoryPath,
  searchMemory,
  storeMemory,
  type MemoryConfig,
  type MemorySearchResult,
  type MemoryStats,
} from '../lib/api';

export function DeltaMemoryPage() {
  const [stats, setStats] = useState<MemoryStats | null>(null);
  const [config, setConfig] = useState<MemoryConfig | null>(null);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<MemorySearchResult[]>([]);
  const [note, setNote] = useState('');
  const [indexPath, setIndexPath] = useState('');
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    Promise.all([getMemoryStats(), getMemoryConfig().catch(() => null)])
      .then(([s, c]) => {
        setStats(s);
        setConfig(c);
      })
      .catch((err: Error) => setError(err.message));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const onSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!query.trim()) return;
    setBusy(true);
    setError(null);
    setStatus(null);
    try {
      const r = await searchMemory(query.trim(), 8);
      setResults(r);
      setStatus(`${r.length} matching ${r.length === 1 ? 'entry' : 'entries'}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Search failed.');
    } finally {
      setBusy(false);
    }
  };

  const onStore = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!note.trim()) return;
    setBusy(true);
    setError(null);
    setStatus(null);
    try {
      await storeMemory(note.trim(), { source: 'delta_ui' });
      setNote('');
      setStatus('Saved to local memory.');
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save note.');
    } finally {
      setBusy(false);
    }
  };

  const onIndex = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!indexPath.trim()) return;
    setBusy(true);
    setError(null);
    setStatus(null);
    try {
      const res = await indexMemoryPath(indexPath.trim());
      setStatus(`Indexed ${res.chunks_indexed} chunks${res.note ? ` — ${res.note}` : ''}`);
      setIndexPath('');
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not index path.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="dx-page">
      <div className="dx-page-inner">
        <header className="dx-page-head">
          <div>
            <div className="dx-page-kicker">Knowledge</div>
            <h1 className="dx-page-title">Memory</h1>
            <p className="dx-page-sub">Local semantic store for preferences, facts, and indexed files.</p>
          </div>
          <button type="button" className="dx-action" onClick={load}>
            <RefreshCw size={13} /> Refresh
          </button>
        </header>

        <section className="dx-kpi-row">
          <div className="dx-kpi">
            <span className="dx-kpi-label">Entries</span>
            <span className="dx-kpi-val">{stats?.entries ?? '—'}</span>
          </div>
          <div className="dx-kpi">
            <span className="dx-kpi-label">Backend</span>
            <span className="dx-kpi-val" style={{ fontSize: 19, fontFamily: 'var(--dx-mono)' }}>
              {stats?.backend || config?.backend || '—'}
            </span>
          </div>
          <div className="dx-kpi">
            <span className="dx-kpi-label">Auto Recall</span>
            <span className="dx-kpi-val" style={{ fontSize: 19 }}>
              {config ? (config.context_from_memory ? `Top ${config.context_top_k}` : 'Manual') : '—'}
            </span>
          </div>
        </section>

        {(error || status || config?.detail) && (
          <p style={{ fontSize: 12.5, color: error ? 'var(--dx-err)' : 'var(--dx-violet-bright)', margin: 0 }}>
            {error || status || config?.detail}
          </p>
        )}

        <section className="dx-section">
          <h2 className="dx-section-title">Search recall</h2>
          <form onSubmit={onSearch} className="flex items-center gap-4">
            <div className="flex items-center gap-2.5 flex-1">
              <Search size={14} style={{ color: 'var(--dx-text-muted)', flexShrink: 0 }} />
              <input
                className="dx-field"
                placeholder="Query remembered facts or notes…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>
            <button type="submit" className="dx-action dx-action-primary" disabled={busy || !query.trim()}>
              Search
            </button>
          </form>

          {results.length > 0 && (
            <div className="dx-ledger">
              {results.map((r, i) => (
                <article key={`${i}-${r.score}`} className="dx-row dx-row-top">
                  <div className="min-w-0 flex-1">
                    <p style={{ fontSize: 14, color: 'var(--dx-text)', lineHeight: 1.55, margin: 0 }}>
                      {r.content}
                    </p>
                    {typeof r.metadata?.source === 'string' && (
                      <span style={{ fontSize: 11, color: 'var(--dx-text-muted)' }}>
                        {r.metadata.source}
                      </span>
                    )}
                  </div>
                  <span style={{ fontFamily: 'var(--dx-mono)', fontSize: 11.5, color: 'var(--dx-violet-bright)', flexShrink: 0 }}>
                    {(r.score * 100).toFixed(0)}%
                  </span>
                </article>
              ))}
            </div>
          )}
        </section>

        <section className="grid grid-cols-1 md:grid-cols-2 gap-10 pt-2" style={{ borderTop: '1px solid var(--dx-line)' }}>
          <form onSubmit={onStore} className="dx-section pt-6">
            <h2 className="dx-section-title">Store note</h2>
            <textarea
              className="dx-field min-h-[84px] resize-y"
              placeholder="Write a fact or preference to keep locally…"
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
            <div>
              <button type="submit" className="dx-action dx-action-primary" disabled={busy || !note.trim()}>
                Save note
              </button>
            </div>
          </form>

          <form onSubmit={onIndex} className="dx-section pt-6">
            <h2 className="dx-section-title">Index local path</h2>
            <input
              className="dx-field"
              placeholder="C:\Users\...\Documents\Notes"
              value={indexPath}
              onChange={(e) => setIndexPath(e.target.value)}
            />
            <p style={{ fontSize: 12, color: 'var(--dx-text-muted)', margin: 0 }}>
              Indexed strictly on this computer. Nothing is uploaded.
            </p>
            <div>
              <button type="submit" className="dx-action" disabled={busy || !indexPath.trim()}>
                Index path
              </button>
            </div>
          </form>
        </section>
      </div>
    </div>
  );
}
