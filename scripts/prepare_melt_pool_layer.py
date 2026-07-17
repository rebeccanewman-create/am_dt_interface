from pathlib import Path
import subprocess
import re

import cv2
import numpy as np
import pandas as pd
from imageio_ffmpeg import get_ffmpeg_exe


# ============================================================
# SCRIPT VERSION
# ============================================================

SCRIPT_VERSION = "melt pool connector v3"


# ============================================================
# SETTINGS
# ============================================================

LAYER_NUMBER = 1

# 1.0 = extract 1 image per second from the video.
# Your 13-minute video gives about 789 frames total.
SAMPLE_FPS = 1.0

# Use 300 for testing. Later change this to None for the whole video.
MAX_FRAMES_FOR_TEST = 300

# Higher = only brightest pixels count as melt pool.
# If heatmap is too sparse later, lower this to 99.0 or 98.5.
HOT_THRESHOLD_PERCENTILE = 99.5

# Heatmap formula:
# heatmap_value = intensity weight + spreading weight
INTENSITY_WEIGHT = 0.5
SPREADING_WEIGHT = 0.5

BASE_DIR = Path(__file__).resolve().parents[1]

VIDEO_PATH = BASE_DIR / "raw" / "melt_pool" / "MPMcamera_L0001.AVI"
XYPT_PATH = BASE_DIR / "raw" / "xypt" / "XYPT_L0001.csv"
DAQ_PATH = BASE_DIR / "raw" / "daq" / "DAQ_L0001.txt"

OUT_DIR = BASE_DIR / "processed"
FRAMES_DIR = OUT_DIR / "frames_L0001"
OUT_CSV = OUT_DIR / "meltpool_connected_L0001.csv"
# XYPT rows before this are ignored.
# Spreadsheet row 102 means skip the first 101 rows.
XYPT_DATA_START_ROW = 102

# ============================================================
# GENERAL HELPERS
# ============================================================

def normalize_name(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def normalize_score(values):
    values = pd.to_numeric(values, errors="coerce")
    min_value = values.min()
    max_value = values.max()

    if pd.isna(min_value) or pd.isna(max_value) or max_value == min_value:
        return pd.Series(np.zeros(len(values)), index=values.index)

    return (values - min_value) / (max_value - min_value)


def split_data_line(line):
    line = str(line).strip()

    if "," in line:
        return [cell.strip() for cell in line.split(",") if cell.strip() != ""]

    return [cell.strip() for cell in re.split(r"\s+", line) if cell.strip() != ""]


def mostly_numeric_cells(cells):
    if not cells:
        return False

    numeric_count = 0

    for cell in cells:
        try:
            float(cell)
            numeric_count += 1
        except ValueError:
            pass

    return numeric_count / len(cells) >= 0.6


def looks_like_units_row(cells):
    if not cells:
        return False

    unit_words = {"mm", "m", "cm", "w", "kw", "s", "sec", "ms", "v", "a"}

    matches = 0

    for cell in cells:
        clean = normalize_name(cell)

        if clean in unit_words:
            matches += 1

    return matches >= 2


# ============================================================
# STEP 1: EXTRACT VIDEO FRAMES
# ============================================================

def extract_frames():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    FRAMES_DIR.mkdir(parents=True, exist_ok=True)

    existing_frames = sorted(FRAMES_DIR.glob("frame_*.png"))

    if existing_frames:
        print(f"Frames already exist: {len(existing_frames)}")
        print("Skipping extraction.")
        return existing_frames

    if not VIDEO_PATH.exists():
        raise FileNotFoundError(f"Video not found: {VIDEO_PATH}")

    ffmpeg = get_ffmpeg_exe()
    output_pattern = str(FRAMES_DIR / "frame_%06d.png")

    command = [
        ffmpeg,
        "-y",
        "-i", str(VIDEO_PATH),
        "-vf", f"fps={SAMPLE_FPS}",
    ]

    if MAX_FRAMES_FOR_TEST is not None:
        command += ["-frames:v", str(MAX_FRAMES_FOR_TEST)]

    command += [output_pattern]

    print("Extracting video frames...")
    print(" ".join(command))
    print()

    subprocess.run(command, check=True)

    frame_paths = sorted(FRAMES_DIR.glob("frame_*.png"))

    print(f"Extracted frames: {len(frame_paths)}")
    print()

    return frame_paths


# ============================================================
# STEP 2: ANALYZE MELT POOL INTENSITY / SPREADING
# ============================================================

def estimate_global_threshold(frame_paths):
    sample_pixels = []

    for path in frame_paths:
        image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)

        if image is None:
            continue

        sample_pixels.append(image[::10, ::10].ravel())

    if not sample_pixels:
        raise RuntimeError("No readable frames found.")

    all_pixels = np.concatenate(sample_pixels)

    raw_threshold = np.percentile(all_pixels, HOT_THRESHOLD_PERCENTILE)

    # If the video saturates at 255, using exactly 255 can be too strict.
    threshold = min(raw_threshold, 254)

    print(f"Raw hot-pixel threshold: {raw_threshold:.2f}")
    print(f"Using hot-pixel threshold: {threshold:.2f}")
    print()

    return threshold


