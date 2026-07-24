import * as THREE from 'three';
import { state } from './state.js';
import { loadDTRegistration, mapPartLocalToViewer } from './coordinateMapper.js';

let allRows = [];
let overlayObject = null;
let modelRoot = null;

const MAX_POINTS_TO_RENDER = 100000;

const overlayState = {
  viewer: null,
  currentPart: 1,

  startLayer: 1,
  endLayer: 1,

  pointSize: 1,
  colorBy: 'heatmapValue',
  registration: null,

  modelVisible: true,
  showOutsideXct: false,
  overlayEnabled: true
};

export async function setupMeltPoolStlOverlayFromFolder(viewer, files) {
  modelRoot = findModelRoot(viewer);
  overlayState.viewer = viewer;
  overlayState.registration = await loadDTRegistration(files);

  if (!modelRoot) {
    updateStatus('STL model was not found in the Three.js scene.');
    return;
  }

  // Make sure the STL is restored to normal when this loads.
  restoreModelMaterial();
  setModelVisibility(true);

  const masterFile = findMasterMeltPoolFile(files);

  if (!masterFile) {
    updateStatus('No processed/meltpool_points_master.csv file found for STL overlay.');
    return;
  }

  const text = await masterFile.text();

  allRows = parseCSV(text)
    .map(row => cleanMasterRow(row))
    .filter(row =>
      Number.isFinite(row.partId) &&
      Number.isFinite(row.layer) &&
      Number.isFinite(row.xLocal) &&
      Number.isFinite(row.yLocal) &&
      Number.isFinite(row.zMm) &&
      Number.isFinite(row.value)
    );

  if (!allRows.length) {
    updateStatus('Master melt pool file was found, but no valid rows were parsed.');
    return;
  }

  configureControls(viewer);
  renderStlMeltPoolOverlay(viewer);

  const parts = [...new Set(allRows.map(row => row.partId))].sort((a, b) => a - b);
  const layers = [...new Set(allRows.map(row => row.layer))].sort((a, b) => a - b);

  updateStatus(
    `Loaded ${allRows.length.toLocaleString()} melt pool points from ${masterFile.name}. Parts: ${parts.join(', ')}. Layers: ${layers[0]}–${layers[layers.length - 1]}.`
  );

  console.log('Melt-pool coordinates are rendered in physical millimetres.');
  console.log('Loaded melt pool rows:', allRows.length);
}

function findMasterMeltPoolFile(files) {
  const registered = files.find(file => {
    const name = file.name.toLowerCase();
    return name === 'meltpool_points_master_registered.csv';
  });

  if (registered) return registered;

  return files.find(file => {
    const name = file.name.toLowerCase();

    return (
      name === 'meltpool_points_master.csv' ||
      name.includes('meltpool_points_master')
    );
  }) || null;
}

function findModelRoot(viewer) {
  if (state.model) return state.model;
  if (viewer.model) return viewer.model;
  if (viewer.currentModel) return viewer.currentModel;

  let largestMesh = null;
  let largestVolume = 0;

  viewer.scene.traverse(object => {
    if (!object.isMesh) return;
    if (object.name?.toLowerCase().includes('melt pool')) return;

    const box = new THREE.Box3().setFromObject(object);
    const size = new THREE.Vector3();
    box.getSize(size);

    const volume = size.x * size.y * size.z;

    if (volume > largestVolume) {
      largestVolume = volume;
      largestMesh = object;
    }
  });

  return largestMesh;
}

