"""Whole-file 5-tier duplicate detection, shingling, Pareto analytics & LPT workflow scheduling for crawl_dir/raw.

Never modifies or deletes files inside crawl_dir/raw/. All cached reports and
human review decisions are persisted under crawl_dir/reports/raw-analysis/.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pymupdf

from .artifact_io import atomic_json, sha256_file

try:  # Optional: Trend Micro Locality Sensitive Hash (whole-file binary fuzzy hash)
    import tlsh as _tlsh  # type: ignore
except ImportError:  # pragma: no cover - pure-Python CTPH fallback used automatically
    _tlsh = None

MIN_NATIVE_CHARS = 150
LARGE_IMAGE_AREA_FRAC = 0.25
OUTLINED_DRAWING_THRESHOLD = 500
NUM_MINHASH_PERMS = 64
LSH_BANDS = 32
LSH_ROWS = 2  # 32 * 2 = 64 -> >99.9% recall at Jaccard >= 0.50

WORD_RE = re.compile(r"[a-z0-9]+")
MONEY_RE = re.compile(r"\$\d[\d,]*(?:\.\d{1,2})?")
YEAR_RE = re.compile(r"\b20[12]\d\b")
HCPCS_RE = re.compile(r"\b[A-Z]\d{4}\b")
PERCENT_RE = re.compile(r"\b\d+(?:\.\d+)?%")

# Deterministic 64-perm hash parameters (a*x + b) mod P
_MERSENNE_P = (1 << 61) - 1
_MINHASH_PARAMS = [
    ((2654435761 * (i + 1) + 1013904223) % _MERSENNE_P, (1664525 * (i + 7) + 374761393) % _MERSENNE_P)
    for i in range(NUM_MINHASH_PERMS)
]


# --------------------------------------------------------------------------- helpers


def _normalize_text(text: str) -> str:
    lowered = text.lower()
    # Strip isolated page-number footers like "page 3 of 12"
    lowered = re.sub(r"\bpage\s+\d+\s+of\s+\d+\b", " ", lowered)
    return re.sub(r"\s+", " ", lowered).strip()


def _words(text: str) -> list[str]:
    return WORD_RE.findall(text.lower())


def _shingles(words: list[str], k: int) -> set[str]:
    if len(words) < k:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i : i + k]) for i in range(len(words) - k + 1)}


def _hash64(value: str) -> int:
    return int.from_bytes(hashlib.blake2b(value.encode("utf-8"), digest_size=8).digest(), "big")


def _minhash_signature(shingles: set[str]) -> list[int]:
    if not shingles:
        return []
    hashes = [_hash64(s) % _MERSENNE_P for s in shingles]
    sig: list[int] = []
    for a, b in _MINHASH_PARAMS:
        sig.append(min((a * h + b) % _MERSENNE_P for h in hashes))
    return sig


def _simhash64(words: list[str]) -> int:
    if not words:
        return 0
    weights: dict[str, int] = defaultdict(int)
    for w in words:
        weights[w] += 1
    bits = [0] * 64
    for tok, w in weights.items():
        h = _hash64(tok)
        for i in range(64):
            bits[i] += w if ((h >> i) & 1) else -w
    out = 0
    for i, val in enumerate(bits):
        if val > 0:
            out |= 1 << i
    return out


def _hamming64(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _binary_fuzzy_fingerprint(raw_bytes: bytes) -> dict[str, Any]:
    """Tier 3: TLSH if installed, plus pure-Python 32-slice piecewise CTPH signature."""
    tlsh_hash = ""
    if _tlsh is not None and len(raw_bytes) >= 50:
        try:
            tlsh_hash = str(_tlsh.hash(raw_bytes))
        except Exception:
            tlsh_hash = ""
    # Pure-Python piecewise signature: 32 equal chunks -> 2-byte blake2s digest per slice
    n = len(raw_bytes)
    slices: list[str] = []
    if n > 0:
        step = max(1, n // 32)
        for i in range(32):
            start = min(n, i * step)
            end = n if i == 31 else min(n, (i + 1) * step)
            if start < end:
                slices.append(hashlib.blake2s(raw_bytes[start:end], digest_size=2).hexdigest())
    return {
        "algo": "tlsh" if tlsh_hash else "ctph_piecewise32",
        "tlsh": tlsh_hash,
        "ctph_slices": slices,
    }


def _binary_fuzzy_similarity(a: dict[str, Any], b: dict[str, Any]) -> tuple[float, str]:
    if a.get("tlsh") and b.get("tlsh") and _tlsh is not None:
        try:
            dist = int(_tlsh.diff(a["tlsh"], b["tlsh"]))
            sim = max(0.0, round(1.0 - dist / 200.0, 3))
            return sim, f"tlsh_dist={dist}"
        except Exception:
            pass
    sa, sb = set(a.get("ctph_slices", [])), set(b.get("ctph_slices", []))
    if not sa or not sb:
        return 0.0, "ctph_empty"
    j = len(sa & sb) / len(sa | sb)
    return round(j, 3), f"ctph_jaccard={j:.3f}"


def _page_dhash64(page: pymupdf.Page) -> int:
    """Tier 5: 64-bit difference hash (dHash) on a 9x8 grayscale thumbnail."""
    w, h = max(1.0, float(page.rect.width)), max(1.0, float(page.rect.height))
    mat = pymupdf.Matrix(9.0 / w, 8.0 / h)
    pix = page.get_pixmap(matrix=mat, colorspace=pymupdf.csGRAY, alpha=False)
    samples = pix.samples
    pw, ph = pix.width, pix.height
    if pw < 2 or ph < 1:
        return 0
    bits = 0
    bit_idx = 0
    for r in range(min(8, ph)):
        row_off = r * pw
        for c in range(min(8, pw - 1)):
            if samples[row_off + c] > samples[row_off + c + 1]:
                bits |= 1 << bit_idx
            bit_idx += 1
    return bits


def _extract_entities(raw_text: str) -> dict[str, set[str]]:
    return {
        "money": set(MONEY_RE.findall(raw_text)),
        "years": set(YEAR_RE.findall(raw_text)),
        "hcpcs": set(HCPCS_RE.findall(raw_text)),
        "percents": set(PERCENT_RE.findall(raw_text)),
    }


def _material_diff(ent_a: dict[str, set[str]], ent_b: dict[str, set[str]]) -> dict[str, Any]:
    diffs: dict[str, dict[str, list[str]]] = {}
    for key in ("years", "money", "hcpcs", "percents"):
        only_a = sorted(ent_a[key] - ent_b[key])[:8]
        only_b = sorted(ent_b[key] - ent_a[key])[:8]
        if only_a or only_b:
            diffs[key] = {"only_a": only_a, "only_b": only_b}
    return {
        "has_material_diff": bool(diffs),
        "diffs": diffs,
    }


# --------------------------------------------------------------------------- download manifests


def _load_download_manifests(crawl_dir: Path) -> dict[str, Any]:
    curated_by_rel: dict[str, dict[str, Any]] = {}
    curated_path = crawl_dir / "src" / "documents.json"
    if curated_path.is_file():
        data = json.loads(curated_path.read_text(encoding="utf-8"))
        for doc in data.get("documents", []):
            rel = str(doc.get("relative_path", "")).lstrip("/")
            if rel:
                curated_by_rel[rel] = doc

    dl_run_by_rel: dict[str, dict[str, Any]] = {}
    dl_run_path = crawl_dir / "download_run.json"
    if dl_run_path.is_file():
        data = json.loads(dl_run_path.read_text(encoding="utf-8"))
        items = data.get("results") or data.get("documents") or []
        for item in items:
            rel = str(item.get("relative_path", "")).lstrip("/")
            if rel:
                dl_run_by_rel[rel] = item

    catalog_failed: list[dict[str, Any]] = []
    catalog_by_rel: dict[str, dict[str, Any]] = {}
    cat_path = crawl_dir / "download_catalog_run.json"
    if cat_path.is_file():
        data = json.loads(cat_path.read_text(encoding="utf-8"))
        for item in data.get("results", []):
            rel = str(item.get("relative_path", "")).lstrip("/")
            if rel:
                catalog_by_rel[rel] = item
            if item.get("status") == "failed":
                catalog_failed.append(item)

    return {
        "curated_by_rel": curated_by_rel,
        "dl_run_by_rel": dl_run_by_rel,
        "catalog_by_rel": catalog_by_rel,
        "catalog_failed": catalog_failed,
    }


# --------------------------------------------------------------------------- review store


def review_decisions_path(reports_dir: Path) -> Path:
    return reports_dir / "review_decisions.json"


def load_review_decisions(reports_dir: Path) -> dict[str, dict[str, Any]]:
    path = review_decisions_path(reports_dir)
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return dict(data.get("decisions", {}))


def save_review_decisions(reports_dir: Path, decisions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(decisions),
        "decisions": decisions,
    }
    atomic_json(review_decisions_path(reports_dir), payload)
    return payload


# --------------------------------------------------------------------------- Pareto + Zipf


def _compute_pareto_zipf(files: list[dict[str, Any]]) -> dict[str, Any]:
    page_items = sorted(
        [(int(f["page_count"]), int(f["byte_size"]), f["rel_path"], f["family"]) for f in files if f["page_count"] > 0],
        reverse=True,
    )
    n = len(page_items)
    total_pages = sum(x[0] for x in page_items)
    total_bytes = sum(x[1] for x in page_items)
    if n == 0 or total_pages == 0:
        return {"n_pdfs": 0, "total_pages": 0, "lorenz": [], "zipf_points": [], "buckets": []}

    shares: dict[str, dict[str, Any]] = {}
    for pct in (1, 5, 10, 20, 50):
        k = max(1, round(n * pct / 100))
        p_sum = sum(x[0] for x in page_items[:k])
        b_sum = sum(x[1] for x in page_items[:k])
        shares[f"top_{pct}pct"] = {
            "pdf_count": k,
            "page_share_pct": round(p_sum / total_pages * 100, 1),
            "byte_share_pct": round(b_sum / max(1, total_bytes) * 100, 1),
            "min_pages_cutoff": page_items[k - 1][0],
        }

    # Lorenz curve (~40 evenly spaced points for smooth SVG plotting)
    lorenz = [{"pdf_pct": 0.0, "page_pct": 0.0, "byte_pct": 0.0}]
    cum_p = 0
    cum_b = 0
    step = max(1, n // 40)
    for idx, (pg, bsz, _, _) in enumerate(page_items, 1):
        cum_p += pg
        cum_b += bsz
        if idx % step == 0 or idx == n or idx in (1, 5, 10, 20):
            lorenz.append(
                {
                    "pdf_pct": round(idx / n * 100, 1),
                    "page_pct": round(cum_p / total_pages * 100, 1),
                    "byte_pct": round(cum_b / max(1, total_bytes) * 100, 1),
                }
            )

    # Zipf log-log rank-size fit
    xs = [math.log10(i) for i in range(1, n + 1)]
    ys = [math.log10(x[0]) for x in page_items]
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs) or 1.0
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
    intercept = my - slope * mx
    ss_tot = sum((y - my) ** 2 for y in ys) or 1.0
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    r2 = 1.0 - ss_res / ss_tot

    zipf_points = []
    for idx, (pg, _, rel, _) in enumerate(page_items, 1):
        if idx <= 25 or idx % max(1, n // 35) == 0 or idx == n:
            zipf_points.append(
                {
                    "rank": idx,
                    "pages": pg,
                    "log_rank": round(math.log10(idx), 3),
                    "log_pages": round(math.log10(pg), 3),
                    "rel_path": rel,
                }
            )

    # Hill Pareto tail index alpha for pages >= 10
    tail = [x[0] for x in page_items if x[0] >= 10]
    denom = sum(math.log(p / 10.0) for p in tail)
    hill_alpha = round(len(tail) / denom, 3) if tail and denom > 0 else None

    # Length buckets
    bucket_defs = [
        ("1-2", 1, 2),
        ("3-5", 3, 5),
        ("6-15", 6, 15),
        ("16-40", 16, 40),
        ("41-100", 41, 100),
        ("101-500", 101, 500),
        ("501+", 501, 10**9),
    ]
    buckets = []
    for label, lo, hi in bucket_defs:
        matched = [x for x in page_items if lo <= x[0] <= hi]
        p_sum = sum(x[0] for x in matched)
        buckets.append(
            {
                "label": label,
                "pdf_count": len(matched),
                "pdf_pct": round(len(matched) / n * 100, 1),
                "page_count": p_sum,
                "page_pct": round(p_sum / total_pages * 100, 1),
            }
        )

    # Family breakdown
    by_family: dict[str, dict[str, Any]] = {}
    for f in files:
        fam = f["family"]
        rec = by_family.setdefault(
            fam,
            {"family": fam, "pdf_count": 0, "page_count": 0, "ocr_pages": 0, "exact_dups": 0},
        )
        rec["pdf_count"] += 1
        rec["page_count"] += int(f["page_count"])
        rec["ocr_pages"] += len(f["ocr_pages"])
        if f.get("is_exact_dup_non_canonical"):
            rec["exact_dups"] += 1

    return {
        "n_pdfs": n,
        "total_pages": total_pages,
        "total_bytes": total_bytes,
        "median_pages": statistics.median(x[0] for x in page_items),
        "mean_pages": round(total_pages / n, 1),
        "max_pages": page_items[0][0],
        "max_doc": page_items[0][2],
        "shares": shares,
        "zipf_slope": round(slope, 3),
        "zipf_r2": round(r2, 3),
        "hill_alpha": hill_alpha,
        "lorenz": lorenz,
        "zipf_points": zipf_points,
        "buckets": buckets,
        "families": sorted(by_family.values(), key=lambda x: -x["page_count"]),
    }


# --------------------------------------------------------------------------- 6-queue LPT scheduler


def build_ingestion_schedule(
    files: list[dict[str, Any]],
    decisions: dict[str, dict[str, Any]],
    *,
    workers: int = 4,
    shard_size: int = 20,
    shard_threshold: int = 41,
    sec_native_page: float = 0.35,
    sec_ocr_page: float = 4.5,
) -> dict[str, Any]:
    """Assign every PDF to one of 6 real crawl_dir queues and compute naive vs. LPT-sharded makespan."""
    workers = max(1, min(64, int(workers)))
    shard_size = max(5, min(200, int(shard_size)))
    shard_threshold = max(10, min(500, int(shard_threshold)))

    queues: dict[str, dict[str, Any]] = {
        "tq-skip-dup": {
            "queue": "tq-skip-dup",
            "harness": "also_in[] provenance pointer only ($0)",
            "pdfs": [],
            "total_pages": 0,
            "work_units": 0,
            "est_cpu_sec": 0.0,
        },
        "tq-harness-coverage": {
            "queue": "tq-harness-coverage",
            "harness": "coverage_tables/harness_fullpage.py ($0 native)",
            "pdfs": [],
            "total_pages": 0,
            "work_units": 0,
            "est_cpu_sec": 0.0,
        },
        "tq-harness-form": {
            "queue": "tq-harness-form",
            "harness": "harness_form ($0 fillable PDF extractor)",
            "pdfs": [],
            "total_pages": 0,
            "work_units": 0,
            "est_cpu_sec": 0.0,
        },
        "tq-figure-specs": {
            "queue": "tq-figure-specs",
            "harness": "src/pipeline/figure_specs.py ($0 authored specs)",
            "pdfs": [],
            "total_pages": 0,
            "work_units": 0,
            "est_cpu_sec": 0.0,
        },
        "tq-sharded-large": {
            "queue": "tq-sharded-large",
            "harness": f"cache/page-splits/ + process_document ({shard_size}p LPT shards)",
            "pdfs": [],
            "total_pages": 0,
            "work_units": 0,
            "est_cpu_sec": 0.0,
        },
        "tq-fast-native": {
            "queue": "tq-fast-native",
            "harness": "process_document.py (native Docling do_ocr=False)",
            "pdfs": [],
            "total_pages": 0,
            "work_units": 0,
            "est_cpu_sec": 0.0,
        },
        "tq-ocr-visual": {
            "queue": "tq-ocr-visual",
            "harness": "1-time 150/300-DPI Vision LLM spec compiler (flagged pages only)",
            "pdfs": [],
            "total_pages": 0,
            "work_units": 0,
            "est_cpu_sec": 0.0,
        },
    }

    naive_jobs: list[float] = []
    optimized_units: list[float] = []
    skipped_pages = 0
    total_ocr_pages_scheduled = 0

    for f in files:
        rel = f["rel_path"]
        pages = int(f["page_count"])
        ocr_pages = list(f["ocr_pages"])
        native_pages = max(0, pages - len(ocr_pages))
        naive_cost = native_pages * sec_native_page + len(ocr_pages) * sec_ocr_page
        naive_jobs.append(naive_cost)

        dec = decisions.get(rel, {})
        dec_status = dec.get("status", "unreviewed")
        is_skip = dec_status in ("duplicate_skip", "quarantine") or (
            dec_status == "unreviewed" and f.get("is_exact_dup_non_canonical")
        )

        if is_skip:
            q = queues["tq-skip-dup"]
            q["pdfs"].append({"rel_path": rel, "pages": pages, "reason": dec_status if dec_status != "unreviewed" else "exact_sha256_duplicate"})
            q["total_pages"] += pages
            skipped_pages += pages
            continue

        # Flagged OCR pages always route to tq-ocr-visual (only the flagged pages!)
        if ocr_pages:
            oq = queues["tq-ocr-visual"]
            oq["pdfs"].append({"rel_path": rel, "pages": len(ocr_pages), "ocr_page_numbers": ocr_pages})
            oq["total_pages"] += len(ocr_pages)
            oq["work_units"] += len(ocr_pages)
            ocr_cost = len(ocr_pages) * sec_ocr_page
            oq["est_cpu_sec"] += ocr_cost
            total_ocr_pages_scheduled += len(ocr_pages)
            for _ in ocr_pages:
                optimized_units.append(sec_ocr_page)

        if native_pages <= 0:
            continue

        # Route native pages to the best specialized crawl_dir harness
        fam = f["family"]
        name_low = f["file_name"].lower()
        if "ey-limra" in name_low:
            target_q = "tq-figure-specs"
            units = 1
        elif fam == "coverage-policies" and name_low.startswith("geha-coverage-policy-"):
            target_q = "tq-harness-coverage"
            units = max(1, math.ceil(native_pages / shard_size)) if native_pages >= shard_threshold else 1
        elif f.get("is_fillable_form") or fam in ("forms", "forms_directory"):
            target_q = "tq-harness-form"
            units = 1
        elif native_pages >= shard_threshold:
            target_q = "tq-sharded-large"
            units = max(1, math.ceil(native_pages / shard_size))
        else:
            target_q = "tq-fast-native"
            units = 1

        q = queues[target_q]
        cost = native_pages * sec_native_page
        q["pdfs"].append({"rel_path": rel, "pages": native_pages, "shards": units})
        q["total_pages"] += native_pages
        q["work_units"] += units
        q["est_cpu_sec"] += cost
        per_unit = cost / units
        for _ in range(units):
            optimized_units.append(per_unit)

    def lpt_makespan(durations: list[float], w: int) -> float:
        if not durations:
            return 0.0
        heap = [0.0] * w
        for d in sorted(durations, reverse=True):
            load = heapq.heappop(heap)
            heapq.heappush(heap, load + d)
        return round(max(heap), 1)

    def fifo_makespan(durations: list[float], w: int) -> float:
        if not durations:
            return 0.0
        heap = [0.0] * w
        for d in durations:
            load = heapq.heappop(heap)
            heapq.heappush(heap, load + d)
        return round(max(heap), 1)

    naive_ms = fifo_makespan(naive_jobs, workers)
    lpt_ms = lpt_makespan(optimized_units, workers)

    for q in queues.values():
        q["est_cpu_sec"] = round(q["est_cpu_sec"], 1)
        q["pdf_count"] = len(q["pdfs"])

    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "params": {
            "workers": workers,
            "shard_size": shard_size,
            "shard_threshold": shard_threshold,
            "sec_native_page": sec_native_page,
            "sec_ocr_page": sec_ocr_page,
        },
        "makespan": {
            "naive_1pdf_per_job_sec": naive_ms,
            "lpt_sharded_dedup_sec": lpt_ms,
            "speedup_ratio": round(naive_ms / max(0.1, lpt_ms), 2),
            "skipped_duplicate_pages": skipped_pages,
            "ocr_pages_isolated": total_ocr_pages_scheduled,
        },
        "queues": list(queues.values()),
    }


# --------------------------------------------------------------------------- main 5-tier scanner


def _directory_summary(pdf_files: list[dict[str, Any]], non_pdf_files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    dir_map: dict[str, dict[str, Any]] = {}
    for f in pdf_files:
        fam = f["family"]
        d = dir_map.setdefault(
            fam,
            {
                "directory": fam,
                "pdf_count": 0,
                "non_pdf_count": 0,
                "total_pages": 0,
                "total_bytes": 0,
                "unique_sha256": set(),
                "exact_dup_files": 0,
                "ocr_pdfs": 0,
                "ocr_pages": 0,
                "curated_verified": 0,
                "untracked_downloads": 0,
            },
        )
        d["pdf_count"] += 1
        d["total_pages"] += f["page_count"]
        d["total_bytes"] += f["byte_size"]
        d["unique_sha256"].add(f["sha256"])
        if f["is_exact_dup_non_canonical"]:
            d["exact_dup_files"] += 1
        if f["ocr_pages"]:
            d["ocr_pdfs"] += 1
            d["ocr_pages"] += len(f["ocr_pages"])
        if f["download_status"] == "curated_verified":
            d["curated_verified"] += 1
        elif f["download_status"] in ("untracked_download", "duplicate_download"):
            d["untracked_downloads"] += 1

    for nf in non_pdf_files:
        fam = nf["family"]
        d = dir_map.setdefault(
            fam,
            {
                "directory": fam,
                "pdf_count": 0,
                "non_pdf_count": 0,
                "total_pages": 0,
                "total_bytes": 0,
                "unique_sha256": set(),
                "exact_dup_files": 0,
                "ocr_pdfs": 0,
                "ocr_pages": 0,
                "curated_verified": 0,
                "untracked_downloads": 0,
            },
        )
        d["non_pdf_count"] += 1

    directories = []
    for d in sorted(dir_map.values(), key=lambda x: -x["total_pages"]):
        directories.append({**d, "unique_sha256": len(d["unique_sha256"])})
    return directories


def _summary(
    pdf_files: list[dict[str, Any]],
    non_pdf_files: list[dict[str, Any]],
    duplicate_clusters: list[dict[str, Any]],
    shingle_pairs: list[dict[str, Any]],
    pareto: dict[str, Any],
    failed_downloads: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "total_pdfs": len(pdf_files),
        "unique_sha256": len({f["sha256"] for f in pdf_files}),
        "exact_dup_groups": sum(1 for c in duplicate_clusters if c["tier"] == "tier1_exact_sha256"),
        "extra_exact_dup_files": sum(1 for f in pdf_files if f["is_exact_dup_non_canonical"]),
        "canonical_text_dup_groups": sum(1 for c in duplicate_clusters if c["tier"] == "tier2_canonical_text"),
        "shingle_near_dup_pairs": len(shingle_pairs),
        "material_diff_pairs": sum(1 for p in shingle_pairs if p["material_diff_warning"]),
        "total_pages": pareto["total_pages"],
        "ocr_pdfs": sum(1 for f in pdf_files if f["ocr_pages"]),
        "ocr_pages": sum(len(f["ocr_pages"]) for f in pdf_files),
        "non_pdf_artifacts": len(non_pdf_files),
        "failed_catalog_downloads": len(failed_downloads),
    }


def without_hidden(bundle: dict[str, Any], hidden: Callable[[str], bool]) -> dict[str, Any]:
    """The analysis as if the hidden files weren't in raw/, with every total worked out again."""
    analysis, audit = bundle["analysis"], bundle["download_audit"]
    files = [dict(f) for f in analysis["files"] if not hidden(f["rel_path"])]
    others = [f for f in analysis["non_pdf_files"] if not hidden(f["rel_path"])]
    by_path = {f["rel_path"]: f for f in files}
    clusters = []
    for cluster in bundle["duplicate_clusters"]:
        members = [path for path in cluster["members"] if path in by_path]
        canonical = cluster["canonical"] if cluster["canonical"] in members else members[0] if members else ""
        if canonical and cluster["tier"] == "tier1_exact_sha256":
            by_path[canonical]["is_exact_dup_non_canonical"] = False
        if len(members) > 1:
            extra = [by_path[path] for path in members if path != canonical]
            clusters.append({
                **cluster, "canonical": canonical, "members": members, "member_count": len(members),
                "wasted_bytes": sum(f["byte_size"] for f in extra), "wasted_pages": sum(f["page_count"] for f in extra),
            })
        elif members and cluster["tier"] == "tier1_exact_sha256":
            by_path[canonical]["exact_dup_group_id"] = None
    pairs = [p for p in bundle["shingle_pairs"] if p["file_a"] in by_path and p["file_b"] in by_path]
    decisions = {path: decision for path, decision in bundle["decisions"].items() if not hidden(path)}
    failed = [item for item in audit["failed_catalog_downloads"] if not hidden(str(item.get("relative_path", "")))]
    pareto = _compute_pareto_zipf(files)
    return {
        "analysis": {
            **analysis, "summary": _summary(files, others, clusters, pairs, pareto, failed), "pareto": pareto,
            "directories": _directory_summary(files, others), "files": files, "non_pdf_files": others,
        },
        "duplicate_clusters": clusters,
        "shingle_pairs": pairs,
        "download_audit": {
            **audit, "failed_catalog_downloads": failed, "non_pdf_artifacts": others,
            "status_counts": dict(Counter(f["download_status"] for f in files)),
        },
        "schedule": build_ingestion_schedule(files, decisions, **bundle["schedule"].get("params", {})),
        "decisions": decisions,
    }


