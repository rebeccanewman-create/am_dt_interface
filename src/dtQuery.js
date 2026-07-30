const DEFAULT_API_URL = 'http://127.0.0.1:8001';

const dtState = {
  manifest: null,
  validationReport: null,
  queryIndex: null,
  partSummary: [],
  layerSummary: [],
  localPackageLoaded: false,
  backendReachable: false,
  backendHealth: null,
  backendUrl: loadBackendUrl(),
  conversationId: createConversationId(),
  currentViewerAction: null,
  uiInitialized: false
};

export function initializeDTQueryUI() {
  if (dtState.uiInitialized) return;
  dtState.uiInitialized = true;

  const input = document.getElementById('dtQuestionInput');
  const askButton = document.getElementById('dtAskButton');
  const clearButton = document.getElementById('dtClearButton');
  const connectButton = document.getElementById('dtConnectButton');
  const apiInput = document.getElementById('dtApiUrlInput');
  const suggestionButtons = document.querySelectorAll('.dt-suggestion');

  if (!input || !askButton) {
    console.warn('DT query controls are missing from index.html.');
    return;
  }

  if (apiInput) apiInput.value = dtState.backendUrl;

  askButton.addEventListener('click', () => {
    answerQuestion(input.value);
  });

  input.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      answerQuestion(input.value);
    }
  });

  clearButton?.addEventListener('click', clearConversation);

  connectButton?.addEventListener('click', async () => {
    const nextUrl = normalizeApiUrl(apiInput?.value || DEFAULT_API_URL);
    dtState.backendUrl = nextUrl;
    window.localStorage.setItem('dtQueryApiUrl', nextUrl);
    if (apiInput) apiInput.value = nextUrl;
    await checkBackendConnection(true);
  });

  suggestionButtons.forEach(button => {
    button.addEventListener('click', () => {
      const question = button.dataset.question || '';
      input.value = question;
      answerQuestion(question);
    });
  });

  document
    .getElementById('dtApplyViewerAction')
    ?.addEventListener('click', applyCurrentViewerAction);

  checkBackendConnection(false);
}

export async function setupDTQueryFromFolder(files) {
  initializeDTQueryUI();

  const output = document.getElementById('dtAnswerOutput');

  try {
    const manifestFile = findFile(files, 'manifest.json');
    const validationFile = findFile(files, 'validation_report.json');
    const queryIndexFile = findFile(files, 'dt_query_index.json');
    const partSummaryFile = findFile(files, 'part_summary.csv');
    const layerSummaryFile = findFile(files, 'layer_summary.csv');

    if (!manifestFile) {
      throw new Error('Missing manifest.json');
    }

    dtState.manifest = JSON.parse(await manifestFile.text());
    dtState.validationReport = validationFile
      ? JSON.parse(await validationFile.text())
      : dtState.manifest.package_status || {};
    dtState.queryIndex = queryIndexFile
      ? JSON.parse(await queryIndexFile.text())
      : null;
    dtState.partSummary = partSummaryFile
      ? parseCsv(await partSummaryFile.text()).map(normalizeRow)
      : normalizeManifestPartSummary(dtState.manifest);
    dtState.layerSummary = layerSummaryFile
      ? parseCsv(await layerSummaryFile.text()).map(normalizeRow)
      : [];
    dtState.localPackageLoaded = true;

    await checkBackendConnection(false);

    if (output) {
      output.innerHTML = renderWelcomeMessage();
    }

    console.log('DT query package context loaded.', {
      buildId: dtState.manifest?.build_id,
      partSummaryRows: dtState.partSummary.length,
      layerSummaryRows: dtState.layerSummary.length,
      backendReachable: dtState.backendReachable
    });
  } catch (error) {
    console.error('DT query setup error:', error);
    dtState.localPackageLoaded = false;

    if (output) {
      output.innerHTML = `
        <p><strong>DT package context failed to load.</strong></p>
        <p>${escapeHtml(error.message)}</p>
        <div class="query-source">
          The selected folder needs a readable <code>manifest.json</code>.
        </div>
      `;
    }
  }
}

