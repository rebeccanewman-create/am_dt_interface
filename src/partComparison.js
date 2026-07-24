let partComparisonChart = null;

export async function setupPartComparisonFromFolder(files) {
  console.log('Starting part comparison setup...');

  const canvas = document.getElementById('partComparisonChart');
  const modeSelect = document.getElementById('partComparisonMode');
  const summary = document.getElementById('partComparisonSummary');

  if (!canvas || !modeSelect || !summary) {
    console.error('Part comparison elements are missing from index.html.');
    return;
  }

  const masterCsvFile = files.find(file => {
    const path = (file.webkitRelativePath || file.name).toLowerCase();
    return path.includes('meltpool_points_master') && path.endsWith('.csv');
  });

  if (!masterCsvFile) {
    console.warn('No meltpool_points_master.csv found for part comparison.');
    summary.textContent = 'No meltpool_points_master.csv found.';
    return;
  }

  console.log('Part comparison CSV found:', masterCsvFile.name);

  const text = await masterCsvFile.text();
  const rows = parseCsv(text);

  const cleanRows = rows
    .map(normalizeRow)
    .filter(row =>
      Number.isFinite(row.partId) &&
      Number.isFinite(row.layer) &&
      Number.isFinite(row.intensityScore) &&
      Number.isFinite(row.spreadingScore)
    );

  console.log('Usable part comparison rows:', cleanRows.length);

  if (cleanRows.length === 0) {
    summary.textContent = 'CSV found, but no usable intensity/spread rows were detected.';
    return;
  }

  function render() {
    if (modeSelect.value === 'layers') {
      renderLayerTrendChart(canvas, cleanRows);
    } else {
      renderSummaryChart(canvas, cleanRows);
    }

    renderSummaryText(summary, cleanRows);
  }

  modeSelect.addEventListener('change', render);
  render();

  console.log('Part comparison chart rendered.');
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
  return {
    partId: toNumber(row.part_id ?? row.partId ?? row.Part),
    layer: toNumber(row.layer ?? row.Layer),
    intensityScore: toNumber(row.intensity_score ?? row.intensityScore ?? row.mean_intensity),
    spreadingScore: toNumber(row.spreading_score ?? row.spreadingScore ?? row.hot_area_px),
    heatmapValue: toNumber(row.heatmap_value ?? row.heatmapValue),
    meanIntensity: toNumber(row.mean_intensity ?? row.meanIntensity),
    hotAreaPx: toNumber(row.hot_area_px ?? row.hotAreaPx)
  };
}

function toNumber(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : NaN;
}

function average(values) {
  const clean = values.filter(Number.isFinite);
  if (clean.length === 0) return 0;
  return clean.reduce((sum, value) => sum + value, 0) / clean.length;
}

function groupByPart(rows) {
  const groups = new Map();

  for (const row of rows) {
    if (!groups.has(row.partId)) {
      groups.set(row.partId, []);
    }

    groups.get(row.partId).push(row);
  }

  return [...groups.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([partId, partRows]) => ({
      partId,
      rows: partRows
    }));
}

function renderSummaryChart(canvas, rows) {
  const groups = groupByPart(rows);

  const labels = groups.map(group => `Part ${group.partId}`);

  const intensityData = groups.map(group =>
    average(group.rows.map(row => row.intensityScore))
  );

  const spreadData = groups.map(group =>
    average(group.rows.map(row => row.spreadingScore))
  );

  replaceChart(canvas, {
    type: 'bar',
    data: {
      labels,
      datasets: [
        {
          label: 'Intensity',
          data: intensityData
        },
        {
          label: 'Spread',
          data: spreadData
        }
      ]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          labels: {
            color: '#e5e7eb'
          }
        },
        title: {
          display: true,
          text: 'Average intensity and spread by part',
          color: '#e5e7eb'
        }
      },
      scales: {
        x: {
          ticks: {
            color: '#cbd5e1'
          },
          grid: {
            color: 'rgba(148, 163, 184, 0.15)'
          }
        },
        y: {
          beginAtZero: true,
          ticks: {
            color: '#cbd5e1'
          },
          grid: {
            color: 'rgba(148, 163, 184, 0.15)'
          },
          title: {
            display: true,
            text: 'Normalized score',
            color: '#cbd5e1'
          }
        }
      }
    }
  });
}

function renderLayerTrendChart(canvas, rows) {
  const groups = groupByPart(rows);

  const datasets = groups.map(group => {
    const layerGroups = new Map();

    for (const row of group.rows) {
      if (!layerGroups.has(row.layer)) {
        layerGroups.set(row.layer, []);
      }

      layerGroups.get(row.layer).push(row);
    }

    const data = [...layerGroups.entries()]
      .sort((a, b) => a[0] - b[0])
      .map(([layer, layerRows]) => ({
        x: layer,
        y: average(layerRows.map(row => row.heatmapValue))
      }));

    return {
      label: `Part ${group.partId}`,
      data,
      pointRadius: 0,
      borderWidth: 2,
      tension: 0.2
    };
  });

  replaceChart(canvas, {
    type: 'line',
    data: {
      datasets
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      parsing: false,
      plugins: {
        legend: {
          labels: {
            color: '#e5e7eb'
          }
        },
        title: {
          display: true,
          text: 'Average heatmap value by layer',
          color: '#e5e7eb'
        }
      },
      scales: {
        x: {
          type: 'linear',
          ticks: {
            color: '#cbd5e1'
          },
          grid: {
            color: 'rgba(148, 163, 184, 0.15)'
          },
          title: {
            display: true,
            text: 'Layer',
            color: '#cbd5e1'
          }
        },
        y: {
          beginAtZero: true,
          ticks: {
            color: '#cbd5e1'
          },
          grid: {
            color: 'rgba(148, 163, 184, 0.15)'
          },
          title: {
            display: true,
            text: 'Average heatmap value',
            color: '#cbd5e1'
          }
        }
      }
    }
  });
}

function replaceChart(canvas, config) {
  if (!window.Chart) {
    console.error('Chart.js is not loaded.');
    return;
  }

  if (partComparisonChart) {
    partComparisonChart.destroy();
  }

  partComparisonChart = new window.Chart(canvas, config);
}

function renderSummaryText(container, rows) {
  const groups = groupByPart(rows);

  const stats = groups.map(group => {
    const avgIntensity = average(group.rows.map(row => row.intensityScore));
    const avgSpread = average(group.rows.map(row => row.spreadingScore));
    const avgHeatmap = average(group.rows.map(row => row.heatmapValue));

    return {
      partId: group.partId,
      count: group.rows.length,
      avgIntensity,
      avgSpread,
      avgHeatmap
    };
  });

  const highestIntensity = [...stats].sort((a, b) => b.avgIntensity - a.avgIntensity)[0];
  const highestSpread = [...stats].sort((a, b) => b.avgSpread - a.avgSpread)[0];
  const highestHeatmap = [...stats].sort((a, b) => b.avgHeatmap - a.avgHeatmap)[0];

  container.innerHTML = `
    <p><strong>Rows analyzed:</strong> ${rows.length.toLocaleString()}</p>
    <p><strong>Highest average intensity:</strong> Part ${highestIntensity.partId} (${highestIntensity.avgIntensity.toFixed(3)})</p>
    <p><strong>Highest average spread:</strong> Part ${highestSpread.partId} (${highestSpread.avgSpread.toFixed(3)})</p>
    <p><strong>Highest combined heatmap:</strong> Part ${highestHeatmap.partId} (${highestHeatmap.avgHeatmap.toFixed(3)})</p>
  `;
}