import * as THREE from 'three';
import { STLLoader } from 'three/addons/loaders/STLLoader.js';
import { loadDTRegistration, mapPartLocalToViewer } from './coordinateMapper.js';

const xctState = {
  viewer: null,
  points: [],
  surfaceFiles: [],
  pointGroup: null,
  surfaceGroup: null,
  modelBox: null,
  registration: null,

  currentPart: 1,
  pointSize: 2,
  minScore: 0,

  minLayer: 1,
  maxLayer: 250,
  startLayer: 1,
  endLayer: 250,

  overlayEnabled: true,
  showPoints: true,
  showSurface: false
};

export async function setupXCTOverlayFromFolder(viewer, files) {
  xctState.viewer = viewer;
  xctState.registration = await loadDTRegistration(files);

  const status = document.getElementById('xctStatus');

  const pointFile = findFile(files, 'xct_candidate_points.csv');
  xctState.surfaceFiles = findXctSurfaceFiles(files);

  if (!pointFile && xctState.surfaceFiles.length === 0) {
    if (status) {
      status.textContent = 'No XCT candidate points or surface STLs found in this package.';
    }
    console.warn('No XCT files found.');
    return;
  }

  xctState.modelBox = getViewerModelBox(viewer);

  if (!xctState.modelBox) {
    if (status) {
      status.textContent = 'XCT files found, but model bounds could not be detected.';
    }
    console.warn('Could not determine viewer model bounds for XCT overlay.');
    return;
  }

  if (pointFile) {
    const text = await pointFile.text();
    xctState.points = parseCsv(text).map(normalizeXctPoint);
  } else {
    xctState.points = [];
  }

  initializeLayerRange();

  removeExistingXctGroups(viewer);

  xctState.pointGroup = new THREE.Group();
  xctState.pointGroup.name = 'XCT candidate points';

  xctState.surfaceGroup = new THREE.Group();
  xctState.surfaceGroup.name = 'XCT surface STLs';

  viewer.scene.add(xctState.pointGroup);
  viewer.scene.add(xctState.surfaceGroup);

  await loadXctSurfaces();

  setupXctControls();

  renderXctOverlay();

  if (status) {
    status.innerHTML = `
      <p><strong>XCT overlay loaded.</strong></p>
      <p>${xctState.points.length.toLocaleString()} candidate points loaded.</p>
      <p>${xctState.surfaceFiles.length} surface STL file(s) found.</p>
      <p>Layer range: ${xctState.minLayer}–${xctState.maxLayer}</p>
    `;
  }

  console.log('XCT overlay loaded:', {
    points: xctState.points.length,
    surfaceFiles: xctState.surfaceFiles.length,
    minLayer: xctState.minLayer,
    maxLayer: xctState.maxLayer
  });
}

function initializeLayerRange() {
  const layers = xctState.points
    .map(row => row.estimatedLayer)
    .filter(value => Number.isFinite(value));

  if (!layers.length) {
    xctState.minLayer = 1;
    xctState.maxLayer = 250;
    xctState.startLayer = 1;
    xctState.endLayer = 250;
    return;
  }

  xctState.minLayer = Math.min(...layers);
  xctState.maxLayer = Math.max(...layers);
  xctState.startLayer = xctState.minLayer;
  xctState.endLayer = xctState.maxLayer;
}

function setupXctControls() {
  const overlayToggle = document.getElementById('xctOverlayToggle');
  const showPoints = document.getElementById('xctShowPoints');
  const showSurface = document.getElementById('xctShowSurface');
  const partSelect = document.getElementById('xctPartSelect');
  const pointSize = document.getElementById('xctPointSize');
  const minScore = document.getElementById('xctMinScore');
  const startLayer = document.getElementById('xctStartLayer');
  const endLayer = document.getElementById('xctEndLayer');
  const applyLayer = document.getElementById('xctApplyLayerFilter');
  const layerHint = document.getElementById('xctLayerHint');

  if (overlayToggle) {
    updateXctOverlayToggleButton();

    overlayToggle.onclick = () => {
      xctState.overlayEnabled = !xctState.overlayEnabled;
      updateXctOverlayToggleButton();
      renderXctOverlay();
    };
  }

  if (showPoints) {
    showPoints.checked = xctState.showPoints;

    showPoints.onchange = () => {
      xctState.showPoints = showPoints.checked;
      renderXctOverlay();
    };
  }

  if (showSurface) {
    showSurface.checked = xctState.showSurface;

    showSurface.onchange = () => {
      xctState.showSurface = showSurface.checked;
      renderXctOverlay();
    };
  }

  if (partSelect) {
    partSelect.value = String(xctState.currentPart);

    partSelect.onchange = () => {
      xctState.currentPart = Number(partSelect.value);
      renderXctOverlay();
    };
  }

  if (pointSize) {
    pointSize.value = String(xctState.pointSize);

    pointSize.oninput = () => {
      xctState.pointSize = Number(pointSize.value);
      renderXctOverlay();
    };
  }

  if (minScore) {
    minScore.value = String(xctState.minScore);

    minScore.oninput = () => {
      xctState.minScore = Number(minScore.value);
      renderXctOverlay();
    };
  }

  if (startLayer) {
    startLayer.min = String(xctState.minLayer);
    startLayer.max = String(xctState.maxLayer);
    startLayer.value = String(xctState.startLayer);
  }

  if (endLayer) {
    endLayer.min = String(xctState.minLayer);
    endLayer.max = String(xctState.maxLayer);
    endLayer.value = String(xctState.endLayer);
  }

  if (layerHint) {
    layerHint.textContent = `Available XCT layers: ${xctState.minLayer}–${xctState.maxLayer}`;
  }

  if (applyLayer) {
    applyLayer.onclick = () => {
      const nextStart = Number(startLayer?.value);
      const nextEnd = Number(endLayer?.value);

      if (!Number.isFinite(nextStart) || !Number.isFinite(nextEnd)) {
        updateStatus('Enter valid XCT start and end layers.');
        return;
      }

      xctState.startLayer = clamp(
        Math.min(nextStart, nextEnd),
        xctState.minLayer,
        xctState.maxLayer
      );

      xctState.endLayer = clamp(
        Math.max(nextStart, nextEnd),
        xctState.minLayer,
        xctState.maxLayer
      );

      if (startLayer) startLayer.value = String(xctState.startLayer);
      if (endLayer) endLayer.value = String(xctState.endLayer);

      renderXctOverlay();
    };
  }
}

