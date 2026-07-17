from pathlib import Path
import re

import cv2
import numpy as np
import pandas as pd


# ============================================================
# SETTINGS
# ============================================================

BASE_DIR = Path(__file__).resolve().parents[1]

RAW_MELT_POOL_DIR = BASE_DIR / "raw" / "melt_pool"
RAW_XYPT_DIR = BASE_DIR / "raw" / "xypt"
PROCESSED_DIR = BASE_DIR / "processed"

OUTPUT_CSV = PROCESSED_DIR / "meltpool_points_master.csv"

# Start small for testing.
# After it works, change LAYER_END to 250.
LAYER_START = 1
LAYER_END = 250

# For a fast test, limit frames per layer.
# After it works, change this to None.
MAX_FRAMES_PER_LAYER = None

# Spreadsheet row 102 means skip the first 101 rows.
XYPT_DATA_START_ROW = 102

# This dataset uses 250 layers at 20 micrometers per layer.
LAYER_THICKNESS_MM = 0.02

# Overhang part nominal footprint from STL dimensions.
PART_LENGTH_X_MM = 9.0
PART_WIDTH_Y_MM = 5.0

# Allow a little margin because commanded scan path and final geometry do not match perfectly.
PART_MARGIN_MM = 0.35

# Lower-left commanded corner of each part in AMMT machine coordinates.
# From the paper.
PART_CORNERS = {
    1: {"x": -6.0, "y": 11.0},
    2: {"x": -2.0, "y": 2.0},
    3: {"x": 2.0, "y": -7.0},
    4: {"x": 6.0, "y": -16.0},
}

# Brightest pixels count as melt pool region.
# If too few pixels are counted later, lower to 99.0 or 98.5.
HOT_THRESHOLD_PERCENTILE = 99.5

INTENSITY_WEIGHT = 0.5
SPREADING_WEIGHT = 0.5


# ============================================================
# HELPERS
# ============================================================

def layer_name(layer):
    return f"L{layer:04d}"


def normalize_score(series):
    series = pd.to_numeric(series, errors="coerce")
    min_value = series.min()
    max_value = series.max()

    if pd.isna(min_value) or pd.isna(max_value) or max_value == min_value:
        return pd.Series(np.zeros(len(series)), index=series.index)

    return (series - min_value) / (max_value - min_value)


def find_file_for_layer(folder, layer, extensions):
    lname = layer_name(layer).lower()

    for file in folder.glob("*"):
        name = file.name.lower()

        if lname in name and any(name.endswith(ext.lower()) for ext in extensions):
            return file

    return None


def read_xypt_file(path):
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
        raise RuntimeError(f"Expected at least 4 XYPT columns, found {len(df.columns)}")

    df = df.iloc[:, :4]
    df.columns = ["x_machine", "y_machine", "power_w", "trigger"]

    for col in df.columns:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=["x_machine", "y_machine", "power_w", "trigger"])
    df = df.reset_index(drop=True)

    # Trigger value 2 means the melt pool camera captured a frame.
    trigger_rows = df[df["trigger"] == 2].copy().reset_index(drop=True)

    print(f"XYPT rows after skip: {len(df)}")
    print(f"Trigger rows / MPM frames expected: {len(trigger_rows)}")

    return trigger_rows


def estimate_video_threshold(video_path, max_sample_frames=1000):
    cap = cv2.VideoCapture(str(video_path))

    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {video_path}")

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    sample_count = min(max_sample_frames, total_frames)

    if sample_count <= 0:
        raise RuntimeError(f"No frames found in video: {video_path}")

    sample_indices = np.linspace(0, total_frames - 1, sample_count).astype(int)
    pixel_samples = []

    for index in sample_indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(index))
        ok, frame = cap.read()

        if not ok:
            continue

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        # Downsample pixels to reduce memory.
        pixel_samples.append(gray[::8, ::8].ravel())

    cap.release()

    if not pixel_samples:
        raise RuntimeError("Could not sample video frames for threshold.")

    all_pixels = np.concatenate(pixel_samples)
    raw_threshold = np.percentile(all_pixels, HOT_THRESHOLD_PERCENTILE)

    # Avoid threshold being exactly 255, because then many frames can appear empty.
    threshold = min(raw_threshold, 254)

    print(f"Video threshold: raw={raw_threshold:.2f}, using={threshold:.2f}")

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


