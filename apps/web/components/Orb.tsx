"use client";

// The orb: Rain's face. It is drawn on a <canvas> about 60 times a second.
//
// Nothing here is a canned animation. Each frame asks `getLevel()` how loud
// the real audio is right now (the microphone while listening, Rain's voice
// while speaking) and the shape and glow follow that number.

import { useEffect, useRef } from "react";
import type { AssistantState } from "@/lib/events";

type Props = {
  state: AssistantState;
  active: boolean; // voice is switched on
  getLevel: () => number; // current loudness, 0 to 1
  size?: number;
};

// One colour per state, as [red, green, blue].
const COLOURS: Record<AssistantState, [number, number, number]> = {
  idle: [70, 150, 190],
  listening: [34, 211, 238],
  thinking: [167, 139, 250],
  speaking: [125, 240, 255],
};

export default function Orb({ state, active, getLevel, size = 420 }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  // The drawing loop is set up once. It reads the latest props from refs, so
  // changing state doesn't restart the animation.
  const stateRef = useRef(state);
  const activeRef = useRef(active);
  const getLevelRef = useRef(getLevel);
  useEffect(() => {
    stateRef.current = state;
    activeRef.current = active;
    getLevelRef.current = getLevel;
  }, [state, active, getLevel]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;

    // Draw at the screen's real pixel density so the orb stays sharp.
    const ratio = window.devicePixelRatio || 1;
    canvas.width = size * ratio;
    canvas.height = size * ratio;
    ctx.scale(ratio, ratio);

    const centre = size / 2;
    // The orb is kept well inside the canvas so its glow has room to fade
    // out completely before reaching the canvas edge.
    const baseRadius = size * 0.19;

    let frame = 0;
    let level = 0; // smoothed loudness
    let colour = [...COLOURS.idle];
    const started = performance.now();

    function draw(now: number) {
      const t = (now - started) / 1000;
      const current = stateRef.current;

      // Ease towards the real loudness: rise fast, fall slowly, so the orb
      // feels alive without flickering.
      const target = getLevelRef.current();
      level += (target - level) * (target > level ? 0.35 : 0.08);

      // Ease the colour towards the current state's colour.
      const goal = activeRef.current || current !== "idle" ? COLOURS[current] : [90, 100, 115];
      colour = colour.map((c, i) => c + (goal[i] - c) * 0.06);
      const [r, g, b] = colour.map(Math.round);
      const rgba = (alpha: number) => `rgba(${r},${g},${b},${alpha})`;

      // A slow breath when quiet, so the orb is never completely still.
      const breath = Math.sin(t * 1.6) * 0.02;
      const energy = current === "thinking" ? 0.12 + 0.05 * Math.sin(t * 6) : level;
      const radius = baseRadius * (1 + breath + energy * 0.28);

      ctx!.clearRect(0, 0, size, size);

      // 1. Outer glow, larger and brighter with sound.
      //    It always ends, fully transparent, exactly at the canvas edge.
      const glow = ctx!.createRadialGradient(centre, centre, radius * 0.6, centre, centre, centre);
      glow.addColorStop(0, rgba(0.3 + energy * 0.35));
      glow.addColorStop(0.5, rgba(0.08 + energy * 0.1));
      glow.addColorStop(1, rgba(0));
      ctx!.fillStyle = glow;
      ctx!.fillRect(0, 0, size, size);

      // 2. Rippling outline: a circle whose edge is pushed in and out by a
      //    few overlapping waves. Louder sound means bigger waves.
      const waves = 3;
      for (let w = 0; w < waves; w++) {
        const wobble = radius * (0.03 + energy * 0.22) * (1 - w * 0.22);
        const speed = current === "thinking" ? 2.4 : 1.1;
        ctx!.beginPath();
        for (let step = 0; step <= 120; step++) {
          const angle = (step / 120) * Math.PI * 2;
          const offset =
            Math.sin(angle * 3 + t * speed * (1 + w * 0.4) + w * 2) * 0.6 +
            Math.sin(angle * 5 - t * speed * 1.7 + w) * 0.4;
          // Never let a ripple reach the canvas edge, where it would be cut off.
          const edge = Math.min(centre - 2, radius * (1.12 + w * 0.1) + offset * wobble);
          const x = centre + Math.cos(angle) * edge;
          const y = centre + Math.sin(angle) * edge;
          if (step === 0) ctx!.moveTo(x, y);
          else ctx!.lineTo(x, y);
        }
        ctx!.closePath();
        ctx!.strokeStyle = rgba(0.5 - w * 0.14);
        ctx!.lineWidth = 1.2;
        ctx!.stroke();
      }

      // 3. The core: a soft sphere, lit from the upper left.
      const core = ctx!.createRadialGradient(
        centre - radius * 0.3, centre - radius * 0.35, radius * 0.05,
        centre, centre, radius,
      );
      core.addColorStop(0, `rgba(255,255,255,${0.75 + energy * 0.25})`);
      core.addColorStop(0.35, rgba(0.9));
      core.addColorStop(1, rgba(0.12));
      ctx!.beginPath();
      ctx!.arc(centre, centre, radius, 0, Math.PI * 2);
      ctx!.fillStyle = core;
      ctx!.fill();

      // 4. While thinking, a bright arc circles the orb.
      if (current === "thinking") {
        ctx!.beginPath();
        ctx!.arc(centre, centre, radius * 1.45, t * 3, t * 3 + Math.PI * 0.6);
        ctx!.strokeStyle = rgba(0.9);
        ctx!.lineWidth = 2;
        ctx!.lineCap = "round";
        ctx!.stroke();
      }

      frame = requestAnimationFrame(draw);
    }

    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [size]);

  return <canvas ref={canvasRef} style={{ width: size, height: size }} aria-hidden="true" />;
}
