export const state = {
  model: null,
  modelFileName: null,

  // Active dataset currently shown in stats/charts/timeline/overlay
  dataFileName: null,
  dataset: {
    metadata: {},
    rows: [],
    columns: [],
    derived: {},
    units: {}
  },

  // Multiple data-file support
  dataFiles: [],
  activeDataFileId: null,

  // Later comparison support
  datasets: [],
  activeDatasetId: null,

  currentIndex: 0,
  playbackTimer: null,
  overlayMode: 'none',
  chartPointRadius: 3,
  manifest: null
};

export function hasData() {
  return state.dataset.rows.length > 0;
}