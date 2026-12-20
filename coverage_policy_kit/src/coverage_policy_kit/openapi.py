"""Hand-written OpenAPI 3.0 spec and Swagger UI page for the inspector API (server.py).

The stdlib server does not generate a spec, so this describes the routes handled in
``make_handler``. Keep the two in sync when adding a route.
"""

from __future__ import annotations

from typing import Any

SWAGGER_VERSION = "5.17.14"
# SRI hashes for the pinned swagger-ui-dist files on jsDelivr.
SWAGGER_CSS_SRI = "sha384-wxLW6kwyHktdDGr6Pv1zgm/VGJh99lfUbzSn6HNHBENZlCN7W602k9VkGdxuFvPn"
SWAGGER_JS_SRI = "sha384-wmyclcVGX/WhUkdkATwhaK1X1JtiNrr2EoYJ+diV3vj4v6OC5yCeSu+yW13SYJep"

DOCS_HTML = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Coverage Policy Kit inspector API</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@{SWAGGER_VERSION}/swagger-ui.css"
      integrity="{SWAGGER_CSS_SRI}" crossorigin="anonymous"></head>
<body><div id="ui"></div>
<script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@{SWAGGER_VERSION}/swagger-ui-bundle.js"
        integrity="{SWAGGER_JS_SRI}" crossorigin="anonymous"></script>
<script>window.ui = SwaggerUIBundle({{url: "/openapi.json", dom_id: "#ui", deepLinking: true}});</script>
</body></html>"""

_DOC = {"name": "doc_id", "in": "path", "required": True, "schema": {"type": "string"},
        "description": "Document id, e.g. geha-coverage-policy-bendamustine"}
_PAGE = {"name": "page", "in": "path", "required": True, "schema": {"type": "integer", "minimum": 1}}
_JSON = {"application/json": {"schema": {"type": "object"}}}
_PNG = {"image/png": {"schema": {"type": "string", "format": "binary"}}}
_ERR = {"description": "Error", "content": {"application/json": {"schema": {
    "type": "object", "properties": {"error": {"type": "string"}}}}}}
_BBOX = {"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4,
         "description": "[x1, y1, x2, y2] on a 0..1000 top-left canvas"}


def _ok(desc: str = "OK") -> dict[str, Any]:
    return {"200": {"description": desc, "content": _JSON}}


def build_spec() -> dict[str, Any]:
    p = "/api/documents/{doc_id}/page/{page}"
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "Coverage Policy Kit inspector API",
            "version": "1.0.0",
            "description": (
                "API behind the coverage-policy inspector UI. **Try it out sends real requests:** "
                "POST .../review writes to or deletes from the production `crawl_dir/reviewed/` folder, "
                "POST .../boxes saves decisions under `box_reviews/`, POST .../table-html sends PDF text "
                "(and optionally an image) to DeepSeek via Nous using the server's NOUS_API_KEY, and "
                "POST .../compile-ocr can call a vision LLM."
            ),
        },
        "paths": {
            "/api/health": {"get": {"tags": ["corpus"], "summary": "PDF and page counts, OCR counts, LLM key flag",
                                    "responses": _ok()}},
            "/api/documents": {"get": {"tags": ["corpus"], "summary": "All documents with approved pages",
                                       "responses": _ok()}},
            p: {"get": {"tags": ["pages"], "summary": "Everything for one page: extracted HTML/markdown, tables, "
                                                      "schemas, verification, approved pages, review dir",
                        "parameters": [_DOC, _PAGE], "responses": {**_ok(), "404": _ERR, "500": _ERR}}},
            p + "/image.png": {"get": {"tags": ["pages"], "summary": "Page rendered as a PNG",
                                       "parameters": [_DOC, _PAGE, {"name": "dpi", "in": "query",
                                                      "schema": {"type": "integer", "minimum": 72, "maximum": 300, "default": 180}}],
                                       "responses": {"200": {"description": "PNG", "content": _PNG}, "404": _ERR}}},
            p + "/crop.png": {"get": {"tags": ["pages"], "summary": "Cropped region of the page as a PNG",
                                      "parameters": [_DOC, _PAGE,
                                                     {"name": "bbox", "in": "query", "schema": {"type": "string", "default": "0,0,1000,1000"},
                                                      "description": "x1,y1,x2,y2 on the 0..1000 canvas"},
                                                     {"name": "dpi", "in": "query",
                                                      "schema": {"type": "integer", "minimum": 72, "maximum": 400, "default": 300}}],
                                      "responses": {"200": {"description": "PNG", "content": _PNG}, "400": _ERR, "404": _ERR}}},
            p + "/boxes": {
                "get": {"tags": ["boxes"], "summary": "Docling table boxes with schemas, saved decisions, drawn box, "
                                                      "and the default prompt/schema/model",
                        "parameters": [_DOC, _PAGE],
                        "description": "The first call per PDF starts Docling in the background; docling_status is "
                                       "`running` until it finishes (then `ready` or `error`).",
                        "responses": {**_ok(), "404": _ERR}},
                "post": {"tags": ["boxes"], "summary": "Approve/unapprove/delete/restore a box, save the drawn box, "
                                                       "or retry Docling (writes box_reviews/)",
                         "parameters": [_DOC, _PAGE],
                         "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {
                             "box_id": {"type": "string", "example": "docling-0"},
                             "status": {"type": "string", "enum": ["approved", "pending", "deleted"]},
                             "custom": {**_BBOX, "nullable": True, "description": "Drawn box, or null to delete it"},
                             "retry_docling": {"type": "boolean"}}}}}},
                         "responses": {**_ok("Updated boxes payload"), "404": _ERR, "422": _ERR}},
            },
            p + "/table-html": {"post": {
                "tags": ["llm"], "summary": "Send a box to DeepSeek via Nous and get an HTML table back",
                "parameters": [_DOC, _PAGE],
                "requestBody": {"required": True, "content": {"application/json": {"schema": {
                    "type": "object", "required": ["bbox"], "properties": {
                        "bbox": _BBOX,
                        "prompt": {"type": "string", "description": "Template with {{document}} {{page}} {{bbox}} {{text}} {{schema}}"},
                        "schema": {"type": "string"},
                        "model": {"type": "string", "default": "deepseek/deepseek-v4.1-flash"},
                        "include_image": {"type": "boolean", "default": False}}}}}},
                "responses": {**_ok("html and prompt_sent"), "404": _ERR, "422": _ERR, "502": _ERR}}},
            p + "/review": {"post": {
                "tags": ["review"], "summary": "Approve or unapprove one page in reviewed/ (production)",
                "parameters": [_DOC, _PAGE],
                "requestBody": {"required": True, "content": {"application/json": {"schema": {
                    "type": "object", "required": ["action"], "properties": {
                        "action": {"type": "string", "enum": ["approve", "unapprove"]}}}}}},
                "responses": {**_ok("approved_pages for the document"), "404": _ERR, "422": _ERR, "500": _ERR}}},
            "/api/documents/{doc_id}/compile-ocr": {"post": {
                "tags": ["ocr"], "summary": "Compile OCR page specs with a vision LLM (needs an LLM key)",
                "parameters": [_DOC],
                "requestBody": {"required": False, "content": {"application/json": {"schema": {
                    "type": "object", "properties": {"force": {"type": "boolean", "default": False},
                                                     "provider": {"type": "string"}, "model": {"type": "string"}}}}}},
                "responses": {**_ok(), "400": _ERR, "404": _ERR}}},
        },
    }
