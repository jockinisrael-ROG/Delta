import { memo, useSyncExternalStore } from 'react';
import { tailWords, type OrbTranscriptStore } from '../../lib/orbTranscript';

type Props = {
  store: OrbTranscriptStore;
};

/**
 * Transparent live voice transcript rendered directly inside the Ultron/DELTA orb.
 * Subscribes directly to OrbTranscriptStore so partial STT and streamed reply updates
 * never trigger parent HUD re-renders.
 */
export const OrbLiveTranscript = memo(function OrbLiveTranscript({ store }: Props) {
  const snap = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot);
  const userShown = tailWords(snap.userText, snap.replyText ? 96 : 180);
  const replyShown = tailWords(snap.replyText, 210);
  const hasAny = Boolean(userShown || replyShown);

  if (!hasAny) {
    return <div className="jv-orb-transcript jv-orb-tr-empty" aria-live="polite" aria-atomic="false" />;
  }

  const activeLen = replyShown ? replyShown.length : userShown.length;
  const densityClass = activeLen > 125 ? 'is-dense' : activeLen > 70 ? 'is-long' : '';

  return (
    <div
      className={`jv-orb-transcript ${densityClass} ${snap.fading ? 'is-fading' : ''}`}
      aria-live="polite"
      aria-atomic="false"
    >
      {replyShown ? (
        <>
          {userShown && (
            <span className="jv-orb-tr-recap" key={`u-${snap.turnKey}`}>
              You: {userShown}
            </span>
          )}
          <span className="jv-orb-tr-role jv-orb-tr-role-delta">DELTA</span>
          <p className="jv-orb-tr-text jv-orb-tr-reply" key={`r-${snap.turnKey}`}>
            {replyShown}
          </p>
        </>
      ) : (
        <>
          <span className={`jv-orb-tr-role ${snap.stage === 'listening' ? 'is-live' : ''}`}>
            {snap.stage === 'listening' ? 'You · Listening' : 'You'}
          </span>
          <p
            className={`jv-orb-tr-text jv-orb-tr-user ${snap.userFinal ? 'is-final' : 'is-partial'}`}
            key={`u-${snap.turnKey}`}
          >
            {userShown}
          </p>
        </>
      )}
    </div>
  );
});