function configureControls(viewer) {
  const partSelect = document.getElementById('stlPartSelect');
  const startLayerInput = document.getElementById('stlStartLayerInput');
  const endLayerInput = document.getElementById('stlEndLayerInput');
  const layerSlider = document.getElementById('stlLayerSlider');
  const layerLabel = document.getElementById('stlLayerLabel');
  const pointSizeSlider = document.getElementById('stlPointSize');
  const colorSelect = document.getElementById('stlColorBy');
  const modelVisibleToggle = document.getElementById('stlModelVisibleToggle');
  const showOutsideToggle = document.getElementById('stlShowOutsideXct');
  const overlayToggle = document.getElementById('meltPoolOverlayToggle');

  const layers = [...new Set(allRows.map(row => row.layer))].sort((a, b) => a - b);
  const parts = [...new Set(allRows.map(row => row.partId))].sort((a, b) => a - b);

  const minLayer = Math.min(...layers);
  const maxLayer = Math.max(...layers);

  overlayState.startLayer = minLayer;
  overlayState.endLayer = maxLayer;
  overlayState.currentPart = parts[0];

  if (partSelect) {
    partSelect.innerHTML = parts
      .map(part => `<option value="${part}">Part ${part}</option>`)
      .join('');

    partSelect.value = String(parts[0]);

    partSelect.addEventListener('change', () => {
      overlayState.currentPart = Number(partSelect.value);
      renderStlMeltPoolOverlay(viewer);
    });
  }

  if (startLayerInput) {
    startLayerInput.min = minLayer;
    startLayerInput.max = maxLayer;
    startLayerInput.value = minLayer;

    startLayerInput.addEventListener('change', () => {
      overlayState.startLayer = clampLayer(Number(startLayerInput.value), minLayer, maxLayer);

      if (overlayState.startLayer > overlayState.endLayer) {
        overlayState.endLayer = overlayState.startLayer;

        if (endLayerInput) endLayerInput.value = overlayState.endLayer;
        if (layerSlider) layerSlider.value = overlayState.endLayer;
      }

      startLayerInput.value = overlayState.startLayer;

      updateLayerLabel();
      renderStlMeltPoolOverlay(viewer);
    });
  }

  if (endLayerInput) {
    endLayerInput.min = minLayer;
    endLayerInput.max = maxLayer;
    endLayerInput.value = maxLayer;

    endLayerInput.addEventListener('change', () => {
      overlayState.endLayer = clampLayer(Number(endLayerInput.value), minLayer, maxLayer);

      if (overlayState.endLayer < overlayState.startLayer) {
        overlayState.startLayer = overlayState.endLayer;

        if (startLayerInput) startLayerInput.value = overlayState.startLayer;
      }

      endLayerInput.value = overlayState.endLayer;

      if (layerSlider) {
        layerSlider.value = overlayState.endLayer;
      }

      updateLayerLabel();
      renderStlMeltPoolOverlay(viewer);
    });
  }

  if (layerSlider) {
    layerSlider.min = minLayer;
    layerSlider.max = maxLayer;
    layerSlider.value = maxLayer;

    layerSlider.addEventListener('input', () => {
      overlayState.endLayer = Number(layerSlider.value);

      if (overlayState.endLayer < overlayState.startLayer) {
        overlayState.startLayer = overlayState.endLayer;

        if (startLayerInput) {
          startLayerInput.value = overlayState.startLayer;
        }
      }

      if (endLayerInput) {
        endLayerInput.value = overlayState.endLayer;
      }

      updateLayerLabel();
      renderStlMeltPoolOverlay(viewer);
    });
  }

  if (pointSizeSlider) {
    overlayState.pointSize = Number(pointSizeSlider.value);

    pointSizeSlider.addEventListener('input', () => {
      overlayState.pointSize = Number(pointSizeSlider.value);
      renderStlMeltPoolOverlay(viewer);
    });
  }

  if (colorSelect) {
    overlayState.colorBy = colorSelect.value;

    colorSelect.addEventListener('change', () => {
      overlayState.colorBy = colorSelect.value;
      renderStlMeltPoolOverlay(viewer);
    });
  }

  if (modelVisibleToggle) {
    modelVisibleToggle.checked = true;
    overlayState.modelVisible = true;

    modelVisibleToggle.addEventListener('change', () => {
      overlayState.modelVisible = modelVisibleToggle.checked;
      setModelVisibility(overlayState.modelVisible);
      renderStlMeltPoolOverlay(viewer);
    });
  }

  if (showOutsideToggle) {
    showOutsideToggle.checked = false;
    overlayState.showOutsideXct = false;

    showOutsideToggle.onchange = () => {
      overlayState.showOutsideXct = showOutsideToggle.checked;
      renderStlMeltPoolOverlay(viewer);
    };
  }

  if (overlayToggle) {
    overlayState.overlayEnabled = true;
    overlayToggle.textContent = 'Hide melt-pool overlay';

    overlayToggle.onclick = () => {
      overlayState.overlayEnabled = !overlayState.overlayEnabled;
      overlayToggle.textContent = overlayState.overlayEnabled
        ? 'Hide melt-pool overlay'
        : 'Show melt-pool overlay';
      renderStlMeltPoolOverlay(viewer);
    };
  }

  updateLayerLabel();

  function updateLayerLabel() {
    if (layerLabel) {
      layerLabel.textContent = `${overlayState.startLayer}–${overlayState.endLayer}`;
    }
  }
}

