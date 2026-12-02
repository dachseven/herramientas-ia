import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { STLLoader } from 'three/addons/loaders/STLLoader.js';

const container = document.getElementById('canvasContainer');
const scene = new THREE.Scene();
scene.up.set(0, 0, 1);

const camera = new THREE.PerspectiveCamera(45, container.clientWidth / container.clientHeight, 0.01, 100000);
camera.up.set(0, 0, 1);
camera.position.set(15, 15, 15);

const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(container.clientWidth, container.clientHeight);
container.appendChild(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;

scene.add(new THREE.HemisphereLight(0xdbeafe, 0x1e293b, 0.9));
const d1 = new THREE.DirectionalLight(0xffffff, 1.15);
d1.position.set(1, 2, 1.5);
scene.add(d1);

let gridHelper = new THREE.GridHelper(50, 20, 0x3b82f6, 0x262d3d);
gridHelper.rotation.x = Math.PI / 2;
scene.add(gridHelper);
scene.add(new THREE.AxesHelper(5));

let meshObj = null, wireObj = null, bLines = null, nmLines = null;
let showWire = false, showXray = false, showErrors = true, viewingOriginal = false, hasModel = false;
const loader = new STLLoader();

(function loop() {
  requestAnimationFrame(loop);
  controls.update();
  renderer.render(scene, camera);
})();

window.addEventListener('resize', () => {
  camera.aspect = container.clientWidth / container.clientHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(container.clientWidth, container.clientHeight);
});

function setLoading(on, txt = 'Procesando .SKP en Blender...') {
  document.getElementById('loadingText').textContent = txt;
  document.getElementById('loadingOverlay').classList.toggle('hidden', !on);
}

function addLog(msg, err = false) {
  const el = document.createElement('div');
  el.className = 'log-entry' + (err ? ' err' : '');
  el.textContent = `[${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}] ${msg}`;
  document.getElementById('logList').prepend(el);
}

function clearScene() {
  for (const o of [meshObj, wireObj, bLines, nmLines]) {
    if (o) { scene.remove(o); o.geometry?.dispose(); o.material?.dispose(); }
  }
  meshObj = wireObj = bLines = nmLines = null;
}

function mkLines(coords, color) {
  if (!coords || !coords.length) return null;
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(coords, 3));
  const l = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color, depthTest: false }));
  l.renderOrder = 5;
  return l;
}

async function loadMesh(which = 'current', fit = false) {
  const r = await fetch(`/api/mesh/${which}.stl?t=${Date.now()}`);
  if (!r.ok) return;
  const geom = loader.parse(await r.arrayBuffer());
  geom.computeVertexNormals();
  clearScene();

  meshObj = new THREE.Mesh(geom, new THREE.MeshStandardMaterial({
    color: viewingOriginal ? 0x94a3b8 : 0x60a5fa,
    roughness: 0.4, metalness: 0.1, side: THREE.DoubleSide, flatShading: true,
    transparent: showXray, opacity: showXray ? 0.4 : 1.0, depthWrite: !showXray,
  }));
  scene.add(meshObj);

  wireObj = new THREE.Mesh(geom, new THREE.MeshBasicMaterial({ color: 0x0f172a, wireframe: true, transparent: true, opacity: 0.35 }));
  wireObj.visible = showWire;
  scene.add(wireObj);

  if (fit) window.resetCamera();
}

function renderDiag(d) {
  const banner = document.getElementById('diagStatus');
  if (d.is_solid) {
    banner.className = 'status-banner status-ok';
    banner.textContent = '✅ SKP Sólido y Limpio';
  } else {
    banner.className = 'status-banner status-bad';
    banner.textContent = '⚠️ Con bordes abiertos o non-manifold';
  }
  document.getElementById('dObjs').textContent = d.objects;
  document.getElementById('dVerts').textContent = d.vertices.toLocaleString();
  document.getElementById('dFaces').textContent = d.faces.toLocaleString();
  const bEl = document.getElementById('dBoundary');
  bEl.textContent = d.boundary_edges;
  bEl.parentElement.classList.toggle('has-err', d.boundary_edges > 0);
  const nEl = document.getElementById('dNonManifold');
  nEl.textContent = d.non_manifold_edges;
  nEl.parentElement.classList.toggle('has-err', d.non_manifold_edges > 0);

  document.getElementById('dDimX').textContent = `${d.dimensions_m[0]} m`;
  document.getElementById('dDimY').textContent = `${d.dimensions_m[1]} m`;
  document.getElementById('dDimZ').textContent = `${d.dimensions_m[2]} m`;

  if (bLines) { scene.remove(bLines); bLines.geometry.dispose(); bLines = null; }
  if (nmLines) { scene.remove(nmLines); nmLines.geometry.dispose(); nmLines = null; }
  bLines = mkLines(d.overlays?.boundary_segments, 0xff3b30);
  if (bLines) { bLines.visible = showErrors; scene.add(bLines); }
  nmLines = mkLines(d.overlays?.non_manifold_segments, 0xffd60a);
  if (nmLines) { nmLines.visible = showErrors; scene.add(nmLines); }
}

function updateBtns(u, r) {
  document.getElementById('btnUndo').disabled = !u;
  document.getElementById('btnRedo').disabled = !r;
  document.getElementById('btnCompare').disabled = !hasModel;
  document.getElementById('btnExport').disabled = !hasModel;
}

