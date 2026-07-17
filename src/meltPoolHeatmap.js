let heatmapRows = [];
let frameUrlMap = new Map();

const heatmapState = {
  currentIndex: 0,
  xMin: 0,
  xMax: 1,
  yMin: 0,
  yMax: 1
};

export async function setupMeltPoolHeatmapFromFolder(files) {
  const connectedFile = findConnectedMeltPoolFile(files);

  if (!connectedFile) {
    updateStatus('No processed melt pool connected CSV found.');
    return;
  }

  frameUrlMap = buildFrameUrlMap(files);

  const text = await connectedFile.text();
  heatmapRows = parseCSV(text)
    .map(cleanHeatmapRow)
    .filter(row =>
      Number.isFinite(row.x) &&
      Number.isFinite(row.y) &&
      Number.isFinite(row.heatmapValue)
    );

  if (!heatmapRows.length) {
    updateStatus('Processed melt pool CSV was found, but no valid X/Y/heatmap rows were parsed.');
    return;
  }

  computeBounds();
  configureSlider();

  renderMeltPoolHeatmap(0);

  updateStatus(`Loaded ${heatmapRows.length} melt pool heatmap points from ${connectedFile.name}.`);
}

function findConnectedMeltPoolFile(files) {
  return files.find(file => {
    const name = file.name.toLowerCase();

    return (
      name.includes('meltpool_connected') &&
      name.endsWith('.csv')
    );
  }) || null;
}

function buildFrameUrlMap(files) {
  const map = new Map();

  files.forEach(file => {
    const relativePath = (file.webkitRelativePath || file.name).replaceAll('\\', '/');

    if (
      relativePath.toLowerCase().includes('frames_l0001') &&
      relativePath.toLowerCase().endsWith('.png')
    ) {
      const normalized = normalizePath(relativePath);
      const fileNameOnly = normalizePath(file.name);

      const objectUrl = URL.createObjectURL(file);

      map.set(normalized, objectUrl);
      map.set(fileNameOnly, objectUrl);

      const framesIndex = normalized.indexOf('frames_l0001/');
      if (framesIndex !== -1) {
        map.set(normalized.slice(framesIndex), objectUrl);
      }
    }
  });

  return map;
}