async function answerQuestion(question) {
  const output = document.getElementById('dtAnswerOutput');
  const askButton = document.getElementById('dtAskButton');
  const input = document.getElementById('dtQuestionInput');
  const cleanQuestion = String(question || '').trim();

  if (!output || !askButton) return;

  if (!cleanQuestion) {
    output.innerHTML = '<p>Type a question first.</p>';
    return;
  }

  setBusy(true);
  output.innerHTML = `
    <div class="dt-thinking">
      <span class="dt-spinner" aria-hidden="true"></span>
      <div>
        <strong>Analyzing the digital twin…</strong>
        <p>Checking available tools and evidence.</p>
      </div>
    </div>
  `;

  try {
    if (dtState.backendReachable) {
      const response = await fetchJson(
        `${dtState.backendUrl}/api/chat`,
        {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            question: cleanQuestion,
            conversation_id: dtState.conversationId,
            client_context: getViewerContext()
          })
        },
        120000
      );

      dtState.conversationId =
        response.conversation_id || dtState.conversationId;
      dtState.currentViewerAction = response.viewer_action || null;
      output.innerHTML = renderAIResponse(response);
      updateViewerActionButton();
      console.log('AI DT query response:', response);
    } else {
      if (!dtState.localPackageLoaded) {
        throw new Error(
          'No query backend or local DT package is available. Start the backend or select a package folder.'
        );
      }

      const result = routeOfflineQuestion(cleanQuestion);
      dtState.currentViewerAction = result.viewerAction || null;
      output.innerHTML = renderOfflineResult(result);
      updateViewerActionButton();
    }

    if (input) input.value = cleanQuestion;
  } catch (error) {
    console.error('DT question error:', error);
    output.innerHTML = `
      <p><strong>The question could not be completed.</strong></p>
      <p>${escapeHtml(error.message)}</p>
      <div class="query-source">
        Backend: <code>${escapeHtml(dtState.backendUrl)}</code><br>
        Check that the private backend terminal is still running.
      </div>
    `;
  } finally {
    setBusy(false);
  }
}

async function checkBackendConnection(showFailure) {
  const status = document.getElementById('dtBackendStatus');

  if (status) {
    status.className = 'dt-backend-status is-checking';
    status.textContent = 'Checking AI backend…';
  }

  try {
    const health = await fetchJson(
      `${dtState.backendUrl}/health`,
      {method: 'GET'},
      5000
    );
    dtState.backendReachable = true;
    dtState.backendHealth = health;

    const mismatch =
      dtState.manifest?.build_id &&
      health.build_id &&
      dtState.manifest.build_id !== health.build_id;

    if (status) {
      status.className = mismatch
        ? 'dt-backend-status is-warning'
        : 'dt-backend-status is-connected';

      if (mismatch) {
        status.textContent =
          `Connected, but backend package is ${health.build_id} while the viewer loaded ${dtState.manifest.build_id}.`;
      } else if (health.llm_configured) {
        status.textContent =
          `AI connected · ${health.llm_model || 'private model'} · ${health.available_datasets.length} datasets`;
      } else {
        status.textContent =
          `Backend connected · offline tools · ${health.available_datasets.length} datasets`;
      }
    }
  } catch (error) {
    dtState.backendReachable = false;
    dtState.backendHealth = null;

    if (status) {
      status.className = 'dt-backend-status is-offline';
      status.textContent = dtState.localPackageLoaded
        ? 'AI backend offline · browser tools remain available'
        : 'AI backend offline';
    }

    if (showFailure) {
      const output = document.getElementById('dtAnswerOutput');
      if (output) {
        output.innerHTML = `
          <p><strong>Could not connect to the private backend.</strong></p>
          <p>${escapeHtml(error.message)}</p>
          <div class="query-source">
            Expected: <code>${escapeHtml(dtState.backendUrl)}</code>
          </div>
        `;
      }
    }
  }
}

async function clearConversation() {
  const oldId = dtState.conversationId;
  dtState.conversationId = createConversationId();
  dtState.currentViewerAction = null;

  if (dtState.backendReachable && oldId) {
    try {
      await fetchJson(
        `${dtState.backendUrl}/api/conversations/${encodeURIComponent(oldId)}/clear`,
        {method: 'POST'},
        5000
      );
    } catch (error) {
      console.warn('Could not clear backend conversation:', error);
    }
  }

  const input = document.getElementById('dtQuestionInput');
  const output = document.getElementById('dtAnswerOutput');
  if (input) input.value = '';
  if (output) output.innerHTML = renderWelcomeMessage();
  updateViewerActionButton();
}

