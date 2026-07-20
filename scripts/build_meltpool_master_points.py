from pathlib import Path
import cv2
import numpy as np
import pandas as pd


# ============================================================
# SETTINGS
# ============================================================

PROJECT_DIR = Path(__file__).resolve().parents[1]

# If your raw data is still inside the project folder, keep this:
DATA_DIR = Path(r"C:\Users\rpn\OneDrive - NIST\dt_project\data")

# If you moved raw/processed data somewhere else later, use something like:
# DATA_DIR = Path(r"C:\Users\rpn\OneDrive - NIST\AMDT_DATA")

RAW_MELT_POOL_DIR = DATA_DIR / "raw" / "melt_pool"
RAW_XYPT_DIR = DATA_DIR / "raw" / "xypt"
PROCESSED_DIR = DATA_DIR / "processed"

OUTPUT_CSV = PROCESSED_DIR / "meltpool_points_master.csv"

# Change this for testing vs full build.
LAYER_START = 1
LAYER_END = 250 

# Main scaling control.
# 300 points/layer × 250 layers = 75,000 points total.
SAMPLES_PER_LAYER = 300

# XYPT spreadsheet row where real numeric data begins.
# Spreadsheet row 102 means skip first 101 rows.
XYPT_DATA_START_ROW = 102

# Dataset build height information.
LAYER_THICKNESS_MM = 0.02
TOTAL_LAYERS = 250

# Overhang part nominal footprint.
PART_LENGTH_X_MM = 9.0
PART_WIDTH_Y_MM = 5.0

# Small margin because scan path and geometry edge are not perfectly identical.
PART_MARGIN_MM = 0.40

# Lower-left commanded corner of each part in machine coordinates.
PART_CORNERS = {
    1: {"x": -6.0, "y": 11.0},
    2: {"x": -2.0, "y": 2.0},
    3: {"x": 2.0, "y": -7.0},
    4: {"x": 6.0, "y": -16.0},
}

# Melt pool image analysis.
HOT_THRESHOLD_PERCENTILE = 99.5

INTENSITY_WEIGHT = 0.5
SPREADING_WEIGHT = 0.5


# ============================================================
# GENERAL HELPERS
# ============================================================

def layer_name(layer):
    return f"L{layer:04d}"


def find_file_for_layer(folder, layer, extensions):
    lname = layer_name(layer).lower()

    if not folder.exists():
        return None

    for file in folder.rglob("*"):
        name = file.name.lower()

        if lname in name and any(name.endswith(ext.lower()) for ext in extensions):
            return file

    return None


def normalize_score(series):
    series = pd.to_numeric(series, errors="coerce")

    min_value = series.min()
    max_value = series.max()

    if pd.isna(min_value) or pd.isna(max_value) or max_value == min_value:
        return pd.Series(np.zeros(len(series)), index=series.index)

    return (series - min_value) / (max_value - min_value)


def normalize_within_group(df, group_column, value_column):
    return df.groupby(group_column)[value_column].transform(normalize_score)


# ============================================================
# XYPT PROCESSING
# ============================================================

def read_xypt_trigger_rows(path):
    print(f"Reading XYPT: {path.name}")

    df = pd.read_csv(
        path,
        header=None,
        skiprows=XYPT_DATA_START_ROW - 1,
        sep=",",
        engine="python"
    )

    df = df.dropna(axis=1, how="all")

    if len(df.columns) < 4:
        raise RuntimeError(
            f"Expected at least 4 XYPT columns in {path.name}, found {len(df.columns)}"
        )

    df = df.iloc[:, :4]
    df.columns = ["x_machine", "y_machine", "power_w", "trigger"]

    for column in df.columns:
        df[column] = pd.to_numeric(df[column], errors="coerce")

    df = df.dropna(subset=["x_machine", "y_machine", "power_w", "trigger"])
    df = df.reset_index(drop=True)

    # In this dataset, trigger == 2 indicates melt pool camera frame capture.
    trigger_rows = df[df["trigger"] == 2].copy()

    # Fallback in case a file uses any nonzero trigger.
    if len(trigger_rows) == 0:
        trigger_rows = df[df["trigger"] > 0].copy()

    trigger_rows = trigger_rows.reset_index(drop=True)

    # Frame index corresponds to trigger-row order.
    trigger_rows["frame_index"] = np.arange(len(trigger_rows))

    print(f"XYPT rows after skip: {len(df):,}")
    print(f"Trigger/camera rows: {len(trigger_rows):,}")

    return trigger_rows