function clampLayer(value, minLayer, maxLayer) {
  if (!Number.isFinite(value)) return minLayer;

  return Math.max(minLayer, Math.min(maxLayer, Math.round(value)));
}

function setModelVisibility(visible) {
  if (!modelRoot) return;

  modelRoot.traverse(object => {
    if (!object.isMesh) return;
    object.visible = visible;
  });
}

function restoreModelMaterial() {
  if (!modelRoot) return;

  modelRoot.traverse(object => {
    if (!object.isMesh) return;

    const materials = Array.isArray(object.material)
      ? object.material
      : [object.material];

    materials.forEach(material => {
      if (!material) return;

      material.transparent = false;
      material.opacity = 1;
      material.depthWrite = true;
      material.depthTest = true;
      material.needsUpdate = true;
    });
  });
}

function renderStlMeltPoolOverlay(viewer) {
  const scene = viewer.scene;

  if (!scene || !modelRoot) {
    updateStatus('STL overlay is missing model information.');
    return;
  }

  restoreModelMaterial();
  setModelVisibility(overlayState.modelVisible);

  removeExistingOverlay(scene);

  if (!overlayState.overlayEnabled) {
    updateStatus('Melt-pool overlay is hidden.');
    updateReadout(null, 0, 0);
    return;
  }

  let rowsToShow = filterRowsForDisplay();

  if (!rowsToShow.length) {
    updateStatus(
      `No melt pool points found for Part ${overlayState.currentPart}, layers ${overlayState.startLayer}–${overlayState.endLayer}.`
    );
    updateReadout(null, 0, 0);
    return;
  }

  const originalCount = rowsToShow.length;
  rowsToShow = downsampleRows(rowsToShow, MAX_POINTS_TO_RENDER);

  const colorRange = getVisibleColorRange(rowsToShow);

  const positions = [];
  const colors = [];

  for (const row of rowsToShow) {
    const point = mapLocalPartPointToStl(row);

    positions.push(point.x, point.y, point.z);

    const rawValue = getColorValue(row);
    const normalizedValue = normalizeForVisibleRange(rawValue, colorRange);

    const color = colorFromValue(normalizedValue);
    colors.push(color.r, color.g, color.b);
  }

  const geometry = new THREE.BufferGeometry();

  geometry.setAttribute(
    'position',
    new THREE.Float32BufferAttribute(positions, 3)
  );

  geometry.setAttribute(
    'color',
    new THREE.Float32BufferAttribute(colors, 3)
  );

  const material = new THREE.PointsMaterial({
    size: Number(overlayState.pointSize),
    vertexColors: true,
    sizeAttenuation: false,
    transparent: true,
    opacity: 0.95,

    // Respect surface occlusion so internal/behind-surface points do not
    // visually bleed through the model.
    depthTest: true,
    depthWrite: false
  });

  overlayObject = new THREE.Points(geometry, material);
  overlayObject.name = 'Melt Pool Master STL Overlay';

  scene.add(overlayObject);

  updateStatus(
    `Showing ${rowsToShow.length.toLocaleString()} of ${originalCount.toLocaleString()} melt pool points for Part ${overlayState.currentPart}, layers ${overlayState.startLayer}–${overlayState.endLayer}.`
  );

  updateReadout(rowsToShow, originalCount, rowsToShow.length);
}

