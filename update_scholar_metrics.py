#!/usr/bin/env python3
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests


PROFILE_URL = "https://scholar.google.com/citations?user=jpIFgToAAAAJ&hl=en"
ROOT = Path(__file__).resolve().parent
OUTPUT_PATH = ROOT / "scholar_metrics.js"
INDEX_PATH = ROOT / "index.html"


def parse_metric_rows(html):
    metrics = {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S):
        text = re.sub(r"<.*?>", " ", row)
        text = re.sub(r"\s+", " ", text).strip()

        citation_match = re.match(r"Citations\s+([0-9,]+)\s+", text)
        h_index_match = re.match(r"h-index\s+([0-9,]+)\s+", text)

        if citation_match:
            metrics["citations"] = int(citation_match.group(1).replace(",", ""))
        if h_index_match:
            metrics["hIndex"] = int(h_index_match.group(1).replace(",", ""))

    return metrics


def write_metrics(metrics):
    payload = {
        "citations": metrics["citations"],
        "hIndex": metrics["hIndex"],
        "updatedAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "source": "Google Scholar",
        "sourceUrl": PROFILE_URL,
    }
    lines = ["window.scholarMetrics = {"]
    for key, value in payload.items():
        encoded = json.dumps(value)
        comma = "," if key != "sourceUrl" else ""
        lines.append(f"  {key}: {encoded}{comma}")
    lines.append("};")
    OUTPUT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def update_page_metrics(metrics):
    page = INDEX_PATH.read_text(encoding="utf-8")
    for metric, ids in (
        ("citations", ("scholar-citations", "glance-citations")),
        ("hIndex", ("scholar-h-index", "glance-h-index")),
    ):
        for element_id in ids:
            pattern = rf'(id="{element_id}">)[^<]*(</span>)'
            page, count = re.subn(
                pattern,
                lambda match: match.group(1) + format(metrics[metric], ",") + match.group(2),
                page,
            )
            if count != 1:
                raise ValueError(f"Expected one metric element: {element_id}")
    INDEX_PATH.write_text(page, encoding="utf-8")


def handle_block(status):
    # A blocked request is never a new observation. Only tolerate a recent,
    # internally consistent snapshot for this profile.
    try:
        data = OUTPUT_PATH.read_text(encoding="utf-8")
        page = INDEX_PATH.read_text(encoding="utf-8")
        fields = dict(re.findall(r'^  (\w+): (.*?)(?:,)?$', data, re.M))
        stamp = json.loads(fields["updatedAt"])
        age = datetime.now(timezone.utc) - datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if not timedelta(0) <= age <= timedelta(days=14):
            raise ValueError(f"snapshot outside the 14-day window ({stamp})")
        if json.loads(fields["sourceUrl"]) != PROFILE_URL:
            raise ValueError("unexpected profile URL")
        for key, suffix in (("citations", "citations"), ("hIndex", "h-index")):
            value = int(fields[key])
            for prefix in ("scholar", "glance"):
                if value < 1 or page.count(f'id="{prefix}-{suffix}">{value:,}</span>') != 1:
                    raise ValueError(f"invalid or inconsistent {key}")
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as exc:
        print(f"::error::Scholar HTTP {status}. Cannot use saved metrics: {exc}", file=sys.stderr)
        return 1
    print(f"::warning::Scholar HTTP {status}. No refresh. Keeping verified metrics from {stamp}.")
    return 0


def main():
    citations, h_index = os.getenv("VERIFIED_CITATIONS"), os.getenv("VERIFIED_H_INDEX")
    if citations or h_index:
        if not all(re.fullmatch(r"[1-9][0-9]*", v or "") for v in (citations, h_index)):
            print("::error::Provide both verified all-time counts as positive integers.")
            return 1
        metrics = {"citations": int(citations), "hIndex": int(h_index)}
        if metrics["hIndex"] ** 2 > metrics["citations"]:
            print("::error::Inconsistent citation count and h-index.")
            return 1
        update_page_metrics(metrics)
        write_metrics(metrics)
        print("Applied manually verified Google Scholar counts.")
        return 0
    try:
        response = requests.get(
            PROFILE_URL,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=30,
        )
        response.raise_for_status()
        metrics = parse_metric_rows(response.text)
        if not all(isinstance(metrics.get(key), int) and metrics[key] > 0
                   for key in ("citations", "hIndex")):
            raise ValueError("Could not find valid citation and h-index rows")
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code in (403, 429):
            return handle_block(exc.response.status_code)
        print(f"::error::Scholar refresh failed: {exc}", file=sys.stderr)
        return 1
    except (requests.RequestException, ValueError) as exc:
        print(f"::error::Scholar refresh failed: {exc}", file=sys.stderr)
        return 1

    update_page_metrics(metrics)
    write_metrics(metrics)
    print(f"Updated Scholar metrics: citations={metrics['citations']}, hIndex={metrics['hIndex']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