# ============================================================
# PART ASSIGNMENT
# ============================================================

def assign_part_and_local_xy(x_machine, y_machine):
    for part_id, corner in PART_CORNERS.items():
        x_local = x_machine - corner["x"]
        y_local = y_machine - corner["y"]

        inside_x = -PART_MARGIN_MM <= x_local <= PART_LENGTH_X_MM + PART_MARGIN_MM
        inside_y = -PART_MARGIN_MM <= y_local <= PART_WIDTH_Y_MM + PART_MARGIN_MM

        if inside_x and inside_y:
            return {
                "part_id": part_id,
                "x_local": x_local,
                "y_local": y_local,
            }

    return None


def build_candidate_points(trigger_rows, total_video_frames):
    candidates = []

    for _, row in trigger_rows.iterrows():
        frame_index = int(row["frame_index"])

        if frame_index >= total_video_frames:
            continue

        x_machine = float(row["x_machine"])
        y_machine = float(row["y_machine"])

        part_info = assign_part_and_local_xy(x_machine, y_machine)

        if part_info is None:
            continue

        candidates.append({
            "frame_index": frame_index,
            "x_machine": x_machine,
            "y_machine": y_machine,
            "power_w": float(row["power_w"]),
            "trigger": float(row["trigger"]),
            "part_id": part_info["part_id"],
            "x_local": part_info["x_local"],
            "y_local": part_info["y_local"],
        })

    return candidates


def sample_candidates(candidates, samples_per_layer):
    if len(candidates) <= samples_per_layer:
        return candidates

    indices = np.linspace(0, len(candidates) - 1, samples_per_layer)
    indices = np.round(indices).astype(int)

    return [candidates[i] for i in indices]


# ============================================================
# VIDEO / FRAME ANALYSIS
# ============================================================

def estimate_video_threshold(video_path, sample_count=200):
    cap = cv2.VideoCapture(str(video_path))

    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {video_path}")

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

    if total_frames <= 0:
        raise RuntimeError(f"No frames found in video: {video_path}")

    sample_count = min(sample_count, total_frames)
    sample_indices = np.linspace(0, total_frames - 1, sample_count).astype(int)

    pixel_samples = []

    for frame_index in sample_indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(frame_index))
        ok, frame = cap.read()

        if not ok:
            continue

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        # Downsample pixels to keep memory low.
        pixel_samples.append(gray[::8, ::8].ravel())

    cap.release()

    if not pixel_samples:
        raise RuntimeError(f"Could not sample frames from {video_path.name}")

    all_pixels = np.concatenate(pixel_samples)

    raw_threshold = np.percentile(all_pixels, HOT_THRESHOLD_PERCENTILE)
    threshold = min(raw_threshold, 254)

    print(f"Frame threshold: raw={raw_threshold:.2f}, using={threshold:.2f}")

    return threshold


def analyze_frame(frame, threshold):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

    hot_mask = gray >= threshold
    hot_pixels = gray[hot_mask]

    if hot_pixels.size == 0:
        return {
            "hot_area_px": 0,
            "hot_fraction": 0.0,
            "mean_intensity": 0.0,
            "max_intensity": 0.0,
            "centroid_x_px": np.nan,
            "centroid_y_px": np.nan,
        }

    y_coords, x_coords = np.nonzero(hot_mask)
    weights = hot_pixels.astype(float)

    centroid_x = float(np.sum(x_coords * weights) / np.sum(weights))
    centroid_y = float(np.sum(y_coords * weights) / np.sum(weights))

    return {
        "hot_area_px": int(hot_pixels.size),
        "hot_fraction": float(hot_pixels.size / gray.size),
        "mean_intensity": float(np.mean(hot_pixels)),
        "max_intensity": float(np.max(hot_pixels)),
        "centroid_x_px": centroid_x,
        "centroid_y_px": centroid_y,
    }


def read_frame_at_index(cap, frame_index):
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(frame_index))
    ok, frame = cap.read()

    if not ok:
        return None

    return frame


# ============================================================
# LAYER PROCESSING
# ============================================================

