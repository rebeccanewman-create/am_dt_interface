import * as THREE from 'three';
import { state } from './state.js';
import {
  loadDTRegistration,
  mapPartLocalToViewer
} from './coordinateMapper.js';

let modelRoot = null;
let pointObject = null;
let pathObject = null;
let rowsByPartLayer = new Map();
let availableParts = [];
let availableLayers = [];

const xyptState = {
  viewer: null,
  registration: null,
  enabled: true,
  showPoints: false,
  showPath: false,
  showThroughModel: false,
  currentPart: 1,
  currentLayer: 1,
  pointSize: 2,
  colorBy: 'power'
};

export async function setupXYPTOverlayFromFolder(viewer, files) {
  xyptState.viewer = viewer;
  xyptState.registration = await loadDTRegistration(files);
  modelRoot = findModelRoot(viewer);
  clearXYPTObjects();
  rowsByPartLayer = new Map();
  availableParts = [];
  availableLayers = [];

  if (!modelRoot) {
    updateStatus('XYPT overlays could not find the main STL model.');
    return;
  }

  const xyptFile = findXYPTFile(files);

  if (!xyptFile) {
    configureControls(viewer, false);
    updateStatus(
      'No processed/xypt_points_master_registered.csv file was found.'
    );
    updateReadout(null, 0);
    return;
  }

  const xyptText = await readXYPTTextFile(xyptFile);
  const parsedFile = parseDelimitedXYPT(xyptText);
  const parsedRows = parsedFile.rows
    .map((row, rowIndex) => cleanXYPTrow(row, rowIndex))
    .filter(row =>
      Number.isFinite(row.partId) &&
      Number.isFinite(row.layer) &&
      Number.isFinite(row.layerPointIndex) &&
      hasRenderableCoordinates(row)
    );

  for (const row of parsedRows) {
    const key = partLayerKey(row.partId, row.layer);

    if (!rowsByPartLayer.has(key)) {
      rowsByPartLayer.set(key, []);
    }

    rowsByPartLayer.get(key).push(row);
  }

  for (const rows of rowsByPartLayer.values()) {
    rows.sort((a, b) => a.layerPointIndex - b.layerPointIndex);
  }

  availableParts = [...new Set(parsedRows.map(row => row.partId))]
    .sort((a, b) => a - b);
  availableLayers = [...new Set(parsedRows.map(row => row.layer))]
    .sort((a, b) => a - b);

  if (!parsedRows.length || !availableParts.length || !availableLayers.length) {
    configureControls(viewer, false);
    const detectedColumns = parsedFile.headers.length
      ? parsedFile.headers.join(', ')
      : 'none';
    updateStatus(
      'The XYPT file was found, but no valid rows were parsed. ' +
      `Detected columns: ${detectedColumns}.`
    );
    console.warn('XYPT parse diagnostics:', {
      fileName: xyptFile.name,
      relativePath: xyptFile.webkitRelativePath || xyptFile.name,
      fileSizeBytes: xyptFile.size,
      encoding: parsedFile.encoding,
      delimiter: parsedFile.delimiter,
      headers: parsedFile.headers,
      sourceRowCount: parsedFile.rows.length,
      firstParsedRow: parsedFile.rows[0] || null
    });
    updateReadout(null, 0);
    return;
  }

  xyptState.currentPart = availableParts[0];
  xyptState.currentLayer = availableLayers[availableLayers.length - 1];
  xyptState.enabled = true;
  xyptState.showPoints = false;
  xyptState.showPath = false;
  xyptState.showThroughModel = false;

  configureControls(viewer, true);
  renderXYPTOverlays();

  updateStatus(
    `Loaded ${parsedRows.length.toLocaleString()} registered XYPT points ` +
    `from ${xyptFile.name}. Select one part and layer to display its points.`
  );
}

