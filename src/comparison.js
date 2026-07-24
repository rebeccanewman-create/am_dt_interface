import { state } from './state.js';
import { toNumber, formatNumber } from './utils.js';
import {
  getNumericColumns,
  getNumericColumnValues,
  getDatasetColumnMap
} from './columnMap.js';

let comparisonChart = null;

export function renderComparisonSummary() {
  const container = document.getElementById('comparisonSummary');

  if (!container) return;

  const datasets = state.datasets || [];

  if (!datasets.length) {
    container.innerHTML = 'No comparison datasets loaded.';
    renderComparisonChart();
    return;
  }

  const summaries = datasets.map(dataset => summarizeDataset(dataset));

  container.innerHTML = `
    <table>
      <thead>
        <tr>
          <th>Dataset</th>
          <th>Rows</th>
          <th>Numeric columns</th>
          <th>Primary column</th>
          <th>Min</th>
          <th>Max</th>
          <th>Avg</th>
          <th>Std. dev.</th>
        </tr>
      </thead>
      <tbody>
        ${summaries.map(summary => {
          const activeStyle = summary.isActive
            ? ' style="font-weight: 700;"'
            : '';

          if (summary.error) {
            return `
              <tr${activeStyle}>
                <td>${escapeHtml(summary.name)}</td>
                <td colspan="7">Could not analyze: ${escapeHtml(summary.error)}</td>
              </tr>
            `;
          }

          return `
            <tr${activeStyle}>
              <td>${escapeHtml(summary.name)}</td>
              <td>${escapeHtml(summary.rows)}</td>
              <td>${escapeHtml(summary.numericColumns)}</td>
              <td>${escapeHtml(summary.primaryColumn)}</td>
              <td>${escapeHtml(summary.min)}</td>
              <td>${escapeHtml(summary.max)}</td>
              <td>${escapeHtml(summary.avg)}</td>
              <td>${escapeHtml(summary.stdDev)}</td>
            </tr>
          `;
        }).join('')}
      </tbody>
    </table>
  `;

  renderComparisonChart();
}

function renderComparisonChart() {
  const canvas = document.getElementById('comparisonChart');
  const status = document.getElementById('comparisonChartStatus');

  if (!canvas) return;

  const validDatasets = (state.datasets || []).filter(dataset => {
    return !dataset.parseError && dataset.rows?.length;
  });

  if (validDatasets.length < 2) {
    if (comparisonChart) {
      comparisonChart.destroy();
      comparisonChart = null;
    }

    if (status) {
      status.textContent = 'Load at least two valid datasets to compare curves.';
    }

    return;
  }

  const comparisonColumn = chooseComparisonColumn(validDatasets);

  if (!comparisonColumn) {
    if (comparisonChart) {
      comparisonChart.destroy();
      comparisonChart = null;
    }

    if (status) {
      status.textContent = 'No shared numeric column found for comparison.';
    }

    return;
  }

  const chartDatasets = validDatasets
    .map(dataset => {
      const column =
        dataset.columns?.includes(comparisonColumn)
          ? comparisonColumn
          : choosePrimaryColumn(dataset);

      if (!column) return null;

      const points = buildChartPoints(dataset, column);

      if (!points.length) return null;

      return {
        label: `${dataset.fileName || dataset.id} — ${column}`,
        data: points,
        pointRadius: 0,
        showLine: true,
        borderWidth: 2,
        tension: 0.12
      };
    })
    .filter(Boolean);

  if (!chartDatasets.length) {
    if (status) {
      status.textContent = 'Datasets were loaded, but no plottable numeric values were found.';
    }

    return;
  }

  if (comparisonChart) {
    comparisonChart.destroy();
  }

  comparisonChart = new Chart(canvas, {
    type: 'scatter',
    data: {
      datasets: chartDatasets
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: {
        mode: 'nearest',
        intersect: false
      },
      plugins: {
        legend: {
          display: true
        },
        tooltip: {
          callbacks: {
            label(context) {
              const label = context.dataset.label || 'Dataset';
              const x = context.parsed.x;
              const y = context.parsed.y;

              return `${label}: index ${x}, value ${formatNumber(y)}`;
            }
          }
        }
      },
      scales: {
        x: {
          title: {
            display: true,
            text: 'Measurement index'
          },
          ticks: {
            color: '#95a3b8'
          },
          grid: {
            color: 'rgba(149,163,184,.15)'
          }
        },
        y: {
          title: {
            display: true,
            text: comparisonColumn
          },
          ticks: {
            color: '#95a3b8'
          },
          grid: {
            color: 'rgba(149,163,184,.15)'
          }
        }
      }
    }
  });

  if (status) {
    status.textContent =
      `Comparison chart showing "${comparisonColumn}" across ${chartDatasets.length} datasets.`;
  }
}

