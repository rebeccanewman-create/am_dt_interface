import { ModelViewer } from './viewer.js';
import { state } from './state.js';
import { setupMeltPoolStlOverlayFromFolder } from './meltPoolStlOverlay.js';
import { setupMeltPoolHeatmapFromFolder } from './meltPoolHeatmap.js';
import { setupPartComparisonFromFolder } from './partComparison.js';
import { setupDTQueryFromFolder } from './dtQuery.js';
import { setupXCTOverlayFromFolder } from './xctOverlay.js';

document.addEventListener('DOMContentLoaded', () => {
  const viewerElement = document.getElementById('viewerContainer');

  if (!viewerElement) {
    console.error('Missing #viewerContainer in index.html');
    return;
  }

  const viewer = new ModelViewer(viewerElement);

  setupPartFolderChooser(viewer);
  setupFullscreenButton();
  setupThemeButton();

  console.log('AM Digital Twin Explorer loaded.');
});

function setupPartFolderChooser(viewer) {
  const input = document.getElementById('partFolderInput');

  if (!input) {
    console.error('Missing #partFolderInput in index.html');
    return;
  }

  input.addEventListener('change', async event => {
    const files = Array.from(event.target.files || []);

    if (!files.length) {
      alert('No files were selected.');
      return;
    }

    console.log(`Selected ${files.length} files.`);
    renderFileList(files);
    resetPageMessages();

    const modelFile = findModelFile(files);

    if (!modelFile) {
      alert('No STL, GLB, or GLTF file was found in the selected folder.');
      return;
    }

    setViewerStatus(`Loading model: ${modelFile.name}`);

    try {
      await viewer.loadFile(modelFile);

      state.modelFileName = modelFile.name;

      const title = document.getElementById('viewerTitle');
      const status = document.getElementById('viewerStatus');

      if (title) title.textContent = modelFile.name;
      if (status) status.textContent = 'Model loaded from selected folder.';

      console.log('Model loaded:', modelFile.name);
    } catch (error) {
      console.error('Model load error:', error);
      alert('The model file was found, but it could not be loaded. Check the console for details.');
      return;
    }

    try {
      await setupMeltPoolStlOverlayFromFolder(viewer, files);
      console.log('3D melt pool STL overlay loaded.');
    } catch (error) {
      console.error('3D overlay load error:', error);

      const overlayStatus = document.getElementById('stlOverlayStatus');
      if (overlayStatus) {
        overlayStatus.textContent = '3D overlay failed to load. Check the console for details.';
      }
    }

    try {
      await setupMeltPoolHeatmapFromFolder(files);
      console.log('Melt pool frame viewer loaded.');
    } catch (error) {
      console.error('Frame viewer load error:', error);

      const frameStatus = document.getElementById('meltPoolFrameStatus');
      if (frameStatus) {
        frameStatus.textContent = 'Frame viewer failed to load. Check the console for details.';
      }
    }

    try {
      await setupPartComparisonFromFolder(files);
      console.log('Part comparison loaded.');
    } catch (error) {
      console.error('Part comparison load error:', error);

      const summary = document.getElementById('partComparisonSummary');
      if (summary) {
        summary.textContent = 'Part comparison failed to load. Check the console for details.';
      }
    }

    try {
      await setupDTQueryFromFolder(files);
      console.log('DT query layer loaded.');
    } catch (error) {
      console.error('DT query layer load error:', error);

      const output = document.getElementById('dtAnswerOutput');
      if (output) {
        output.textContent = 'DT query layer failed to load. Check the console for details.';
      }
    }

    try {
      await setupXCTOverlayFromFolder(viewer, files);
      console.log('XCT overlay loaded.');
    } catch (error) {
      console.error('XCT overlay load error:', error);

      const xctStatus = document.getElementById('xctOverlayStatus');
      if (xctStatus) {
        xctStatus.textContent = 'XCT overlay failed to load. Check the console for details.';
      }
    }

    try {
  await setupXCTOverlayFromFolder(viewer, files);
  console.log('XCT overlay loaded.');
} catch (error) {
  console.error('XCT overlay load error:', error);

  const status = document.getElementById('xctStatus');
  if (status) {
    status.textContent = 'XCT overlay failed to load. Check the console for details.';
  }
}
  });
}

function findModelFile(files) {
  const modelFiles = files.filter(file => {
    const name = file.name.toLowerCase();
    const path = (file.webkitRelativePath || file.name).toLowerCase();

    return (
      (
        name.endsWith('.stl') ||
        name.endsWith('.glb') ||
        name.endsWith('.gltf')
      ) &&
      !path.includes('xct_surfaces') &&
      !name.includes('surface_cleaned')
    );
  });

  if (!modelFiles.length) return null;

  const stlFile = modelFiles.find(file =>
    file.name.toLowerCase().endsWith('.stl')
  );

  return stlFile || modelFiles[0];
}

function renderFileList(files) {
  const fileList = document.getElementById('fileList');

  if (!fileList) return;

  const importantFiles = files.filter(file => {
    const name = file.name.toLowerCase();
    const path = (file.webkitRelativePath || '').toLowerCase();

    return (
      name.endsWith('.stl') ||
      name.includes('manifest') ||
      name.includes('validation_report') ||
      name.includes('dt_query_index') ||
      name.includes('meltpool_points_master') ||
      name.includes('part_summary') ||
      name.includes('layer_summary') ||
      name.includes('top_signal_layers') ||
      name.includes('meltpool_connected') ||
      path.includes('frames_l0001')
    );
  });

  const preview = importantFiles.slice(0, 40);

  fileList.innerHTML = `
    <strong>${files.length.toLocaleString()} files selected</strong>
    <br />
    <span>${importantFiles.length.toLocaleString()} relevant files found</span>
    <ul>
      ${preview.map(file => `
        <li>${file.webkitRelativePath || file.name}</li>
      `).join('')}
    </ul>
    ${importantFiles.length > preview.length ? `<p>Showing first ${preview.length} relevant files.</p>` : ''}
  `;
}

function resetPageMessages() {
  const comparisonSummary = document.getElementById('partComparisonSummary');
  const frameStatus = document.getElementById('meltPoolFrameStatus');
  const overlayStatus = document.getElementById('stlOverlayStatus');
  const dtOutput = document.getElementById('dtAnswerOutput');

  if (comparisonSummary) {
    comparisonSummary.textContent = 'Loading part comparison...';
  }

  if (frameStatus) {
    frameStatus.textContent = 'Checking for processed melt pool frame data...';
  }

  if (overlayStatus) {
    overlayStatus.textContent = 'Loading 3D melt pool overlay...';
  }

  if (dtOutput) {
    dtOutput.textContent = 'Loading DT query layer...';
  }
}

function setViewerStatus(message) {
  const status = document.getElementById('viewerStatus');

  if (status) {
    status.textContent = message;
  }
}

function setupFullscreenButton() {
  const button = document.getElementById('fullscreenBtn');
  const viewerContainer = document.getElementById('viewerContainer');

  if (!button || !viewerContainer) return;

  button.addEventListener('click', () => {
    if (!document.fullscreenElement) {
      viewerContainer.requestFullscreen?.();
    } else {
      document.exitFullscreen?.();
    }
  });
}

function setupThemeButton() {
  const button = document.getElementById('themeToggle');

  if (!button) return;

  button.addEventListener('click', () => {
    document.body.classList.toggle('light-theme');
  });
}