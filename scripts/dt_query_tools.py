from pathlib import Path
import argparse
import json
import re

import numpy as np
import pandas as pd


METRIC_MAP = {
    "intensity": "avg_intensity_score",
    "brightness": "avg_intensity_score",
    "bright": "avg_intensity_score",

    "spread": "avg_spreading_score",
    "spreading": "avg_spreading_score",
    "area": "avg_spreading_score",

    "heatmap": "avg_heatmap_value",
    "combined": "avg_heatmap_value",
    "signal": "avg_heatmap_value",
}


METRIC_EXPLANATIONS = {
    "intensity": {
        "metric": "intensity_score",
        "meaning": "A normalized relative brightness signal from the melt pool image.",
        "caution": "It is not calibrated temperature."
    },
    "spread": {
        "metric": "spreading_score",
        "meaning": "A normalized hot-pixel area signal used as a relative proxy for melt pool spread.",
        "caution": "It is not a direct physical melt pool width."
    },
    "heatmap": {
        "metric": "heatmap_value",
        "meaning": "A combined value using relative intensity and relative spread.",
        "caution": "It is useful for comparing parts/layers, not proving defects by itself."
    }
}


def clean_for_json(value):
    if isinstance(value, dict):
        return {key: clean_for_json(val) for key, val in value.items()}

    if isinstance(value, list):
        return [clean_for_json(item) for item in value]

    if isinstance(value, np.integer):
        return int(value)

    if isinstance(value, np.floating):
        return float(value)

    if pd.isna(value):
        return None

    return value


def detect_metric(text):
    text = text.lower()

    for word, column in METRIC_MAP.items():
        if word in text:
            return word, column

    return "heatmap", "avg_heatmap_value"


def detect_part_id(text):
    match = re.search(r"part\s*(\d+)", text.lower())

    if not match:
        return None

    return int(match.group(1))


def detect_layer(text):
    match = re.search(r"layer\s*(\d+)", text.lower())

    if not match:
        return None

    return int(match.group(1))