function normalizePath(path) {
  return String(path)
    .replaceAll('\\', '/')
    .toLowerCase();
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

function cleanHeatmapRow(row) {
  return {
    layer: toNumber(row.layer),
    sampleIndex: toNumber(row.sample_index),
    timeS: toNumber(row.time_s),
    imageFile: row.image_file,
    x: toNumber(row.x),
    y: toNumber(row.y),
    ltz: toNumber(row.ltz),
    heatmapValue: toNumber(row.heatmap_value),
    spreadingScore: toNumber(row.spreading_score),
    intensityScore: toNumber(row.intensity_score),
    hotAreaPx: toNumber(row.hot_area_px),
    meanIntensity: toNumber(row.mean_intensity),
    xyptPower: toNumber(row.xypt_power),
    daqPower: toNumber(row.daq_p_w)
  };
}

function toNumber(value) {
  const number = Number(value);

  return Number.isFinite(number) ? number : null;
}

function computeBounds() {
  const xs = heatmapRows.map(row => row.x).filter(Number.isFinite);
  const ys = heatmapRows.map(row => row.y).filter(Number.isFinite);

  heatmapState.xMin = Math.min(...xs);
  heatmapState.xMax = Math.max(...xs);
  heatmapState.yMin = Math.min(...ys);
  heatmapState.yMax = Math.max(...ys);

  if (heatmapState.xMin === heatmapState.xMax) {
    heatmapState.xMax += 1;
  }

  if (heatmapState.yMin === heatmapState.yMax) {
    heatmapState.yMax += 1;
  }
}

function configureSlider() {
  const slider = document.getElementById('meltPoolSlider');

  if (!slider) return;

  slider.min = 0;
  slider.max = Math.max(0, heatmapRows.length - 1);
  slider.value = 0;

  slider.addEventListener('input', () => {
    renderMeltPoolHeatmap(Number(slider.value));
  });
}

function renderMeltPoolHeatmap(index) {
  heatmapState.currentIndex = Math.max(
    0,
    Math.min(index, heatmapRows.length - 1)
  );

  drawHeatmapCanvas();
  updateFrameImage();
  updateReadout();
}

function drawHeatmapCanvas() {
  const canvas = document.getElementById('meltPoolHeatmapCanvas');

  if (!canvas) return;

  const ctx = canvas.getContext('2d');
  const width = canvas.width;
  const height = canvas.height;

  ctx.clearRect(0, 0, width, height);

  ctx.fillStyle = '#050814';
  ctx.fillRect(0, 0, width, height);

  drawAxes(ctx, width, height);

  const currentIndex = heatmapState.currentIndex;

  for (let i = 0; i <= currentIndex; i++) {
    const row = heatmapRows[i];
    drawPoint(ctx, row, i === currentIndex);
  }
}

function drawAxes(ctx, width, height) {
  ctx.strokeStyle = 'rgba(149, 163, 184, 0.35)';
  ctx.lineWidth = 1;

  ctx.strokeRect(40, 20, width - 60, height - 60);

  ctx.fillStyle = '#95a3b8';
  ctx.font = '12px sans-serif';

  ctx.fillText(`X: ${formatNumber(heatmapState.xMin)} to ${formatNumber(heatmapState.xMax)}`, 45, height - 18);
  ctx.save();
  ctx.translate(14, height / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.fillText(`Y: ${formatNumber(heatmapState.yMin)} to ${formatNumber(heatmapState.yMax)}`, 0, 0);
  ctx.restore();

  drawLegend(ctx, width, height);
}

function drawLegend(ctx, width) {
  const x = width - 145;
  const y = 28;
  const legendWidth = 105;
  const legendHeight = 10;

  const gradient = ctx.createLinearGradient(x, y, x + legendWidth, y);
  gradient.addColorStop(0, '#1d4ed8');
  gradient.addColorStop(0.5, '#facc15');
  gradient.addColorStop(1, '#7f1d1d');

  ctx.fillStyle = gradient;
  ctx.fillRect(x, y, legendWidth, legendHeight);

  ctx.fillStyle = '#95a3b8';
  ctx.font = '11px sans-serif';
  ctx.fillText('low', x, y + 24);
  ctx.fillText('high', x + legendWidth - 24, y + 24);
}

function drawPoint(ctx, row, isCurrent) {
  const point = mapToCanvas(row.x, row.y);

  ctx.beginPath();
  ctx.arc(point.x, point.y, isCurrent ? 6 : 3, 0, Math.PI * 2);
  ctx.fillStyle = colorFromHeatmapValue(row.heatmapValue);
  ctx.fill();

  if (isCurrent) {
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 2;
    ctx.stroke();
  }
}

function mapToCanvas(x, y) {
  const canvas = document.getElementById('meltPoolHeatmapCanvas');
  const width = canvas.width;
  const height = canvas.height;

  const plotLeft = 40;
  const plotRight = width - 20;
  const plotTop = 20;
  const plotBottom = height - 40;

  const xNorm = (x - heatmapState.xMin) / (heatmapState.xMax - heatmapState.xMin);
  const yNorm = (y - heatmapState.yMin) / (heatmapState.yMax - heatmapState.yMin);

  return {
    x: plotLeft + xNorm * (plotRight - plotLeft),
    y: plotBottom - yNorm * (plotBottom - plotTop)
  };
}

function colorFromHeatmapValue(value) {
  const t = Math.max(0, Math.min(1, value ?? 0));

  if (t < 0.5) {
    const local = t / 0.5;
    return interpolateColor('#1d4ed8', '#facc15', local);
  }

  const local = (t - 0.5) / 0.5;
  return interpolateColor('#facc15', '#7f1d1d', local);
}

function interpolateColor(colorA, colorB, t) {
  const a = hexToRgb(colorA);
  const b = hexToRgb(colorB);

  const r = Math.round(a.r + (b.r - a.r) * t);
  const g = Math.round(a.g + (b.g - a.g) * t);
  const blue = Math.round(a.b + (b.b - a.b) * t);

  return `rgb(${r}, ${g}, ${blue})`;
}

function hexToRgb(hex) {
  const clean = hex.replace('#', '');

  return {
    r: parseInt(clean.slice(0, 2), 16),
    g: parseInt(clean.slice(2, 4), 16),
    b: parseInt(clean.slice(4, 6), 16)
  };
}

function updateFrameImage() {
  const image = document.getElementById('meltPoolFrameImage');

  if (!image) return;

  const row = heatmapRows[heatmapState.currentIndex];

  if (!row?.imageFile) {
    image.removeAttribute('src');
    return;
  }

  const normalizedImageFile = normalizePath(row.imageFile);
  const url =
    frameUrlMap.get(normalizedImageFile) ||
    frameUrlMap.get(normalizedImageFile.split('/').pop());

  if (url) {
    image.src = url;
  } else {
    image.removeAttribute('src');
  }
}

function updateReadout() {
  const readout = document.getElementById('meltPoolReadout');
  const slider = document.getElementById('meltPoolSlider');

  if (!readout) return;

  const row = heatmapRows[heatmapState.currentIndex];

  if (slider) {
    slider.value = heatmapState.currentIndex;
  }

  readout.innerHTML = `
    <div class="metadata-item"><span>Frame</span><strong>${row.sampleIndex ?? heatmapState.currentIndex}</strong></div>
    <div class="metadata-item"><span>Time</span><strong>${formatNumber(row.timeS)} s</strong></div>
    <div class="metadata-item"><span>X</span><strong>${formatNumber(row.x)}</strong></div>
    <div class="metadata-item"><span>Y</span><strong>${formatNumber(row.y)}</strong></div>
    <div class="metadata-item"><span>LTZ</span><strong>${formatNumber(row.ltz)}</strong></div>
    <div class="metadata-item"><span>Heatmap value</span><strong>${formatNumber(row.heatmapValue)}</strong></div>
    <div class="metadata-item"><span>Spreading score</span><strong>${formatNumber(row.spreadingScore)}</strong></div>
    <div class="metadata-item"><span>Intensity score</span><strong>${formatNumber(row.intensityScore)}</strong></div>
    <div class="metadata-item"><span>Hot area</span><strong>${formatNumber(row.hotAreaPx)} px</strong></div>
    <div class="metadata-item"><span>Mean intensity</span><strong>${formatNumber(row.meanIntensity)}</strong></div>
  `;
}

function updateStatus(message) {
  const status = document.getElementById('meltPoolFrameStatus');

  if (status) {
    status.textContent = message;
  }
}

function formatNumber(value) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '—';
  }

  return Number(value).toLocaleString(undefined, {
    maximumFractionDigits: 4
  });
}