# XCT datum registration fix

## Outcome

This version stops treating every dataset as a unitless bounding box.

- The NIST XCT surface STL and XCT TIFF stack define the canonical
  `xct_part_mm` coordinate frame.
- CAD, XCT points, XCT surfaces, and melt-pool points are rendered in physical
  millimetres.
- The XCT surface is no longer independently centered or scaled to the CAD.
- Melt-pool rows are preserved. Points outside the XCT material are classified
  and hidden by default, not deleted.
- The interface includes **Show points outside XCT material** so the excluded
  measurements can always be inspected.

## Why the old display was wrong

The former browser code divided every coordinate by 9, 5, and 5, clamped it to
0–1, swapped axes, and expanded it into the displayed CAD bounding box. The XCT
surface was separately scaled and centered into that same box. Those operations
made the overlays look approximately aligned while discarding the physical
relationship between them.

The NIST XCT documentation says the data was already registered before export:

1. Primary datum: EDM-cut bottom face, constraining Z.
2. Secondary datum: −Y face.
3. Tertiary datum: −X face.
4. TIFFs and surface STLs exported in this part frame.
5. XCT voxel scale: approximately 83.66 pixels/mm, or 0.012 mm/voxel.

The EDM cut removed some of the original five-millimetre Z thickness. Stretching
the surviving XCT part back to five millimetres would erase that real physical
difference.

The supplied Part 1 files independently support this:

| Check | Supplied Part 1 result |
|---|---:|
| TIFF dimensions | 774 × 440 pixels |
| TIFF resolution | 83.661005 pixels/mm |
| XCT STL raw X bounds | −0.083 to 8.984 mm |
| XCT STL raw Y bounds | −0.093 to 5.002 mm |
| XCT STL raw Z bounds | −0.139 to 4.794 mm |
| Robust top reference plane | approximately 4.607 mm |

Those values are already close to the NIST part frame. They are inconsistent
with the previous assumption that the XCT mesh needed an arbitrary 90° viewer
rotation and independent fit-to-box scaling.

## Changed files

- `src/coordinateMapper.js`
- `src/meltPoolStlOverlay.js`
- `src/xctOverlay.js`
- `src/main.js`
- `index.html`
- `scripts/build_xct_package.py`
- `scripts/register_overlays_to_xct.py`
- `xct_registration_config.example.json`
- `xct_part1_input_validation.json`

## 1. Make a safe code branch

Your checkpoint and tag already protect the previous version:

```powershell
cd "C:\Users\rpn\OneDrive - NIST\dt_project\interface"
git status
git switch feature-xct-datum-registration
```

Copy the changed files from this delivery into that branch. Do not overwrite
your old repository before comparing the files.

After copying:

```powershell
.\.venv\Scripts\python.exe -m py_compile `
  scripts\build_xct_package.py `
  scripts\register_overlays_to_xct.py

git diff --check
git status
```

## 2. Install the Python dependencies

Your existing XCT builder already uses most of these:

```powershell
.\.venv\Scripts\python.exe -m pip install numpy pandas scipy tifffile
```

## 3. Create a registered package without changing the current package

Use the scientifically preferred rigid-datum mode first:

```powershell
.\.venv\Scripts\python.exe scripts\register_overlays_to_xct.py `
  --project-root "C:\Users\rpn\OneDrive - NIST\dt_project" `
  --package "C:\Users\rpn\OneDrive - NIST\dt_project\viewer_test\viewer_dt_package_xct_018" `
  --mode rigid_datum
```

Replace `_018` with the package you currently trust.

The script creates a new folder such as:

```text
viewer_dt_package_xct_registered
viewer_dt_package_xct_registered_001
```

It does not edit the source package.

### What rigid-datum mode does

- Preserves one millimetre as one millimetre.
- Preserves the NIST XCT datum axes.
- Estimates six flat supplemental reference planes from axis-aligned XCT
  surface facets.
- Uses the measured top reference to estimate the process-to-XCT Z translation
  caused by the EDM cut.
- Checks each registered melt-pool point against the material in the matching
  XCT TIFF slice.
- Keeps points inside the XCT material and points within the selected boundary
  tolerance.

Default boundary tolerance:

```text
0.04 mm
```

Change it only when justified:

```powershell
.\.venv\Scripts\python.exe scripts\register_overlays_to_xct.py `
  --project-root "C:\Users\rpn\OneDrive - NIST\dt_project" `
  --package "C:\path\to\trusted_package" `
  --mode rigid_datum `
  --boundary-tolerance-mm 0.06
```

## 4. Optional envelope-scaling experiment

If you specifically want the nominal process envelope mapped to the six fitted
XCT planes, create a separate package:

```powershell
.\.venv\Scripts\python.exe scripts\register_overlays_to_xct.py `
  --project-root "C:\Users\rpn\OneDrive - NIST\dt_project" `
  --package "C:\path\to\trusted_package" `
  --output-name "viewer_dt_package_xct_affine_test" `
  --mode affine_envelope
```

This anisotropically scales X, Y, and Z. It can be useful as a visualization
comparison, but it is not the default because it can conceal real shrinkage,
distortion, and material removed by EDM. Do not use affine-envelope output for
dimensional or GD&T claims.

## 5. Load and verify

Serve the interface the same way you normally do, then choose the new registered
package folder.

Verify:

1. The nominal CAD loads.
2. **Show XCT surface STL** aligns without a second centering/scaling step.
3. Melt-pool points appear when their layer range includes surviving XCT
   material.
4. **Show points outside XCT material** is unchecked by default.
5. Checking it restores all classified measurements, including points outside
   the material.

Inspect:

```text
processed/meltpool_points_master_registered.csv
processed/xct_registration_report.json
manifest.json
```

Important registered CSV columns:

```text
registered_xct_x
registered_xct_y
registered_xct_z
inside_xct_material
distance_to_xct_material_mm
display_eligible
```

The original columns and rows remain present.

## 6. Rebuild XCT candidate points in physical coordinates

Copy:

```text
xct_registration_config.example.json
```

to:

```text
C:\Users\rpn\OneDrive - NIST\dt_project\data\raw\xct\xct_registration_config.json
```

Then run:

```powershell
.\.venv\Scripts\python.exe scripts\build_xct_package.py
```

The revised builder uses TIFF voxel spacing and crop origin. It does not stretch
the cropped image across the nominal 9 × 5 × 5 mm CAD box.

## 7. Commit only after verification

```powershell
git add index.html `
  src\coordinateMapper.js `
  src\meltPoolStlOverlay.js `
  src\xctOverlay.js `
  src\main.js `
  scripts\build_xct_package.py `
  scripts\register_overlays_to_xct.py `
  xct_registration_config.example.json `
  xct_part1_input_validation.json `
  XCT_DATUM_REGISTRATION_GUIDE.md

git commit -m "Register overlays in physical XCT datum frame"
git push
```

Do not commit raw TIFFs, AVIs, generated packages, or `.venv`.

## Rollback

To return to the protected working branch:

```powershell
git switch feature-part-package-detection
```

To inspect the exact protected checkpoint without changing either branch:

```powershell
git switch --detach pre-xct-datum-registration
```

To resume the new work:

```powershell
git switch feature-xct-datum-registration
```

## Interpretation rule

An outside point is not automatically a bad measurement. It may represent:

- a process-coordinate registration error;
- an incorrect part-assignment rectangle;
- a point from material later removed by EDM;
- real as-built distortion relative to nominal CAD;
- XCT segmentation uncertainty near a boundary.

That is why this implementation classifies and hides points for display while
preserving every original row and reporting the exclusion count.