def analyze_one_frame(path, threshold):
    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)

    if image is None:
        raise RuntimeError(f"Could not read image: {path}")

    hot_mask = image >= threshold
    hot_pixels = image[hot_mask]

    if hot_pixels.size == 0:
        return {
            "hot_area_px": 0,
            "hot_fraction": 0,
            "mean_intensity": 0,
            "max_intensity": 0,
            "centroid_x_px": np.nan,
            "centroid_y_px": np.nan
        }

    y_coords, x_coords = np.nonzero(hot_mask)
    weights = hot_pixels.astype(float)

    centroid_x = np.sum(x_coords * weights) / np.sum(weights)
    centroid_y = np.sum(y_coords * weights) / np.sum(weights)

    return {
        "hot_area_px": int(hot_pixels.size),
        "hot_fraction": float(hot_pixels.size / image.size),
        "mean_intensity": float(np.mean(hot_pixels)),
        "max_intensity": float(np.max(hot_pixels)),
        "centroid_x_px": float(centroid_x),
        "centroid_y_px": float(centroid_y)
    }


def analyze_frames(frame_paths):
    threshold = estimate_global_threshold(frame_paths)

    records = []

    for index, path in enumerate(frame_paths):
        if MAX_FRAMES_FOR_TEST is not None and index >= MAX_FRAMES_FOR_TEST:
            break

        stats = analyze_one_frame(path, threshold)
        time_s = index / SAMPLE_FPS

        records.append({
            "layer": LAYER_NUMBER,
            "sample_index": index,
            "time_s": time_s,
            "image_file": str(path.relative_to(OUT_DIR)).replace("\\", "/"),
            **stats
        })

        if index % 50 == 0:
            print(f"Analyzed frame {index} / {len(frame_paths)}")

    df = pd.DataFrame(records)

    df["spreading_score"] = normalize_score(df["hot_area_px"])
    df["intensity_score"] = normalize_score(df["mean_intensity"])

    df["heatmap_value"] = (
        INTENSITY_WEIGHT * df["intensity_score"] +
        SPREADING_WEIGHT * df["spreading_score"]
    )

    print("Frame analysis complete.")
    print()

    return df


# ============================================================
# STEP 3: READ HEADERLESS XYPT FILE
# ============================================================

def read_xypt_file(path):
    print(f"Reading XYPT as headerless command file: {path}")
    print(f"Skipping rows before spreadsheet row {XYPT_DATA_START_ROW}")

    if not Path(path).exists():
        raise FileNotFoundError(f"XYPT file not found: {path}")

    # Spreadsheet row 102 means Python skips first 101 rows.
    skiprows = XYPT_DATA_START_ROW - 1

    df = pd.read_csv(
        path,
        header=None,
        sep=None,
        engine="python",
        skiprows=skiprows
    )

    df = df.dropna(axis=1, how="all")

    if len(df.columns) < 4:
        raise RuntimeError(
            f"XYPT file has {len(df.columns)} columns, but expected at least 4: X, Y, Power, Trigger."
        )

    df = df.iloc[:, :4]
    df.columns = ["x", "y", "xypt_power", "trigger"]

    for col in df.columns:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # Keep rows with valid X/Y values.
    df = df.dropna(subset=["x", "y"]).reset_index(drop=True)

    print("XYPT columns assigned:")
    print(list(df.columns))
    print(f"XYPT rows parsed after row skip: {len(df)}")

    print()
    print("XYPT coordinate ranges:")
    print(f"x: {df['x'].min()} to {df['x'].max()}")
    print(f"y: {df['y'].min()} to {df['y'].max()}")
    print(f"power: {df['xypt_power'].min()} to {df['xypt_power'].max()}")
    print(f"trigger: {df['trigger'].min()} to {df['trigger'].max()}")
    print()

    return df


