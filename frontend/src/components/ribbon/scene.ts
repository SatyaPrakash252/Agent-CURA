import {
  BufferAttribute,
  BufferGeometry,
  Color,
  DoubleSide,
  Mesh,
  MeshBasicMaterial,
  OrthographicCamera,
  Scene,
  WebGLRenderer,
} from 'three';

export interface RibbonWordSample {
  w: string;
  start: number;
  end: number;
  speaker: string;
}

export interface RibbonSceneCallbacks {
  onReady?: () => void;
  onContextLost?: (canRetry: boolean) => void;
  onProgressRender?: (progress: number) => void;
}

export interface RibbonSceneHandle {
  setProgress: (value: number, fromScroll?: boolean) => void;
  setVisible: (visible: boolean) => void;
  dispose: () => void;
}

const TUBULAR_SEGMENTS = 512;
const RADIAL_SEGMENTS = 8;
const MAX_TILT_RAD = (12 * Math.PI) / 180;
const LANE_CENTERS_Y = [1.08, 0.36, -0.36, -1.08] as const;

// 8-point rectangular cross-section profile (thin tape with beveled edges)
const PROFILE: ReadonlyArray<readonly [number, number]> = [
  [1.0, 0.28],
  [1.0, -0.28],
  [0.42, -1.0],
  [-0.42, -1.0],
  [-1.0, -0.28],
  [-1.0, 0.28],
  [-0.42, 1.0],
  [0.42, 1.0],
];

function sampleSpeechWord(words: RibbonWordSample[], sec: number) {
  let lo = 0;
  let hi = words.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (words[mid].start <= sec) lo = mid;
    else hi = mid - 1;
  }
  const word = words[lo];
  const inWord = sec >= word.start && sec <= word.end;
  return { word, idx: lo, inWord };
}

const LANE_SIZE = TUBULAR_SEGMENTS / 4; // 128 segments per lane (0..512)

function computeAct2Pose(i: number) {
  const lane = Math.min(3, Math.floor(i / LANE_SIZE));
  const local = i - lane * LANE_SIZE;
  const xStart = lane % 2 === 0 ? -3.55 : 3.35;
  const xEnd = lane % 2 === 0 ? 3.35 : -3.55;

  // Reserve rings around each lane boundary so caps render flat and jumps have zero area
  if (lane > 0 && local === 0) {
    return { bx: xStart, by: LANE_CENTERS_Y[lane], halfW2: 0, halfH2: 0 };
  }
  if (lane > 0 && local === 1) {
    return { bx: xStart, by: LANE_CENTERS_Y[lane], halfW2: 0.025, halfH2: 0.115 };
  }
  if (lane < 3 && local === LANE_SIZE - 1) {
    return { bx: xEnd, by: LANE_CENTERS_Y[lane], halfW2: 0, halfH2: 0 };
  }
  if (lane < 3 && local === LANE_SIZE - 2) {
    return { bx: xEnd, by: LANE_CENTERS_Y[lane], halfW2: 0.025, halfH2: 0.115 };
  }

  const minIdx = lane > 0 ? 1 : 0;
  const maxIdx = lane < 3 ? LANE_SIZE - 2 : LANE_SIZE;
  const u = Math.min(1, Math.max(0, (local - minIdx) / Math.max(1, maxIdx - minIdx)));
  return {
    bx: xStart + u * (xEnd - xStart),
    by: LANE_CENTERS_Y[lane],
    halfW2: 0.025,
    halfH2: 0.115,
  };
}

