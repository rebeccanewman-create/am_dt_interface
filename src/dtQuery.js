let dtState = {
  manifest: null,
  validationReport: null,
  queryIndex: null,
  partSummary: [],
  layerSummary: [],
  loaded: false
};

export async function setupDTQueryFromFolder(files) {
  const input = document.getElementById('dtQuestionInput');
  const askButton = document.getElementById('dtAskButton');
  const output = document.getElementById('dtAnswerOutput');
  const suggestionButtons = document.querySelectorAll('.dt-suggestion');

  if (!input || !askButton || !output) {
    console.warn('DT query elements are missing from index.html.');
    return;
  }

  try {
    const manifestFile = findFile(files, 'manifest.json');
    const validationFile = findFile(files, 'validation_report.json');
    const queryIndexFile = findFile(files, 'dt_query_index.json');
    const partSummaryFile = findFile(files, 'part_summary.csv');
    const layerSummaryFile = findFile(files, 'layer_summary.csv');

    if (!manifestFile) throw new Error('Missing manifest.json');
    if (!validationFile) throw new Error('Missing validation_report.json');
    if (!partSummaryFile) throw new Error('Missing part_summary.csv');
    if (!layerSummaryFile) throw new Error('Missing layer_summary.csv');

    dtState.manifest = JSON.parse(await manifestFile.text());
    dtState.validationReport = JSON.parse(await validationFile.text());
    dtState.queryIndex = queryIndexFile ? JSON.parse(await queryIndexFile.text()) : null;

    dtState.partSummary = parseCsv(await partSummaryFile.text()).map(normalizeRow);
    dtState.layerSummary = parseCsv(await layerSummaryFile.text()).map(normalizeRow);
    dtState.loaded = true;

    output.innerHTML = `
      <p><strong>DT query layer loaded.</strong></p>
      <p>You can now ask about package status, part comparisons, top layers, or metric meanings.</p>
      <div class="query-source">
        Loaded sources: manifest.json, validation_report.json, part_summary.csv, layer_summary.csv
      </div>
    `;

    console.log('DT query layer loaded successfully.');
    console.log('Part summary rows:', dtState.partSummary.length);
    console.log('Layer summary rows:', dtState.layerSummary.length);

  } catch (error) {
    console.error('DT query setup error:', error);

    dtState.loaded = false;

    output.innerHTML = `
      <p><strong>DT query layer failed to load.</strong></p>
      <p>${escapeHtml(error.message)}</p>
      <div class="query-source">
        The uploaded folder must contain manifest.json, validation_report.json,
        processed/part_summary.csv, and processed/layer_summary.csv.
      </div>
    `;

    return;
  }

  askButton.onclick = () => {
    answerQuestion(input.value);
  };

  input.onkeydown = event => {
    if (event.key === 'Enter') {
      answerQuestion(input.value);
    }
  };

  suggestionButtons.forEach(button => {
    button.onclick = () => {
      const question = button.dataset.question || '';
      input.value = question;
      answerQuestion(question);
    };
  });
}

function findFile(files, targetName) {
  const target = targetName.toLowerCase();

  return files.find(file => {
    const path = (file.webkitRelativePath || file.name).toLowerCase();
    return path.endsWith(target);
  });
}

function answerQuestion(question) {
  const output = document.getElementById('dtAnswerOutput');

  if (!output) return;

  const q = String(question || '').trim();

  if (!q) {
    output.innerHTML = `<p>Type a question first.</p>`;
    return;
  }

  if (!dtState.loaded) {
    output.innerHTML = `<p><strong>No DT package loaded.</strong></p>`;
    return;
  }

  const result = routeQuestion(q);

  output.innerHTML = renderResult(result);
  console.log('DT query result:', result);
}

