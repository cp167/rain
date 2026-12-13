// Can this browser draw WebGL (3D graphics)? Kept apart from the 3D orb so
// checking doesn't load three.js. If not, the page uses the 2D orb.
export function supportsWebGL(): boolean {
  if (typeof document === "undefined") return false;
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas.getContext("webgl2") || canvas.getContext("webgl"));
  } catch {
    return false;
  }
}
