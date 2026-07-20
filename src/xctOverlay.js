import * as THREE from 'three';
import { STLLoader } from 'three/addons/loaders/STLLoader.js';

const xctState = {
  viewer: null,
  points: [],
  surfaceFiles: [],
  pointGroup: null,
  surfaceGroup: null,
  modelBox: null,

  currentPart: 1,
  pointSize: 2,
  minScore: 0,
  showPoints: true,
  showSurface: false
};

const PART_LENGTH_X_MM = 9.0;
const PART_WIDTH_Y_MM = 5.0;
const PART_HEIGHT_Z_MM = 5.0;

export async function setupXCTOverlayFromFolder(viewer, files) {
  xctState.viewer = viewer;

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
    `;
  }

  console.log('XCT overlay loaded:', {
    points: xctState.points.length,
    surfaceFiles: xctState.surfaceFiles.length
  });
}

function setupXctControls() {
  const showPoints = document.getElementById('xctShowPoints');
  const showSurface = document.getElementById('xctShowSurface');
  const partSelect = document.getElementById('xctPartSelect');
  const pointSize = document.getElementById('xctPointSize');
  const minScore = document.getElementById('xctMinScore');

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
}

function renderXctOverlay() {
  if (!xctState.pointGroup || !xctState.surfaceGroup) return;

  clearGroup(xctState.pointGroup);

  xctState.pointGroup.visible = xctState.showPoints;
  xctState.surfaceGroup.visible = xctState.showSurface;

  updateSurfaceVisibility();

  const rows = xctState.points.filter(row =>
    row.partId === xctState.currentPart &&
    row.candidateScore >= xctState.minScore
  );

  if (rows.length === 0) {
    updateStatus(`No XCT candidate points match the current filter for Part ${xctState.currentPart}.`);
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
    depthTest: false,
    depthWrite: false
  });

  const points = new THREE.Points(geometry, material);
  points.name = 'XCT low-density candidate points';

  xctState.pointGroup.add(points);

  updateStatus(
    `Showing ${rows.length.toLocaleString()} XCT candidate points for Part ${xctState.currentPart}.`
  );
}

function mapXctPointToModel(row) {
  const box = xctState.modelBox;

  const size = new THREE.Vector3();
  box.getSize(size);

  // Prefer normalized values from backend.
  // If missing, use local mm values.
  const xNorm = Number.isFinite(row.xNorm)
    ? clamp01(row.xNorm)
    : clamp01(row.xLocal / PART_LENGTH_X_MM);

  const yNorm = Number.isFinite(row.yNorm)
    ? clamp01(row.yNorm)
    : clamp01(row.yLocal / PART_WIDTH_Y_MM);

  const zNorm = Number.isFinite(row.zNorm)
    ? clamp01(row.zNorm)
    : clamp01(row.zMm / PART_HEIGHT_Z_MM);

  // Same base mapping as the current DT viewer:
  // x = length direction
  // y = build height
  // z = part depth
  return new THREE.Vector3(
    box.min.x + xNorm * size.x,
    box.min.y + zNorm * size.y,
    box.min.z + yNorm * size.z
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
      mesh.name = file.name;

      normalizeSurfaceMeshToModelBox(mesh);

      mesh.userData.partId = detectPartId(file.name);
      mesh.visible = mesh.userData.partId === xctState.currentPart;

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
      xctState.showSurface &&
      child.userData.partId === xctState.currentPart;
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

  // Blue to red.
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