/** Genie's presence: a soft shape on a canvas that breathes, listens, thinks and talks. */
import { useEffect, useRef, type RefObject } from "react";
import type { VoiceState } from "./useVoice";

const MOODS: Record<VoiceState, { speed: number; wobble: number; swirl: number }> = {
  off: { speed: 0.5, wobble: 0.05, swirl: 0.2 },
  connecting: { speed: 1.2, wobble: 0.05, swirl: 1 },
  listening: { speed: 0.9, wobble: 0.07, swirl: 0.3 },
  thinking: { speed: 2.6, wobble: 0.1, swirl: 2.4 },
  speaking: { speed: 1.5, wobble: 0.08, swirl: 0.6 },
};
const LAYERS = [
  { color: "rgba(246,189,58,.95)", scale: 1, phase: 0 },
  { color: "rgba(47,158,105,.80)", scale: 0.93, phase: 2.1 },
  { color: "rgba(11,93,63,.92)", scale: 0.82, phase: 4.2 },
];

export function Orb({ size, state = "off", level }: { size: number; state?: VoiceState; level?: RefObject<number> }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const mood = useRef(state);
  mood.current = state;

  useEffect(() => {
    const element = canvas.current!;
    const ctx = element.getContext("2d")!;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    element.width = element.height = size * ratio;
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const now = { speed: 0.5, wobble: 0.05, swirl: 0.2 };
    let time = Math.random() * 10, turn = 0, last = performance.now(), frame = 0;

    const draw = (t: number) => {
      const dt = Math.min((t - last) / 1000, 0.05);
      last = t;
      const goal = MOODS[mood.current];
      for (const key of ["speed", "wobble", "swirl"] as const) now[key] += (goal[key] - now[key]) * 0.06;
      time += dt * now.speed;
      turn += dt * now.swirl;
      const loud = level?.current ?? 0;
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      ctx.clearRect(0, 0, size, size);
      for (const { color, scale, phase } of LAYERS) {
        const radius = size * 0.36 * scale * (1 + loud * 0.2);
        const wobble = now.wobble + loud * 0.1;
        ctx.beginPath();
        for (let i = 0; i <= 72; i++) {
          const a = (i / 72) * Math.PI * 2;
          const bump = Math.sin(a * 3 + time * 1.7 + phase) + 0.6 * Math.sin(a * 5 - time * 2.3 + phase * 1.7) + 0.5 * Math.sin(a * 2 + time + phase);
          const r = radius * (1 + bump * wobble * 0.5);
          const x = size / 2 + Math.cos(a + turn * (phase ? 1 : -1) * 0.5) * r;
          const y = size / 2 + Math.sin(a + turn * (phase ? 1 : -1) * 0.5) * r;
          if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
        }
        ctx.closePath();
        ctx.fillStyle = color;
        ctx.fill();
      }
      if (!still) frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [size, level]);

  return <canvas ref={canvas} style={{ width: size, height: size }} aria-hidden="true" />;
}