def process_layer(layer):
    lname = layer_name(layer)

    video_path = find_file_for_layer(RAW_MELT_POOL_DIR, layer, [".avi"])
    xypt_path = find_file_for_layer(RAW_XYPT_DIR, layer, [".csv"])

    if video_path is None:
        print(f"Skipping layer {layer}: no AVI found.")
        return []

    if xypt_path is None:
        print(f"Skipping layer {layer}: no XYPT CSV found.")
        return []

    print()
    print("=" * 70)
    print(f"Processing layer {layer}")
    print("=" * 70)
    print(f"Video: {video_path.name}")
    print(f"XYPT:  {xypt_path.name}")

    trigger_rows = read_xypt_file(xypt_path)

    cap = cv2.VideoCapture(str(video_path))

    if not cap.isOpened():
        print(f"Could not open video for layer {layer}.")
        return []

    total_video_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    threshold = estimate_video_threshold(video_path)

    usable_frames = min(total_video_frames, len(trigger_rows))

    if MAX_FRAMES_PER_LAYER is not None:
        usable_frames = min(usable_frames, MAX_FRAMES_PER_LAYER)

    print(f"Video frames found: {total_video_frames}")
    print(f"Frames to process this layer: {usable_frames}")

    records = []

    for frame_index in range(usable_frames):
        ok, frame = cap.read()

        if not ok:
            print(f"Stopped early at frame {frame_index}.")
            break

        xypt = trigger_rows.iloc[frame_index]

        x_machine = float(xypt["x_machine"])
        y_machine = float(xypt["y_machine"])
        power_w = float(xypt["power_w"])
        trigger = float(xypt["trigger"])

        part_info = assign_part_and_local_xy(x_machine, y_machine)

        # Ignore laser points that do not fall inside one of the four part footprints.
        if part_info is None:
            continue

        frame_stats = analyze_frame(frame, threshold)

        z_mm = (layer - 1) * LAYER_THICKNESS_MM

        records.append({
            "part_id": part_info["part_id"],
            "layer": layer,
            "frame_index": frame_index,

            "x_machine": x_machine,
            "y_machine": y_machine,
            "x_local": part_info["x_local"],
            "y_local": part_info["y_local"],
            "z_mm": z_mm,

            "power_w": power_w,
            "trigger": trigger,

            **frame_stats,
        })

        if frame_index % 1000 == 0:
            print(f"Layer {layer}: processed frame {frame_index} / {usable_frames}")

    cap.release()

    print(f"Layer {layer}: kept {len(records)} points inside part footprints.")

    return records


def main():
    print("Building master melt pool point file")
    print("=" * 70)

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    all_records = []

    for layer in range(LAYER_START, LAYER_END + 1):
        layer_records = process_layer(layer)
        all_records.extend(layer_records)

    if not all_records:
        raise RuntimeError("No melt pool point records were created.")

    df = pd.DataFrame(all_records)

    # Normalize across the whole processed subset.
    df["spreading_score"] = normalize_score(df["hot_area_px"])
    df["intensity_score"] = normalize_score(df["mean_intensity"])

    df["heatmap_value"] = (
        SPREADING_WEIGHT * df["spreading_score"] +
        INTENSITY_WEIGHT * df["intensity_score"]
    )

    df = df.sort_values(["part_id", "layer", "frame_index"]).reset_index(drop=True)

    df.to_csv(OUTPUT_CSV, index=False)

    print()
    print("=" * 70)
    print("DONE")
    print(f"Wrote: {OUTPUT_CSV}")
    print(f"Total rows: {len(df)}")
    print()
    print("Rows by part:")
    print(df["part_id"].value_counts().sort_index().to_string())
    print()
    print("Rows by layer:")
    print(df["layer"].value_counts().sort_index().to_string())
    print()
    print("Important output columns:")
    print("- part_id: which of the four parts the point belongs to")
    print("- layer: build layer, 1–250")
    print("- x_local, y_local, z_mm: local coordinate on the single STL")
    print("- heatmap_value: color value from melt pool brightness/spreading")


if __name__ == "__main__":
    main()