class DTQueryLayer:
    def __init__(self, package_dir):
        self.package_dir = Path(package_dir)

        self.manifest_path = self.package_dir / "manifest.json"
        self.validation_path = self.package_dir / "validation_report.json"
        self.query_index_path = self.package_dir / "dt_query_index.json"

        self.part_summary_path = self.package_dir / "processed" / "part_summary.csv"
        self.layer_summary_path = self.package_dir / "processed" / "layer_summary.csv"

        self.manifest = self.load_json(self.manifest_path)
        self.validation_report = self.load_json(self.validation_path)
        self.query_index = self.load_json(self.query_index_path)

        self.part_summary = pd.read_csv(self.part_summary_path)
        self.layer_summary = pd.read_csv(self.layer_summary_path)

    def load_json(self, path):
        if not path.exists():
            raise FileNotFoundError(f"Missing required JSON file: {path}")

        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)

    def get_package_status(self):
        status = self.validation_report

        answer_text = (
            f"DT package status is {status['status']}. "
            f"It contains {status['actual']['total_points']:,} melt pool points, "
            f"{status['actual']['layers_found']} layer(s), and parts "
            f"{status['actual']['parts_found']}."
        )

        if status["issues"]:
            answer_text += " Issues found: " + "; ".join(status["issues"])

        return {
            "tool": "get_package_status",
            "answer_text": answer_text,
            "source": "validation_report.json",
            "data": status
        }

    def compare_parts(self, metric="heatmap"):
        metric_name, column = detect_metric(metric)

        if column not in self.part_summary.columns:
            raise ValueError(f"Metric column not found in part_summary.csv: {column}")

        ranked = self.part_summary.sort_values(column, ascending=False)

        best = ranked.iloc[0]

        answer_text = (
            f"Part {int(best['part_id'])} has the highest average {metric_name} "
            f"with a value of {float(best[column]):.4f}."
        )

        return {
            "tool": "compare_parts",
            "metric": metric_name,
            "answer_text": answer_text,
            "source": "processed/part_summary.csv",
            "data": clean_for_json(ranked.to_dict(orient="records"))
        }

    def get_part_summary(self, part_id):
        matches = self.part_summary[self.part_summary["part_id"] == part_id]

        if matches.empty:
            return {
                "tool": "get_part_summary",
                "answer_text": f"No summary was found for Part {part_id}.",
                "source": "processed/part_summary.csv",
                "data": None
            }

        row = matches.iloc[0].to_dict()

        answer_text = (
            f"Part {part_id} has {int(row['point_count']):,} points across "
            f"{int(row['layer_count'])} layer(s). "
            f"Average intensity is {float(row['avg_intensity_score']):.4f}, "
            f"average spread is {float(row['avg_spreading_score']):.4f}, and "
            f"average combined heatmap value is {float(row['avg_heatmap_value']):.4f}."
        )

        return {
            "tool": "get_part_summary",
            "part_id": part_id,
            "answer_text": answer_text,
            "source": "processed/part_summary.csv",
            "data": clean_for_json(row)
        }

    def get_layer_summary(self, part_id, layer):
        matches = self.layer_summary[
            (self.layer_summary["part_id"] == part_id) &
            (self.layer_summary["layer"] == layer)
        ]

        if matches.empty:
            return {
                "tool": "get_layer_summary",
                "answer_text": f"No layer summary was found for Part {part_id}, Layer {layer}.",
                "source": "processed/layer_summary.csv",
                "data": None
            }

        row = matches.iloc[0].to_dict()

        answer_text = (
            f"For Part {part_id}, Layer {layer}, average intensity is "
            f"{float(row['avg_intensity_score']):.4f}, average spread is "
            f"{float(row['avg_spreading_score']):.4f}, and average heatmap value is "
            f"{float(row['avg_heatmap_value']):.4f}."
        )

        return {
            "tool": "get_layer_summary",
            "part_id": part_id,
            "layer": layer,
            "answer_text": answer_text,
            "source": "processed/layer_summary.csv",
            "data": clean_for_json(row)
        }

    def get_top_layers(self, metric="heatmap", part_id=None, n=5):
        metric_name, column = detect_metric(metric)

        if column not in self.layer_summary.columns:
            raise ValueError(f"Metric column not found in layer_summary.csv: {column}")

        df = self.layer_summary.copy()

        if part_id is not None:
            df = df[df["part_id"] == part_id]

        ranked = df.sort_values(column, ascending=False).head(n)

        if ranked.empty:
            return {
                "tool": "get_top_layers",
                "answer_text": "No matching layers were found.",
                "source": "processed/layer_summary.csv",
                "data": []
            }

        first = ranked.iloc[0]

        part_text = f" for Part {part_id}" if part_id is not None else ""

        answer_text = (
            f"The highest average {metric_name} layer{part_text} is "
            f"Part {int(first['part_id'])}, Layer {int(first['layer'])}, "
            f"with a value of {float(first[column]):.4f}."
        )

        return {
            "tool": "get_top_layers",
            "metric": metric_name,
            "part_id": part_id,
            "n": n,
            "answer_text": answer_text,
            "source": "processed/layer_summary.csv",
            "data": clean_for_json(ranked.to_dict(orient="records"))
        }

    def explain_metric(self, metric):
        metric_name, _ = detect_metric(metric)

        explanation = METRIC_EXPLANATIONS.get(metric_name, METRIC_EXPLANATIONS["heatmap"])

        answer_text = (
            f"{explanation['metric']} means: {explanation['meaning']} "
            f"Caution: {explanation['caution']}"
        )

        return {
            "tool": "explain_metric",
            "metric": metric_name,
            "answer_text": answer_text,
            "source": "manifest.json",
            "data": explanation
        }

    def list_tools(self):
        return {
            "tool": "list_tools",
            "answer_text": "These are the available DT query tools.",
            "source": "dt_query_index.json",
            "data": self.query_index["supported_tools"]
        }

    def answer_simple_question(self, question):
        q = question.lower()

        part_id = detect_part_id(q)
        layer = detect_layer(q)
        metric_name, _ = detect_metric(q)

        if "status" in q or "valid" in q or "complete" in q:
            return self.get_package_status()

        if "what does" in q or "explain" in q or "meaning" in q:
            return self.explain_metric(metric_name)

        if layer is not None and part_id is not None:
            return self.get_layer_summary(part_id, layer)

        if "top" in q and "layer" in q:
            return self.get_top_layers(metric=metric_name, part_id=part_id, n=5)

        if "highest" in q or "compare" in q or "which part" in q:
            return self.compare_parts(metric=metric_name)

        if part_id is not None:
            return self.get_part_summary(part_id)

        return {
            "tool": "answer_simple_question",
            "answer_text": (
                "I could not map that question to a specific DT tool. "
                "Try asking about highest intensity, highest spread, top layers, package status, or a specific part."
            ),
            "source": "dt_query_index.json",
            "data": self.list_tools()["data"]
        }


def main():
    parser = argparse.ArgumentParser(description="Query an AM digital twin package.")

    parser.add_argument(
        "--package",
        required=True,
        help="Path to the DT package folder."
    )

    parser.add_argument(
        "--ask",
        default=None,
        help="Ask a simple question about the DT package."
    )

    parser.add_argument(
        "--tool",
        default=None,
        choices=[
            "status",
            "compare_parts",
            "part_summary",
            "layer_summary",
            "top_layers",
            "explain_metric",
            "list_tools"
        ],
        help="Run a specific DT query tool."
    )

    parser.add_argument("--metric", default="heatmap")
    parser.add_argument("--part", type=int, default=None)
    parser.add_argument("--layer", type=int, default=None)
    parser.add_argument("--n", type=int, default=5)

    args = parser.parse_args()

    dt = DTQueryLayer(args.package)

    if args.ask:
        result = dt.answer_simple_question(args.ask)

    elif args.tool == "status":
        result = dt.get_package_status()

    elif args.tool == "compare_parts":
        result = dt.compare_parts(metric=args.metric)

    elif args.tool == "part_summary":
        if args.part is None:
            raise ValueError("--part is required for part_summary")
        result = dt.get_part_summary(args.part)

    elif args.tool == "layer_summary":
        if args.part is None or args.layer is None:
            raise ValueError("--part and --layer are required for layer_summary")
        result = dt.get_layer_summary(args.part, args.layer)

    elif args.tool == "top_layers":
        result = dt.get_top_layers(metric=args.metric, part_id=args.part, n=args.n)

    elif args.tool == "explain_metric":
        result = dt.explain_metric(args.metric)

    else:
        result = dt.list_tools()

    print(json.dumps(clean_for_json(result), indent=2))


if __name__ == "__main__":
    main()