def connect_xypt(summary_df):
    try:
        xypt = read_xypt_file(XYPT_PATH)
    except Exception as error:
        print(f"Could not read XYPT file: {error}")
        print("Skipping XYPT connection.")
        print()
        return summary_df

    # Trigger is not time. It marks command/laser state.
    # If trigger has active rows, use only active triggered rows.
    active_xypt = xypt.copy()

    if "trigger" in active_xypt.columns:
        triggered_rows = active_xypt[active_xypt["trigger"] > 0].copy()

        if len(triggered_rows) > 10:
            active_xypt = triggered_rows.reset_index(drop=True)
            trigger_filter_used = True
        else:
            trigger_filter_used = False
    else:
        trigger_filter_used = False

    if len(active_xypt) < 2:
        print("Not enough active XYPT rows found. Skipping XYPT connection.")
        print()
        return summary_df

    x_values = active_xypt["x"].to_numpy()
    y_values = active_xypt["y"].to_numpy()
    power_values = active_xypt["xypt_power"].to_numpy()
    trigger_values = active_xypt["trigger"].to_numpy()

    matched_rows = []

    for i in range(len(summary_df)):
        if len(summary_df) == 1:
            row_index = 0
        else:
            # Match progress through sampled video to progress through active XYPT path.
            progress = i / (len(summary_df) - 1)
            row_index = round(progress * (len(active_xypt) - 1))

        matched_rows.append(row_index)

    summary_df["xypt_row"] = matched_rows
    summary_df["x"] = [x_values[i] for i in matched_rows]
    summary_df["y"] = [y_values[i] for i in matched_rows]
    summary_df["xypt_power"] = [power_values[i] for i in matched_rows]
    summary_df["xypt_trigger"] = [trigger_values[i] for i in matched_rows]

    summary_df["xypt_match_method"] = (
        "progress approximation using triggered XYPT rows"
        if trigger_filter_used
        else "progress approximation using XYPT rows after row 102"
    )

    print("XYPT connection complete.")
    print(f"Trigger filter used: {trigger_filter_used}")
    print(f"Active XYPT rows used: {len(active_xypt)}")
    print()
    print("Connected summary X/Y ranges:")
    print(f"x: {summary_df['x'].min()} to {summary_df['x'].max()}")
    print(f"y: {summary_df['y'].min()} to {summary_df['y'].max()}")
    print()

    return summary_df

# ============================================================
# STEP 4: READ DAQ FILE WITH METADATA
# ============================================================

def read_daq_file(path):
    print(f"Reading DAQ file with metadata support: {path}")

    if not Path(path).exists():
        raise FileNotFoundError(f"DAQ file not found: {path}")

    raw_text = Path(path).read_text(errors="ignore")
    lines = [line for line in raw_text.splitlines() if line.strip()]

    header_index = None
    header_cells = None

    for i, line in enumerate(lines):
        cells = split_data_line(line)
        normalized = [normalize_name(cell) for cell in cells]

        has_x = "x" in normalized
        has_y = "y" in normalized
        has_z = "ltz" in normalized or "z" in normalized
        has_p = "p" in normalized or "pw" in normalized or "power" in normalized

        if has_x and has_y and has_z and has_p:
            header_index = i
            header_cells = cells
            break

    if header_index is None:
        raise RuntimeError("Could not find DAQ table header. Expected a row like: X Y LTZ P")

    data_start = header_index + 1

    if data_start < len(lines):
        next_cells = split_data_line(lines[data_start])

        if looks_like_units_row(next_cells) or not mostly_numeric_cells(next_cells):
            data_start += 1

    records = []

    for line in lines[data_start:]:
        cells = split_data_line(line)

        if len(cells) < len(header_cells):
            continue

        if not mostly_numeric_cells(cells[:len(header_cells)]):
            continue

        record = {}

        for col, cell in zip(header_cells, cells):
            record[col] = cell

        records.append(record)

    if not records:
        raise RuntimeError("Found DAQ header, but no numeric DAQ rows were parsed.")

    df = pd.DataFrame(records)
    df.columns = [str(col).strip() for col in df.columns]

    for col in df.columns:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    print("DAQ columns found:")
    print(list(df.columns))
    print(f"DAQ rows parsed: {len(df)}")
    print()

    return df


def find_daq_column(df, possible_names):
    normalized_targets = [normalize_name(name) for name in possible_names]

    for col in df.columns:
        norm_col = normalize_name(col)

        if norm_col in normalized_targets:
            return col

    return None