function findXYPTFile(files) {
  const registered = rankXYPTCandidates(
    files.filter(file =>
      file.name.toLowerCase() === 'xypt_points_master_registered.csv'
    )
  );

  if (registered.length) return registered[0];

  const fallback = files.filter(file => {
    const name = file.name.toLowerCase();
    return (
      name === 'xypt_points_master.csv' ||
      name.includes('xypt_points_master')
    );
  });

  return rankXYPTCandidates(fallback)[0] || null;
}

function rankXYPTCandidates(files) {
  return [...files].sort((left, right) => {
    const leftPath = (
      left.webkitRelativePath ||
      left.name ||
      ''
    ).toLowerCase().replace(/\\/g, '/');
    const rightPath = (
      right.webkitRelativePath ||
      right.name ||
      ''
    ).toLowerCase().replace(/\\/g, '/');

    const leftNonempty = Number(left.size) > 0 ? 1 : 0;
    const rightNonempty = Number(right.size) > 0 ? 1 : 0;

    if (leftNonempty !== rightNonempty) {
      return rightNonempty - leftNonempty;
    }

    const leftProcessed = leftPath.includes('/processed/') ? 1 : 0;
    const rightProcessed = rightPath.includes('/processed/') ? 1 : 0;

    if (leftProcessed !== rightProcessed) {
      return rightProcessed - leftProcessed;
    }

    return Number(right.size || 0) - Number(left.size || 0);
  });
}

