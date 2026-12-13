"use client";

// The liquid orb: a drop of iridescent water that moves with Rain's voice.
//
// It's drawn with three.js through react-three-fiber, using one hand-written
// shader for both the shape and the look:
//
//   Shape (vertex shader): a sphere pushed in and out by smooth 3D noise,
//   so it wobbles like a water drop. Louder audio means bigger, faster
//   waves; thinking means a restless churn. The surface normals are
//   recalculated after the wobble, so light falls on the new shape
//   correctly rather than on the original sphere.
//
//   Look (fragment shader), all faked cheaply instead of true ray-traced
//   refraction:
//     - Transparency: the middle of the drop is nearly clear; it gets more
//       solid towards the edges (the Fresnel effect, which is why real
//       glass and water look brighter at grazing angles).
//     - Iridescence: a rainbow sheen whose colours shift with the viewing
//       angle and the ripples, like a soap bubble (thin-film interference).
//     - Reflections: sharp highlights from two imaginary softbox lights
//       and a horizon band, giving the bright streaks in glass renders.
//   The inside surface is drawn too, faintly, so you see curves through
//   the drop the way you would through real water.
//
// The state tints the whole drop (cyan listening, violet thinking...), so
// it still tells you what Rain is doing.

import { Canvas, useFrame } from "@react-three/fiber";
import { useMemo, useRef } from "react";
import * as THREE from "three";
import type { AssistantState } from "@/lib/events";

type Props = {
  state: AssistantState;
  active: boolean; // voice is switched on
  getLevel: () => number; // current loudness, 0 to 1
  size?: number;
};

// A tint per state, as [red, green, blue] from 0 to 1.
const TINTS: Record<AssistantState, [number, number, number]> = {
  idle: [0.42, 0.6, 0.9],
  listening: [0.15, 0.85, 1.0],
  thinking: [0.72, 0.42, 1.0],
  speaking: [0.3, 0.95, 0.95],
};
const ASLEEP: [number, number, number] = [0.5, 0.55, 0.62];

// 3D simplex noise (Ashima Arts / Stefan Gustavson, MIT licence): a smooth
// random value for any point in space.
const NOISE = /* glsl */ `
vec3 mod289(vec3 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec4 mod289(vec4 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec4 permute(vec4 x) { return mod289(((x * 34.0) + 10.0) * x); }
vec4 taylorInvSqrt(vec4 r) { return 1.79284291400159 - 0.85373472095314 * r; }
float snoise(vec3 v) {
  const vec2 C = vec2(1.0 / 6.0, 1.0 / 3.0);
  const vec4 D = vec4(0.0, 0.5, 1.0, 2.0);
  vec3 i = floor(v + dot(v, C.yyy));
  vec3 x0 = v - i + dot(i, C.xxx);
  vec3 g = step(x0.yzx, x0.xyz);
  vec3 l = 1.0 - g;
  vec3 i1 = min(g.xyz, l.zxy);
  vec3 i2 = max(g.xyz, l.zxy);
  vec3 x1 = x0 - i1 + C.xxx;
  vec3 x2 = x0 - i2 + C.yyy;
  vec3 x3 = x0 - D.yyy;
  i = mod289(i);
  vec4 p = permute(permute(permute(
            i.z + vec4(0.0, i1.z, i2.z, 1.0))
          + i.y + vec4(0.0, i1.y, i2.y, 1.0))
          + i.x + vec4(0.0, i1.x, i2.x, 1.0));
  float n_ = 0.142857142857;
  vec3 ns = n_ * D.wyz - D.xzx;
  vec4 j = p - 49.0 * floor(p * ns.z * ns.z);
  vec4 x_ = floor(j * ns.z);
  vec4 y_ = floor(j - 7.0 * x_);
  vec4 x = x_ * ns.x + ns.yyyy;
  vec4 y = y_ * ns.x + ns.yyyy;
  vec4 h = 1.0 - abs(x) - abs(y);
  vec4 b0 = vec4(x.xy, y.xy);
  vec4 b1 = vec4(x.zw, y.zw);
  vec4 s0 = floor(b0) * 2.0 + 1.0;
  vec4 s1 = floor(b1) * 2.0 + 1.0;
  vec4 sh = -step(h, vec4(0.0));
  vec4 a0 = b0.xzyw + s0.xzyw * sh.xxyy;
  vec4 a1 = b1.xzyw + s1.xzyw * sh.zzww;
  vec3 p0 = vec3(a0.xy, h.x);
  vec3 p1 = vec3(a0.zw, h.y);
  vec3 p2 = vec3(a1.xy, h.z);
  vec3 p3 = vec3(a1.zw, h.w);
  vec4 norm = taylorInvSqrt(vec4(dot(p0, p0), dot(p1, p1), dot(p2, p2), dot(p3, p3)));
  p0 *= norm.x; p1 *= norm.y; p2 *= norm.z; p3 *= norm.w;
  vec4 m = max(0.5 - vec4(dot(x0, x0), dot(x1, x1), dot(x2, x2), dot(x3, x3)), 0.0);
  m = m * m;
  return 105.0 * dot(m * m, vec4(dot(p0, x0), dot(p1, x1), dot(p2, x2), dot(p3, x3)));
}
`;