function buildRibbonGeometry(words: RibbonWordSample[], durationSeconds: number): BufferGeometry {
  const ringCount = TUBULAR_SEGMENTS + 1;
  const vertexCount = ringCount * RADIAL_SEGMENTS;
  const posA = new Float32Array(vertexCount * 3);
  const colA = new Float32Array(vertexCount * 3);
  const posB = new Float32Array(vertexCount * 3);
  const colB = new Float32Array(vertexCount * 3);

  const ink = new Color('#131614');
  const ink70 = new Color('#3B403D');
  const ink55 = new Color('#5C625E');
  const tmpColor = new Color();
  const duration = Math.max(durationSeconds, 1);

  for (let i = 0; i < ringCount; i++) {
    const t = i / TUBULAR_SEGMENTS;
    const sec = t * duration;
    const { word, idx, inWord } = sampleSpeechWord(words, sec);
    const wordDur = Math.max(0.08, word.end - word.start);
    const isDoctor = word.speaker === 'Doctor';

    // Act 1 spine: unstructured speech trajectory weighted by word timing and speaker
    const ax = -3.55 + t * 7.1;
    const amp = Math.min(1.15, 0.28 + wordDur * 1.35);
    const ay = (isDoctor ? 1 : -1) * amp * Math.sin(idx * 0.55 + t * Math.PI * 5);
    const az =
      Math.cos(idx * 0.42 + t * Math.PI * 6) * 0.85 + (isDoctor ? 0.35 : -0.35);
    const burstScale = inWord ? Math.min(1.4, 0.65 + wordDur * 1.2) : 0.14;
    const halfW1 = 0.032 * burstScale;
    const halfH1 = 0.13 * burstScale;

    // Depth cue without scene lighting: foreground near camera reads darkest
    const depthMix = Math.min(1, Math.max(0, (1.2 - az) / 2.4));

    // Act 2 spine: 4 parallel horizontal SOAP bars with boustrophedon pinched turns
    const { bx, by, halfW2, halfH2 } = computeAct2Pose(i);

    for (let j = 0; j < RADIAL_SEGMENTS; j++) {
      const [pu, pv] = PROFILE[j];
      const base = (i * RADIAL_SEGMENTS + j) * 3;
      const isEdgeFace = j % 4 === 0 || j % 4 === 1;

      // Act 1 rectangle rotated slightly around Z to reveal 3D thickness under drag
      posA[base] = ax + pu * halfW1 * 0.25;
      posA[base + 1] = ay + pv * halfH1;
      posA[base + 2] = az + pu * halfW1;

      tmpColor.copy(ink).lerp(ink55, depthMix * 0.85);
      if (isEdgeFace) tmpColor.lerp(ink70, 0.35);
      colA[base] = tmpColor.r;
      colA[base + 1] = tmpColor.g;
      colA[base + 2] = tmpColor.b;

      // Act 2 clean horizontal ruled bars
      posB[base] = bx;
      posB[base + 1] = by + pv * halfH2;
      posB[base + 2] = pu * halfW2;

      tmpColor.copy(isEdgeFace ? ink70 : ink);
      colB[base] = tmpColor.r;
      colB[base + 1] = tmpColor.g;
      colB[base + 2] = tmpColor.b;
    }
  }

  const indices: number[] = [];
  for (let i = 0; i < TUBULAR_SEGMENTS; i++) {
    const aRing = i * RADIAL_SEGMENTS;
    const bRing = (i + 1) * RADIAL_SEGMENTS;
    for (let j = 0; j < RADIAL_SEGMENTS; j++) {
      const nextJ = (j + 1) % RADIAL_SEGMENTS;
      const v0 = aRing + j;
      const v1 = aRing + nextJ;
      const v2 = bRing + nextJ;
      const v3 = bRing + j;
      indices.push(v0, v3, v1, v1, v3, v2);
    }
  }

  const geometry = new BufferGeometry();
  geometry.setIndex(indices);
  geometry.setAttribute('position', new BufferAttribute(posA, 3));
  geometry.setAttribute('color', new BufferAttribute(colA, 3));
  geometry.setAttribute('aTarget', new BufferAttribute(posB, 3));
  geometry.setAttribute('aTargetColor', new BufferAttribute(colB, 3));
  geometry.computeBoundingSphere();
  return geometry;
}