function findModelRoot(viewer) {
  if (state.model) return state.model;
  if (viewer.model) return viewer.model;
  if (viewer.currentModel) return viewer.currentModel;

  let largestMesh = null;
  let largestVolume = 0;

  viewer.scene.traverse(object => {
    if (!object.isMesh) return;

    const name = String(object.name || '').toLowerCase();
    if (name.includes('xct surface')) return;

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

function configureControls(viewer, enabled) {
  const masterToggle = document.getElementById('xyptOverlayToggle');
  const pointsToggle = document.getElementById('xyptShowPoints');
  const pathToggle = document.getElementById('xyptShowPath');
  const throughToggle = document.getElementById('xyptShowThroughModel');
  const partSelect = document.getElementById('xyptPartSelect');
  const layerInput = document.getElementById('xyptLayerInput');
  const layerSlider = document.getElementById('xyptLayerSlider');
  const layerLabel = document.getElementById('xyptLayerLabel');
  const pointSize = document.getElementById('xyptPointSize');
  const colorBy = document.getElementById('xyptColorBy');

  const controls = [
    masterToggle,
    pointsToggle,
    pathToggle,
    throughToggle,
    partSelect,
    layerInput,
    layerSlider,
    pointSize,
    colorBy
  ];

  controls.forEach(control => {
    if (control) control.disabled = !enabled;
  });

  if (!enabled) return;

  const minLayer = availableLayers[0];
  const maxLayer = availableLayers[availableLayers.length - 1];

  if (masterToggle) {
    masterToggle.checked = true;
    masterToggle.onchange = () => {
      xyptState.enabled = masterToggle.checked;
      renderXYPTOverlays();
    };
  }

  if (pointsToggle) {
    pointsToggle.checked = xyptState.showPoints;
    pointsToggle.onchange = () => {
      xyptState.showPoints = pointsToggle.checked;
      renderXYPTOverlays();
    };
  }

  if (pathToggle) {
    pathToggle.checked = xyptState.showPath;
    pathToggle.onchange = () => {
      xyptState.showPath = pathToggle.checked;
      renderXYPTOverlays();
    };
  }

  if (throughToggle) {
    throughToggle.checked = xyptState.showThroughModel;
    throughToggle.onchange = () => {
      xyptState.showThroughModel = throughToggle.checked;
      renderXYPTOverlays();
    };
  }

  if (partSelect) {
    partSelect.innerHTML = availableParts
      .map(part => `<option value="${part}">Part ${part}</option>`)
      .join('');
    partSelect.value = String(xyptState.currentPart);
    partSelect.onchange = () => {
      xyptState.currentPart = Number(partSelect.value);
      renderXYPTOverlays();
    };
  }

  if (layerInput) {
    layerInput.min = String(minLayer);
    layerInput.max = String(maxLayer);
    layerInput.value = String(xyptState.currentLayer);
    layerInput.onchange = () => {
      setCurrentLayer(Number(layerInput.value));
    };
  }

  if (layerSlider) {
    layerSlider.min = String(minLayer);
    layerSlider.max = String(maxLayer);
    layerSlider.value = String(xyptState.currentLayer);
    layerSlider.oninput = () => {
      setCurrentLayer(Number(layerSlider.value));
    };
  }

  if (pointSize) {
    xyptState.pointSize = Number(pointSize.value);
    pointSize.oninput = () => {
      xyptState.pointSize = Number(pointSize.value);
      renderXYPTOverlays();
    };
  }

  if (colorBy) {
    xyptState.colorBy = colorBy.value;
    colorBy.onchange = () => {
      xyptState.colorBy = colorBy.value;
      renderXYPTOverlays();
    };
  }

  updateLayerControls();

  function setCurrentLayer(value) {
    xyptState.currentLayer = nearestAvailableLayer(
      value,
      minLayer,
      maxLayer
    );
    updateLayerControls();
    renderXYPTOverlays();
  }

  function updateLayerControls() {
    if (layerInput) {
      layerInput.value = String(xyptState.currentLayer);
    }

    if (layerSlider) {
      layerSlider.value = String(xyptState.currentLayer);
    }

    if (layerLabel) {
      layerLabel.textContent = String(xyptState.currentLayer);
    }
  }
}

function nearestAvailableLayer(value, minLayer, maxLayer) {
  if (!Number.isFinite(value)) return minLayer;

  const clamped = Math.max(
    minLayer,
    Math.min(maxLayer, Math.round(value))
  );
  let nearest = availableLayers[0];
  let difference = Math.abs(nearest - clamped);

  for (const layer of availableLayers) {
    const candidateDifference = Math.abs(layer - clamped);

    if (candidateDifference < difference) {
      nearest = layer;
      difference = candidateDifference;
    }
  }

  return nearest;
}

function renderXYPTOverlays() {
  clearXYPTObjects();

  if (!xyptState.enabled) {
    updateStatus('XYPT overlays are hidden.');
    updateReadout(null, 0);
    return;
  }

  const rows = rowsByPartLayer.get(
    partLayerKey(xyptState.currentPart, xyptState.currentLayer)
  ) || [];

  if (!rows.length) {
    updateStatus(
      `No XYPT points were found for Part ${xyptState.currentPart}, ` +
      `Layer ${xyptState.currentLayer}.`
    );
    updateReadout(null, 0);
    return;
  }

  const pointPositions = [];
  const pointColors = [];
  const mappedRows = [];
  const powerRange = visiblePowerRange(rows);

  for (const row of rows) {
    const point = mapXYPTPoint(row);
    mappedRows.push({ row, point });
    pointPositions.push(point.x, point.y, point.z);

    const color = colorForRow(row, powerRange);
    pointColors.push(color.r, color.g, color.b);
  }

  const depthTest = !xyptState.showThroughModel;

  if (xyptState.showPoints) {
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute(
      'position',
      new THREE.Float32BufferAttribute(pointPositions, 3)
    );
    geometry.setAttribute(
      'color',
      new THREE.Float32BufferAttribute(pointColors, 3)
    );

    const material = new THREE.PointsMaterial({
      size: Number(xyptState.pointSize),
      sizeAttenuation: false,
      vertexColors: true,
      transparent: true,
      opacity: 0.95,
      depthTest,
      depthWrite: false
    });

    pointObject = new THREE.Points(geometry, material);
    pointObject.name = 'XYPT Full Resolution Points';
    pointObject.renderOrder = 10;
    xyptState.viewer.scene.add(pointObject);
  }

  let pathSegmentCount = 0;

if (xyptState.showPath) {
  const pathPositions = [];

  // Connect neighboring displayed records in their original scan order.
  // This works even when sampled layer_point_index values are not consecutive.
  for (let index = 1; index < mappedRows.length; index += 1) {
    const previous = mappedRows[index - 1];
    const current = mappedRows[index];

    if (!shouldConnectXYPTRows(previous.row, current.row)) {
      continue;
    }

    pathPositions.push(
      previous.point.x,
      previous.point.y,
      previous.point.z,
      current.point.x,
      current.point.y,
      current.point.z
    );

    pathSegmentCount += 1;
  }

  if (pathPositions.length) {
    const geometry = new THREE.BufferGeometry();

    geometry.setAttribute(
      'position',
      new THREE.Float32BufferAttribute(pathPositions, 3)
    );

    const material = new THREE.LineBasicMaterial({
      color: 0x22d3ee,
      transparent: true,
      opacity: 1,
      // The path shares coordinates with the points and model surface.
      // Draw it on top so it remains visible.
      depthTest: false,
      depthWrite: false
    });

    pathObject = new THREE.LineSegments(geometry, material);
    pathObject.name = 'XYPT Ordered Scan Path';
    pathObject.renderOrder = 20;

    xyptState.viewer.scene.add(pathObject);
  }
}

  updateStatus(
    `Showing ${rows.length.toLocaleString()} XYPT points and ` +
    `${pathSegmentCount.toLocaleString()} ordered path segments for ` +
    `Part ${xyptState.currentPart}, Layer ${xyptState.currentLayer}.`
  );
  updateReadout(rows, pathSegmentCount);
}

function shouldConnectXYPTRows(previousRow, currentRow) {
  // Preferred rule: the package builder already marked safe segments.
  if (currentRow.connectFromPrevious) {
    return true;
  }

  // Backup rule for packages where Boolean values were read incorrectly:
  // connect only when both neighboring points belong to the same safe segment.
  return (
    Number.isFinite(previousRow.pathSegmentId) &&
    Number.isFinite(currentRow.pathSegmentId) &&
    previousRow.pathSegmentId === currentRow.pathSegmentId
  );
}

function mapXYPTPoint(row) {
  const hasRegistered = (
    Number.isFinite(row.registeredXctX) &&
    Number.isFinite(row.registeredXctY) &&
    Number.isFinite(row.registeredXctZ)
  );

  return mapPartLocalToViewer(
    {
      xLocal: hasRegistered ? row.registeredXctX : row.xLocal,
      yLocal: hasRegistered ? row.registeredXctY : row.yLocal,
      zMm: hasRegistered ? row.registeredXctZ : row.zMm
    },
    modelRoot,
    xyptState.registration,
    hasRegistered ? 'xct' : 'melt_pool',
    row.partId
  );
}

function clearXYPTObjects() {
  disposeObject(pointObject);
  disposeObject(pathObject);
  pointObject = null;
  pathObject = null;
}

function disposeObject(object) {
  if (!object) return;
  object.parent?.remove(object);
  object.geometry?.dispose();

  if (Array.isArray(object.material)) {
    object.material.forEach(material => material?.dispose());
  } else {
    object.material?.dispose();
  }
}

function cleanXYPTrow(row, rowIndex) {
  return {
    partId: firstNumber(row, ['part_id', 'part', 'part_number']),
    layer: firstNumber(row, ['layer', 'layer_id', 'layer_number']),
    layerPointIndex: firstNumber(
      row,
      [
        'layer_point_index',
        'point_index',
        'row_index',
        'source_file_row'
      ],
      rowIndex
    ),
    partPointIndex: firstNumber(
      row,
      ['part_point_index', 'point_in_part']
    ),
    pathSegmentId: firstNumber(
      row,
      ['path_segment_id', 'segment_id']
    ),
    connectFromPrevious: firstBoolean(
      row,
      ['connect_from_previous', 'connect_previous', 'connected']
    ),
    xMachine: firstNumber(row, ['x_machine', 'machine_x', 'x']),
    yMachine: firstNumber(row, ['y_machine', 'machine_y', 'y']),
    xLocal: firstNumber(row, ['x_local', 'local_x']),
    yLocal: firstNumber(row, ['y_local', 'local_y']),
    zMm: firstNumber(row, ['z_mm', 'z_local', 'local_z', 'z']),
    registeredXctX: firstNumber(
      row,
      ['registered_xct_x', 'registered_stl_x', 'x_registered']
    ),
    registeredXctY: firstNumber(
      row,
      ['registered_xct_y', 'registered_stl_y', 'y_registered']
    ),
    registeredXctZ: firstNumber(
      row,
      ['registered_xct_z', 'registered_stl_z', 'z_registered']
    ),
    powerW: firstNumber(
      row,
      ['power_w', 'xypt_power', 'power', 'p']
    ),
    trigger: firstNumber(
      row,
      ['trigger', 'xypt_trigger', 't']
    )
  };
}

function hasRenderableCoordinates(row) {
  const local = (
    Number.isFinite(row.xLocal) &&
    Number.isFinite(row.yLocal) &&
    Number.isFinite(row.zMm)
  );
  const registered = (
    Number.isFinite(row.registeredXctX) &&
    Number.isFinite(row.registeredXctY) &&
    Number.isFinite(row.registeredXctZ)
  );
  return local || registered;
}

function visiblePowerRange(rows) {
  const powers = rows.map(row => row.powerW).filter(Number.isFinite);

  if (!powers.length) return { min: 0, max: 1 };

  const min = Math.min(...powers);
  const max = Math.max(...powers);
  return min === max ? { min: min - 1, max: max + 1 } : { min, max };
}

function colorForRow(row, range) {
  if (xyptState.colorBy === 'constant') {
    return new THREE.Color('#22d3ee');
  }

  if (xyptState.colorBy === 'layer') {
    const min = availableLayers[0];
    const max = availableLayers[availableLayers.length - 1];
    const value = max === min ? 0.5 : (row.layer - min) / (max - min);
    return gradientColor(value);
  }

  const value = Number.isFinite(row.powerW)
    ? (row.powerW - range.min) / (range.max - range.min)
    : 0;
  return gradientColor(value);
}

function gradientColor(value) {
  const t = Math.max(0, Math.min(1, value));
  const blue = new THREE.Color('#2563eb');
  const yellow = new THREE.Color('#facc15');
  const red = new THREE.Color('#ef4444');

  if (t < 0.5) {
    return blue.lerp(yellow, t / 0.5);
  }

  return yellow.lerp(red, (t - 0.5) / 0.5);
}

function updateStatus(message) {
  const status = document.getElementById('xyptStatus');
  if (status) status.textContent = message;
}

function updateReadout(rows, pathSegmentCount) {
  const readout = document.getElementById('xyptReadout');
  if (!readout) return;

  if (!rows?.length) {
    readout.innerHTML = '';
    return;
  }

  const powers = rows.map(row => row.powerW).filter(Number.isFinite);
  const averagePower = powers.length
    ? powers.reduce((sum, value) => sum + value, 0) / powers.length
    : null;

  readout.innerHTML = `
    <div class="metadata-item"><span>Part</span><strong>${xyptState.currentPart}</strong></div>
    <div class="metadata-item"><span>Layer</span><strong>${xyptState.currentLayer}</strong></div>
    <div class="metadata-item"><span>Points</span><strong>${rows.length.toLocaleString()}</strong></div>
    <div class="metadata-item"><span>Path segments</span><strong>${pathSegmentCount.toLocaleString()}</strong></div>
    <div class="metadata-item"><span>Average power</span><strong>${formatNumber(averagePower)} W</strong></div>
  `;
}

async function readXYPTTextFile(file) {
  const buffer = await file.arrayBuffer();
  const bytes = new Uint8Array(buffer);
  let encoding = 'utf-8';

  if (bytes.length >= 2 && bytes[0] === 0xff && bytes[1] === 0xfe) {
    encoding = 'utf-16le';
  } else if (
    bytes.length >= 2 &&
    bytes[0] === 0xfe &&
    bytes[1] === 0xff
  ) {
    encoding = 'utf-16be';
  } else {
    const sampleLength = Math.min(bytes.length, 4096);
    let evenNulls = 0;
    let oddNulls = 0;

    for (let index = 0; index < sampleLength; index += 1) {
      if (bytes[index] !== 0) continue;
      if (index % 2 === 0) evenNulls += 1;
      else oddNulls += 1;
    }

    const nullRatio = (evenNulls + oddNulls) / Math.max(sampleLength, 1);

    if (nullRatio > 0.10) {
      encoding = oddNulls >= evenNulls ? 'utf-16le' : 'utf-16be';
    }
  }

  return {
    text: new TextDecoder(encoding).decode(bytes),
    encoding
  };
}

function parseDelimitedXYPT(decodedFile) {
  const text = decodedFile.text;
  const lines = text
    .split(/\r\n|\n|\r/)
    .filter(line => line.trim().length > 0);

  if (lines.length < 2) {
    return {
      rows: [],
      headers: [],
      delimiter: 'unknown',
      encoding: decodedFile.encoding
    };
  }

  const delimiter = detectDelimiter(lines[0]);
  const headers = splitDelimitedLine(lines[0], delimiter)
    .map(normalizeHeader);

  const rows = lines.slice(1).map(line => {
    const cells = splitDelimitedLine(line, delimiter);
    const row = {};

    headers.forEach((header, index) => {
      row[header] = cells[index] ?? '';
    });

    return row;
  });

  return {
    rows,
    headers,
    delimiter: delimiter === '\t' ? 'tab' : delimiter,
    encoding: decodedFile.encoding
  };
}

function detectDelimiter(headerLine) {
  const candidates = [',', '\t', ';'];
  let bestDelimiter = null;
  let bestCellCount = 1;

  for (const delimiter of candidates) {
    const cellCount = splitDelimitedLine(headerLine, delimiter).length;

    if (cellCount > bestCellCount) {
      bestDelimiter = delimiter;
      bestCellCount = cellCount;
    }
  }

  return bestDelimiter || 'whitespace';
}

function splitDelimitedLine(line, delimiter) {
  if (delimiter === 'whitespace') {
    return line.trim().split(/\s+/);
  }

  const cells = [];
  let current = '';
  let quoted = false;

  for (let index = 0; index < line.length; index += 1) {
    const character = line[index];

    if (character === '"') {
      quoted = !quoted;
    } else if (character === delimiter && !quoted) {
      cells.push(current.trim().replace(/^"|"$/g, ''));
      current = '';
    } else {
      current += character;
    }
  }

  cells.push(current.trim().replace(/^"|"$/g, ''));
  return cells;
}

function normalizeHeader(value) {
  return String(value ?? '')
    .replace(/^\uFEFF/, '')
    .replace(/\u0000/g, '')
    .trim()
    .replace(/([a-z0-9])([A-Z])/g, '$1_$2')
    .toLowerCase()
    .replace(/\([^)]*\)/g, '')
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
}

function firstNumber(row, keys, fallback = null) {
  for (const key of keys) {
    const value = toNumber(row[key]);
    if (Number.isFinite(value)) return value;
  }

  return fallback;
}

function firstBoolean(row, keys) {
  for (const key of keys) {
    if (Object.prototype.hasOwnProperty.call(row, key)) {
      return toBoolean(row[key]);
    }
  }

  return false;
}

function toNumber(value) {
  if (
    value === null ||
    value === undefined ||
    String(value).trim() === ''
  ) {
    return null;
  }

  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function toBoolean(value) {
  return (
    value === true ||
    value === 1 ||
    value === '1' ||
    String(value).toLowerCase() === 'true'
  );
}

function partLayerKey(partId, layer) {
  return `${partId}:${layer}`;
}

function formatNumber(value) {
  if (!Number.isFinite(value)) return '—';

  return Number(value).toLocaleString(undefined, {
    maximumFractionDigits: 3
  });
}