def process_layer(layer):
    print()
    print("=" * 80)
    print(f"Processing layer {layer}")
    print("=" * 80)

    video_path = find_file_for_layer(RAW_MELT_POOL_DIR, layer, [".avi"])
    xypt_path = find_file_for_layer(RAW_XYPT_DIR, layer, [".csv"])

    if video_path is None:
        print(f"Skipping layer {layer}: no AVI found.")
        return []

    if xypt_path is None:
        print(f"Skipping layer {layer}: no XYPT CSV found.")
        return []

    print(f"Video: {video_path.name}")
    print(f"XYPT:  {xypt_path.name}")

    trigger_rows = read_xypt_trigger_rows(xypt_path)

    cap = cv2.VideoCapture(str(video_path))

    if not cap.isOpened():
        print(f"Could not open video for layer {layer}.")
        return []

    total_video_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    print(f"Video frames found: {total_video_frames:,}")

    threshold = estimate_video_threshold(video_path)

    candidates = build_candidate_points(trigger_rows, total_video_frames)
    print(f"Candidate points inside part footprints: {len(candidates):,}")

    sampled_candidates = sample_candidates(candidates, SAMPLES_PER_LAYER)
    print(f"Sampled points for layer: {len(sampled_candidates):,}")

    z_mm = (layer - 1) * LAYER_THICKNESS_MM

    records = []

    for i, candidate in enumerate(sampled_candidates):
        frame_index = candidate["frame_index"]
        frame = read_frame_at_index(cap, frame_index)

        if frame is None:
            continue

        frame_stats = analyze_frame(frame, threshold)

        records.append({
            "part_id": candidate["part_id"],
            "layer": layer,
            "frame_index": frame_index,

            "x_machine": candidate["x_machine"],
            "y_machine": candidate["y_machine"],
            "x_local": candidate["x_local"],
            "y_local": candidate["y_local"],
            "z_mm": z_mm,

            "power_w": candidate["power_w"],
            "trigger": candidate["trigger"],

            **frame_stats,
        })

        if (i + 1) % 50 == 0:
            print(f"Analyzed {i + 1}/{len(sampled_candidates)} sampled frames")

    cap.release()

    print(f"Layer {layer}: wrote {len(records):,} records")

    return records


# ============================================================
# MAIN
# ============================================================

def main():
    print("Building scalable master melt pool point CSV")
    print("=" * 80)
    print(f"Layer range: {LAYER_START}–{LAYER_END}")
    print(f"Samples per layer: {SAMPLES_PER_LAYER}")
    print(f"Expected max rows: {(LAYER_END - LAYER_START + 1) * SAMPLES_PER_LAYER:,}")
    print()

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    all_records = []

    for layer in range(LAYER_START, LAYER_END + 1):
        try:
            layer_records = process_layer(layer)
            all_records.extend(layer_records)
        except Exception as error:
            print(f"ERROR processing layer {layer}: {error}")
            print("Continuing to next layer...")

    if not all_records:
        raise RuntimeError("No melt pool point records were created.")

    df = pd.DataFrame(all_records)

    # Global normalization across the whole processed build.
    df["spreading_score"] = normalize_score(df["hot_area_px"])
    df["intensity_score"] = normalize_score(df["mean_intensity"])

    df["heatmap_value"] = (
        SPREADING_WEIGHT * df["spreading_score"] +
        INTENSITY_WEIGHT * df["intensity_score"]
    )

    # Also include layer-normalized values.
    # These can help if some layers are much brighter/darker than others.
    df["spreading_score_layer"] = normalize_within_group(df, "layer", "hot_area_px")
    df["intensity_score_layer"] = normalize_within_group(df, "layer", "mean_intensity")

    df["heatmap_value_layer"] = (
        SPREADING_WEIGHT * df["spreading_score_layer"] +
        INTENSITY_WEIGHT * df["intensity_score_layer"]
    )

    df = df.sort_values(["layer", "part_id", "frame_index"]).reset_index(drop=True)

    df.to_csv(OUTPUT_CSV, index=False)

    print()
    print("=" * 80)
    print("DONE")
    print(f"Wrote: {OUTPUT_CSV}")
    print(f"Total rows: {len(df):,}")
    print()
    print("Rows by part:")
    print(df["part_id"].value_counts().sort_index().to_string())
    print()
    print("Rows by layer:")
    print(df["layer"].value_counts().sort_index().to_string())
    print()
    print("Important columns for website:")
    print("- part_id")
    print("- layer")
    print("- x_local")
    print("- y_local")
    print("- z_mm")
    print("- heatmap_value")
    print("- intensity_score")
    print("- spreading_score")
    print()
    print("Use this CSV in your viewer package:")
    print("processed/meltpool_points_master.csv")


if __name__ == "__main__":
    main()