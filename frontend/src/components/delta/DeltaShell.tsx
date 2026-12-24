import { useState } from 'react';
import { Outlet, useLocation } from 'react-router';
import { Menu, PanelRightClose, PanelRightOpen, ShieldAlert } from 'lucide-react';
import { authHeaders } from '../../lib/api';
import { useDeltaVoice } from '../../lib/deltaVoiceContext';
import { UltronTour } from '../UltronTour';
import { DeltaInspector } from './DeltaInspector';
import { DeltaSidebar } from './DeltaSidebar';

const ROUTE_META: Record<string, { title: string; sub: string }> = {
  '/': { title: 'Workspace', sub: 'Autonomous Desktop Session' },
  '/ultron': { title: 'Workspace', sub: 'Autonomous Desktop Session' },
  '/conversation': { title: 'Workspace', sub: 'Active Thread' },
  '/tasks': { title: 'Tasks', sub: 'Execution queue & history' },
  '/browser': { title: 'Browser', sub: 'Active session & Karunya policy' },
  '/files': { title: 'Files', sub: 'Local user folders' },
  '/documents': { title: 'Documents', sub: 'Library & generated files' },
  '/memory': { title: 'Memory', sub: 'Local semantic recall' },
  '/activity': { title: 'Activity', sub: 'Verified audit ledger' },
  '/settings': { title: 'Settings', sub: 'Voice, inference & safety' },
  '/settings/advanced': { title: 'System Settings', sub: 'Models & runtime' },
  '/agents': { title: 'Agents', sub: 'Scheduled workflows' },
  '/dashboard': { title: 'Metrics', sub: 'Usage telemetry' },
  '/data-sources': { title: 'Data Sources', sub: 'Connected stores' },
  '/logs': { title: 'Logs', sub: 'Server diagnostics' },
  '/get-started': { title: 'Setup', sub: 'Environment guide' },
  '/chat': { title: 'Direct Chat', sub: 'Legacy model chat' },
};

export function DeltaShell() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const location = useLocation();
  const { system, settings, messages, clearConversation, refreshSystem, voiceTour, closeVoiceTour } =
    useDeltaVoice();

  const meta =
    ROUTE_META[location.pathname] ||
    Object.entries(ROUTE_META).find(([p]) => p !== '/' && location.pathname.startsWith(p))?.[1] || {
      title: 'Workspace',
      sub: 'DELTA',
    };

  const pending = system.agent?.pending_confirm;
  const answerConfirm = async (approved: boolean) => {
    if (!pending) return;
    await fetch('/v1/ultron/agent/confirm', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ conversation_id: pending.conversation_id, approved }),
    }).catch(() => undefined);
    refreshSystem();
  };

  const isLocal = settings.model !== 'ultron-free';
  const showNewThread =
    location.pathname === '/' ||
    location.pathname === '/ultron' ||
    location.pathname === '/conversation';

  return (
    <div className={`wb-app ${inspectorOpen ? '' : 'no-inspector'}`}>
      <DeltaSidebar mobileOpen={mobileOpen} onCloseMobile={() => setMobileOpen(false)} />

      <main className="wb-center">
        <header className="wb-topbar">
          <div className="wb-crumb">
            <button
              type="button"
              className="wb-icon-btn wb-mobile-only"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation"
            >
              <Menu size={16} />
            </button>
            <span>{meta.title}</span>
            <span className="wb-crumb-sep">/</span>
            <span className="wb-crumb-sub">{meta.sub}</span>
          </div>

          <div className="wb-top-actions">
            <span className="wb-chip hidden sm:inline-flex">
              <span className={`dot ${system.backendOnline ? (isLocal ? 'ok' : 'v') : 'err'}`} />
              {!system.backendOnline ? 'Offline' : isLocal ? 'Local Only' : 'Hybrid'}
            </span>
            <span className="wb-chip mono hidden md:inline-flex">
              {system.modelName || 'local'}
            </span>
            {showNewThread && (
              <button
                type="button"
                className="wb-btn"
                onClick={clearConversation}
                disabled={messages.length === 0}
              >
                New Thread
              </button>
            )}
            <button
              type="button"
              className={`wb-icon-btn ${inspectorOpen ? 'active' : ''}`}
              onClick={() => setInspectorOpen((v) => !v)}
              aria-label={inspectorOpen ? 'Hide inspector' : 'Show inspector'}
              title={inspectorOpen ? 'Hide inspector' : 'Show inspector'}
            >
              {inspectorOpen ? <PanelRightClose size={16} /> : <PanelRightOpen size={16} />}
            </button>
          </div>
        </header>

        {!system.backendOnline && (
          <div className="wb-banner is-err" role="alert">
            <span className="inline-flex items-center gap-2">
              <span className="dot err" />
              Backend unreachable — check that the DELTA desktop service is running.
            </span>
          </div>
        )}

        {pending && (
          <div className="wb-banner" role="alertdialog" aria-label="Action confirmation">
            <span className="inline-flex items-center gap-2 min-w-0">
              <ShieldAlert size={14} style={{ color: 'var(--wb-warn)', flexShrink: 0 }} />
              <span className="truncate">{pending.say}</span>
            </span>
            <div className="flex items-center gap-2 shrink-0">
              <button type="button" className="wb-btn wb-btn-pri" onClick={() => void answerConfirm(true)}>
                Approve
              </button>
              <button type="button" className="wb-btn" onClick={() => void answerConfirm(false)}>
                Decline
              </button>
            </div>
          </div>
        )}

        <div className="wb-center-body">
          <Outlet />
        </div>
      </main>

      {inspectorOpen && <DeltaInspector />}

      {voiceTour !== null && <UltronTour key={voiceTour} start={voiceTour} onClose={closeVoiceTour} />}
    </div>
  );
}