window.resetCamera = () => {
  if (!meshObj) return;
  const box = new THREE.Box3().setFromObject(meshObj);
  const c = box.getCenter(new THREE.Vector3());
  const s = box.getSize(new THREE.Vector3());
  const m = Math.max(s.x, s.y, s.z, 1);
  controls.target.copy(c);
  camera.position.set(c.x + m * 1.3, c.y - m * 1.3, c.z + m * 0.9);
  camera.near = Math.max(0.001, m * 0.001);
  camera.far = m * 100;
  camera.updateProjectionMatrix();
  controls.update();
};

window.toggleWireframe = () => {
  showWire = !showWire;
  document.getElementById('btnWire').classList.toggle('active', showWire);
  if (wireObj) wireObj.visible = showWire;
};
window.toggleXray = () => {
  showXray = !showXray;
  document.getElementById('btnXray').classList.toggle('active', showXray);
  if (meshObj) {
    meshObj.material.transparent = showXray;
    meshObj.material.opacity = showXray ? 0.4 : 1.0;
    meshObj.material.depthWrite = !showXray;
    meshObj.material.needsUpdate = true;
  }
};
window.toggleErrorOverlays = () => {
  showErrors = !showErrors;
  document.getElementById('btnErrors').classList.toggle('active', showErrors);
  if (bLines) bLines.visible = showErrors;
  if (nmLines) nmLines.visible = showErrors;
};

window.toggleCompare = async () => {
  if (!hasModel) return;
  viewingOriginal = !viewingOriginal;
  const btn = document.getElementById('btnCompare');
  btn.classList.toggle('active', viewingOriginal);
  btn.textContent = viewingOriginal ? '👁️ Viendo: ORIGINAL' : '👁️ Viendo: Reparado';
  const w = viewingOriginal ? 'original' : 'current';
  await loadMesh(w, false);
  const res = await fetch(`/api/diagnose?which=${w}`);
  const data = await res.json();
  if (data.diagnostics) renderDiag(data.diagnostics);
};

async function uploadFile(file) {
  if (!file) return;
  setLoading(true, `Importando ${file.name} con Blender...`);
  try {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch('/api/upload', { method: 'POST', body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Error cargando SKP');
    hasModel = true;
    viewingOriginal = false;
    document.getElementById('emptyState').style.display = 'none';
    document.getElementById('fileNameBadge').textContent = data.filename;
    await loadMesh('current', true);
    renderDiag(data.diagnostics);
    updateBtns(data.can_undo, data.can_redo);
    (data.logs || []).forEach((m) => addLog(m));
  } catch (e) {
    addLog(e.message, true);
    alert(e.message);
  } finally {
    setLoading(false);
  }
}

function getFormParams() {
  return {
    weld_mm: document.getElementById('pWeldOn').checked ? +document.getElementById('pWeldMm').value : 0,
    straighten: document.getElementById('pStraighten').checked,
    angle_deg: +document.getElementById('pAngleDeg').value,
    snap_mm: +document.getElementById('pSnapMm').value,
    dissolve_coplanar: document.getElementById('pDissolve').checked,
    dissolve_deg: +document.getElementById('pDissolveDeg').value,
    delete_loose: document.getElementById('pLoose').checked,
    fix_normals: document.getElementById('pNormals').checked,
    fill_holes: document.getElementById('pHoles').checked,
    hole_sides: +document.getElementById('pHoleSides').value,
    merge_all_objects: document.getElementById('pMergeObjs').checked,
  };
}

window.applyCustomRepair = async () => {
  if (!hasModel) return alert('Primero cargá un .SKP');
  setLoading(true, 'Reparando geometría técnica del .SKP...');
  try {
    const res = await fetch('/api/repair', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(getFormParams()),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Error reparando SKP');
    viewingOriginal = false;
    document.getElementById('btnCompare').textContent = '👁️ Viendo: Reparado';
    document.getElementById('btnCompare').classList.remove('active');
    await loadMesh('current', false);
    renderDiag(data.diagnostics);
    updateBtns(data.can_undo, data.can_redo);
    (data.logs || []).forEach((m) => addLog(m));
  } catch (e) {
    addLog(e.message, true);
    alert(e.message);
  } finally {
    setLoading(false);
  }
};

window.runPreset = (preset) => {
  document.getElementById('pWeldOn').checked = true;
  document.getElementById('pWeldMm').value = preset === 'solid_merged' ? '1.0' : '0.5';
  document.getElementById('pStraighten').checked = true;
  document.getElementById('pDissolve').checked = true;
  document.getElementById('pLoose').checked = true;
  document.getElementById('pNormals').checked = true;
  document.getElementById('pHoles').checked = true;
  document.getElementById('pMergeObjs').checked = (preset === 'solid_merged');
  window.applyCustomRepair();
};

window.historyAction = async (act) => {
  const res = await fetch(`/api/${act}`, { method: 'POST' });
  const data = await res.json();
  if (!res.ok) return;
  await loadMesh('current', false);
  renderDiag(data.diagnostics);
  updateBtns(data.can_undo, data.can_redo);
  (data.logs || []).forEach((m) => addLog(m));
};

document.getElementById('fileInput').addEventListener('change', (e) => uploadFile(e.target.files[0]));
document.getElementById('btnExport').addEventListener('click', () => {
  window.location.href = `/api/export?format=${document.getElementById('exportFormat').value}`;
});
const dz = document.getElementById('dropZone');
dz.addEventListener('dragover', (e) => e.preventDefault());
dz.addEventListener('drop', (e) => {
  e.preventDefault();
  if (e.dataTransfer.files?.length) uploadFile(e.dataTransfer.files[0]);
});