function renderWelcomeMessage() {
  const buildId = dtState.manifest?.build_id || 'loaded package';

  if (dtState.backendReachable && dtState.backendHealth?.llm_configured) {
    return `
      <p><strong>AI query service ready for ${escapeHtml(buildId)}.</strong></p>
      <p>
        Ask about parts, layers, melt-pool signals, XYPT, XCT,
        registration, comparisons, relationships, or general AM concepts.
      </p>
      <div class="query-source">
        Quantitative claims are calculated by read-only DT tools and shown
        with evidence.
      </div>
    `;
  }

  if (dtState.backendReachable) {
    return `
      <p><strong>DT tools ready for ${escapeHtml(buildId)}.</strong></p>
      <p>
        The backend is connected without an LLM key. Direct package,
        comparison, layer, and registration questions still work.
      </p>
    `;
  }

  return `
    <p><strong>Browser query tools ready for ${escapeHtml(buildId)}.</strong></p>
    <p>
      Start the private backend to enable broad questions, conversation,
      cross-dataset reasoning, and general AM explanations.
    </p>
  `;
}

function renderAIResponse(response) {
  const answer = formatPlainText(response.answer || 'No answer returned.');
  const evidence = renderEvidence(response.evidence || []);
  const limitations = renderLimitations(response.limitations || []);
  const trace = renderToolTrace(response.tool_trace || []);
  const modeLabel = {
    native_tools: 'AI + native DT tools',
    grounded_context: 'AI + grounded DT context',
    offline_tools: 'Deterministic DT tools'
  }[response.mode] || response.mode || 'DT query';

  return `
    <article class="dt-answer">
      <div class="dt-answer-text">${answer}</div>
      ${evidence}
      ${limitations}
      ${trace}
      <div class="query-source">
        Mode: <code>${escapeHtml(modeLabel)}</code>
        ${response.provider_model
          ? `<br>Model: <code>${escapeHtml(response.provider_model)}</code>`
          : ''}
      </div>
    </article>
  `;
}

function renderEvidence(items) {
  if (!items.length) return '';

  return `
    <details class="dt-result-details" open>
      <summary>Evidence (${items.length})</summary>
      <ol class="dt-evidence-list">
        ${items.map(item => `
          <li>
            <code>${escapeHtml(item.source || 'unknown source')}</code>
            <span>${escapeHtml(item.description || '')}</span>
            ${Number.isFinite(Number(item.rows_used))
              ? `<small>${Number(item.rows_used).toLocaleString()} rows used</small>`
              : ''}
          </li>
        `).join('')}
      </ol>
    </details>
  `;
}

function renderLimitations(items) {
  const cleanItems = [...new Set(items.filter(Boolean))];
  if (!cleanItems.length) return '';

  return `
    <details class="dt-result-details">
      <summary>Limitations (${cleanItems.length})</summary>
      <ul class="dt-limitations-list">
        ${cleanItems.map(item => `<li>${escapeHtml(item)}</li>`).join('')}
      </ul>
    </details>
  `;
}

function renderToolTrace(items) {
  if (!items.length) return '';

  return `
    <details class="dt-result-details">
      <summary>Calculations and tools (${items.length})</summary>
      <ul class="dt-tool-list">
        ${items.map(item => `
          <li class="${item.error ? 'has-error' : ''}">
            <code>${escapeHtml(item.tool || 'unknown')}</code>
            <span>${escapeHtml(item.summary || '')}</span>
          </li>
        `).join('')}
      </ul>
    </details>
  `;
}

function updateViewerActionButton() {
  const button = document.getElementById('dtApplyViewerAction');
  if (!button) return;

  button.hidden = !dtState.currentViewerAction;
}

function applyCurrentViewerAction() {
  const action = dtState.currentViewerAction;
  if (!action) return;

  if (action.part_id != null) {
    setSelectAndDispatch('stlPartSelect', action.part_id);
    setSelectAndDispatch('xyptPartSelect', action.part_id);
    setSelectAndDispatch('xctPartSelect', action.part_id);
  }

  const start = action.layer_start ?? action.layer;
  const end = action.layer_end ?? action.layer;

  if (start != null) {
    setInputAndDispatch('stlStartLayerInput', start);
    setInputAndDispatch('xctStartLayer', start);
  }

  if (end != null) {
    setInputAndDispatch('stlEndLayerInput', end);
    setInputAndDispatch('stlLayerSlider', end);
    setInputAndDispatch('xyptLayerInput', end);
    setInputAndDispatch('xyptLayerSlider', end);
    setInputAndDispatch('xctEndLayer', end);
  }

  document.getElementById('xctApplyLayerFilter')?.click();
}