function setMeltPoolOverlayVisibility() {
  if (!overlayState.viewer) return;

  const visible = overlayState.overlayEnabled;

  overlayState.viewer.scene.traverse(object => {
    const name = String(object.name || '').toLowerCase();

    if (
      name.includes('melt') ||
      name.includes('melt-pool') ||
      name.includes('melt pool') ||
      name.includes('stl overlay')
    ) {
      object.visible = visible;
    }
  });

  const status = document.getElementById('stlOverlayStatus');

  if (status && !visible) {
    status.textContent = 'Melt-pool overlay is hidden.';
  }
}

function filterRowsForDisplay() {
  return allRows.filter(row => {
    if (row.partId !== overlayState.currentPart) return false;
    if (!overlayState.showOutsideXct && row.displayEligible === false) return false;

    return (
      row.layer >= overlayState.startLayer &&
      row.layer <= overlayState.endLayer
    );
  });
}

function downsampleRows(rows, maxPoints) {
  if (rows.length <= maxPoints) return rows;

  const step = Math.ceil(rows.length / maxPoints);
  const sampled = [];

  for (let i = 0; i < rows.length; i += step) {
    sampled.push(rows[i]);
  }

  return sampled;
}

function mapLocalPartPointToStl(row) {
  const xLocal = Number.isFinite(row.registeredXctX)
    ? row.registeredXctX
    : row.xLocal;
  const yLocal = Number.isFinite(row.registeredXctY)
    ? row.registeredXctY
    : row.yLocal;
  const zMm = Number.isFinite(row.registeredXctZ)
    ? row.registeredXctZ
    : row.zMm;

  return mapPartLocalToViewer(
    {
      xLocal,
      yLocal,
      zMm
    },
    modelRoot,
    overlayState.registration,
    Number.isFinite(row.registeredXctX) ? 'xct' : 'melt_pool',
    row.partId
  );
}

function removeExistingOverlay(scene) {
  if (!overlayObject) return;

  scene.remove(overlayObject);

  if (overlayObject.geometry) {
    overlayObject.geometry.dispose();
  }

  if (overlayObject.material) {
    overlayObject.material.dispose();
  }

  overlayObject = null;
}

function cleanMasterRow(row) {
  return {
    partId: toNumber(row.part_id),
    layer: toNumber(row.layer),
    frameIndex: toNumber(row.frame_index),

    xMachine: toNumber(row.x_machine),
    yMachine: toNumber(row.y_machine),

    xLocal: toNumber(row.x_local),
    yLocal: toNumber(row.y_local),
    zMm: toNumber(row.z_mm),

    registeredXctX: toNumber(row.registered_xct_x),
    registeredXctY: toNumber(row.registered_xct_y),
    registeredXctZ: toNumber(row.registered_xct_z),
    insideXctMaterial: toBooleanOrNull(row.inside_xct_material),
    displayEligible: toBooleanOrNull(row.display_eligible),
    distanceToXctMaterialMm: toNumber(row.distance_to_xct_material_mm),

    powerW: toNumber(row.power_w),

    hotAreaPx: toNumber(row.hot_area_px),
    meanIntensity: toNumber(row.mean_intensity),
    spreadingScore: toNumber(row.spreading_score),
    intensityScore: toNumber(row.intensity_score),

    value:
      toNumber(row.heatmap_value) ??
      toNumber(row.intensity_score) ??
      toNumber(row.spreading_score) ??
      0
  };
}

function getColorValue(row) {
  if (overlayState.colorBy === 'intensityScore') {
    return row.intensityScore;
  }

  if (overlayState.colorBy === 'spreadingScore') {
    return row.spreadingScore;
  }

  if (overlayState.colorBy === 'meanIntensity') {
    return row.meanIntensity;
  }

  if (overlayState.colorBy === 'hotAreaPx') {
    return row.hotAreaPx;
  }

  return row.value;
}