function renderXctOverlay() {
  if (!xctState.pointGroup || !xctState.surfaceGroup) return;

  clearGroup(xctState.pointGroup);

  if (!xctState.overlayEnabled) {
    xctState.pointGroup.visible = false;
    xctState.surfaceGroup.visible = false;
    updateStatus('XCT overlay is hidden.');
    return;
  }

  xctState.pointGroup.visible = xctState.showPoints;
  xctState.surfaceGroup.visible = xctState.showSurface;

  updateSurfaceVisibility();

  const rows = xctState.points.filter(row =>
    row.partId === xctState.currentPart &&
    row.candidateScore >= xctState.minScore &&
    row.estimatedLayer >= xctState.startLayer &&
    row.estimatedLayer <= xctState.endLayer
  );

  if (!xctState.showPoints) {
    updateStatus(`XCT points are hidden. Surface display is ${xctState.showSurface ? 'on' : 'off'}.`);
    return;
  }

  if (rows.length === 0) {
    updateStatus(
      `No XCT candidate points match Part ${xctState.currentPart}, layers ${xctState.startLayer}–${xctState.endLayer}.`
    );
    return;
  }

  const geometry = new THREE.BufferGeometry();
  const positions = [];
  const colors = [];

  for (const row of rows) {
    const point = mapXctPointToModel(row);

    positions.push(point.x, point.y, point.z);

    const color = colorFromScore(row.candidateScore);
    colors.push(color.r, color.g, color.b);
  }

  geometry.setAttribute(
    'position',
    new THREE.Float32BufferAttribute(positions, 3)
  );

  geometry.setAttribute(
    'color',
    new THREE.Float32BufferAttribute(colors, 3)
  );

  const material = new THREE.PointsMaterial({
  size: Number(xctState.pointSize),
  vertexColors: true,
  sizeAttenuation: false,
  depthTest: true,
  depthWrite: true
});

  const points = new THREE.Points(geometry, material);
  points.name = 'XCT low-density candidate points';

  xctState.pointGroup.add(points);

  updateStatus(
    `Showing ${rows.length.toLocaleString()} XCT candidate points for Part ${xctState.currentPart}, layers ${xctState.startLayer}–${xctState.endLayer}.`
  );
}

function mapXctPointToModel(row) {
  return mapPartLocalToViewer(
    {
      xLocal: row.xLocal,
      yLocal: row.yLocal,
      zMm: row.zMm
    },
    xctState.modelBox,
    xctState.registration
  );
}

async function loadXctSurfaces() {
  if (!xctState.surfaceGroup) return;

  clearGroup(xctState.surfaceGroup);

  const loader = new STLLoader();

  for (const file of xctState.surfaceFiles) {
    try {
      const arrayBuffer = await file.arrayBuffer();
      const geometry = loader.parse(arrayBuffer);

      geometry.computeVertexNormals();

      const material = new THREE.MeshStandardMaterial({
        color: 0x38bdf8,
        transparent: true,
        opacity: 0.22,
        depthWrite: false
      });

      const mesh = new THREE.Mesh(geometry, material);
      mesh.name = `XCT surface STL Part ${detectPartId(file.name) ?? 'unknown'}`;

      normalizeSurfaceMeshToModelBox(mesh);

      mesh.userData.partId = detectPartId(file.name);
      mesh.visible = false;

      xctState.surfaceGroup.add(mesh);
    } catch (error) {
      console.warn('Could not load XCT surface STL:', file.name, error);
    }
  }
}