export function mountRibbonScene(
  container: HTMLElement,
  words: RibbonWordSample[],
  durationSeconds: number,
  callbacks: RibbonSceneCallbacks = {}
): RibbonSceneHandle {
  const isCoarse = window.matchMedia('(pointer: coarse)').matches;
  const deviceMemory = (navigator as Navigator & { deviceMemory?: number }).deviceMemory;
  const maxDpr = typeof deviceMemory === 'number' && deviceMemory >= 8 ? 2 : 1.5;
  const fullDpr = Math.min(window.devicePixelRatio || 1, maxDpr);

  const renderer = new WebGLRenderer({
    antialias: !isCoarse,
    powerPreference: 'default',
    alpha: false,
  });
  renderer.setPixelRatio(fullDpr);
  renderer.setClearColor('#F4F3EF', 1);

  const canvas = renderer.domElement;
  canvas.setAttribute('aria-hidden', 'true');
  canvas.style.width = '100%';
  canvas.style.height = '100%';
  canvas.style.display = 'block';
  canvas.style.touchAction = 'pan-y';
  container.appendChild(canvas);

  const scene = new Scene();
  const camera = new OrthographicCamera(-5, 5, 2, -2, 0.1, 30);
  camera.position.set(0, 0, 10);

  const uniforms = { uProgress: { value: 0 } };
  const material = new MeshBasicMaterial({ vertexColors: true, side: DoubleSide });
  material.onBeforeCompile = (shader) => {
    shader.uniforms.uProgress = uniforms.uProgress;
    shader.vertexShader = shader.vertexShader
      .replace(
        '#include <common>',
        '#include <common>\nattribute vec3 aTarget;\nattribute vec3 aTargetColor;\nuniform float uProgress;'
      )
      .replace(
        '#include <color_vertex>',
        '#include <color_vertex>\n#ifdef USE_COLOR\n  vColor.rgb = mix( color.rgb, aTargetColor, uProgress );\n#endif'
      )
      .replace(
        '#include <begin_vertex>',
        '#include <begin_vertex>\ntransformed = mix( position, aTarget, uProgress );'
      );
  };

  const geometry = buildRibbonGeometry(words, durationSeconds);
  const mesh = new Mesh(geometry, material);
  scene.add(mesh);

  let width = 1200;
  let height = 480;
  let isVisible = true;
  let isDisposed = false;
  let isHalfRes = false;
  let scrollRestoreTimer: number | null = null;
  let contextLossCount = 0;

  // Damped spring state for pointer drag tilt (±12°) and target uProgress
  let targetProgress = 0;
  let targetRx = 0;
  let targetRy = 0;
  let vx = 0;
  let vy = 0;
  let vp = 0;
  let dragging = false;
  let dragStartX = 0;
  let dragStartY = 0;
  let baseRx = 0;
  let baseRy = 0;
  let loopActive = false;

  const updateCameraBounds = (w: number, h: number) => {
    const aspect = Math.max(0.5, w / Math.max(h, 1));
    let halfH = 2.0;
    let halfW = halfH * aspect;
    if (halfW < 5.0) {
      halfW = 5.0;
      halfH = halfW / aspect;
    }
    camera.left = -halfW;
    camera.right = halfW;
    camera.top = halfH;
    camera.bottom = -halfH;
    camera.updateProjectionMatrix();
  };

  const applySize = (dpr: number) => {
    renderer.setPixelRatio(dpr);
    renderer.setSize(width, height, false);
    updateCameraBounds(width, height);
  };

  const renderOnce = () => {
    if (isDisposed || !isVisible || document.hidden) return;
    renderer.render(scene, camera);
    callbacks.onProgressRender?.(uniforms.uProgress.value);
  };

  const stopLoop = () => {
    if (!loopActive) return;
    loopActive = false;
    renderer.setAnimationLoop(null);
  };

  const tick = () => {
    if (isDisposed || !isVisible || document.hidden) {
      stopLoop();
      return;
    }
    const dx = targetRx - mesh.rotation.x;
    const dy = targetRy - mesh.rotation.y;
    const dp = targetProgress - uniforms.uProgress.value;
    vx = (vx + dx * 0.18) * 0.72;
    vy = (vy + dy * 0.18) * 0.72;
    vp = (vp + dp * 0.24) * 0.7;

    mesh.rotation.x += vx;
    mesh.rotation.y += vy;
    uniforms.uProgress.value = Math.min(1, Math.max(0, uniforms.uProgress.value + vp));
    renderOnce();

    const settled =
      !dragging &&
      Math.abs(dx) < 0.0005 &&
      Math.abs(dy) < 0.0005 &&
      Math.abs(dp) < 0.0005 &&
      Math.abs(vx) < 0.0005 &&
      Math.abs(vy) < 0.0005 &&
      Math.abs(vp) < 0.0005;

    if (settled) {
      mesh.rotation.set(targetRx, targetRy, 0);
      uniforms.uProgress.value = targetProgress;
      renderOnce();
      stopLoop();
    }
  };

  const ensureLoop = () => {
    if (isDisposed || !isVisible || document.hidden || loopActive) return;
    loopActive = true;
    renderer.setAnimationLoop(tick);
  };

  const resizeObserver = new ResizeObserver((entries) => {
    const rect = entries[0]?.contentRect;
    if (!rect || rect.width === 0 || rect.height === 0) return;
    width = Math.round(rect.width);
    height = Math.round(rect.height);
    applySize(isHalfRes ? fullDpr * 0.5 : fullDpr);
    renderOnce();
  });
  resizeObserver.observe(container);

  // Initial measure & paint
  const rect = container.getBoundingClientRect();
  if (rect.width > 0 && rect.height > 0) {
    width = Math.round(rect.width);
    height = Math.round(rect.height);
  }
  applySize(fullDpr);
  renderOnce();
  callbacks.onReady?.();

  // Desktop pointer drag (±12° tilt on X/Y); skipped on coarse touch devices
  const onPointerDown = (e: PointerEvent) => {
    if (isCoarse || e.button !== 0) return;
    dragging = true;
    dragStartX = e.clientX;
    dragStartY = e.clientY;
    baseRx = targetRx;
    baseRy = targetRy;
    canvas.setPointerCapture?.(e.pointerId);
    ensureLoop();
  };

  const onPointerMove = (e: PointerEvent) => {
    if (!dragging) return;
    const dx = (e.clientX - dragStartX) / Math.max(width, 1);
    const dy = (e.clientY - dragStartY) / Math.max(height, 1);
    targetRy = Math.max(-MAX_TILT_RAD, Math.min(MAX_TILT_RAD, baseRy + dx * MAX_TILT_RAD * 2.2));
    targetRx = Math.max(-MAX_TILT_RAD, Math.min(MAX_TILT_RAD, baseRx + dy * MAX_TILT_RAD * 2.2));
  };

  const onPointerEnd = () => {
    if (!dragging) return;
    dragging = false;
    // Gently relax back toward zero tilt with damped spring
    targetRx = 0;
    targetRy = 0;
    ensureLoop();
  };

  if (!isCoarse) {
    canvas.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerEnd);
    window.addEventListener('pointercancel', onPointerEnd);
  }

  const onVisibilityChange = () => {
    if (document.hidden) stopLoop();
    else if (isVisible) renderOnce();
  };
  document.addEventListener('visibilitychange', onVisibilityChange);

  const onContextLost = (e: Event) => {
    e.preventDefault();
    contextLossCount += 1;
    stopLoop();
    callbacks.onContextLost?.(contextLossCount <= 1);
  };
  const onContextRestored = () => {
    if (contextLossCount <= 1 && !isDisposed) {
      applySize(fullDpr);
      renderOnce();
      callbacks.onReady?.();
    }
  };
  canvas.addEventListener('webglcontextlost', onContextLost);
  canvas.addEventListener('webglcontextrestored', onContextRestored);

  return {
    setProgress: (value: number, fromScroll = false) => {
      const clamped = Math.min(1, Math.max(0, value));
      targetProgress = clamped;

      if (fromScroll) {
        if (!isHalfRes) {
          isHalfRes = true;
          applySize(fullDpr * 0.5);
        }
        if (scrollRestoreTimer !== null) window.clearTimeout(scrollRestoreTimer);
        scrollRestoreTimer = window.setTimeout(() => {
          scrollRestoreTimer = null;
          if (!isDisposed) {
            isHalfRes = false;
            applySize(fullDpr);
            renderOnce();
          }
        }, 150);
      }

      if (fromScroll) {
        // Immediate shader update on scroll with zero JS vertex work
        uniforms.uProgress.value = clamped;
        renderOnce();
      } else {
        ensureLoop();
      }
    },
    setVisible: (visible: boolean) => {
      isVisible = visible;
      if (!visible) stopLoop();
      else renderOnce();
    },
    dispose: () => {
      isDisposed = true;
      stopLoop();
      if (scrollRestoreTimer !== null) window.clearTimeout(scrollRestoreTimer);
      resizeObserver.disconnect();
      document.removeEventListener('visibilitychange', onVisibilityChange);
      if (!isCoarse) {
        canvas.removeEventListener('pointerdown', onPointerDown);
        window.removeEventListener('pointermove', onPointerMove);
        window.removeEventListener('pointerup', onPointerEnd);
        window.removeEventListener('pointercancel', onPointerEnd);
      }
      canvas.removeEventListener('webglcontextlost', onContextLost);
      canvas.removeEventListener('webglcontextrestored', onContextRestored);
      geometry.dispose();
      material.dispose();
      renderer.dispose();
      if (canvas.parentElement === container) {
        container.removeChild(canvas);
      }
    },
  };
}
