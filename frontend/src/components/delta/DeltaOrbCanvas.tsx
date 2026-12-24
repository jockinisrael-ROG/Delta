import { memo, useEffect, useRef } from 'react';
import { NeuralOrb } from '../../lib/neuralOrb';
import { drawSphere, fire, makeMesh } from '../../lib/neuralSphere';
import {
  OrbParams,
  resolveOrbState,
  type Effort,
  type HudPhase,
  type OrbState,
} from '../../lib/orbStates';

export type OrbMode = 'neural' | 'classic';

export type OrbSignals = {
  effort: Effort;
  tools: number;
  wakeAt: number;
  doneAt: number;
  errorAt: number;
};

type Props = {
  phase: HudPhase;
  mode?: OrbMode;
  levelRef?: React.MutableRefObject<number>;
  signalsRef?: React.MutableRefObject<OrbSignals>;
  className?: string;
};

// Permanently locked to DELTA purple across all states (no red/humanoid fallback).
const DELTA_PURPLE_ACCENT = '#a855f7';

/**
 * Reusable wrapper around DELTA's original WebGL2 particle orb (`NeuralOrb`)
 * with 2D filament sphere fallback (`neuralSphere`).
 */
export const DeltaOrbCanvas = memo(function DeltaOrbCanvas({
  phase,
  mode = 'neural',
  levelRef,
  signalsRef,
  className = '',
}: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const phaseRef = useRef<HudPhase>(phase);
  phaseRef.current = phase;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let raf = 0;

    let neural: NeuralOrb | null = null;
    if (mode === 'neural') {
      try {
        neural = NeuralOrb.create(canvas);
      } catch {
        neural = null;
      }
    }

    const ctx2d = neural ? null : canvas.getContext('2d');
    const mesh = neural ? null : makeMesh();
    const orbParams = new OrbParams();
    let prevState: OrbState = 'idle';
    let stateSince = performance.now();
    let prevTime = performance.now();
    let lastDraw = 0;
    let lostHandled = false;

    const getSignals = (): OrbSignals =>
      signalsRef?.current ?? {
        effort: 'easy',
        tools: 0,
        wakeAt: -Infinity,
        doneAt: -Infinity,
        errorAt: -Infinity,
      };

    const tick = (now: number) => {
      raf = requestAnimationFrame(tick);
      if (neural && !lostHandled && neural.contextLost) {
        lostHandled = true;
        return;
      }
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const rect = canvas.getBoundingClientRect();
      const targetW = Math.max(120, Math.round(rect.width * dpr));
      const targetH = Math.max(120, Math.round(rect.height * dpr));
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }

      const dt = Math.min(0.08, Math.max(0.001, (now - prevTime) / 1000));
      prevTime = now;

      const sig = getSignals();
      const curPhase = phaseRef.current;
      const orbState = resolveOrbState({
        phase: curPhase,
        effort: sig.effort,
        tools: sig.tools,
        wakeAt: sig.wakeAt,
        doneAt: sig.doneAt,
        errorAt: sig.errorAt,
        now,
      });
      if (orbState !== prevState) {
        prevState = orbState;
        stateSince = now;
      }

      const lvl = Math.max(0, Math.min(1, levelRef?.current ?? 0));
      if (neural) {
        if (now - lastDraw < 16) return;
        lastDraw = now;
        const row = orbParams.step(orbState, dt);
        neural.render({
          t: now / 1000,
          dt,
          params: row,
          stateAge: (now - stateSince) / 1000,
          amp: curPhase === 'speaking' ? Math.max(0.28, lvl) : 0,
          listen: curPhase === 'listening' ? Math.max(0.18, lvl) : 0,
          sinceWake: sig.wakeAt > -Infinity ? (now - sig.wakeAt) / 1000 : Infinity,
          sinceDone: sig.doneAt > -Infinity ? (now - sig.doneAt) / 1000 : Infinity,
          accent: DELTA_PURPLE_ACCENT,
        });
      } else if (ctx2d && mesh) {
        ctx2d.clearRect(0, 0, canvas.width, canvas.height);
        const speed = curPhase === 'thinking' ? 2.1 : curPhase === 'speaking' ? 1.6 : 1;
        if (curPhase === 'thinking' || curPhase === 'speaking') {
          if (Math.random() < 0.08) fire(mesh, 1 + Math.floor(Math.random() * 2));
        }
        const half = Math.min(canvas.width, canvas.height) / 2;
        const level2d =
          curPhase === 'speaking'
            ? Math.max(0.28, lvl)
            : curPhase === 'listening'
              ? Math.max(0.18, lvl * 0.7)
              : curPhase === 'thinking'
                ? 0.25
                : 0.06;
        drawSphere(ctx2d, mesh, half, half * 0.72, now * speed, level2d, '#a78bfa');
      }
    };

    raf = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(raf);
      try {
        neural?.dispose?.();
      } catch {
        // ignore GL teardown failures on unmount
      }
    };
  }, [mode, levelRef, signalsRef]);

  return (
    <canvas
      key={mode}
      ref={canvasRef}
      className={`delta-orb-canvas ${className}`}
      aria-hidden="true"
    />
  );
});
