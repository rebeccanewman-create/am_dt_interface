import * as THREE from 'three';

const IDENTITY_MATRIX = [
  1, 0, 0, 0,
  0, 1, 0, 0,
  0, 0, 1, 0,
  0, 0, 0, 1
];

const DEFAULT_REGISTRATION = {
  canonicalCoordinateSystem: 'xct_part_mm',
  partDimensionsMm: {
    lengthX: 9.0,
    widthY: 5.0,
    heightZ: 5.0
  },
  sourceToCanonical: {
    cad: IDENTITY_MATRIX,
    xct: IDENTITY_MATRIX,
    melt_pool: IDENTITY_MATRIX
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
    console.warn('No manifest.json found. Using physical millimetre coordinates.');
    return cloneDefaultRegistration();
  }

  try {
    const manifest = JSON.parse(await manifestFile.text());
    const dims =
      manifest.part_dimensions_mm ||
      manifest.build_geometry?.part_dimensions_mm ||
      {};

    const coordinateRegistration = manifest.coordinate_registration || {};
    const transforms = coordinateRegistration.source_to_canonical || {};

    const registration = {
      canonicalCoordinateSystem:
        coordinateRegistration.canonical_coordinate_system ||
        manifest.canonical_coordinate_system ||
        'xct_part_mm',

      partDimensionsMm: {
        lengthX: Number(dims.length_x ?? dims.lengthX ?? 9.0),
        widthY: Number(dims.width_y ?? dims.widthY ?? 5.0),
        heightZ: Number(dims.height_z ?? dims.heightZ ?? 5.0)
      },

      sourceToCanonical: {
        cad: readMatrix(transforms.cad?.matrix ?? transforms.cad),
        xct: readMatrix(transforms.xct?.matrix ?? transforms.xct),
        melt_pool: readMatrix(
          transforms.melt_pool?.matrix ?? transforms.melt_pool
        )
      },

      method: coordinateRegistration.method || 'physical_mm_identity',
      perPart: coordinateRegistration.per_part || {}
    };

    console.log('Loaded physical DT registration:', registration);
    return registration;
  } catch (error) {
    console.warn('Could not load coordinate registration from manifest:', error);
    return cloneDefaultRegistration();
  }
}

/**
 * Maps a point expressed in a physical source frame into the viewer.
 *
 * The main CAD STL is only translated to the viewer origin. It is not scaled.
 * XCT and process coordinates therefore remain in millimetres. This replaces
 * the former bounding-box normalization, axis swapping, and 0–1 clamping.
 */
export function mapPartLocalToViewer(
  row,
  modelRoot,
  registration = DEFAULT_REGISTRATION,
  source = 'xct',
  partId = null
) {
  if (!modelRoot) {
    return new THREE.Vector3(0, 0, 0);
  }

  const point = new THREE.Vector3(
    readFiniteNumber(row.xLocal ?? row.x_local),
    readFiniteNumber(row.yLocal ?? row.y_local),
    readFiniteNumber(row.zMm ?? row.z_mm)
  );

  point.applyMatrix4(getSourceMatrix(registration, source, partId));

  modelRoot.updateMatrixWorld(true);
  return modelRoot.localToWorld(point);
}

/**
 * Applies the same physical source-to-canonical and CAD-to-viewer transforms
 * to an entire mesh, such as the registered XCT surface STL.
 */
export function placePhysicalObjectInViewer(
  object,
  modelRoot,
  registration = DEFAULT_REGISTRATION,
  source = 'xct',
  partId = null
) {
  if (!object || !modelRoot) return;

  modelRoot.updateMatrixWorld(true);

  const matrix = modelRoot.matrixWorld
    .clone()
    .multiply(getSourceMatrix(registration, source, partId));

  object.matrixAutoUpdate = false;
  object.matrix.copy(matrix);
  object.matrixWorldNeedsUpdate = true;
}

export function getSourceMatrix(
  registration = DEFAULT_REGISTRATION,
  source = 'xct',
  partId = null
) {
  const partTransform =
    registration.perPart?.[String(partId)]?.source_to_canonical?.[source];

  const values =
    partTransform?.matrix ||
    partTransform ||
    registration.sourceToCanonical?.[source] ||
    IDENTITY_MATRIX;

  return matrixFromRowMajor(values);
}

function readMatrix(value) {
  if (!Array.isArray(value) || value.length !== 16) {
    return [...IDENTITY_MATRIX];
  }

  const numbers = value.map(Number);
  return numbers.every(Number.isFinite) ? numbers : [...IDENTITY_MATRIX];
}

function matrixFromRowMajor(value) {
  const values = readMatrix(value);
  const matrix = new THREE.Matrix4();

  matrix.set(
    values[0], values[1], values[2], values[3],
    values[4], values[5], values[6], values[7],
    values[8], values[9], values[10], values[11],
    values[12], values[13], values[14], values[15]
  );

  return matrix;
}

function readFiniteNumber(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : 0;
}

function cloneDefaultRegistration() {
  return {
    canonicalCoordinateSystem: DEFAULT_REGISTRATION.canonicalCoordinateSystem,
    partDimensionsMm: { ...DEFAULT_REGISTRATION.partDimensionsMm },
    sourceToCanonical: {
      cad: [...IDENTITY_MATRIX],
      xct: [...IDENTITY_MATRIX],
      melt_pool: [...IDENTITY_MATRIX]
    },
    method: 'physical_mm_identity',
    perPart: {}
  };
}
