import * as THREE from 'three';

const DEFAULT_REGISTRATION = {
  partDimensionsMm: {
    lengthX: 9.0,
    widthY: 5.0,
    heightZ: 5.0
  },

  viewerMapping: {
    rotationAxis: 'none',
    rotationCcwDeg: 0,
    flipX: false,
    flipY: false,
    flipZ: false
  }
};

export async function loadDTRegistration(files) {
  const manifestFile = files.find(file => {
    const path = (file.webkitRelativePath || file.name)
      .toLowerCase()
      .replaceAll('\\', '/');

    return path.endsWith('manifest.json');
  });

  if (!manifestFile) {
    console.warn('No manifest.json found. Using default coordinate registration.');
    return DEFAULT_REGISTRATION;
  }

  try {
    const manifest = JSON.parse(await manifestFile.text());

    const dims =
      manifest.part_dimensions_mm ||
      manifest.build_geometry?.part_dimensions_mm ||
      {};

    const viewerMapping =
      manifest.viewer_mapping ||
      manifest.coordinate_alignment ||
      {};

    const registration = {
      partDimensionsMm: {
        lengthX: Number(dims.length_x ?? dims.lengthX ?? 9.0),
        widthY: Number(dims.width_y ?? dims.widthY ?? 5.0),
        heightZ: Number(dims.height_z ?? dims.heightZ ?? 5.0)
      },

      viewerMapping: {
        rotationAxis: String(viewerMapping.rotation_axis ?? 'none').toLowerCase(),
        rotationCcwDeg: Number(viewerMapping.rotation_ccw_deg ?? 0),
        flipX: Boolean(viewerMapping.flip_x),
        flipY: Boolean(viewerMapping.flip_y),
        flipZ: Boolean(viewerMapping.flip_z)
      }
    };

    console.log('Loaded shared DT coordinate registration:', registration);

    return registration;
  } catch (error) {
    console.warn('Could not load coordinate registration from manifest:', error);
    return DEFAULT_REGISTRATION;
  }
}

export function mapPartLocalToViewer(row, modelBox, registration = DEFAULT_REGISTRATION) {
  if (!modelBox) {
    return new THREE.Vector3(0, 0, 0);
  }

  const dims = registration.partDimensionsMm || DEFAULT_REGISTRATION.partDimensionsMm;

  const xLocal = Number(row.xLocal ?? row.x_local);
  const yLocal = Number(row.yLocal ?? row.y_local);
  const zMm = Number(row.zMm ?? row.z_mm);

  let point = {
    x: clamp01(xLocal / dims.lengthX),
    y: clamp01(zMm / dims.heightZ),
    z: clamp01(yLocal / dims.widthY)
  };

  point = applyViewerMapping(point, registration.viewerMapping);

  const size = new THREE.Vector3();
  modelBox.getSize(size);

  return new THREE.Vector3(
    modelBox.min.x + point.x * size.x,
    modelBox.min.y + point.y * size.y,
    modelBox.min.z + point.z * size.z
  );
}

function applyViewerMapping(point, viewerMapping = DEFAULT_REGISTRATION.viewerMapping) {
  let x = clamp01(point.x);
  let y = clamp01(point.y);
  let z = clamp01(point.z);

  if (viewerMapping.flipX) x = 1 - x;
  if (viewerMapping.flipY) y = 1 - y;
  if (viewerMapping.flipZ) z = 1 - z;

  const axis = String(viewerMapping.rotationAxis ?? 'none').toLowerCase();
  const rotation = normalizeRotation(viewerMapping.rotationCcwDeg ?? 0);

  if (axis === 'x') {
    const rotated = rotatePair(y, z, rotation);
    y = rotated.a;
    z = rotated.b;
  }

  if (axis === 'y') {
    const rotated = rotatePair(x, z, rotation);
    x = rotated.a;
    z = rotated.b;
  }

  if (axis === 'z') {
    const rotated = rotatePair(x, y, rotation);
    x = rotated.a;
    y = rotated.b;
  }

  return {
    x: clamp01(x),
    y: clamp01(y),
    z: clamp01(z)
  };
}

function rotatePair(a, b, rotation) {
  a = clamp01(a);
  b = clamp01(b);

  if (rotation === 90) {
    return {
      a: 1 - b,
      b: a
    };
  }

  if (rotation === 180) {
    return {
      a: 1 - a,
      b: 1 - b
    };
  }

  if (rotation === 270) {
    return {
      a: b,
      b: 1 - a
    };
  }

  return { a, b };
}

function normalizeRotation(value) {
  return ((Number(value) % 360) + 360) % 360;
}

function clamp01(value) {
  const number = Number(value);

  if (!Number.isFinite(number)) return 0;

  return Math.max(0, Math.min(1, number));
}