const VERTEX = /* glsl */ `
uniform float uTime;
uniform float uAmplitude;
uniform float uSpeed;
varying vec3 vNormalW;
varying vec3 vViewW;
varying vec3 vLocal;
${NOISE}

// How far a point on the sphere is pushed out: big slow swells plus a
// smaller ripple, which gives the soft, uneven outline of a water drop.
float wobble(vec3 p) {
  float t = uTime * uSpeed;
  float swell = snoise(p * 0.75 + vec3(t * 0.6, t * 0.4, -t * 0.5));
  float ripple = snoise(p * 1.5 - vec3(t * 0.9)) * 0.22;
  return (swell + ripple) * uAmplitude;
}

vec3 displaced(vec3 p) {
  vec3 n = normalize(p);
  return n * (1.0 + wobble(n));
}

void main() {
  vec3 p = displaced(position);

  // Recalculate the surface direction after the wobble: nudge the point a
  // tiny step in two directions along the surface, wobble those too, and
  // take the cross product of the two edges.
  vec3 n = normalize(position);
  vec3 helper = abs(n.y) < 0.99 ? vec3(0.0, 1.0, 0.0) : vec3(1.0, 0.0, 0.0);
  vec3 t1 = normalize(cross(n, helper));
  vec3 t2 = normalize(cross(n, t1));
  float e = 0.01;
  vec3 pa = displaced(n + t1 * e);
  vec3 pb = displaced(n + t2 * e);
  vec3 bentNormal = normalize(cross(pa - p, pb - p));
  if (dot(bentNormal, n) < 0.0) bentNormal = -bentNormal;

  vec4 world = modelMatrix * vec4(p, 1.0);
  vNormalW = normalize(mat3(modelMatrix) * bentNormal);
  vViewW = normalize(cameraPosition - world.xyz);
  vLocal = p;
  gl_Position = projectionMatrix * viewMatrix * world;
}
`;

const FRAGMENT = /* glsl */ `
uniform float uTime;
uniform float uEnergy;
uniform vec3 uTint;
uniform float uInner; // 1 for the inside surface, 0 for the outside
varying vec3 vNormalW;
varying vec3 vViewW;
varying vec3 vLocal;
${NOISE}

// A smooth rainbow: feed it a number, get a colour that cycles through
// the spectrum (a "cosine palette").
vec3 rainbow(float x) {
  return 0.5 + 0.5 * cos(6.28318 * (x + vec3(0.0, 0.33, 0.67)));
}

void main() {
  vec3 N = normalize(vNormalW);
  vec3 V = normalize(vViewW);
  if (uInner > 0.5) N = -N; // the inside surface faces the other way

  float facing = clamp(dot(N, V), 0.0, 1.0);
  float fresnel = pow(1.0 - facing, 2.0);

  // Iridescence: the colour depends on the viewing angle and the ripples,
  // and drifts slowly, like light on a soap bubble.
  float swirl = snoise(vLocal * 1.6 + uTime * 0.15);
  vec3 film = rainbow(fresnel * 1.2 + swirl * 0.45 + uTime * 0.04);
  film = mix(film, uTint, 0.55);

  // Colour flowing through the body of the drop, like light refracted
  // through water: strongest in the middle, where the edges aren't.
  float flow = snoise(vLocal * 1.1 + vec3(0.0, uTime * 0.25, uTime * 0.1));
  vec3 body = mix(uTint, rainbow(flow * 0.5 + uTime * 0.03 + 0.55), 0.3);
  float bodyAmount = smoothstep(-0.2, 0.9, flow) * (1.0 - fresnel) * (0.32 + uEnergy * 0.35);

  // Reflections of two imaginary softbox lights and a horizon band, the
  // bright streaks of a glass render.
  vec3 R = reflect(-V, N);
  float key = pow(max(dot(R, normalize(vec3(-0.5, 0.75, 0.45))), 0.0), 38.0);
  float fill = pow(max(dot(R, normalize(vec3(0.75, -0.25, 0.6))), 0.0), 9.0) * 0.45;
  float horizon = exp(-abs(R.y + 0.08) * 14.0) * 0.45;
  float highlights = key * 1.6 + fill + horizon * (0.5 + fresnel);

  // Faint caustic-like lines running through the body.
  float veins = smoothstep(0.9, 1.0, 1.0 - abs(snoise(vLocal * 1.8 - uTime * 0.2))) * 0.7;

  vec3 colour = uTint * 0.08;                        // a hint of colour in the clear middle
  colour += body * bodyAmount;                        // colour flowing inside
  colour += film * fresnel * (1.9 + uEnergy * 1.4);   // rainbow edges
  colour += film * veins * (0.6 + uEnergy);           // inner streaks
  colour += mix(vec3(1.0), film, 0.35) * highlights;  // white-ish reflections

  float alpha = clamp(0.08 + fresnel * 0.95 + highlights * 0.8 + veins * 0.4 + bodyAmount * 0.8, 0.0, 1.0);
  if (uInner > 0.5) {
    colour *= 0.55;
    alpha *= 0.5;
  }
  gl_FragColor = vec4(colour, alpha);
}
`;