function routeQuestion(question) {
  const q = question.toLowerCase();

  const partId = detectPartId(q);
  const layer = detectLayer(q);
  const metric = detectMetric(q);

  if (
    q.includes('status') ||
    q.includes('valid') ||
    q.includes('complete') ||
    q.includes('package')
  ) {
    return getPackageStatus();
  }

  if (
    q.includes('what does') ||
    q.includes('explain') ||
    q.includes('meaning') ||
    q.includes('mean')
  ) {
    return explainMetric(metric);
  }

  if (partId !== null && layer !== null) {
    return getLayerSummary(partId, layer);
  }

  if (q.includes('top') && q.includes('layer')) {
    return getTopLayers(metric, partId, 5);
  }

  if (
    q.includes('highest') ||
    q.includes('compare') ||
    q.includes('which part') ||
    q.includes('most')
  ) {
    return compareParts(metric);
  }

  if (partId !== null) {
    return getPartSummary(partId);
  }

  return {
    tool: 'unknown',
    answer: 'I could not match that question to a DT tool yet. Try asking about highest spread, highest intensity, top layers, package status, or a specific part.',
    source: 'dt_query_index.json'
  };
}

function getPackageStatus() {
  const report = dtState.validationReport;
  const actual = report.actual || {};
  const issues = report.issues || [];

  let answer = `The DT package status is ${report.status}. It contains ${formatNumber(actual.total_points)} melt pool points, ${actual.layers_found} layers, and parts ${(actual.parts_found || []).join(', ')}.`;

  if (issues.length > 0) {
    answer += ` Issues found: ${issues.join('; ')}.`;
  } else {
    answer += ' No validation issues were reported.';
  }

  return {
    tool: 'get_package_status',
    answer,
    source: 'validation_report.json'
  };
}

function compareParts(metric) {
  const config = getMetricConfig(metric);

  const rows = [...dtState.partSummary]
    .filter(row => Number.isFinite(row[config.partColumn]))
    .sort((a, b) => b[config.partColumn] - a[config.partColumn]);

  if (!rows.length) {
    return {
      tool: 'compare_parts',
      answer: 'No usable part summary data was found.',
      source: 'processed/part_summary.csv'
    };
  }

  const best = rows[0];

  const detailsHtml = rows
    .map(row => `Part ${row.part_id}: ${row[config.partColumn].toFixed(4)}`)
    .join('<br>');

  return {
    tool: 'compare_parts',
    answer: `Part ${best.part_id} has the highest average ${config.label.toLowerCase()} with a value of ${best[config.partColumn].toFixed(4)}.`,
    source: 'processed/part_summary.csv',
    detailsHtml
  };
}

function getPartSummary(partId) {
  const row = dtState.partSummary.find(item => item.part_id === partId);

  if (!row) {
    return {
      tool: 'get_part_summary',
      answer: `No summary was found for Part ${partId}.`,
      source: 'processed/part_summary.csv'
    };
  }

  return {
    tool: 'get_part_summary',
    answer: `Part ${partId} has ${formatNumber(row.point_count)} points across ${row.layer_count} layers. Average intensity is ${row.avg_intensity_score.toFixed(4)}, average spread is ${row.avg_spreading_score.toFixed(4)}, and average combined heatmap value is ${row.avg_heatmap_value.toFixed(4)}.`,
    source: 'processed/part_summary.csv'
  };
}

function getLayerSummary(partId, layer) {
  const row = dtState.layerSummary.find(item =>
    item.part_id === partId && item.layer === layer
  );

  if (!row) {
    return {
      tool: 'get_layer_summary',
      answer: `No layer summary was found for Part ${partId}, Layer ${layer}.`,
      source: 'processed/layer_summary.csv'
    };
  }

  return {
    tool: 'get_layer_summary',
    answer: `For Part ${partId}, Layer ${layer}, average intensity is ${row.avg_intensity_score.toFixed(4)}, average spread is ${row.avg_spreading_score.toFixed(4)}, and average heatmap value is ${row.avg_heatmap_value.toFixed(4)}.`,
    source: 'processed/layer_summary.csv'
  };
}

