import { ModelViewer } from './viewer.js';
import { initCharts } from './charts.js';
import { configureTimeline } from './timeline.js';
import { bindUI, loadDatasetFromText } from './ui.js';
import { state } from './state.js';

function getFileId(file) {
  return file.webkitRelativePath || file.name;
}

function findFileByManifestPath(files, manifestPath) {
  if (!manifestPath) return null;

  const normalizedPath = manifestPath.replaceAll('\\', '/').toLowerCase();

  return files.find(file => {
    const relativePath = (file.webkitRelativePath || file.name)
      .replaceAll('\\', '/')
      .toLowerCase();

    return relativePath.endsWith(normalizedPath);
  });
}

async function readManifest(files) {
  const manifestFile = files.find(
    file => file.name.toLowerCase() === 'manifest.json'
  );

  if (!manifestFile) return null;

  try {
    const manifestText = await manifestFile.text();
    return JSON.parse(manifestText);
  } catch (error) {
    console.error('Manifest parse error:', error);

    alert(
      `manifest.json was found but could not be parsed.\n\n${error.message}`
    );

    return null;
  }
}

function chooseModelFile(files, manifest) {
  if (manifest?.primaryModel) {
    const modelFromManifest = findFileByManifestPath(files, manifest.primaryModel);

    if (modelFromManifest) {
      return modelFromManifest;
    }

    console.warn(
      `Manifest requested model "${manifest.primaryModel}", but it was not found.`
    );
  }

  return files.find(file => {
    const name = file.name.toLowerCase();

    return (
      name.endsWith('.stl') ||
      name.endsWith('.glb') ||
      name.endsWith('.gltf')
    );
  }) || null;
}

function getDataFiles(files) {
  return files.filter(file => {
    const name = file.name.toLowerCase();

    if (name === 'manifest.json') return false;

    return (
      name.endsWith('.csv') ||
      name.endsWith('.json') ||
      name.endsWith('.txt')
    );
  });
}

function getHdf5Files(files) {
  return files.filter(file => {
    const name = file.name.toLowerCase();

    return (
      name.endsWith('.h5') ||
      name.endsWith('.hdf5')
    );
  });
}

function getSysmlFiles(files) {
  return files.filter(file => {
    const name = file.name.toLowerCase();

    return (
      name.endsWith('.sysml') ||
      name.endsWith('.xmi') ||
      name.endsWith('.xml')
    );
  });
}

function choosePrimaryDataFile(dataFiles, manifest, allFiles) {
  if (manifest?.primaryData) {
    const dataFromManifest = findFileByManifestPath(allFiles, manifest.primaryData);

    if (dataFromManifest) {
      return dataFromManifest;
    }

    console.warn(
      `Manifest requested data "${manifest.primaryData}", but it was not found.`
    );
  }

  return dataFiles[0] || null;
}

function updateProjectFileList({
  files,
  manifest,
  modelFile,
  dataFiles,
  activeDataFile,
  hdf5Files,
  sysmlFiles
}) {
  const fileList = document.getElementById('fileList');
  if (!fileList) return;

  const folderName =
    files[0]?.webkitRelativePath?.split('/')[0] ||
    'Selected folder';

  const dataOptions = dataFiles
    .map(file => {
      const id = getFileId(file);
      const selected = activeDataFile && getFileId(activeDataFile) === id
        ? 'selected'
        : '';

      return `<option value="${escapeHtml(id)}" ${selected}>${escapeHtml(file.name)}</option>`;
    })
    .join('');

  fileList.innerHTML = `
    <p><strong>Folder:</strong> ${escapeHtml(folderName)}</p>
    <p><strong>Manifest:</strong> ${manifest ? 'manifest.json loaded' : 'No manifest.json found'}</p>
    <p><strong>Model:</strong> ${modelFile ? escapeHtml(modelFile.name) : 'No model found'}</p>
    <p><strong>Data files:</strong> ${dataFiles.length}</p>
    <p><strong>HDF5 files detected:</strong> ${hdf5Files.length}</p>
    <p><strong>SysML/model files detected:</strong> ${sysmlFiles.length}</p>

    ${
      dataFiles.length
        ? `
          <label for="activeDataFileSelect">
            <strong>Active dataset:</strong>
          </label>
          <select id="activeDataFileSelect">
            ${dataOptions}
          </select>
        `
        : '<p>No CSV/JSON/TXT data files found.</p>'
    }
  `;
}