function getVisibleColorRange(rows) {
  const values = rows
    .map(row => getColorValue(row))
    .filter(Number.isFinite);

  if (!values.length) {
    return { min: 0, max: 1 };
  }

  const sorted = [...values].sort((a, b) => a - b);

  const lowIndex = Math.floor(sorted.length * 0.02);
  const highIndex = Math.floor(sorted.length * 0.98);

  const min = sorted[lowIndex];
  const max = sorted[highIndex];

  if (min === max) {
    return { min: min - 1, max: max + 1 };
  }

  return { min, max };
}

function normalizeForVisibleRange(value, range) {
  if (!Number.isFinite(value)) return 0;

  return clamp01((value - range.min) / (range.max - range.min));
}

function parseCSV(text) {
  const lines = text
    .split(/\r?\n/)
    .filter(line => line.trim().length > 0);

  if (lines.length < 2) return [];

  const headers = splitCSVLine(lines[0]);

  return lines.slice(1).map(line => {
    const cells = splitCSVLine(line);
    const row = {};

    headers.forEach((header, index) => {
      row[header] = cells[index] ?? '';
    });

    return row;
  });
}

function splitCSVLine(line) {
  const cells = [];
  let current = '';
  let quoted = false;

  for (let i = 0; i < line.length; i++) {
    const char = line[i];

    if (char === '"') {
      quoted = !quoted;
    } else if (char === ',' && !quoted) {
      cells.push(current.trim().replace(/^"|"$/g, ''));
      current = '';
    } else {
      current += char;
    }
  }

  cells.push(current.trim().replace(/^"|"$/g, ''));

  return cells;
}

function toNumber(value) {
  const number = Number(value);

  return Number.isFinite(number) ? number : null;
}

function clamp01(value) {
  return Math.max(0, Math.min(1, value));
}

function colorFromValue(value) {
  const t = clamp01(value ?? 0);

  const blue = new THREE.Color('#1d4ed8');
  const yellow = new THREE.Color('#facc15');
  const red = new THREE.Color('#7f1d1d');

  if (t < 0.5) {
    return blue.lerp(yellow, t / 0.5);
  }

  return yellow.lerp(red, (t - 0.5) / 0.5);
}

function updateStatus(message) {
  const status = document.getElementById('stlOverlayStatus');

  if (status) {
    status.textContent = message;
  }
}

function updateReadout(rows, originalCount, renderedCount) {
  const readout = document.getElementById('stlOverlayReadout');

  if (!readout) return;

  if (!rows || !rows.length) {
    readout.innerHTML = '';
    return;
  }

  const values = rows.map(row => getColorValue(row)).filter(Number.isFinite);
  const avg = values.reduce((sum, value) => sum + value, 0) / values.length;
  const max = Math.max(...values);
  const min = Math.min(...values);

  readout.innerHTML = `
    <div class="metadata-item"><span>Part</span><strong>${overlayState.currentPart}</strong></div>
    <div class="metadata-item"><span>Layer range</span><strong>${overlayState.startLayer}–${overlayState.endLayer}</strong></div>
    <div class="metadata-item"><span>Color by</span><strong>${overlayState.colorBy}</strong></div>
    <div class="metadata-item"><span>Original points</span><strong>${originalCount.toLocaleString()}</strong></div>
    <div class="metadata-item"><span>Rendered points</span><strong>${renderedCount.toLocaleString()}</strong></div>
    <div class="metadata-item"><span>Min value</span><strong>${formatNumber(min)}</strong></div>
    <div class="metadata-item"><span>Avg value</span><strong>${formatNumber(avg)}</strong></div>
    <div class="metadata-item"><span>Max value</span><strong>${formatNumber(max)}</strong></div>
  `;
}

function formatNumber(value) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '—';
  }

  return Number(value).toLocaleString(undefined, {
    maximumFractionDigits: 4
  });
}

function toBooleanOrNull(value) {
  if (value === true || String(value).toLowerCase() === 'true' || value === 1 || value === '1') {
    return true;
  }

  if (value === false || String(value).toLowerCase() === 'false' || value === 0 || value === '0') {
    return false;
  }

  return null;
}