def run_raw_corpus_analysis(
    crawl_dir: Path,
    reports_dir: Path,
    *,
    shingle_k: int = 5,
    min_jaccard: float = 0.25,
    min_containment: float = 0.60,
) -> dict[str, Any]:
    """Scan crawl_dir/raw (read-only), compute 5-tier whole-file dedup, Pareto & LPT schedule."""
    raw_dir = crawl_dir / "raw"
    reports_dir.mkdir(parents=True, exist_ok=True)
    manifests = _load_download_manifests(crawl_dir)
    decisions = load_review_decisions(reports_dir)

    pdf_files: list[dict[str, Any]] = []
    non_pdf_files: list[dict[str, Any]] = []

    # Internal caches for pairwise comparison
    shingle_sets: dict[str, set[str]] = {}
    minhash_sigs: dict[str, list[int]] = {}
    simhashes: dict[str, int] = {}
    fuzzy_sigs: dict[str, dict[str, Any]] = {}
    visual_hashes: dict[str, list[int]] = {}
    entities_by_rel: dict[str, dict[str, set[str]]] = {}
    page_hash_sets: dict[str, list[str]] = {}

    for path in sorted(raw_dir.rglob("*")):
        if not path.is_file() or path.name.startswith("."):
            continue
        rel = str(path.relative_to(raw_dir))
        family = rel.split("/", 1)[0] if "/" in rel else "(root)"
        if path.suffix.lower() != ".pdf":
            non_pdf_files.append(
                {
                    "rel_path": rel,
                    "family": family,
                    "file_name": path.name,
                    "byte_size": path.stat().st_size,
                    "download_status": "non_pdf_artifact",
                }
            )
            continue

        raw_bytes = path.read_bytes()
        sha = hashlib.sha256(raw_bytes).hexdigest()
        fuzzy = _binary_fuzzy_fingerprint(raw_bytes)
        fuzzy_sigs[rel] = fuzzy

        page_count = 0
        total_chars = 0
        ocr_pages: list[int] = []
        is_fillable = False
        page_texts: list[str] = []
        page_hashes: list[str] = []
        v_hashes: list[int] = []
        open_error = ""

        try:
            with pymupdf.open(stream=raw_bytes, filetype="pdf") as doc:
                page_count = doc.page_count
                is_fillable = bool(getattr(doc, "is_form_pdf", False))
                sample_v_pages = sorted({1, max(1, page_count // 2), page_count}) if page_count > 0 else []
                for pno, page in enumerate(doc, 1):
                    txt = page.get_text("text").strip()
                    char_n = len(txt)
                    total_chars += char_n
                    norm_p = _normalize_text(txt)
                    page_texts.append(txt)
                    page_hashes.append(hashlib.sha256(norm_p.encode("utf-8")).hexdigest()[:16] if norm_p else "")

                    imgs = page.get_images(full=True)
                    drawings = len(page.get_drawings())
                    area = max(1.0, float(page.rect.width * page.rect.height))
                    max_frac = 0.0
                    for im in imgs:
                        for r in page.get_image_rects(im[0]):
                            frac = float(r.width * r.height) / area
                            if frac > max_frac:
                                max_frac = frac
                    if (
                        (char_n == 0 and drawings >= OUTLINED_DRAWING_THRESHOLD)
                        or char_n < MIN_NATIVE_CHARS
                        or max_frac >= LARGE_IMAGE_AREA_FRAC
                    ):
                        ocr_pages.append(pno)
                    if pno in sample_v_pages:
                        v_hashes.append(_page_dhash64(page))
        except Exception as exc:
            open_error = str(exc)

        full_raw_text = "\n".join(page_texts)
        norm_full = _normalize_text(full_raw_text)
        canon_text_sha = hashlib.sha256(norm_full.encode("utf-8")).hexdigest() if norm_full else ""
        wds = _words(norm_full)
        sh_set = _shingles(wds, shingle_k)
        mh = _minhash_signature(sh_set)
        sh64 = _simhash64(wds)

        shingle_sets[rel] = sh_set
        minhash_sigs[rel] = mh
        simhashes[rel] = sh64
        visual_hashes[rel] = v_hashes
        entities_by_rel[rel] = _extract_entities(full_raw_text)
        page_hash_sets[rel] = [h for h in page_hashes if h]

        # Download provenance cross-reference
        curated = manifests["curated_by_rel"].get(rel)
        dl_run = manifests["dl_run_by_rel"].get(rel)
        cat_rec = manifests["catalog_by_rel"].get(rel)

        if curated:
            expected = str(curated.get("sha256", "")).lower()
            dl_status = "curated_verified" if (not expected or expected == sha) else "curated_hash_drift"
            dl_url = curated.get("url", "")
            source_page = curated.get("source_page", "")
            last_updated = curated.get("last_updated", "")
        elif dl_run:
            dl_status = "download_run_verified"
            dl_url = dl_run.get("url", "")
            source_page = ""
            last_updated = ""
        elif cat_rec:
            dl_status = f"catalog_{cat_rec.get('status', 'seen')}"
            dl_url = cat_rec.get("url", "")
            source_page = ""
            last_updated = ""
        else:
            dl_status = "untracked_download"
            dl_url = ""
            source_page = ""
            last_updated = ""

        pdf_files.append(
            {
                "rel_path": rel,
                "family": family,
                "file_name": path.name,
                "byte_size": len(raw_bytes),
                "sha256": sha,
                "sha256_short": sha[:12],
                "canonical_text_sha256": canon_text_sha,
                "canonical_text_short": canon_text_sha[:12] if canon_text_sha else "",
                "simhash64": f"{sh64:016x}",
                "fuzzy_algo": fuzzy["algo"],
                "fuzzy_tlsh": fuzzy["tlsh"],
                "visual_dhashes": [f"{v:016x}" for v in v_hashes],
                "page_count": page_count,
                "total_chars": total_chars,
                "word_count": len(wds),
                "shingle_count": len(sh_set),
                "ocr_pages": ocr_pages,
                "is_fillable_form": is_fillable,
                "open_error": open_error,
                "download_status": dl_status,
                "download_url": dl_url,
                "source_page": source_page,
                "last_updated": last_updated,
                "is_exact_dup_non_canonical": False,
                "exact_dup_group_id": None,
            }
        )

    by_rel = {f["rel_path"]: f for f in pdf_files}

    # --- Tier 1: Exact SHA-256 clusters ---
    sha_groups: dict[str, list[str]] = defaultdict(list)
    for f in pdf_files:
        sha_groups[f["sha256"]].append(f["rel_path"])

    duplicate_clusters: list[dict[str, Any]] = []
    cid = 0
    for sha, rels in sorted(sha_groups.items(), key=lambda x: (-len(x[1]), x[1][0])):
        if len(rels) < 2:
            continue
        cid += 1
        # Prefer curated_verified file as default canonical
        ordered = sorted(rels, key=lambda r: (by_rel[r]["download_status"] != "curated_verified", len(r), r))
        canon = ordered[0]
        for r in ordered:
            by_rel[r]["exact_dup_group_id"] = f"exact-{cid:03d}"
            if r != canon:
                by_rel[r]["is_exact_dup_non_canonical"] = True
                if by_rel[r]["download_status"] == "untracked_download":
                    by_rel[r]["download_status"] = "duplicate_download"
        duplicate_clusters.append(
            {
                "cluster_id": f"exact-{cid:03d}",
                "tier": "tier1_exact_sha256",
                "hash_key": sha,
                "canonical": canon,
                "members": ordered,
                "member_count": len(ordered),
                "wasted_bytes": sum(by_rel[r]["byte_size"] for r in ordered[1:]),
                "wasted_pages": sum(by_rel[r]["page_count"] for r in ordered[1:]),
            }
        )

    # --- Tier 2: Canonical normalized-text exact clusters (different raw SHA-256!) ---
    text_groups: dict[str, list[str]] = defaultdict(list)
    for f in pdf_files:
        if f["canonical_text_sha256"] and f["word_count"] >= 20:
            text_groups[f["canonical_text_sha256"]].append(f["rel_path"])

    for tsha, rels in sorted(text_groups.items(), key=lambda x: (-len(x[1]), x[1][0])):
        unique_byte_shas = {by_rel[r]["sha256"] for r in rels}
        if len(unique_byte_shas) < 2:
            continue
        cid += 1
        ordered = sorted(rels)
        duplicate_clusters.append(
            {
                "cluster_id": f"text-{cid:03d}",
                "tier": "tier2_canonical_text",
                "hash_key": tsha,
                "canonical": ordered[0],
                "members": ordered,
                "member_count": len(ordered),
                "wasted_bytes": sum(by_rel[r]["byte_size"] for r in ordered[1:]),
                "wasted_pages": sum(by_rel[r]["page_count"] for r in ordered[1:]),
            }
        )

    # --- Tier 3 + 4 + 5: Pairwise near-duplicate detection (MinHash LSH + SimHash + Fuzzy + Visual dHash) ---
    # LSH buckets for O(N) candidate generation on text shingles
    lsh_buckets: dict[tuple[int, tuple[int, ...]], list[str]] = defaultdict(list)
    for rel, sig in minhash_sigs.items():
        if len(sig) == NUM_MINHASH_PERMS:
            for b in range(LSH_BANDS):
                band_key = (b, tuple(sig[b * LSH_ROWS : (b + 1) * LSH_ROWS]))
                lsh_buckets[band_key].append(rel)

    candidate_pairs: set[tuple[str, str]] = set()
    for members in lsh_buckets.values():
        if 2 <= len(members) <= 60:
            for i in range(len(members)):
                for j in range(i + 1, len(members)):
                    a, b = sorted((members[i], members[j]))
                    candidate_pairs.add((a, b))

    # Also check all pairs for small corpora (<= 400 PDFs) on SimHash / binary fuzzy / visual dHash
    rels_all = [f["rel_path"] for f in pdf_files]
    if len(rels_all) <= 400:
        for i in range(len(rels_all)):
            ra = rels_all[i]
            for j in range(i + 1, len(rels_all)):
                rb = rels_all[j]
                if by_rel[ra]["sha256"] == by_rel[rb]["sha256"]:
                    continue
                # Fast SimHash / Visual / Fuzzy pre-check
                sh_dist = _hamming64(simhashes[ra], simhashes[rb]) if (simhashes[ra] and simhashes[rb]) else 64
                va, vb = visual_hashes[ra], visual_hashes[rb]
                vis_match = bool(va and vb and len(va) == len(vb) and all(_hamming64(x, y) <= 8 for x, y in zip(va, vb)))
                f_sim, _ = _binary_fuzzy_similarity(fuzzy_sigs[ra], fuzzy_sigs[rb])
                if sh_dist <= 10 or vis_match or f_sim >= 0.45:
                    candidate_pairs.add((ra, rb))

    shingle_pairs: list[dict[str, Any]] = []
    for ra, rb in sorted(candidate_pairs):
        fa, fb = by_rel[ra], by_rel[rb]
        if fa["sha256"] == fb["sha256"]:
            continue

        sa, sb = shingle_sets[ra], shingle_sets[rb]
        inter = sa & sb
        union_n = len(sa | sb)
        jaccard = round(len(inter) / union_n, 4) if union_n else 0.0
        min_n = min(len(sa), len(sb))
        containment = round(len(inter) / min_n, 4) if min_n else 0.0

        sh_dist = _hamming64(simhashes[ra], simhashes[rb]) if (simhashes[ra] and simhashes[rb]) else 64
        f_sim, f_detail = _binary_fuzzy_similarity(fuzzy_sigs[ra], fuzzy_sigs[rb])

        va, vb = visual_hashes[ra], visual_hashes[rb]
        vis_dist = (
            round(sum(_hamming64(x, y) for x, y in zip(va, vb)) / len(va), 1)
            if (va and vb and len(va) == len(vb))
            else None
        )

        # Determine matched tiers
        tiers: list[str] = []
        if fa["canonical_text_sha256"] and fa["canonical_text_sha256"] == fb["canonical_text_sha256"]:
            tiers.append("tier2_canonical_text")
        if f_sim >= 0.45:
            tiers.append("tier3_binary_fuzzy")
        if jaccard >= min_jaccard or containment >= min_containment or sh_dist <= 6:
            tiers.append("tier4_shingling_minhash")
        if vis_dist is not None and vis_dist <= 8.0:
            tiers.append("tier5_visual_dhash")

        if not tiers:
            continue

        mdiff = _material_diff(entities_by_rel[ra], entities_by_rel[rb])
        # Classify relationship
        if "tier2_canonical_text" in tiers:
            relation = "same_text_different_pdf_metadata"
        elif containment >= 0.85 and jaccard < 0.65:
            relation = "subset_or_excerpt"
        elif jaccard >= 0.80 and mdiff["has_material_diff"]:
            relation = "near_dup_revision_material_diff"
        elif jaccard >= 0.80:
            relation = "near_duplicate"
        elif "tier5_visual_dhash" in tiers and not sa and not sb:
            relation = "visual_duplicate_ocr_needed"
        else:
            relation = "shared_template_boilerplate"

        shingle_pairs.append(
            {
                "pair_id": f"pair-{len(shingle_pairs) + 1:04d}",
                "file_a": ra,
                "file_b": rb,
                "family_a": fa["family"],
                "family_b": fb["family"],
                "pages_a": fa["page_count"],
                "pages_b": fb["page_count"],
                "tiers": tiers,
                "relation": relation,
                "shingle_k": shingle_k,
                "jaccard": jaccard,
                "containment": containment,
                "shared_shingles": len(inter),
                "simhash_hamming": sh_dist,
                "fuzzy_similarity": f_sim,
                "fuzzy_detail": f_detail,
                "visual_dhash_avg_dist": vis_dist,
                "material_diff_warning": mdiff["has_material_diff"],
                "material_diffs": mdiff["diffs"],
                "sample_shared_shingles": sorted(inter)[:6],
                "sample_only_a": sorted(sa - sb)[:4],
                "sample_only_b": sorted(sb - sa)[:4],
            }
        )

    shingle_pairs.sort(key=lambda p: (-max(p["jaccard"], p["containment"]), p["pair_id"]))

    directories = _directory_summary(pdf_files, non_pdf_files)
    pareto = _compute_pareto_zipf(pdf_files)
    schedule = build_ingestion_schedule(pdf_files, decisions)

    download_audit = {
        "schema_version": 1,
        "curated_manifest_count": len(manifests["curated_by_rel"]),
        "failed_catalog_downloads": manifests["catalog_failed"],
        "non_pdf_artifacts": non_pdf_files,
        "status_counts": {
            st: sum(1 for f in pdf_files if f["download_status"] == st)
            for st in sorted({f["download_status"] for f in pdf_files})
        },
    }

    analysis = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "raw_dir": str(raw_dir),
        "params": {
            "shingle_k": shingle_k,
            "min_jaccard": min_jaccard,
            "min_containment": min_containment,
            "tlsh_available": _tlsh is not None,
        },
        "summary": _summary(
            pdf_files, non_pdf_files, duplicate_clusters, shingle_pairs, pareto, manifests["catalog_failed"]
        ),
        "pareto": pareto,
        "directories": directories,
        "files": pdf_files,
        "non_pdf_files": non_pdf_files,
    }

    # Save modular JSON artifacts for direct JSON-level inspection & downstream tools
    atomic_json(reports_dir / "corpus_analysis.json", analysis)
    atomic_json(reports_dir / "duplicate_clusters.json", {"clusters": duplicate_clusters})
    atomic_json(reports_dir / "shingle_pairs.json", {"shingle_k": shingle_k, "pairs": shingle_pairs})
    atomic_json(reports_dir / "download_audit.json", download_audit)
    atomic_json(reports_dir / "ingestion_schedule.json", schedule)

    return {
        "analysis": analysis,
        "duplicate_clusters": duplicate_clusters,
        "shingle_pairs": shingle_pairs,
        "download_audit": download_audit,
        "schedule": schedule,
        "decisions": decisions,
    }


def load_cached_raw_analysis(reports_dir: Path) -> dict[str, Any] | None:
    core = reports_dir / "corpus_analysis.json"
    if not core.is_file():
        return None
    analysis = json.loads(core.read_text(encoding="utf-8"))
    clusters = json.loads((reports_dir / "duplicate_clusters.json").read_text(encoding="utf-8")).get("clusters", [])
    pairs = json.loads((reports_dir / "shingle_pairs.json").read_text(encoding="utf-8")).get("pairs", [])
    dl_audit = json.loads((reports_dir / "download_audit.json").read_text(encoding="utf-8"))
    schedule = json.loads((reports_dir / "ingestion_schedule.json").read_text(encoding="utf-8"))
    decisions = load_review_decisions(reports_dir)
    return {
        "analysis": analysis,
        "duplicate_clusters": clusters,
        "shingle_pairs": pairs,
        "download_audit": dl_audit,
        "schedule": schedule,
        "decisions": decisions,
    }