function setupActiveDatasetSelector(viewer, manifest) {
  const select = document.getElementById('activeDataFileSelect');

  if (!select) return;

  select.addEventListener('change', async () => {
    const selectedId = select.value;

    const selectedFile = state.dataFiles.find(file =>
      getFileId(file) === selectedId
    );

    if (!selectedFile) return;

    await loadDataFile(selectedFile, viewer, manifest);
  });
}

async function loadDataFile(file, viewer, manifest) {
  try {
    const text = await file.text();

    state.activeDataFileId = getFileId(file);
    state.dataFileName = file.name;

    loadDatasetFromText(text, file.name, viewer, manifest);

    document.getElementById('playbackStatus').textContent =
      `Loaded data from ${file.name}.`;
  } catch (error) {
    console.error('Data load error:', error);

    alert(
      `The data file "${file.name}" was found, but it could not be analyzed.\n\n${error.message}`
    );
  }
}

function setupPartFolderChooser(viewer) {
  const folderInput = document.getElementById('partFolderInput');

  if (!folderInput) return;

  folderInput.addEventListener('change', async () => {
    const files = Array.from(folderInput.files || []);

    if (files.length === 0) return;

    const manifest = await readManifest(files);
    const modelFile = chooseModelFile(files, manifest);
    const dataFiles = getDataFiles(files);
    const hdf5Files = getHdf5Files(files);
    const sysmlFiles = getSysmlFiles(files);
    const activeDataFile = choosePrimaryDataFile(dataFiles, manifest, files);

    state.manifest = manifest;
    state.dataFiles = dataFiles;

    console.log('Selected model:', modelFile?.webkitRelativePath || modelFile?.name);
    console.log('Data files found:', dataFiles.map(file => file.webkitRelativePath || file.name));
    console.log('HDF5 files found:', hdf5Files.map(file => file.webkitRelativePath || file.name));
    console.log('SysML files found:', sysmlFiles.map(file => file.webkitRelativePath || file.name));

    updateProjectFileList({
      files,
      manifest,
      modelFile,
      dataFiles,
      activeDataFile,
      hdf5Files,
      sysmlFiles
    });

    setupActiveDatasetSelector(viewer, manifest);

    if (!modelFile) {
      alert('No STL, GLB, or GLTF model was found in this folder.');
      return;
    }

    try {
      await viewer.loadFile(modelFile);

      state.modelFileName = modelFile.name;

      document.getElementById('viewerTitle').textContent = modelFile.name;
      document.getElementById('viewerStatus').textContent = 'Model loaded from selected folder.';
    } catch (error) {
      console.error('Model load error:', error);
      alert('The model file was found but could not be loaded.');
      return;
    }

    if (!activeDataFile) {
      document.getElementById('summaryText').textContent =
        'Model loaded. No CSV/JSON/TXT data file was found.';
      return;
    }

    await loadDataFile(activeDataFile, viewer, manifest);
  });
}

async function startApp() {
  const viewer = new ModelViewer(document.getElementById('viewerContainer'));

  initCharts();
  bindUI(viewer);
  configureTimeline(viewer);
  setupPartFolderChooser(viewer);

  try {
    await viewer.loadDefaultModel();
    document.getElementById('viewerStatus').textContent = 'Default specimen loaded.';
  } catch (error) {
    document.getElementById('viewerStatus').textContent = 'Upload an STL or GLB to begin.';
    console.error(error);
  }

  // Default data loading is intentionally disabled.
  // The app now expects the user to choose a structured part folder.
}

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

startApp();