function setSelectAndDispatch(id, value) {
  const element = document.getElementById(id);
  if (!element) return;
  element.value = String(value);
  element.dispatchEvent(new Event('change', {bubbles: true}));
}

function setInputAndDispatch(id, value) {
  const element = document.getElementById(id);
  if (!element) return;
  element.value = String(value);
  element.dispatchEvent(new Event('input', {bubbles: true}));
  element.dispatchEvent(new Event('change', {bubbles: true}));
}

function getViewerContext() {
  return {
    viewer_build_id: dtState.manifest?.build_id || null,
    selected_part: numericValue(
      document.getElementById('stlPartSelect')?.value
    ),
    melt_pool_layer_start: numericValue(
      document.getElementById('stlStartLayerInput')?.value
    ),
    melt_pool_layer_end: numericValue(
      document.getElementById('stlEndLayerInput')?.value
    ),
    xypt_layer: numericValue(
      document.getElementById('xyptLayerInput')?.value
    ),
    xct_layer_start: numericValue(
      document.getElementById('xctStartLayer')?.value
    ),
    xct_layer_end: numericValue(
      document.getElementById('xctEndLayer')?.value
    ),
    visible_overlays: {
      melt_pool: isChecked('meltPoolOverlayToggle'),
      xypt_points: isChecked('xyptShowPoints'),
      xypt_path: isChecked('xyptShowPath'),
      xct_points: isChecked('xctShowPoints'),
      xct_surface: isChecked('xctShowSurface'),
      cad_stl: isChecked('stlModelVisibleToggle')
    }
  };
}

function routeOfflineQuestion(question) {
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
    return getOfflinePackageStatus();
  }

  if (
    q.includes('register') ||
    q.includes('coordinate') ||
    q.includes('datum') ||
    q.includes('outside') ||
    q.includes('hidden')
  ) {
    return getOfflineRegistrationSummary(partId);
  }

  if (
    q.includes('what does') ||
    q.includes('explain') ||
    q.includes('meaning') ||
    q.includes('mean')
  ) {
    return explainOfflineMetric(metric);
  }

  if (partId !== null && layer !== null) {
    return getOfflineLayerSummary(partId, layer);
  }

  if (q.includes('top') && q.includes('layer')) {
    return getOfflineTopLayers(metric, partId, 5);
  }

  if (
    q.includes('highest') ||
    q.includes('compare') ||
    q.includes('which part') ||
    q.includes('most')
  ) {
    return compareOfflineParts(metric);
  }

  if (partId !== null) {
    return getOfflinePartSummary(partId);
  }

  return {
    tool: 'offline_router',
    answer:
      'This question needs the private AI backend. The browser fallback can answer package status, metric meanings, part comparisons, top layers, registration questions, and specific part/layer summaries.',
    source: 'browser fallback',
    limitations: [
      'The private LLM backend is not connected.'
    ]
  };
}

function getOfflinePackageStatus() {
  const report = dtState.validationReport || {};
  const actual = report.actual || report;
  const manifestStatus = dtState.manifest?.package_status || {};
  const status = report.status || manifestStatus.status || 'unknown';
  const totalPoints =
    actual.total_points ?? manifestStatus.total_points ?? 'unknown';
  const layers =
    actual.layers_found ?? manifestStatus.layers_found ?? 'unknown';
  const parts =
    actual.parts_found ?? manifestStatus.parts_found ?? [];

  return {
    tool: 'get_package_status',
    answer:
      `The DT package status is ${status}. It reports ${formatNumber(totalPoints)} melt-pool points, ${layers} layers, and parts ${Array.isArray(parts) ? parts.join(', ') : parts}.`,
    source: 'manifest.json / validation_report.json'
  };
}

function compareOfflineParts(metric) {
  const config = getMetricConfig(metric);
  const rows = [...dtState.partSummary]
    .filter(row => Number.isFinite(row[config.partColumn]))
    .sort((a, b) => b[config.partColumn] - a[config.partColumn]);

  if (!rows.length) {
    return {
      tool: 'compare_parts',
      answer: 'No usable part summary data was found.',
      source: 'processed/part_summary.csv / manifest.json'
    };
  }

  const best = rows[0];
  return {
    tool: 'compare_parts',
    answer:
      `Part ${best.part_id} has the highest average ${config.label.toLowerCase()} at ${best[config.partColumn].toFixed(4)}.`,
    source: 'processed/part_summary.csv / manifest.json',
    details: rows.map(row =>
      `Part ${row.part_id}: ${row[config.partColumn].toFixed(4)}`
    )
  };
}