function getTopLayers(metric, partId = null, n = 5) {
  const config = getMetricConfig(metric);

  let rows = [...dtState.layerSummary];

  if (partId !== null) {
    rows = rows.filter(row => row.part_id === partId);
  }

  rows = rows
    .filter(row => Number.isFinite(row[config.layerColumn]))
    .sort((a, b) => b[config.layerColumn] - a[config.layerColumn])
    .slice(0, n);

  if (!rows.length) {
    return {
      tool: 'get_top_layers',
      answer: 'No matching layers were found.',
      source: 'processed/layer_summary.csv'
    };
  }

  const best = rows[0];

  const detailsHtml = rows
    .map(row => `Part ${row.part_id}, Layer ${row.layer}: ${row[config.layerColumn].toFixed(4)}`)
    .join('<br>');

  const partText = partId === null ? '' : ` for Part ${partId}`;

  return {
    tool: 'get_top_layers',
    answer: `The highest average ${config.label.toLowerCase()} layer${partText} is Part ${best.part_id}, Layer ${best.layer}, with a value of ${best[config.layerColumn].toFixed(4)}.`,
    source: 'processed/layer_summary.csv',
    detailsHtml
  };
}

function explainMetric(metric) {
  const config = getMetricConfig(metric);
  const manifestMetrics = dtState.manifest?.metrics || {};
  const info = manifestMetrics[config.manifestKey];

  if (info) {
    return {
      tool: 'explain_metric',
      answer: `${config.manifestKey} means: ${info.meaning} Caution: ${info.caution}`,
      source: 'manifest.json'
    };
  }

  return {
    tool: 'explain_metric',
    answer: `${config.label} is a relative melt pool signal used for comparison. It is not calibrated temperature or absolute defect proof.`,
    source: 'manifest.json'
  };
}

function detectPartId(text) {
  const match = text.match(/part\s*(\d+)/);
  return match ? Number(match[1]) : null;
}

function detectLayer(text) {
  const match = text.match(/layer\s*(\d+)/);
  return match ? Number(match[1]) : null;
}

function detectMetric(text) {
  if (text.includes('intensity') || text.includes('brightness') || text.includes('bright')) {
    return 'intensity';
  }

  if (text.includes('spread') || text.includes('spreading') || text.includes('area')) {
    return 'spread';
  }

  return 'heatmap';
}

function getMetricConfig(metric) {
  if (metric === 'intensity') {
    return {
      label: 'Intensity',
      partColumn: 'avg_intensity_score',
      layerColumn: 'avg_intensity_score',
      manifestKey: 'intensity_score'
    };
  }

  if (metric === 'spread') {
    return {
      label: 'Spread',
      partColumn: 'avg_spreading_score',
      layerColumn: 'avg_spreading_score',
      manifestKey: 'spreading_score'
    };
  }

  return {
    label: 'Combined heatmap value',
    partColumn: 'avg_heatmap_value',
    layerColumn: 'avg_heatmap_value',
    manifestKey: 'heatmap_value'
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

function normalizeRow(row) {
  const clean = {};

  for (const [key, value] of Object.entries(row)) {
    const number = Number(value);

    if (value !== '' && Number.isFinite(number)) {
      clean[key] = number;
    } else {
      clean[key] = value;
    }
  }

  return clean;
}

function renderResult(result) {
  const details = result.detailsHtml
    ? `<div class="query-source">${result.detailsHtml}</div>`
    : '';

  return `
    <p><strong>${escapeHtml(result.answer)}</strong></p>
    ${details}
    <div class="query-source">
      Tool used: <code>${escapeHtml(result.tool)}</code><br>
      Source: <code>${escapeHtml(result.source)}</code>
    </div>
  `;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

function formatNumber(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number.toLocaleString() : 'unknown';
}