function normalizeSurfaceMeshToModelBox(mesh) {
  const targetBox = xctState.modelBox;

  if (!targetBox) return;

  const sourceBox = new THREE.Box3().setFromObject(mesh);

  const sourceSize = new THREE.Vector3();
  const targetSize = new THREE.Vector3();

  sourceBox.getSize(sourceSize);
  targetBox.getSize(targetSize);

  const scale = Math.min(
    targetSize.x / Math.max(sourceSize.x, 1e-9),
    targetSize.y / Math.max(sourceSize.y, 1e-9),
    targetSize.z / Math.max(sourceSize.z, 1e-9)
  );

  mesh.scale.setScalar(scale);

  const scaledBox = new THREE.Box3().setFromObject(mesh);
  const scaledCenter = new THREE.Vector3();
  const targetCenter = new THREE.Vector3();

  scaledBox.getCenter(scaledCenter);
  targetBox.getCenter(targetCenter);

  mesh.position.add(targetCenter.sub(scaledCenter));
}

function updateSurfaceVisibility() {
  if (!xctState.surfaceGroup) return;

  for (const child of xctState.surfaceGroup.children) {
    child.visible =
      xctState.overlayEnabled &&
      xctState.showSurface &&
      child.userData.partId === xctState.currentPart;
  }
}

function updateXctOverlayToggleButton() {
  const button = document.getElementById('xctOverlayToggle');

  if (!button) return;

  if (xctState.overlayEnabled) {
    button.textContent = 'Hide XCT overlay';
    button.classList.remove('toggle-off');
  } else {
    button.textContent = 'Show XCT overlay';
    button.classList.add('toggle-off');
  }
}

function removeExistingXctGroups(viewer) {
  const oldGroups = [];

  viewer.scene.traverse(object => {
    if (
      object.name === 'XCT candidate points' ||
      object.name === 'XCT surface STLs'
    ) {
      oldGroups.push(object);
    }
  });

  for (const group of oldGroups) {
    viewer.scene.remove(group);
  }
}

function getViewerModelBox(viewer) {
  const model =
    viewer.model ||
    viewer.currentModel ||
    viewer.object ||
    viewer.mesh ||
    null;

  if (!model) {
    return null;
  }

  return new THREE.Box3().setFromObject(model);
}

function findFile(files, targetName) {
  const target = targetName.toLowerCase();

  return files.find(file => {
    const path = (file.webkitRelativePath || file.name).toLowerCase();
    return path.endsWith(target);
  });
}

function findXctSurfaceFiles(files) {
  return files.filter(file => {
    const path = (file.webkitRelativePath || file.name).toLowerCase();

    return (
      path.endsWith('.stl') &&
      path.includes('xct_surfaces') &&
      path.includes('surface')
    );
  });
}

function detectPartId(text) {
  const match = String(text).toLowerCase().match(/part[_\s-]*(\d+)/);

  if (!match) return null;

  return Number(match[1]);
}

function normalizeXctPoint(row) {
  return {
    partId: toNumber(row.part_id),
    sliceIndex: toNumber(row.slice_index),

    xNorm: toNumber(row.x_norm),
    yNorm: toNumber(row.y_norm),
    zNorm: toNumber(row.z_norm),

    xLocal: toNumber(row.x_local),
    yLocal: toNumber(row.y_local),
    zMm: toNumber(row.z_mm),

    estimatedLayer: toNumber(row.estimated_layer),
    xctSignal: toNumber(row.xct_signal),
    candidateScore: toNumber(row.candidate_score)
  };
}

function parseCsv(text) {
  const lines = text
    .split(/\r?\n/)
    .filter(line => line.trim().length > 0);

  if (lines.length < 2) return [];

  const headers = splitCsvLine(lines[0]).map(header => header.trim());

  return lines.slice(1).map(line => {
    const values = splitCsvLine(line);
    const row = {};

    headers.forEach((header, index) => {
      row[header] = values[index];
    });

    return row;
  });
}

function splitCsvLine(line) {
  const result = [];
  let current = '';
  let inQuotes = false;

  for (let i = 0; i < line.length; i++) {
    const char = line[i];

    if (char === '"') {
      inQuotes = !inQuotes;
    } else if (char === ',' && !inQuotes) {
      result.push(current);
      current = '';
    } else {
      current += char;
    }
  }

  result.push(current);
  return result;
}

function colorFromScore(score) {
  const value = clamp01(score);

  const color = new THREE.Color();

  color.setHSL((1 - value) * 0.65, 1.0, 0.55);

  return color;
}

function toNumber(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : NaN;
}

function clamp01(value) {
  return Math.max(0, Math.min(1, Number(value)));
}

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function clearGroup(group) {
  while (group.children.length) {
    const child = group.children.pop();

    if (child.geometry) child.geometry.dispose();

    if (child.material) {
      if (Array.isArray(child.material)) {
        child.material.forEach(material => material.dispose());
      } else {
        child.material.dispose();
      }
    }

    group.remove(child);
  }
}

function updateStatus(message) {
  const status = document.getElementById('xctStatus');

  if (status) {
    status.textContent = message;
  }
}