function getOfflinePartSummary(partId) {
  const row = dtState.partSummary.find(item => item.part_id === partId);
  if (!row) {
    return {
      tool: 'get_part_summary',
      answer: `No summary was found for Part ${partId}.`,
      source: 'processed/part_summary.csv / manifest.json'
    };
  }

  return {
    tool: 'get_part_summary',
    answer:
      `Part ${partId} has ${formatNumber(row.point_count)} melt-pool points across ${row.layer_count} layers. Average intensity is ${formatFixed(row.avg_intensity_score)}, average spread is ${formatFixed(row.avg_spreading_score)}, and average heatmap value is ${formatFixed(row.avg_heatmap_value)}.`,
    source: 'processed/part_summary.csv / manifest.json',
    viewerAction: {part_id: partId}
  };
}

function getOfflineLayerSummary(partId, layer) {
  const row = dtState.layerSummary.find(item =>
    item.part_id === partId && item.layer === layer
  );
  if (!row) {
    return {
      tool: 'get_layer_summary',
      answer:
        `No browser-side layer summary was found for Part ${partId}, Layer ${layer}. The backend may still be able to calculate it from point data.`,
      source: 'processed/layer_summary.csv'
    };
  }

  return {
    tool: 'get_layer_summary',
    answer:
      `For Part ${partId}, Layer ${layer}, average intensity is ${formatFixed(row.avg_intensity_score)}, average spread is ${formatFixed(row.avg_spreading_score)}, and average heatmap value is ${formatFixed(row.avg_heatmap_value)}.`,
    source: 'processed/layer_summary.csv',
    viewerAction: {
      part_id: partId,
      layer_start: layer,
      layer_end: layer
    }
  };
}

function getOfflineTopLayers(metric, partId, n) {
  const config = getMetricConfig(metric);
  let rows = [...dtState.layerSummary];
  if (partId !== null) rows = rows.filter(row => row.part_id === partId);

  rows = rows
    .filter(row => Number.isFinite(row[config.layerColumn]))
    .sort((a, b) => b[config.layerColumn] - a[config.layerColumn])
    .slice(0, n);

  if (!rows.length) {
    return {
      tool: 'get_top_layers',
      answer:
        'No browser-side layer summary is available. Start the backend to calculate this from the registered point data.',
      source: 'processed/layer_summary.csv'
    };
  }

  const best = rows[0];
  return {
    tool: 'get_top_layers',
    answer:
      `The highest average ${config.label.toLowerCase()} layer is Part ${best.part_id}, Layer ${best.layer}, at ${best[config.layerColumn].toFixed(4)}.`,
    source: 'processed/layer_summary.csv',
    details: rows.map(row =>
      `Part ${row.part_id}, Layer ${row.layer}: ${row[config.layerColumn].toFixed(4)}`
    ),
    viewerAction: {
      part_id: best.part_id,
      layer_start: best.layer,
      layer_end: best.layer
    }
  };
}

function explainOfflineMetric(metric) {
  const config = getMetricConfig(metric);
  const info = dtState.manifest?.metrics?.[config.manifestKey];
  const answer = info
    ? `${config.manifestKey}: ${info.meaning} Caution: ${info.caution}`
    : `${config.label} is a relative melt-pool signal. It is not calibrated temperature or absolute defect proof.`;

  return {
    tool: 'explain_metric',
    answer,
    source: 'manifest.json'
  };
}

function getOfflineRegistrationSummary(partId) {
  const registration = dtState.manifest?.coordinate_registration;
  if (!registration) {
    return {
      tool: 'get_registration_quality',
      answer:
        'No coordinate_registration block was found in the selected manifest.',
      source: 'manifest.json'
    };
  }

  const policy = registration.display_policy || {};
  const partText = partId == null ? 'all parts' : `Part ${partId}`;
  return {
    tool: 'get_registration_quality',
    answer:
      `The package uses ${registration.method || 'a recorded registration method'} in the ${registration.canonical_coordinate_system || 'canonical'} coordinate system. For ${partText}, the default display policy is ${policy.default || 'not stated'}, with boundary tolerance ${policy.boundary_tolerance_mm ?? 'not stated'} mm.`,
    source: 'manifest.json',
    limitations: [
      'A display classification is not a quantified registration uncertainty.'
    ],
    viewerAction: partId == null ? null : {part_id: partId}
  };
}

