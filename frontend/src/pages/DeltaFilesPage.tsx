import { useCallback, useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router';
import { ExternalLink, File, Folder, RefreshCw, Search } from 'lucide-react';
import { authHeaders } from '../lib/api';
import { useDeltaVoice } from '../lib/deltaVoiceContext';

type FileItem = {
  name: string;
  folder: string;
  is_dir: boolean;
  ext: string;
  size: number;
  mtime: number;
};

function fmtSize(bytes: number): string {
  if (!bytes) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function DeltaFilesPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { sendCommand } = useDeltaVoice();
  const initialFolder = searchParams.get('folder') || 'Downloads';
  const [folder, setFolder] = useState(initialFolder);

  useEffect(() => {
    const qf = searchParams.get('folder');
    if (qf && qf !== folder) setFolder(qf);
  }, [searchParams, folder]);

  const selectFolder = (f: string) => {
    setFolder(f);
    setSearchParams({ folder: f });
  };
  const [folders, setFolders] = useState<string[]>(['Downloads', 'Documents', 'Desktop', 'Pictures']);
  const [query, setQuery] = useState('');
  const [files, setFiles] = useState<FileItem[]>([]);
  const [loading, setLoading] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    const params = new URLSearchParams({ folder, query, limit: '80' });
    fetch(`/v1/ultron/workspace/files?${params}`, { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!d) return;
        setFiles(d.files || []);
        if (Array.isArray(d.folders) && d.folders.length) setFolders(d.folders);
      })
      .catch(() => setFiles([]))
      .finally(() => setLoading(false));
  }, [folder, query]);

  useEffect(() => {
    load();
  }, [load]);

  const openItem = async (f: FileItem) => {
    await fetch('/v1/ultron/workspace/open', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ name: f.name, folder: f.folder }),
    }).catch(() => undefined);
  };

  return (
    <div className="dx-page">
      <div className="dx-page-inner">
        <header className="dx-page-head">
          <div>
            <div className="dx-page-kicker">Local Storage</div>
            <h1 className="dx-page-title">Files</h1>
            <p className="dx-page-sub">Browse and open files inside standard user folders.</p>
          </div>
          <button type="button" className="dx-action" onClick={load}>
            <RefreshCw size={13} /> Refresh
          </button>
        </header>

        <div className="dx-toolbar">
          <div className="dx-tabs">
            {folders.map((f) => (
              <button
                key={f}
                type="button"
                className={`dx-tab ${folder === f ? 'is-active' : ''}`}
                onClick={() => selectFolder(f)}
              >
                {f}
              </button>
            ))}
          </div>
          <div className="relative flex items-center" style={{ minWidth: 210, paddingBottom: 4 }}>
            <Search size={13} style={{ color: 'var(--dx-text-muted)', marginRight: 8, flexShrink: 0 }} />
            <input
              className="dx-field"
              style={{ borderBottom: 0, padding: '6px 0' }}
              placeholder={`Filter ${folder}…`}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
        </div>

        <section>
          {loading ? (
            <p style={{ fontSize: 13, color: 'var(--dx-text-muted)', padding: '28px 0' }}>Loading {folder}…</p>
          ) : files.length === 0 ? (
            <p style={{ fontSize: 13, color: 'var(--dx-text-muted)', padding: '28px 0' }}>
              No matching items in {folder}.
            </p>
          ) : (
            <div className="dx-ledger" style={{ borderTop: 0 }}>
              {files.map((f) => (
                <div key={`${f.folder}/${f.name}`} className="dx-row">
                  <div className="flex items-center gap-3.5 min-w-0 flex-1">
                    {f.is_dir ? (
                      <Folder size={15} strokeWidth={1.5} style={{ color: 'var(--dx-violet)', flexShrink: 0 }} />
                    ) : (
                      <File size={15} strokeWidth={1.5} style={{ color: 'var(--dx-text-muted)', flexShrink: 0 }} />
                    )}
                    <span className="truncate" style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>
                      {f.name}
                    </span>
                  </div>

                  <div className="hidden md:flex items-center gap-6 shrink-0" style={{ fontFamily: 'var(--dx-mono)', fontSize: 11.5, color: 'var(--dx-text-muted)' }}>
                    <span style={{ width: 52 }}>{f.is_dir ? 'DIR' : f.ext.toUpperCase() || 'FILE'}</span>
                    <span style={{ width: 72, textAlign: 'right' }}>{fmtSize(f.size)}</span>
                    <span style={{ width: 92, textAlign: 'right' }}>
                      {new Date(f.mtime * 1000).toLocaleDateString([], { day: 'numeric', month: 'short', year: 'numeric' })}
                    </span>
                  </div>

                  <div className="flex items-center gap-4 shrink-0 pl-2">
                    {!f.is_dir && f.ext === 'pdf' && (
                      <button
                        type="button"
                        className="dx-link-btn is-violet"
                        onClick={() => {
                          sendCommand(`Read ${f.name}`);
                          navigate('/conversation');
                        }}
                      >
                        Read
                      </button>
                    )}
                    <button type="button" className="dx-link-btn" onClick={() => void openItem(f)}>
                      Open <ExternalLink size={11} />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