def connect_daq(summary_df):
    if "x" not in summary_df.columns or "y" not in summary_df.columns:
        print("Summary has no X/Y columns yet, so DAQ matching cannot run.")
        print()
        return summary_df

    try:
        daq = read_daq_file(DAQ_PATH)
    except Exception as error:
        print(f"Could not read DAQ file: {error}")
        print("Skipping DAQ connection.")
        print()
        return summary_df

    x_col = find_daq_column(daq, ["x"])
    y_col = find_daq_column(daq, ["y"])
    z_col = find_daq_column(daq, ["ltz", "z"])
    p_col = find_daq_column(daq, ["p", "pw", "power"])

    print("DAQ matched columns:")
    print(f"X column: {x_col}")
    print(f"Y column: {y_col}")
    print(f"Z/LTZ column: {z_col}")
    print(f"P(W) column: {p_col}")
    print()

    if x_col is None or y_col is None:
        print("DAQ X/Y columns not found. Skipping DAQ matching.")
        print()
        return summary_df

    daq_x = daq[x_col].to_numpy()
    daq_y = daq[y_col].to_numpy()

    daq_z = daq[z_col].to_numpy() if z_col else np.full(len(daq), np.nan)
    daq_p = daq[p_col].to_numpy() if p_col else np.full(len(daq), np.nan)

    valid = np.isfinite(daq_x) & np.isfinite(daq_y)

    daq_x_valid = daq_x[valid]
    daq_y_valid = daq_y[valid]
    daq_z_valid = daq_z[valid]
    daq_p_valid = daq_p[valid]
    valid_indices = np.where(valid)[0]

    if len(daq_x_valid) == 0:
        print("No valid DAQ X/Y numeric rows found.")
        print()
        return summary_df

    print("Coordinate ranges:")
    print(f"Summary X range: {summary_df['x'].min()} to {summary_df['x'].max()}")
    print(f"Summary Y range: {summary_df['y'].min()} to {summary_df['y'].max()}")
    print(f"DAQ X range: {np.nanmin(daq_x_valid)} to {np.nanmax(daq_x_valid)}")
    print(f"DAQ Y range: {np.nanmin(daq_y_valid)} to {np.nanmax(daq_y_valid)}")
    print()

    matched_rows = []
    matched_ltz = []
    matched_p = []
    matched_distance = []

    print("Matching each sampled frame to nearest DAQ X/Y point...")

    for _, row in summary_df.iterrows():
        x = row.get("x", np.nan)
        y = row.get("y", np.nan)

        if pd.isna(x) or pd.isna(y):
            matched_rows.append(np.nan)
            matched_ltz.append(np.nan)
            matched_p.append(np.nan)
            matched_distance.append(np.nan)
            continue

        distances = (daq_x_valid - x) ** 2 + (daq_y_valid - y) ** 2
        nearest_valid_index = int(np.argmin(distances))

        matched_rows.append(int(valid_indices[nearest_valid_index]))
        matched_ltz.append(daq_z_valid[nearest_valid_index])
        matched_p.append(daq_p_valid[nearest_valid_index])
        matched_distance.append(float(np.sqrt(distances[nearest_valid_index])))

    summary_df["daq_row"] = matched_rows
    summary_df["ltz"] = matched_ltz
    summary_df["daq_p_w"] = matched_p
    summary_df["daq_xy_distance"] = matched_distance

    print("DAQ connection complete.")
    print()

    return summary_df


# ============================================================
# MAIN
# ============================================================

def main():
    print("Preparing melt pool heatmap data")
    print(f"SCRIPT VERSION: {SCRIPT_VERSION}")
    print("=" * 50)
    print()

    frame_paths = extract_frames()
    frame_paths = sorted(frame_paths)

    if MAX_FRAMES_FOR_TEST is not None:
        frame_paths = frame_paths[:MAX_FRAMES_FOR_TEST]

    summary = analyze_frames(frame_paths)
    summary = connect_xypt(summary)
    summary = connect_daq(summary)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    summary.to_csv(OUT_CSV, index=False)

    print("=" * 50)
    print("DONE")
    print(f"Wrote connected heatmap file:")
    print(OUT_CSV)
    print()
    print("Important output columns:")
    print("- x, y = XYPT laser/path location")
    print("- ltz = matched DAQ height, if available")
    print("- image_file = extracted melt pool frame")
    print("- hot_area_px = melt pool spreading estimate")
    print("- mean_intensity = melt pool brightness estimate")
    print("- spreading_score = normalized spreading")
    print("- intensity_score = normalized brightness")
    print("- heatmap_value = combined blue-to-red heatmap value")
    print("- daq_p_w = nearest DAQ P(W), if matched")
    print()


if __name__ == "__main__":
    main()