function renderOfflineResult(result) {
  const details = result.details?.length
    ? `<div class="query-source">${result.details.map(escapeHtml).join('<br>')}</div>`
    : '';
  const limitations = renderLimitations(result.limitations || []);

  return `
    <article class="dt-answer">
      <div class="dt-answer-text">${formatPlainText(result.answer)}</div>
      ${details}
      ${limitations}
      <div class="query-source">
        Tool: <code>${escapeHtml(result.tool)}</code><br>
        Source: <code>${escapeHtml(result.source)}</code><br>
        Mode: <code>browser fallback</code>
      </div>
    </article>
  `;
}

function findFile(files, targetName) {
  const target = targetName.toLowerCase();
  const matches = files.filter(file => {
    const path = (file.webkitRelativePath || file.name).toLowerCase();
    return path.endsWith(target);
  });

  if (!matches.length) return null;
  matches.sort((a, b) => {
    const aPath = (a.webkitRelativePath || a.name).toLowerCase();
    const bPath = (b.webkitRelativePath || b.name).toLowerCase();
    const aProcessed = aPath.includes('/processed/') ? 0 : 1;
    const bProcessed = bPath.includes('/processed/') ? 0 : 1;
    return aProcessed - bProcessed || aPath.length - bPath.length;
  });
  return matches[0];
}

function normalizeManifestPartSummary(manifest) {
  const parts = manifest?.parts;
  return Array.isArray(parts)
    ? parts.map(normalizeRow)
    : [];
}

function parseCsv(text) {
  const lines = text
    .replace(/^\uFEFF/, '')
    .split(/\r?\n/)
    .filter(line => line.trim().length > 0);
  if (lines.length < 2) return [];

  const headers = splitCsvLine(lines[0]).map(header => header.trim());
  return lines.slice(1).map(line => {
    const values = splitCsvLine(line);
    return Object.fromEntries(
      headers.map((header, index) => [header, values[index] ?? ''])
    );
  });
}

function splitCsvLine(line) {
  const result = [];
  let current = '';
  let inQuotes = false;

  for (let index = 0; index < line.length; index++) {
    const char = line[index];
    const next = line[index + 1];

    if (char === '"' && inQuotes && next === '"') {
      current += '"';
      index++;
    } else if (char === '"') {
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
    clean[key] =
      value !== '' && Number.isFinite(number)
        ? number
        : value;
  }
  return clean;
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
  if (
    text.includes('intensity') ||
    text.includes('brightness') ||
    text.includes('bright')
  ) return 'intensity';
  if (
    text.includes('spread') ||
    text.includes('spreading') ||
    text.includes('area')
  ) return 'spread';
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

async function fetchJson(url, options, timeoutMs) {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs);

  try {
    const response = await fetch(url, {
      ...options,
      signal: controller.signal
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail =
        typeof data.detail === 'string'
          ? data.detail
          : JSON.stringify(data.detail || data);
      throw new Error(detail || `HTTP ${response.status}`);
    }
    return data;
  } catch (error) {
    if (error.name === 'AbortError') {
      throw new Error('The request timed out.');
    }
    throw error;
  } finally {
    window.clearTimeout(timeout);
  }
}

function setBusy(isBusy) {
  const button = document.getElementById('dtAskButton');
  const input = document.getElementById('dtQuestionInput');
  if (button) {
    button.disabled = isBusy;
    button.textContent = isBusy ? 'Analyzing…' : 'Ask DT';
  }
  if (input) input.disabled = isBusy;
}

function loadBackendUrl() {
  return normalizeApiUrl(
    window.localStorage.getItem('dtQueryApiUrl') || DEFAULT_API_URL
  );
}

function normalizeApiUrl(value) {
  return String(value || DEFAULT_API_URL)
    .trim()
    .replace(/\/+$/, '');
}

function createConversationId() {
  if (window.crypto?.randomUUID) {
    return window.crypto.randomUUID();
  }
  return `dt-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function formatPlainText(value) {
  return escapeHtml(value)
    .replace(/\n{2,}/g, '</p><p>')
    .replace(/\n/g, '<br>');
}

function escapeHtml(value) {
  return String(value ?? '')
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

function formatFixed(value, digits = 4) {
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(digits) : 'unknown';
}

function numericValue(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function isChecked(id) {
  return Boolean(document.getElementById(id)?.checked);
}
