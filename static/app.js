import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { STLLoader } from 'three/addons/loaders/STLLoader.js';

const container = document.getElementById('canvasContainer');
const scene = new THREE.Scene();

const camera = new THREE.PerspectiveCamera(45, container.clientWidth / container.clientHeight, 0.01, 100000);
camera.position.set(120, 120, 120);

const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(container.clientWidth, container.clientHeight);
container.appendChild(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.08;

// Iluminación estilo estudio CAD
scene.add(new THREE.HemisphereLight(0xdbeafe, 0x1e293b, 0.85));
const dir1 = new THREE.DirectionalLight(0xffffff, 1.15);
dir1.position.set(1, 2, 1.5);
scene.add(dir1);
const dir2 = new THREE.DirectionalLight(0x93c5fd, 0.55);
dir2.position.set(-1.5, -1, -1);
scene.add(dir2);

// Grilla y ejes (Z-up visual rotado o Y-up estándar Three.js; adaptamos a Z-up como SketchUp/STL)
scene.up.set(0, 0, 1);
camera.up.set(0, 0, 1);

let gridHelper = new THREE.GridHelper(200, 20, 0x3b82f6, 0x262d3d);
gridHelper.rotation.x = Math.PI / 2;
scene.add(gridHelper);

const axesHelper = new THREE.AxesHelper(30);
scene.add(axesHelper);

let meshObject = null;
let wireObject = null;
let boundaryLines = null;
let nonManifoldLines = null;

let showWireframe = false;
let showXray = false;
let showErrors = true;
let viewingOriginal = false;
let hasModel = false;

const stlLoader = new STLLoader();

function animate() {
  requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);
}
animate();

window.addEventListener('resize', () => {
  const w = container.clientWidth;
  const h = container.clientHeight;
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  renderer.setSize(w, h);
});

// Helpers globales para los botones inline
window.val = (id) => document.getElementById(id).value;

function setLoading(active, text = 'Procesando geometría...') {
  const ov = document.getElementById('loadingOverlay');
  document.getElementById('loadingText').textContent = text;
  ov.classList.toggle('hidden', !active);
}

function addLog(msg, isError = false) {
  const list = document.getElementById('logList');
  const item = document.createElement('div');
  item.className = 'log-entry' + (isError ? ' err' : '');
  const time = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  item.textContent = `[${time}] ${msg}`;
  list.prepend(item);
}

function clearMeshObjects() {
  for (const obj of [meshObject, wireObject, boundaryLines, nonManifoldLines]) {
    if (obj) {
      scene.remove(obj);
      if (obj.geometry) obj.geometry.dispose();
      if (obj.material) obj.material.dispose();
    }
  }
  meshObject = wireObject = boundaryLines = nonManifoldLines = null;
}

function buildOverlayLines(flatCoords, colorHex) {
  if (!flatCoords || flatCoords.length === 0) return null;
  const geom = new THREE.BufferGeometry();
  geom.setAttribute('position', new THREE.Float32BufferAttribute(flatCoords, 3));
  const mat = new THREE.LineBasicMaterial({ color: colorHex, depthTest: false, transparent: true, opacity: 0.95 });
  const lines = new THREE.LineSegments(geom, mat);
  lines.renderOrder = 5;
  return lines;
}

async function loadViewportMesh(which = 'current', fitCamera = false) {
  const url = `/api/mesh/${which}.stl?t=${Date.now()}`;
  const resp = await fetch(url);
  if (!resp.ok) return;
  const buf = await resp.arrayBuffer();
  const geometry = stlLoader.parse(buf);
  geometry.computeVertexNormals();

  clearMeshObjects();

  const mat = new THREE.MeshStandardMaterial({
    color: viewingOriginal ? 0x94a3b8 : 0x60a5fa,
    roughness: 0.42,
    metalness: 0.12,
    side: THREE.DoubleSide,
    flatShading: true,
    transparent: showXray,
    opacity: showXray ? 0.42 : 1.0,
    depthWrite: !showXray,
  });

  meshObject = new THREE.Mesh(geometry, mat);
  scene.add(meshObject);

  const wireMat = new THREE.MeshBasicMaterial({
    color: 0x0f172a,
    wireframe: true,
    transparent: true,
    opacity: 0.35,
  });
  wireObject = new THREE.Mesh(geometry, wireMat);
  wireObject.visible = showWireframe;
  scene.add(wireObject);

  if (fitCamera) {
    window.resetCamera();
  }
}