const GLOW_VERTEX = /* glsl */ `
varying vec2 vUv;
void main() {
  vUv = uv;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}
`;

const GLOW_FRAGMENT = /* glsl */ `
uniform vec3 uTint;
uniform float uStrength;
varying vec2 vUv;
void main() {
  // Fades to exactly zero before the edge: no visible border.
  float d = length(vUv - 0.5) * 2.0;
  float glow = pow(clamp(1.0 - d, 0.0, 1.0), 2.4) * uStrength;
  gl_FragColor = vec4(uTint, glow);
}
`;

function Drop({ state, active, getLevel }: Omit<Props, "size">) {
  const group = useRef<THREE.Group>(null);
  const latest = useRef({ state, active, getLevel });
  latest.current = { state, active, getLevel };

  const tint = useMemo(() => new THREE.Color(...TINTS.idle), []);
  const target = useMemo(() => new THREE.Color(), []);
  const smooth = useRef({ level: 0, amplitude: 0.17, speed: 0.35 });

  // Shared by the inside and outside surfaces.
  const shared = useMemo(
    () => ({
      uTime: { value: 0 },
      uAmplitude: { value: 0.14 },
      uSpeed: { value: 0.35 },
      uEnergy: { value: 0 },
      uTint: { value: tint },
    }),
    [tint],
  );
  const outer = useMemo(() => ({ ...shared, uInner: { value: 0 } }), [shared]);
  const inner = useMemo(() => ({ ...shared, uInner: { value: 1 } }), [shared]);
  const glow = useMemo(() => ({ uTint: { value: tint }, uStrength: { value: 0.25 } }), [tint]);

  useFrame(({ clock }, delta) => {
    const { state: current, active: on, getLevel: level } = latest.current;
    const t = clock.getElapsedTime();
    const s = smooth.current;

    // Rise fast, fall slowly: lively without flicker.
    const raw = level();
    s.level += (raw - s.level) * (raw > s.level ? 0.3 : 0.07);

    const thinking = current === "thinking";
    const energy = thinking ? 0.3 + 0.1 * Math.sin(t * 4) : s.level;

    const wantAmplitude = 0.16 + energy * 0.26 + (thinking ? 0.05 : 0);
    const wantSpeed = thinking ? 1.2 : 0.35 + energy * 1.1;
    s.amplitude += (wantAmplitude - s.amplitude) * 0.1;
    s.speed += (wantSpeed - s.speed) * 0.05;

    target.setRGB(...(on || current !== "idle" ? TINTS[current] : ASLEEP));
    tint.lerp(target, 0.05);

    shared.uTime.value = t;
    shared.uAmplitude.value = s.amplitude;
    shared.uSpeed.value = s.speed;
    shared.uEnergy.value = energy;
    glow.uStrength.value = 0.38 + energy * 0.5;

    if (group.current) {
      group.current.rotation.y += delta * (0.12 + energy * 0.3);
      group.current.rotation.x = Math.sin(t * 0.21) * 0.25;
    }
  });

  return (
    <>
      <mesh position={[0, 0, -1.5]}>
        <planeGeometry args={[6, 6]} />
        <shaderMaterial
          vertexShader={GLOW_VERTEX}
          fragmentShader={GLOW_FRAGMENT}
          uniforms={glow}
          transparent
          depthWrite={false}
          blending={THREE.AdditiveBlending}
        />
      </mesh>

      <group ref={group}>
        {/* Inside surface first, so the outside is drawn over it. */}
        <mesh>
          <icosahedronGeometry args={[1, 96]} />
          <shaderMaterial
            vertexShader={VERTEX}
            fragmentShader={FRAGMENT}
            uniforms={inner}
            side={THREE.BackSide}
            transparent
            depthWrite={false}
          />
        </mesh>
        <mesh>
          <icosahedronGeometry args={[1, 96]} />
          <shaderMaterial
            vertexShader={VERTEX}
            fragmentShader={FRAGMENT}
            uniforms={outer}
            side={THREE.FrontSide}
            transparent
            depthWrite={false}
          />
        </mesh>
      </group>
    </>
  );
}

export default function LiquidOrb({ state, active, getLevel, size = 420 }: Props) {
  return (
    <div style={{ width: size, height: size }} aria-hidden="true">
      <Canvas
        gl={{ alpha: true, antialias: true, powerPreference: "high-performance" }}
        camera={{ position: [0, 0, 4.4], fov: 42 }}
        dpr={[1, 2]}
      >
        <Drop state={state} active={active} getLevel={getLevel} />
      </Canvas>
    </div>
  );
}
