import { useNavigate } from 'react-router';
import { ArrowLeft, ArrowRight, ExternalLink, Plus, RefreshCw } from 'lucide-react';
import { useDeltaVoice } from '../lib/deltaVoiceContext';

export function DeltaBrowserPage() {
  const navigate = useNavigate();
  const { system, sendCommand, refreshSystem } = useDeltaVoice();
  const b = system.browser;

  const exec = (cmd: string) => {
    sendCommand(cmd);
    navigate('/conversation');
  };

  return (
    <div className="dx-page">
      <div className="dx-page-inner">
        <header className="dx-page-head">
          <div>
            <div className="dx-page-kicker">Web Automation</div>
            <h1 className="dx-page-title">Browser</h1>
            <p className="dx-page-sub">
              {b?.active_browser
                ? `${b.active_browser === 'msedge' ? 'Microsoft Edge' : 'Google Chrome'} linked`
                : 'No active browser session'}
            </p>
          </div>
          <button type="button" className="dx-action" onClick={refreshSystem}>
            <RefreshCw size={13} /> Refresh
          </button>
        </header>

        <section className="dx-section">
          <div className="dx-section-head">
            <h2 className="dx-section-title">Active session</h2>
            <span className="inline-flex items-center gap-2" style={{ fontSize: 11, color: 'var(--dx-text-muted)' }}>
              <span className={`dx-dot ${b?.active_browser ? 'ok' : 'warn'}`} />
              {b?.active_browser ? 'Connected' : 'Unlinked'}
            </span>
          </div>

          <div>
            <div style={{ fontSize: 18, fontWeight: 400, color: 'var(--dx-text)' }}>
              {b?.current_tab || b?.current_site || 'Open a site to attach Chrome or Edge'}
            </div>
            {b?.current_url && (
              <div className="truncate mt-1" style={{ fontFamily: 'var(--dx-mono)', fontSize: 12, color: 'var(--dx-text-muted)' }}>
                {b.current_url}
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-2">
            <button type="button" className="dx-action dx-action-primary" onClick={() => exec('Open GCR.')}>
              Karunya Classroom <ExternalLink size={12} />
            </button>
            <button type="button" className="dx-action" onClick={() => exec('Open Google.')}>
              Google
            </button>
            <button type="button" className="dx-action" onClick={() => exec('Open YouTube.')}>
              YouTube
            </button>
            <button type="button" className="dx-action" onClick={() => exec('Go back.')}>
              <ArrowLeft size={12} /> Back
            </button>
            <button type="button" className="dx-action" onClick={() => exec('Go forward.')}>
              Forward <ArrowRight size={12} />
            </button>
            <button type="button" className="dx-action" onClick={() => exec('Open a new tab.')}>
              <Plus size={12} /> New tab
            </button>
            <button type="button" className="dx-action" onClick={() => exec('Change account.')}>
              Switch account
            </button>
          </div>
        </section>

        <section className="dx-section">
          <div className="dx-section-head">
            <h2 className="dx-section-title">{b?.institution || 'Karunya University'} · Classroom identity</h2>
            <span className="inline-flex items-center gap-2" style={{ fontSize: 11, color: 'var(--dx-text-muted)' }}>
              <span className={`dx-dot ${b?.auth_required ? 'warn' : b?.account_verified ? 'ok' : 'violet'}`} />
              {b?.auth_required ? 'Sign-in required' : b?.account_verified ? 'Verified' : 'Configured'}
            </span>
          </div>

          <div className="dx-ledger">
            <div className="dx-row">
              <span style={{ fontSize: 13, color: 'var(--dx-text-muted)' }}>Institutional account</span>
              <span style={{ fontFamily: 'var(--dx-mono)', fontSize: 12.5, color: 'var(--dx-text)' }}>
                {b?.preferred_account || 'Auto-detected from Chrome'}
              </span>
            </div>
            <div className="dx-row">
              <span style={{ fontSize: 13, color: 'var(--dx-text-muted)' }}>Browser profile</span>
              <span style={{ fontFamily: 'var(--dx-mono)', fontSize: 12.5, color: 'var(--dx-text-dim)' }}>
                {b?.preferred_profile || 'Default'}
              </span>
            </div>
            <div className="dx-row">
              <span style={{ fontSize: 13, color: 'var(--dx-text-muted)' }}>Personal Gmail policy</span>
              <span style={{ fontSize: 12.5, color: 'var(--dx-text-dim)' }}>
                Excluded from Classroom & assignment tasks
              </span>
            </div>
          </div>
        </section>

        {b?.list_items && b.list_items.length > 0 && (
          <section className="dx-section">
            <div className="dx-section-head">
              <h2 className="dx-section-title">
                {b.selected_container === 'course_list' ? 'Visible classes' : 'Visible items'}
              </h2>
              <span style={{ fontFamily: 'var(--dx-mono)', fontSize: 11, color: 'var(--dx-text-muted)' }}>
                {b.list_items.length}
              </span>
            </div>
            <div className="dx-ledger">
              {b.list_items.map((it) => (
                <button
                  key={`${it.index}-${it.name}`}
                  type="button"
                  onClick={() => exec(`Open ${it.name}.`)}
                  className="dx-row w-full text-left border-x-0 border-t-0 bg-transparent cursor-pointer"
                >
                  <div className="flex items-center gap-4 min-w-0">
                    <span style={{ fontFamily: 'var(--dx-mono)', fontSize: 11, color: 'var(--dx-text-muted)', width: 22 }}>
                      {String(it.index).padStart(2, '0')}
                    </span>
                    <span className="truncate" style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>
                      {it.name}
                    </span>
                  </div>
                  <ArrowRight size={13} style={{ color: 'var(--dx-text-muted)', flexShrink: 0 }} />
                </button>
              ))}
            </div>
          </section>
        )}
      </div>
    </div>
  );
}
