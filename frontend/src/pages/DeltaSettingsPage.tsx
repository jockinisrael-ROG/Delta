import { Link } from 'react-router';
import { ExternalLink, RotateCcw } from 'lucide-react';
import { authHeaders } from '../lib/api';
import {
  KOKORO_VOICES,
  useDeltaVoice,
  type DeltaSettings,
} from '../lib/deltaVoiceContext';
import { VOICE } from '../components/UltronTour';

export function DeltaSettingsPage() {
  const { settings, updateSettings, resetSettings, voices, system, openVoiceTour, refreshSystem } =
    useDeltaVoice();

  const toggleAgent = async (key: 'vision_enabled' | 'control_enabled', value: boolean) => {
    await fetch('/v1/ultron/agent/settings', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ [key]: value }),
    }).catch(() => undefined);
    refreshSystem();
  };

  const resetVoiceprint = async () => {
    if (!window.confirm('Remove your saved local voiceprint?')) return;
    await fetch('/v1/ultron/voice', { method: 'DELETE', headers: authHeaders() }).catch(() => undefined);
    refreshSystem();
  };

  return (
    <div className="dx-page">
      <div className="dx-page-inner">
        <header className="dx-page-head">
          <div>
            <div className="dx-page-kicker">Configuration</div>
            <h1 className="dx-page-title">Settings</h1>
            <p className="dx-page-sub">Voice, local inference, desktop permissions, and core renderer.</p>
          </div>
          <button type="button" className="dx-action" onClick={resetSettings}>
            <RotateCcw size={13} /> Reset defaults
          </button>
        </header>

        {/* Voice & Wake */}
        <section className="dx-pref-group">
          <div className="dx-pref-meta">
            <h2>Voice &amp; Wake</h2>
            <p>Speech recognition, output synthesis, and local speaker verification.</p>
          </div>
          <div className="dx-pref-body">
            <div className="dx-pref-row">
              <div>
                <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Output engine</div>
                <div style={{ fontSize: 12, color: 'var(--dx-text-muted)' }}>Local neural, Kokoro, or system speech</div>
              </div>
              <div className="dx-seg">
                {([
                  ['ultron', 'Neural'],
                  ['kokoro', 'Kokoro'],
                  ['browser', 'System'],
                ] as const).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    className={settings.engine === id ? 'is-active' : ''}
                    onClick={() => updateSettings({ engine: id as DeltaSettings['engine'] })}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            {settings.engine === 'kokoro' && (
              <div className="dx-pref-row">
                <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Kokoro voice</div>
                <select
                  className="dx-select"
                  value={settings.kokoroVoice}
                  onChange={(e) => updateSettings({ kokoroVoice: e.target.value })}
                >
                  {KOKORO_VOICES.map(([id, label]) => (
                    <option key={id} value={id}>{label}</option>
                  ))}
                </select>
              </div>
            )}

            {settings.engine === 'browser' && (
              <div className="dx-pref-row">
                <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>System voice</div>
                <select
                  className="dx-select"
                  value={settings.browserVoice}
                  onChange={(e) => updateSettings({ browserVoice: e.target.value })}
                >
                  <option value="">Automatic (English)</option>
                  {voices.map((v) => (
                    <option key={v.name} value={v.name}>{v.name} ({v.lang})</option>
                  ))}
                </select>
              </div>
            )}

            <div className="dx-pref-row">
              <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Recognition</div>
              <select
                className="dx-select"
                value={settings.ears}
                onChange={(e) => updateSettings({ ears: e.target.value as DeltaSettings['ears'] })}
              >
                <option value="browser">Browser Speech API</option>
                <option value="whisper">Local Whisper</option>
              </select>
            </div>

            <div className="dx-pref-row">
              <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Language</div>
              <select
                className="dx-select"
                value={settings.lang}
                onChange={(e) => updateSettings({ lang: e.target.value as DeltaSettings['lang'] })}
              >
                <option value="en-IN">English (India)</option>
                <option value="en-GB">English (UK)</option>
                <option value="en-US">English (US)</option>
                <option value="hi-IN">Hindi (India)</option>
              </select>
            </div>

            <div className="dx-pref-row">
              <div>
                <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Speaking rate</div>
                <div style={{ fontSize: 12, fontFamily: 'var(--dx-mono)', color: 'var(--dx-text-muted)' }}>
                  {settings.rate.toFixed(2)}×
                </div>
              </div>
              <input
                type="range"
                min={0.75}
                max={1.35}
                step={0.05}
                value={settings.rate}
                onChange={(e) => updateSettings({ rate: Number(e.target.value) })}
                style={{ width: 190, accentColor: '#a78bfa' }}
              />
            </div>

            <div className="dx-pref-row">
              <div>
                <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>HUD wake word</div>
                <div style={{ fontSize: 12, color: 'var(--dx-text-muted)' }}>Keep dashboard listening for “Delta”</div>
              </div>
              <input
                type="checkbox"
                className="dx-switch"
                checked={settings.wakeWord}
                onChange={(e) => updateSettings({ wakeWord: e.target.checked })}
              />
            </div>

            <div className="dx-pref-row">
              <div>
                <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Voice barge-in</div>
                <div style={{ fontSize: 12, color: 'var(--dx-text-muted)' }}>Interrupt playback when you begin speaking</div>
              </div>
              <input
                type="checkbox"
                className="dx-switch"
                checked={settings.bargeIn}
                onChange={(e) => updateSettings({ bargeIn: e.target.checked })}
              />
            </div>

            <div className="dx-pref-row">
              <div>
                <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Speaker identity</div>
                <div className="inline-flex items-center gap-2" style={{ fontSize: 12, color: 'var(--dx-text-muted)' }}>
                  <span className={`dx-dot ${system.voiceEnrolled ? 'ok' : 'warn'}`} />
                  {system.voiceEnrolled ? 'Enrolled locally' : 'Not enrolled'}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button type="button" className="dx-action dx-action-primary" onClick={() => openVoiceTour(VOICE)}>
                  {system.voiceEnrolled ? 'Re-enroll' : 'Enroll voice'}
                </button>
                {system.voiceEnrolled && (
                  <button type="button" className="dx-action" onClick={() => void resetVoiceprint()}>
                    Clear
                  </button>
                )}
              </div>
            </div>
          </div>
        </section>

        {/* Brain & Routing */}
        <section className="dx-pref-group">
          <div className="dx-pref-meta">
            <h2>Intelligence</h2>
            <p>
              Model routing, response conciseness, and address preference. Active server model:{' '}
              <span style={{ fontFamily: 'var(--dx-mono)', color: 'var(--dx-text-dim)' }}>
                {system.modelName || 'local'}
              </span>
            </p>
          </div>
          <div className="dx-pref-body">
            <div className="dx-pref-row">
              <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Inference mode</div>
              <div className="dx-seg">
                {([
                  ['qwen3.5:2b', 'Local only'],
                  ['ultron-free', 'Hybrid'],
                ] as const).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    className={settings.model === id ? 'is-active' : ''}
                    onClick={() => updateSettings({ model: id })}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="dx-pref-row">
              <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Response style</div>
              <div className="dx-seg">
                {([
                  ['short', 'Concise'],
                  ['detailed', 'Detailed'],
                ] as const).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    className={settings.replyStyle === id ? 'is-active' : ''}
                    onClick={() => updateSettings({ replyStyle: id })}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="dx-pref-row">
              <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Address me as</div>
              <input
                className="dx-field"
                style={{ maxWidth: 220, textAlign: 'right' }}
                placeholder="sir"
                value={settings.callMe}
                onChange={(e) => updateSettings({ callMe: e.target.value })}
              />
            </div>

            <div className="dx-pref-row">
              <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Attribution name</div>
              <input
                className="dx-field"
                style={{ maxWidth: 220, textAlign: 'right' }}
                placeholder="Optional"
                value={settings.creator}
                onChange={(e) => updateSettings({ creator: e.target.value })}
              />
            </div>
          </div>
        </section>

        {/* Desktop & Safety */}
        <section className="dx-pref-group">
          <div className="dx-pref-meta">
            <h2>Desktop &amp; Safety</h2>
            <p>Runtime permissions for screen understanding, mouse/keyboard control, and Classroom policy.</p>
          </div>
          <div className="dx-pref-body">
            <div className="dx-pref-row">
              <div>
                <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Screen vision</div>
                <div style={{ fontSize: 12, color: 'var(--dx-text-muted)' }}>OCR and screenshot inspection</div>
              </div>
              <input
                type="checkbox"
                className="dx-switch"
                checked={Boolean(system.agent?.vision_enabled ?? true)}
                onChange={(e) => void toggleAgent('vision_enabled', e.target.checked)}
              />
            </div>

            <div className="dx-pref-row">
              <div>
                <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Desktop control</div>
                <div style={{ fontSize: 12, color: 'var(--dx-text-muted)' }}>Launch apps, click, and type on Windows</div>
              </div>
              <input
                type="checkbox"
                className="dx-switch"
                checked={Boolean(system.agent?.control_enabled ?? true)}
                onChange={(e) => void toggleAgent('control_enabled', e.target.checked)}
              />
            </div>

            <div className="dx-pref-row">
              <div>
                <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>
                  {system.browser?.institution || 'Karunya University'} Classroom
                </div>
                <div style={{ fontSize: 12, fontFamily: 'var(--dx-mono)', color: 'var(--dx-text-muted)' }}>
                  {system.browser?.preferred_account || 'Auto-detected on next launch'}
                </div>
              </div>
              <Link to="/browser" className="dx-action">Manage</Link>
            </div>
          </div>
        </section>

        {/* Core & Advanced */}
        <section className="dx-pref-group">
          <div className="dx-pref-meta">
            <h2>Core &amp; System</h2>
            <p>The intelligence core remains permanently purple across every state and restart.</p>
          </div>
          <div className="dx-pref-body">
            <div className="dx-pref-row">
              <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Core renderer</div>
              <div className="dx-seg">
                {([
                  ['neural', 'Neural WebGL'],
                  ['classic', 'Classic 2D'],
                ] as const).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    className={settings.orb === id ? 'is-active' : ''}
                    onClick={() => updateSettings({ orb: id })}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="dx-pref-row">
              <div style={{ fontSize: 13.5, color: 'var(--dx-text)' }}>Advanced modules</div>
              <div className="flex flex-wrap justify-end gap-x-4 gap-y-2">
                {[
                  ['/settings/advanced', 'System'],
                  ['/dashboard', 'Metrics'],
                  ['/data-sources', 'Data sources'],
                  ['/agents', 'Agents'],
                  ['/logs', 'Logs'],
                  ['/get-started', 'Setup'],
                ].map(([to, label]) => (
                  <Link key={to} to={to} className="dx-link-btn">
                    {label} <ExternalLink size={10} />
                  </Link>
                ))}
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
