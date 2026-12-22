import { SRGBColorSpace, WebGLRenderTarget } from 'three';
import { captureIds } from './pick.js';
import { Viewer, readJson } from './viewer.js';

const canvas = document.querySelector('canvas');
const viewer = new Viewer(canvas);
let active;
let capture;

function frameCapture(width, height) {
  if (capture?.target.width === width && capture.target.height === height) return capture;
  capture?.target.dispose();
  capture = undefined;
  const target = new WebGLRenderTarget(width, height);
  target.texture.colorSpace = SRGBColorSpace;
  const staging = document.createElement('canvas');
  staging.width = width;
  staging.height = height;
  const context = staging.getContext('2d', { alpha: false });
  if (!context) {
    target.dispose();
    throw new Error('Could not create PNG staging canvas');
  }
  capture = {
    target, staging, context,
    pixels: new Uint8Array(width * height * 4),
    image: new ImageData(width, height),
  };
  return capture;
}

window.pugcRender = async ({ url, camera, preset = 'iso', ids, island, width, height, png = false, pick = false, pickDepth = false, profile }) => {
  const started = performance.now();
  if (url !== active) {
    await viewer.setManifest(await readJson(url), { fit: false });
    active = url;
  }
  if (viewer.viewport?.[0] !== width || viewer.viewport?.[1] !== height) {
    viewer.resize(width, height);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
  }
  viewer.applyProfile(profile ?? {});
  if (camera) viewer.useCamera(camera);
  else viewer.frame(preset, { ids, island });
  const renderer = viewer.renderer;
  const gl = renderer.getContext();
  if (gl.isContextLost()) throw new Error('WebGL context lost before drawing');
  if (!png) {
    const stats = viewer.draw();
    gl.finish();
    return { ...stats, first_frame_ms: performance.now() - started };
  }

  // A compositor screenshot can miss a just-drawn headless WebGL frame.
  // Read this render target instead, before yielding to the browser.
  const { target, staging, context, pixels, image } = frameCapture(width, height);
  const previousTarget = renderer.getRenderTarget();
  let stats;
  try {
    renderer.setRenderTarget(target);
    stats = viewer.draw();
    renderer.readRenderTargetPixels(target, 0, 0, width, height, pixels);
  } finally {
    renderer.setRenderTarget(previousTarget);
  }
  if (gl.isContextLost()) throw new Error('WebGL context lost during frame capture');
  const first_frame_ms = performance.now() - started;

  // WebGL rows start at the lower left; PNG rows start at the upper left.
  const stride = width * 4;
  for (let y = 0; y < height; y++) {
    const row = (height - y - 1) * stride;
    image.data.set(pixels.subarray(row, row + stride), y * stride);
  }
  context.putImageData(image, 0, 0);
  const data = staging.toDataURL('image/png');
  if (!data.startsWith('data:image/png;base64,')) throw new Error('PNG encoding failed');
  const result = { stats: { ...stats, first_frame_ms }, png: data.split(',', 2)[1] };
  if (pick) {
    const { ids: idPlane, depth, camera: depthCamera } = await captureIds(viewer, width, height, pixels, pickDepth);
    result.pick = idPlane;
    if (pickDepth) {
      result.pickDepth = depth;
      result.pickDepthCamera = depthCamera;
    }
  }
  return result;
};
window.pugcClose = () => {
  capture?.target.dispose();
  capture = undefined;
  viewer.clear();
  active = null;
  return viewer.draw();
};
window.pugcMeasure = async ({ preset = 'iso', frames = 30 }) => {
  const times = [];
  viewer.frame(preset);
  for (let index = 0; index < frames; index++) {
    await new Promise(resolve => requestAnimationFrame(resolve));
    const start = performance.now();
    const camera = viewer.navigationCamera;
    camera.position.sub(viewer.frameCenter).applyAxisAngle(camera.up, .02).add(viewer.frameCenter);
    camera.lookAt(viewer.frameCenter);
    viewer.draw();
    viewer.renderer.getContext().finish();
    times.push(performance.now() - start);
  }
  return times;
};
