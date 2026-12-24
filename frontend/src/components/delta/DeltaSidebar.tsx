import { useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';
import {
  Activity,
  CheckSquare,
  Database,
  FileText,
  Folder,
  Globe,
  MessageSquare,
  Search,
  Settings,
  X,
} from 'lucide-react';
import { authHeaders } from '../../lib/api';
import { useDeltaVoice } from '../../lib/deltaVoiceContext';
import { useAppStore } from '../../lib/store';

export function DeltaGlyph({ size = 20 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M12 3.5L21 19.5H3L12 3.5Z"
        stroke="#ededf2"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      <path
        d="M12 9.5L16.2 17H7.8L12 9.5Z"
        stroke="#a78bfa"
        strokeWidth="1.3"
        strokeLinejoin="round"
      />
    </svg>
  );
}

type Props = {
  mobileOpen: boolean;
  onCloseMobile: () => void;
};

export function DeltaSidebar({ mobileOpen, onCloseMobile }: Props) {
  const location = useLocation();
  const navigate = useNavigate();
  const { system, sendCommand } = useDeltaVoice();
  const setCommandPaletteOpen = useAppStore((s) => s.setCommandPaletteOpen);
  const [docCount, setDocCount] = useState<number | null>(null);

  useEffect(() => {
    fetch('/v1/ultron/workspace/documents?limit=150', { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (Array.isArray(d?.documents)) setDocCount(d.documents.length);
      })
      .catch(() => undefined);
  }, []);

  const isActive = (path: string) => {
    if (path === '/') return location.pathname === '/' || location.pathname === '/ultron' || location.pathname === '/conversation';
    return location.pathname === path || location.pathname.startsWith(`${path}/`);
  };

  const go = (path: string) => {
    navigate(path);
    onCloseMobile();
  };

  const navItems = [
    { path: '/', label: 'Workspace', icon: MessageSquare, count: null as number | null },
    {
      path: '/tasks',
      label: 'Tasks',
      icon: CheckSquare,
      count:
        system.agent && (system.agent.status === 'thinking' || system.agent.status === 'executing')
          ? 1
          : null,
    },
    { path: '/browser', label: 'Browser', icon: Globe, count: null },
    { path: '/files', label: 'Files', icon: Folder, count: null },
    { path: '/documents', label: 'Documents', icon: FileText, count: docCount },
    { path: '/memory', label: 'Memory', icon: Database, count: null },
    { path: '/activity', label: 'Activity', icon: Activity, count: null },
  ];

  const listenerLive = Boolean(system.listener?.active && system.listener?.stream_open);
  const bridgeOk = Boolean(system.agent?.bridge_connected);

  return (
    <>
      {mobileOpen && (
        <div className="wb-scrim wb-mobile-only" onClick={onCloseMobile} aria-hidden="true" />
      )}

      <aside
        className={`wb-sidebar ${mobileOpen ? 'is-mobile-open' : ''}`}
        aria-label="DELTA navigation"
      >
        <div className="wb-brand">
          <button type="button" className="wb-brand-link" onClick={() => go('/')}>
            <DeltaGlyph size={20} />
            <span className="wb-brand-name">DELTA</span>
          </button>
          <span className="wb-kbd wb-desktop-only">v1.0</span>
          <button
            type="button"
            className="wb-icon-btn wb-mobile-only"
            onClick={onCloseMobile}
            aria-label="Close navigation"
          >
            <X size={16} />
          </button>
        </div>

        <button
          type="button"
          className="wb-cmd-jump"
          onClick={() => {
            setCommandPaletteOpen(true);
            onCloseMobile();
          }}
        >
          <span className="inline-flex items-center gap-2">
            <Search size={13} />
            <span>Jump or run…</span>
          </span>
          <span className="wb-kbd">⌘K</span>
        </button>

        <div className="wb-sidebar-scroll">
          <div>
            <div className="wb-nav-label">Workspace</div>
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = isActive(item.path);
              return (
                <button
                  key={item.path}
                  type="button"
                  className={`wb-nav-item ${active ? 'active' : ''}`}
                  onClick={() => go(item.path)}
                  aria-current={active ? 'page' : undefined}
                >
                  <span className="wb-nav-item-l">
                    <Icon
                      size={15}
                      strokeWidth={active ? 1.9 : 1.6}
                      style={{ color: active ? 'var(--wb-accent-soft)' : undefined, flexShrink: 0 }}
                    />
                    <span>{item.label}</span>
                  </span>
                  {item.count !== null && item.count > 0 && (
                    <span className="wb-nav-count">{item.count}</span>
                  )}
                </button>
              );
            })}
          </div>

          <div>
            <div className="wb-nav-label">Pinned Context</div>
            <button
              type="button"
              className="wb-pin-item"
              onClick={() => {
                sendCommand('Open Google Classroom.');
                go('/');
              }}
            >
              <span className="dot ok" />
              <span className="truncate">{system.browser?.institution || 'Karunya Classroom'}</span>
            </button>
            <button type="button" className="wb-pin-item" onClick={() => go('/files?folder=Downloads')}>
              <span className="dot" />
              <span className="truncate">Downloads</span>
            </button>
            <button type="button" className="wb-pin-item" onClick={() => go('/files?folder=Documents')}>
              <span className="dot" />
              <span className="truncate">Documents</span>
            </button>
            {system.browser?.current_site && (
              <button type="button" className="wb-pin-item" onClick={() => go('/browser')}>
                <span className="dot v" />
                <span className="truncate">{system.browser.current_site}</span>
              </button>
            )}
          </div>

          <div>
            <div className="wb-nav-label">System</div>
            <button
              type="button"
              className={`wb-nav-item ${isActive('/settings') ? 'active' : ''}`}
              onClick={() => go('/settings')}
            >
              <span className="wb-nav-item-l">
                <Settings
                  size={15}
                  strokeWidth={isActive('/settings') ? 1.9 : 1.6}
                  style={{ color: isActive('/settings') ? 'var(--wb-accent-soft)' : undefined }}
                />
                <span>Settings</span>
              </span>
            </button>
          </div>
        </div>

        <div className="wb-sidebar-foot">
          <div className="wb-stat-line">
            <span className="wb-stat-l">
              <span className={`dot ${system.backendOnline ? 'ok' : 'err'}`} />
              <span>Local GPU</span>
            </span>
            <span className="mono" style={{ fontSize: 11, color: 'var(--wb-text)' }}>
              {system.modelName || 'offline'}
            </span>
          </div>
          <div className="wb-stat-line">
            <span className="wb-stat-l">
              <span className={`dot ${listenerLive ? 'v' : 'w'}`} />
              <span>Wake word</span>
            </span>
            <span className="mono" style={{ fontSize: 11 }}>
              {listenerLive ? `“${system.listener?.wake_word || 'Delta'}”` : 'Standby'}
            </span>
          </div>
          <div className="wb-stat-line">
            <span className="wb-stat-l">
              <span className={`dot ${bridgeOk ? 'ok' : 'w'}`} />
              <span>Desktop bridge</span>
            </span>
            <span className="mono" style={{ fontSize: 11 }}>
              {bridgeOk ? 'Linked' : 'Offline'}
            </span>
          </div>
        </div>
      </aside>
    </>
  );
}