function chooseComparisonColumn(datasets) {
  const columnScores = new Map();

  for (const dataset of datasets) {
    const preferred = choosePrimaryColumn(dataset);

    if (preferred) {
      columnScores.set(preferred, (columnScores.get(preferred) || 0) + 5);
    }

    const numericColumns = getNumericColumns(dataset);

    numericColumns.forEach((columnInfo, index) => {
      const currentScore = columnScores.get(columnInfo.name) || 0;
      const positionBonus = Math.max(0, 3 - index);

      columnScores.set(columnInfo.name, currentScore + 1 + positionBonus);
    });
  }

  if (!columnScores.size) return null;

  return [...columnScores.entries()]
    .sort((a, b) => b[1] - a[1])[0][0];
}

function choosePrimaryColumn(dataset) {
  if (dataset.spatial?.valueColumn) {
    return dataset.spatial.valueColumn;
  }

  const map = getDatasetColumnMap(dataset);
  const numericColumns = getNumericColumns(dataset);

  return (
    map.force ||
    map.stress ||
    map.elongation ||
    map.position ||
    map.strain ||
    numericColumns[0]?.name ||
    null
  );
}

function buildChartPoints(dataset, column) {
  const maxPoints = 2000;
  const rows = dataset.rows || [];

  if (!rows.length) return [];

  const step = Math.max(1, Math.ceil(rows.length / maxPoints));
  const points = [];

  for (let index = 0; index < rows.length; index += step) {
    const value = toNumber(rows[index][column]);

    if (value === null || Number.isNaN(value)) continue;

    points.push({
      x: index,
      y: value
    });
  }

  return points;
}

function summarizeDataset(dataset) {
  if (dataset.parseError) {
    return {
      name: dataset.fileName || dataset.id || 'Unknown dataset',
      error: dataset.parseError,
      isActive: dataset.id === state.activeDataFileId
    };
  }

  const numericColumns = getNumericColumns(dataset);
  const primaryColumn = choosePrimaryColumn(dataset);

  if (!primaryColumn) {
    return {
      name: dataset.fileName || dataset.id || 'Unknown dataset',
      rows: String(dataset.rows?.length || 0),
      numericColumns: '0',
      primaryColumn: 'None',
      min: '—',
      max: '—',
      avg: '—',
      stdDev: '—',
      isActive: dataset.id === state.activeDataFileId
    };
  }

  const values = getNumericColumnValues(dataset.rows || [], primaryColumn);
  const stats = summarizeValues(values);

  return {
    name: dataset.fileName || dataset.id || 'Unknown dataset',
    rows: String(dataset.rows?.length || 0),
    numericColumns: String(numericColumns.length),
    primaryColumn,
    min: formatNumber(stats.min),
    max: formatNumber(stats.max),
    avg: formatNumber(stats.avg),
    stdDev: formatNumber(stats.stdDev),
    isActive: dataset.id === state.activeDataFileId
  };
}

function summarizeValues(values) {
  let min = Infinity;
  let max = -Infinity;
  let sum = 0;
  let count = 0;

  for (const value of values) {
    if (value === null || Number.isNaN(value)) continue;

    if (value < min) min = value;
    if (value > max) max = value;

    sum += value;
    count += 1;
  }

  const avg = count ? sum / count : 0;

  let squaredDifferenceSum = 0;

  for (const value of values) {
    if (value === null || Number.isNaN(value)) continue;

    squaredDifferenceSum += (value - avg) ** 2;
  }

  const variance = count ? squaredDifferenceSum / count : 0;
  const stdDev = Math.sqrt(variance);

  return {
    min,
    max,
    avg,
    stdDev
  };
}

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}