function updateErrorOverlays(diag) {
  if (boundaryLines) { scene.remove(boundaryLines); boundaryLines.geometry.dispose(); boundaryLines = null; }
  if (nonManifoldLines) { scene.remove(nonManifoldLines); nonManifoldLines.geometry.dispose(); nonManifoldLines = null; }

  const ov = diag?.overlays;
  if (!ov) return;

  boundaryLines = buildOverlayLines(ov.boundary_segments, 0xff3b30);
  if (boundaryLines) {
    boundaryLines.visible = showErrors;
    scene.add(boundaryLines);
  }

  nonManifoldLines = buildOverlayLines(ov.non_manifold_segments, 0xffd60a);
  if (nonManifoldLines) {
    nonManifoldLines.visible = showErrors;
    scene.add(nonManifoldLines);
  }
}

function renderDiagnostics(d) {
  const banner = document.getElementById('diagStatus');
  if (d.watertight && d.non_manifold_edges === 0 && d.degenerate_faces === 0) {
    banner.className = 'status-banner status-ok';
    banner.textContent = '✅ Malla Estanca (Watertight & Manifold)';
  } else {
    banner.className = 'status-banner status-bad';
    banner.textContent = d.watertight ? '⚠️ Watertight con alertas' : '❌ Malla Abierta / Con Errores';
  }

  document.getElementById('dVerts').textContent = d.vertices.toLocaleString();
  document.getElementById('dFaces').textContent = d.faces.toLocaleString();
  document.getElementById('dComp').textContent = d.components;
  document.getElementById('dEuler').textContent = d.euler_number;

  const setErr = (id, val) => {
    const el = document.getElementById(id);
    el.textContent = val.toLocaleString();
    el.parentElement.classList.toggle('has-err', val > 0);
  };
  setErr('dBoundary', d.boundary_edges);
  setErr('dNonManifold', d.non_manifold_edges);
  setErr('dDegenerate', d.degenerate_faces);
  setErr('dDuplicate', d.duplicate_faces);

  document.getElementById('dDimX').textContent = d.dimensions[0];
  document.getElementById('dDimY').textContent = d.dimensions[1];
  document.getElementById('dDimZ').textContent = d.dimensions[2];
  document.getElementById('dArea').textContent = d.area;
  document.getElementById('dVol').textContent = d.volume !== null ? d.volume : 'No cerrada';

  updateErrorOverlays(d);
}

function updateHistoryButtons(canUndo, canRedo) {
  document.getElementById('btnUndo').disabled = !canUndo;
  document.getElementById('btnRedo').disabled = !canRedo;
  document.getElementById('btnReset').disabled = !hasModel;
  document.getElementById('btnCompare').disabled = !hasModel;
  document.getElementById('btnExport').disabled = !hasModel;
}

window.resetCamera = () => {
  if (!meshObject) return;
  const box = new THREE.Box3().setFromObject(meshObject);
  const center = box.getCenter(new THREE.Vector3());
  const size = box.getSize(new THREE.Vector3());
  const maxDim = Math.max(size.x, size.y, size.z, 1);

  controls.target.copy(center);
  camera.position.set(center.x + maxDim * 1.25, center.y - maxDim * 1.25, center.z + maxDim * 0.9);
  camera.near = Math.max(0.001, maxDim * 0.001);
  camera.far = maxDim * 100;
  camera.updateProjectionMatrix();
  controls.update();

  // Ajustar grilla al tamaño del modelo
  scene.remove(gridHelper);
  const gSize = Math.pow(10, Math.ceil(Math.log10(maxDim * 2)));
  gridHelper = new THREE.GridHelper(gSize, 20, 0x3b82f6, 0x262d3d);
  gridHelper.rotation.x = Math.PI / 2;
  gridHelper.position.set(center.x, center.y, box.min.z);
  scene.add(gridHelper);
};

window.toggleWireframe = () => {
  showWireframe = !showWireframe;
  document.getElementById('btnWire').classList.toggle('active', showWireframe);
  if (wireObject) wireObject.visible = showWireframe;
};

