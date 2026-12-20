"""Hand-written OpenAPI 3.0 spec and Swagger UI page for the stats server.

aiohttp does not generate a spec, so this describes the routes registered in
``stats_server.create_app``. Keep the two in sync when adding a route.
"""

from __future__ import annotations

from typing import Any

SWAGGER_VERSION = "5.17.14"
# SRI hashes for the pinned swagger-ui-dist files on jsDelivr.
SWAGGER_CSS_SRI = "sha384-wxLW6kwyHktdDGr6Pv1zgm/VGJh99lfUbzSn6HNHBENZlCN7W602k9VkGdxuFvPn"
SWAGGER_JS_SRI = "sha384-wmyclcVGX/WhUkdkATwhaK1X1JtiNrr2EoYJ+diV3vj4v6OC5yCeSu+yW13SYJep"

DOCS_HTML = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>crawl_dir stats API</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@{SWAGGER_VERSION}/swagger-ui.css"
      integrity="{SWAGGER_CSS_SRI}" crossorigin="anonymous"></head>
<body><div id="ui"></div>
<script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@{SWAGGER_VERSION}/swagger-ui-bundle.js"
        integrity="{SWAGGER_JS_SRI}" crossorigin="anonymous"></script>
<script>window.ui = SwaggerUIBundle({{url: "/openapi.json", dom_id: "#ui", deepLinking: true}});</script>
</body></html>"""

_RUN = {"name": "run", "in": "query", "required": True, "schema": {"type": "string"},
        "description": "Run id: family/document/run, e.g. coverage-policies/<doc>/<run-id>"}
_JSON = {"application/json": {"schema": {"type": "object"}}}


def _ok(desc: str = "OK") -> dict[str, Any]:
    return {"200": {"description": desc, "content": _JSON}}


def build_spec() -> dict[str, Any]:
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "crawl_dir stats API",
            "version": "1.0.0",
            "description": (
                "API behind the crawl_dir corpus analysis app. **Try it out sends real requests:** POST/PATCH "
                "routes write files (scan, schedule and review decisions under reports/, stats under stats/), "
                "and POST /api/promotion copies a run into the production `reviewed/` layer."
            ),
        },
        "paths": {
            "/api/runs": {"get": {"tags": ["runs"], "summary": "List runs that have chunks, newest first",
                                  "responses": _ok()}},
            "/api/stats": {
                "get": {"tags": ["runs"], "summary": "Cached chunk-noise stats for a run",
                        "parameters": [_RUN],
                        "responses": {**_ok(), "204": {"description": "No stats computed yet"},
                                      "404": {"description": "Unknown run"}}},
                "post": {"tags": ["runs"], "summary": "Compute and store chunk-noise stats for a run (writes stats/)",
                         "parameters": [_RUN], "responses": {**_ok(), "404": {"description": "Unknown run"}}},
            },
            "/api/raw-analysis": {"get": {"tags": ["raw-analysis"], "summary": "Cached raw-corpus analysis, decisions and schedule",
                                          "responses": {**_ok(), "204": {"description": "No cached analysis yet"}}}},
            "/api/raw-analysis/scan": {"post": {
                "tags": ["raw-analysis"], "summary": "Recompute 5-tier dedup, shingling, Pareto and schedule (writes reports/)",
                "requestBody": {"required": False, "content": {"application/json": {"schema": {"type": "object", "properties": {
                    "shingle_k": {"type": "integer", "minimum": 2, "maximum": 10, "default": 5},
                    "min_jaccard": {"type": "number", "minimum": 0.05, "maximum": 1, "default": 0.25},
                    "min_containment": {"type": "number", "minimum": 0.1, "maximum": 1, "default": 0.6}}}}}},
                "responses": _ok()}},
            "/api/raw-analysis/schedule": {"post": {
                "tags": ["raw-analysis"], "summary": "Recompute the LPT ingestion schedule (writes ingestion_schedule.json)",
                "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {
                    "workers": {"type": "integer", "default": 4},
                    "shard_size": {"type": "integer", "default": 20},
                    "shard_threshold": {"type": "integer", "default": 41},
                    "sec_native_page": {"type": "number", "default": 0.35},
                    "sec_ocr_page": {"type": "number", "default": 4.5}}}}}},
                "responses": {**_ok(), "404": {"description": "Run the raw analysis scan first"}}}},
            "/api/raw-analysis/review": {"patch": {
                "tags": ["raw-analysis"], "summary": "Save review decisions for files (writes review_decisions.json)",
                "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {
                    "updates": {"type": "array", "items": {"$ref": "#/components/schemas/ReviewUpdate"}}}}}}},
                "responses": _ok("Updated decisions and refreshed schedule")}},
            "/api/raw-analysis/json/{name}": {"get": {
                "tags": ["raw-analysis"], "summary": "Raw JSON artifact for the inspector",
                "parameters": [{"name": "name", "in": "path", "required": True, "schema": {"type": "string", "enum": [
                    "corpus_analysis", "duplicate_clusters", "shingle_pairs", "download_audit", "review_decisions",
                    "ingestion_schedule", "documents_manifest", "download_run", "download_catalog_run"]}}],
                "responses": {**_ok(), "400": {"description": "Unknown artifact"}}}},
            "/api/promotion": {
                "get": {"tags": ["promotion"], "summary": "Runs with a read-only promotion pre-check and promoted status",
                        "responses": _ok()},
                "post": {"tags": ["promotion"],
                         "summary": "Promote a run into reviewed/ (production). Re-runs the full gate server-side",
                         "requestBody": {"required": True, "content": {"application/json": {"schema": {
                             "type": "object", "required": ["run"], "properties": {"run": {"type": "string"}}}}}},
                         "responses": {**_ok("Promoted; returns destination"), "404": {"description": "Unknown run"},
                                       "409": {"description": "Already promoted"},
                                       "422": {"description": "Gate failed"}}},
            },
        },
        "components": {"schemas": {"ReviewUpdate": {"type": "object", "required": ["rel_path"], "properties": {
            "rel_path": {"type": "string"},
            "status": {"type": "string", "enum": ["unreviewed", "keep_canonical", "duplicate_skip",
                                                  "distinct_revision", "quarantine", "needs_redownload"]},
            "canonical_of": {"type": "string"}, "download_source": {"type": "string"}, "note": {"type": "string"}}}}},
    }
