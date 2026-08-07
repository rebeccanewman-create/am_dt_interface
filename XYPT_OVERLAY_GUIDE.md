# XYPT Point and Ordered-Path Overlays

This update adds two independent Three.js overlays:

- Full-resolution XYPT points for one selected part and layer.
- Ordered path segments connecting consecutive retained XYPT rows.

The builder expects one XYPT file per layer with four numeric columns:

```text
x, y, power, trigger
```

It retains `trigger == 2` by default, matching the existing melt-pool camera
trigger logic. If a layer contains approximately 1,000 retained points across
four parts, the browser displays approximately 250 points for the selected part.

## 1. Protect the working version

From the interface repository:

```powershell
git switch main
git pull origin main
git switch -c feature-xypt-overlays
```

Copy the update files into the repository, replacing `index.html` and
`src/main.js` when prompted.

## 2. Validate Python syntax

```powershell
.\.venv\Scripts\python.exe -m py_compile `
  scripts\add_xypt_overlays_to_package.py
```

## 3. Build a new package

```powershell
.\.venv\Scripts\python.exe `
  scripts\add_xypt_overlays_to_package.py `
  --project-root "C:\Users\rpn\OneDrive - NIST\dt_project" `
  --package "C:\Users\rpn\OneDrive - NIST\dt_project\viewer_test\viewer_dt_package_xct_registered" `
  --layer-start 1 `
  --layer-end 250 `
  --points-per-part 250 `
  --output-name "viewer_dt_package_xypt"
```

The default XYPT input folder is:

```text
C:\Users\rpn\OneDrive - NIST\dt_project\data\raw\xypt
```

Use `--xypt-root` if the files are stored elsewhere:

```powershell
--xypt-root "C:\path\to\xypt"
```

The script never edits the input package. It creates:

```text
viewer_test/viewer_dt_package_xypt/
  processed/
    xypt_points_master_registered.csv
    xypt_overlay_report.json
```

If that output name already exists, a numbered folder is created.

## 4. Check the processing output

Each layer should report approximately:

```text
triggered=21,000–25,000
retained=1,000
unassigned=0
```

The builder uniformly retains 250 ordered rows per part. This keeps the
browser CSV manageable while preserving the order of the sampled scan path.

Small differences are allowed. Investigate layers with large count warnings in:

```text
processed/xypt_overlay_report.json
```

The registered CSV preserves:

```text
part_id
layer
layer_point_index
part_point_index
path_segment_id
connect_from_previous
x_machine
y_machine
x_local
y_local
z_mm
power_w
trigger
registered_xct_x
registered_xct_y
registered_xct_z
```

## 5. Open the interface

Run:

```powershell
.\.venv\Scripts\python.exe -m http.server 5500
```

Open:

```text
http://localhost:5500
```

Choose the new `viewer_dt_package_xypt` folder.

The new left-side panel provides:

- Point overlay toggle.
- Ordered-path overlay toggle.
- Part selector.
- Single-layer selector and slider.
- Point color and size controls.
- Show-through-model control.

Only one part and one layer are rendered at a time.

## Path rule

A path segment is drawn only when:

1. The current row follows the previous retained XYPT row.
2. Both rows belong to the same layer.
3. Both rows belong to the same part.

No path is drawn between layers, parts, or gaps outside the part footprints.

## Coordinate registration

The builder applies the existing per-part `melt_pool_to_xct` rigid transform
from `manifest.json` or `xct_registration_report.json`. It does not fit or
invent another scale.

Early build layers removed by the EDM cut can lie below the surviving XCT
surface. The interface therefore includes a “Show through model” option for
viewing internal or removed layers.
