import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router';
import { ExternalLink, FileSpreadsheet, FileText, Presentation, RefreshCw } from 'lucide-react';
import { authHeaders } from '../lib/api';
import { useDeltaVoice } from '../lib/deltaVoiceContext';

type DocItem = {
  name: string;
  folder: string;
  ext: string;
  size: number;
  mtime: number;
};

const EXT_FILTERS: Array<{ id: string; label: string }> = [
  { id: '', label: 'All' },
  { id: 'pdf', label: 'PDF' },
  { id: 'docx', label: 'DOCX' },
  { id: 'pptx', label: 'PPTX' },
  { id: 'xlsx', label: 'XLSX' },
  { id: 'md', label: 'Markdown' },
];

function fmtSize(bytes: number): string {
  if (!bytes) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function docIcon(ext: string) {
  if (ext === 'pptx' || ext === 'ppt') return Presentation;
  if (ext === 'xlsx' || ext === 'xls') return FileSpreadsheet;
  return FileText;
}

export function DeltaDocumentsPage() {
  const navigate = useNavigate();
  const { sendCommand } = useDeltaVoice();
  const [ext, setExt] = useState('');
  const [docs, setDocs] = useState<DocItem[]>([]);
  const [loading, setLoading] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    const params = new URLSearchParams({ limit: '80' });
    if (ext) params.set('ext', ext);
    fetch(`/v1/ultron/workspace/documents?${params}`, { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setDocs(d?.documents || []))
      .catch(() => setDocs([]))
      .finally(() => setLoading(false));
  }, [ext]);

  useEffect(() => {
    load();
  }, [load]);

  const openDoc = async (d: DocItem) => {
    await fetch('/v1/ultron/workspace/open', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ name: d.name, folder: d.folder }),
    }).catch(() => undefined);
  };

  const askDelta = (prompt: string) => {
    sendCommand(prompt);
    navigate('/conversation');
  };

  return (
    <div className="dx-page">
      <div className="dx-page-inner">
        <header className="dx-page-head">
          <div>
            <div className="dx-page-kicker">Library</div>
            <h1 className="dx-page-title">Documents</h1>
            <p className="dx-page-sub">PDFs, reports, presentations, and spreadsheets from Documents and Downloads.</p>
          </div>
          <div className="flex items-center gap-2">
            <button type="button" className="dx-action" onClick={() => askDelta('Create a Word document summary template in Documents.')}>
              New DOCX
            </button>
            <button type="button" className="dx-action" onClick={() => askDelta('Create a PowerPoint presentation outline in Documents.')}>
              New PPTX
            </button>
            <button type="button" className="dx-action" onClick={load} aria-label="Refresh documents">
              <RefreshCw size={13} />
            </button>
          </div>
        </header>

        <div className="dx-toolbar">
          <div className="dx-tabs">
            {EXT_FILTERS.map((f) => (
              <button
                key={f.id || 'all'}
                type="button"
                className={`dx-tab ${ext === f.id ? 'is-active' : ''}`}
                onClick={() => setExt(f.id)}
              >
                {f.label}
              </button>
            ))}
          </div>
        </div>

        <section>
          {loading ? (
            <p style={{ fontSize: 13, color: 'var(--dx-text-muted)', padding: '28px 0' }}>Scanning library…</p>
          ) : docs.length === 0 ? (
            <p style={{ fontSize: 13, color: 'var(--dx-text-muted)', padding: '28px 0' }}>
              No matching documents found.
            </p>
          ) : (
            <div className="dx-ledger" style={{ borderTop: 0 }}>
              {docs.map((d) => {
                const Icon = docIcon(d.ext);
                return (
                  <div key={`${d.folder}/${d.name}`} className="dx-row">
                    <div className="flex items-center gap-3.5 min-w-0 flex-1">
                      <Icon size={15} strokeWidth={1.5} style={{ color: 'var(--dx-violet)', flexShrink: 0 }} />
                      <div className="min-w-0">
                        <div className="truncate" style={{ fontSize: 13.5, color: 'var(--dx-text)' }} title={d.name}>
                          {d.name}
                        </div>
                        <div style={{ fontSize: 11.5, color: 'var(--dx-text-muted)' }}>
                          {d.folder}
                        </div>
                      </div>
                    </div>

                    <div className="hidden md:flex items-center gap-6 shrink-0" style={{ fontFamily: 'var(--dx-mono)', fontSize: 11.5, color: 'var(--dx-text-muted)' }}>
                      <span style={{ width: 46 }}>{d.ext.toUpperCase()}</span>
                      <span style={{ width: 72, textAlign: 'right' }}>{fmtSize(d.size)}</span>
                      <span style={{ width: 92, textAlign: 'right' }}>
                        {new Date(d.mtime * 1000).toLocaleDateString([], { day: 'numeric', month: 'short', year: 'numeric' })}
                      </span>
                    </div>

                    <div className="flex items-center gap-4 shrink-0 pl-2">
                      <button type="button" className="dx-link-btn is-violet" onClick={() => askDelta(`Read and summarize ${d.name}`)}>
                        Summarize
                      </button>
                      <button type="button" className="dx-link-btn" onClick={() => void openDoc(d)}>
                        Open <ExternalLink size={11} />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
