import { Color, InstancedBufferAttribute, NoBlending, WebGLRenderTarget } from 'three';

const TERRAIN = 1;
const WATER = 2;
const FIRST_PLACEMENT = 3;
const entryPoint = /\bvoid main\s*\(\s*\)/;

function pickMaterial(source, surface, withDepth) {
  const material = source.clone();
  material.blending = NoBlending;
  material.customProgramCacheKey = () => `pick-${surface}-${withDepth}:${source.customProgramCacheKey()}`;
  material.onBeforeCompile = (shader, renderer) => {
    source.onBeforeCompile(shader, renderer);
    // Keep vertex transforms and the original fragment tests, including alpha cutouts.
    shader.vertexShader = `
      ${surface ? '' : 'attribute float pugcPickId;'}
      flat out highp float pugcSurfaceId;
      ${shader.vertexShader.replace(entryPoint, 'void pugcVertex()')}
      void main() {
        pugcSurfaceId = ${surface ? `${surface}.0` : 'pugcPickId'};
        pugcVertex();
      }
    `;
    shader.fragmentShader = `
      flat in highp float pugcSurfaceId;
      ${withDepth ? 'layout(location = 1) out highp vec4 pugcWindowDepth;' : ''}
      ${shader.fragmentShader.replace(entryPoint, 'void pugcFragment()')}
      void main() {
        pugcFragment();
        if (gl_FragColor.a <= 0.0) discard;
        uint id = uint(pugcSurfaceId);
        gl_FragColor = vec4(float(id & 255u), float((id >> 8u) & 255u),
                            float((id >> 16u) & 255u), 255.0) / 255.0;
        ${withDepth ? `
          uint bits = floatBitsToUint(gl_FragCoord.z);
          pugcWindowDepth = vec4(float(bits & 255u), float((bits >> 8u) & 255u),
                                float((bits >> 16u) & 255u), float(bits >> 24u)) / 255.0;
        ` : ''}
      }
    `;
  };
  return material;
}

function pickObjects(viewer) {
  const ids = new Map(viewer.manifest.instances.map(({ id }, index) => [id, index + FIRST_PLACEMENT]));
  const objects = [];
  for (const { mesh, items } of viewer.meshes.values()) {
    if (!mesh.geometry.userData.sourceFeatureCodes) {
      let attribute = mesh.geometry.getAttribute('pugcPickId');
      if (attribute?.count !== items.length) {
        attribute = new InstancedBufferAttribute(new Float32Array(items.length), 1);
        mesh.geometry.setAttribute('pugcPickId', attribute);
      }
      items.forEach(({ id }, index) => attribute.setX(index, ids.get(id)));
      attribute.needsUpdate = true;
    }
    objects.push({ mesh, surface: 0, original: mesh.material });
  }
  viewer.environment?.traverse(mesh => {
    if (mesh.material) objects.push({ mesh, surface: mesh === viewer.water ? WATER : TERRAIN, original: mesh.material });
  });
  return objects;
}

function drawIds(viewer, width, height, pixels, depthPixels) {
  const { renderer, scene } = viewer;
  const objects = pickObjects(viewer);
  const key = (material, surface) => `${material.id}:${surface}`;
  const sources = new Map();
  for (const { original, surface } of objects) {
    for (const material of [original].flat()) sources.set(key(material, surface), { material, surface });
  }
  // Three sorts opaque draws by material ID. Preserve that order for equal-depth fragments.
  const variants = new Map([...sources].sort((a, b) => a[1].material.id - b[1].material.id)
    .map(([id, { material, surface }]) => [id, pickMaterial(material, surface, Boolean(depthPixels))]));
  const target = new WebGLRenderTarget(width, height, { count: depthPixels ? 2 : 1 });
  const previousTarget = renderer.getRenderTarget();
  const background = scene.background;
  const onShaderError = renderer.debug.onShaderError;
  const gl = renderer.getContext();
  const dither = gl.isEnabled(gl.DITHER);
  function check(stage) {
    const error = gl.getError();
    if (gl.isContextLost() || error !== gl.NO_ERROR) throw new Error(`WebGL pick ${stage} failed (${error})`);
  }
  try {
    for (const { mesh, original, surface } of objects) {
      const variant = material => variants.get(key(material, surface));
      mesh.material = Array.isArray(original) ? original.map(variant) : variant(original);
    }
    renderer.debug.onShaderError = (context, program, vertex, fragment) => {
      throw new Error(context.getShaderInfoLog(vertex) || context.getShaderInfoLog(fragment) ||
                      context.getProgramInfoLog(program) || 'Pick shader failed');
    };
    scene.background = new Color(0);
    gl.disable(gl.DITHER);
    renderer.setRenderTarget(target);
    check('target');
    viewer.draw();
    check('draw');
    renderer.readRenderTargetPixels(target, 0, 0, width, height, pixels, 0, 0);
    check('ID read');
    if (depthPixels) {
      renderer.readRenderTargetPixels(target, 0, 0, width, height, depthPixels, 0, 1);
      check('depth read');
    }
  } finally {
    renderer.setRenderTarget(previousTarget);
    renderer.debug.onShaderError = onShaderError;
    if (dither) gl.enable(gl.DITHER);
    scene.background = background;
    for (const { mesh, original } of objects) mesh.material = original;
    for (const material of variants.values()) material.dispose();
    target.dispose();
  }
}

async function encodePlane(plane) {
  const compressed = new Blob([plane]).stream().pipeThrough(new CompressionStream('deflate'));
  const bytes = new Uint8Array(await new Response(compressed).arrayBuffer());
  let binary = '';
  for (let offset = 0; offset < bytes.length; offset += 32768) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 32768));
  }
  return btoa(binary);
}

export async function captureIds(viewer, width, height, pixels, withDepth = false) {
  const depthPixels = withDepth ? new Uint8Array(width * height * 4) : null;
  drawIds(viewer, width, height, pixels, depthPixels);
  const codes = new Uint8Array(width * height * 3);
  const depth = withDepth ? new Uint8Array(width * height * 4) : null;
  let slot = 0;
  for (let y = height - 1; y >= 0; y--) {
    const row = y * width * 4;
    for (let x = 0; x < width; x++, slot++) {
      const src = row + x * 4;
      codes[slot * 3] = pixels[src];
      codes[slot * 3 + 1] = pixels[src + 1];
      codes[slot * 3 + 2] = pixels[src + 2];
      if (depth && (pixels[src] || pixels[src + 1] || pixels[src + 2])) {
        depth.set(depthPixels.subarray(src, src + 4), slot * 4);
      }
    }
  }
  const result = { ids: await encodePlane(codes) };
  if (depth) {
    const camera = viewer.camera;
    result.depth = await encodePlane(depth);
    result.camera = {
      type: camera.isOrthographicCamera ? 'orthographic' : 'perspective',
      clip_m: [camera.near, camera.far],
      inverse_projection: camera.projectionMatrixInverse.elements,
      projection: camera.projectionMatrix.elements,
      camera_world: camera.matrixWorld.elements,
    };
  }
  return result;
}
