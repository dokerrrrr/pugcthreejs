import { Color, InstancedBufferAttribute, NoBlending, WebGLRenderTarget } from 'three';

const TERRAIN = 1;
const WATER = 2;
const FIRST_PLACEMENT = 3;
const entryPoint = /\bvoid main\s*\(\s*\)/;

function pickMaterial(source, surface) {
  const material = source.clone();
  material.blending = NoBlending;
  material.customProgramCacheKey = () => `pick-${surface}:${source.customProgramCacheKey()}`;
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
      ${shader.fragmentShader.replace(entryPoint, 'void pugcFragment()')}
      void main() {
        pugcFragment();
        if (gl_FragColor.a <= 0.0) discard;
        uint id = uint(pugcSurfaceId);
        gl_FragColor = vec4(float(id & 255u), float((id >> 8u) & 255u),
                            float((id >> 16u) & 255u), 255.0) / 255.0;
      }
    `;
  };
  return material;
}

function pickObjects(viewer) {
  const ids = new Map(viewer.manifest.instances.map(({ id }, index) => [id, index + FIRST_PLACEMENT]));
  const objects = [];
  for (const { mesh, items } of viewer.meshes.values()) {
    let attribute = mesh.geometry.getAttribute('pugcPickId');
    if (attribute?.count !== items.length) {
      attribute = new InstancedBufferAttribute(new Float32Array(items.length), 1);
      mesh.geometry.setAttribute('pugcPickId', attribute);
    }
    items.forEach(({ id }, index) => attribute.setX(index, ids.get(id)));
    attribute.needsUpdate = true;
    objects.push({ mesh, surface: 0, original: mesh.material });
  }
  viewer.environment?.traverse(mesh => {
    if (mesh.material) objects.push({ mesh, surface: mesh === viewer.water ? WATER : TERRAIN, original: mesh.material });
  });
  return objects;
}

function drawIds(viewer, width, height, pixels) {
  const { renderer, scene } = viewer;
  const objects = pickObjects(viewer);
  const key = (material, surface) => `${material.id}:${surface}`;
  const sources = new Map();
  for (const { original, surface } of objects) {
    for (const material of [original].flat()) sources.set(key(material, surface), { material, surface });
  }
  // Three sorts opaque draws by material ID. Preserve that order for equal-depth fragments.
  const variants = new Map([...sources].sort((a, b) => a[1].material.id - b[1].material.id)
    .map(([id, { material, surface }]) => [id, pickMaterial(material, surface)]));
  const target = new WebGLRenderTarget(width, height);
  const previousTarget = renderer.getRenderTarget();
  const background = scene.background;
  const onShaderError = renderer.debug.onShaderError;
  const gl = renderer.getContext();
  const dither = gl.isEnabled(gl.DITHER);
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
    viewer.draw();
    renderer.readRenderTargetPixels(target, 0, 0, width, height, pixels);
    if (gl.isContextLost() || gl.getError() !== gl.NO_ERROR) throw new Error('WebGL pixel index capture failed');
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

export async function captureIds(viewer, width, height, pixels) {
  drawIds(viewer, width, height, pixels);
  const codes = new Uint8Array(width * height * 3);
  let dst = 0;
  for (let y = height - 1; y >= 0; y--) {
    const row = y * width * 4;
    for (let x = 0; x < width; x++) {
      const src = row + x * 4;
      codes[dst++] = pixels[src];
      codes[dst++] = pixels[src + 1];
      codes[dst++] = pixels[src + 2];
    }
  }
  const compressed = new Blob([codes]).stream().pipeThrough(new CompressionStream('deflate'));
  const bytes = new Uint8Array(await new Response(compressed).arrayBuffer());
  let binary = '';
  for (let offset = 0; offset < bytes.length; offset += 32768) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 32768));
  }
  return btoa(binary);
}