window.toggleXray = () => {
  showXray = !showXray;
  document.getElementById('btnXray').classList.toggle('active', showXray);
  if (meshObject) {
    meshObject.material.transparent = showXray;
    meshObject.material.opacity = showXray ? 0.42 : 1.0;
    meshObject.material.depthWrite = !showXray;
    meshObject.material.needsUpdate = true;
  }
};

window.toggleErrorOverlays = () => {
  showErrors = !showErrors;
  document.getElementById('btnErrors').classList.toggle('active', showErrors);
  if (boundaryLines) boundaryLines.visible = showErrors;
  if (nonManifoldLines) nonManifoldLines.visible = showErrors;
};

window.setShading = () => {
  if (meshObject) {
    meshObject.material.flatShading = !meshObject.material.flatShading;
    meshObject.material.needsUpdate = true;
  }
};

window.toggleCompare = async () => {
  if (!hasModel) return;
  viewingOriginal = !viewingOriginal;
  const btn = document.getElementById('btnCompare');
  btn.classList.toggle('active', viewingOriginal);
  btn.textContent = viewingOriginal ? '👁️ Viendo: ORIGINAL' : '👁️ Viendo: Reparado';
  const which = viewingOriginal ? 'original' : 'current';
  setLoading(true, 'Cargando vista...');
  try {
    await loadViewportMesh(which, false);
    const r = await fetch(`/api/diagnose?which=${which}`);
    const data = await r.json();
    if (data.diagnostics) renderDiagnostics(data.diagnostics);
  } finally {
    setLoading(false);
  }
};

async function handleFileUpload(file) {
  if (!file) return;
  setLoading(true, `Cargando ${file.name}...`);
  try {
    const fd = new FormData();
    fd.append('file', file);
    const resp = await fetch('/api/upload', { method: 'POST', body: fd });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || 'Error al cargar');

    hasModel = true;
    viewingOriginal = false;
    document.getElementById('btnCompare').textContent = '👁️ Viendo: Reparado';
    document.getElementById('btnCompare').classList.remove('active');
    document.getElementById('emptyState').style.display = 'none';
    document.getElementById('fileNameBadge').textContent = data.filename;

    await loadViewportMesh('current', true);
    renderDiagnostics(data.diagnostics);
    updateHistoryButtons(data.can_undo, data.can_redo);
    (data.logs || []).forEach((m) => addLog(m));
  } catch (err) {
    addLog(err.message, true);
    alert(err.message);
  } finally {
    setLoading(false);
  }
}

window.applyOp = async (op, params = {}) => {
  if (!hasModel) {
    alert('Primero cargá un modelo 3D.');
    return;
  }
  viewingOriginal = false;
  document.getElementById('btnCompare').textContent = '👁️ Viendo: Reparado';
  document.getElementById('btnCompare').classList.remove('active');

  setLoading(true, `Aplicando ${op}...`);
  try {
    const resp = await fetch('/api/apply', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ op, params }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || 'Error aplicando operación');

    await loadViewportMesh('current', false);
    renderDiagnostics(data.diagnostics);
    updateHistoryButtons(data.can_undo, data.can_redo);
    (data.logs || []).forEach((m) => addLog(m));
  } catch (err) {
    addLog(err.message, true);
    alert(err.message);
  } finally {
    setLoading(false);
  }
};

window.historyAction = async (action) => {
  if (!hasModel) return;
  setLoading(true, 'Actualizando historial...');
  try {
    const resp = await fetch(`/api/${action}`, { method: 'POST' });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || 'Error');
    viewingOriginal = false;
    await loadViewportMesh('current', false);
    renderDiagnostics(data.diagnostics);
    updateHistoryButtons(data.can_undo, data.can_redo);
    (data.logs || []).forEach((m) => addLog(m));
  } catch (err) {
    addLog(err.message, true);
  } finally {
    setLoading(false);
  }
};

document.getElementById('fileInput').addEventListener('change', (e) => {
  handleFileUpload(e.target.files[0]);
});

document.getElementById('btnExport').addEventListener('click', () => {
  const fmt = document.getElementById('exportFormat').value;
  window.location.href = `/api/export?format=${fmt}`;
});

// Drag & Drop en el viewport
const dropZone = document.getElementById('dropZone');
dropZone.addEventListener('dragover', (e) => { e.preventDefault(); });
dropZone.addEventListener('drop', (e) => {
  e.preventDefault();
  if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
    handleFileUpload(e.dataTransfer.files[0]);
  }
});
