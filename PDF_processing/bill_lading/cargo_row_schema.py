"""Use cargo_row.schema.json: validate cargo rows, extract them from column text, and derive the legacy parser group.

    python cargo_row_schema.py check RUN_OR_FILE...     # validate parsed rows (run dirs, fields.json, ground-truth json)
    python cargo_row_schema.py equivalence               # schema-derived group vs candidate_spec.json's `containers` group

Row-level checks use JSON Schema; the x-table-rules (unique container numbers, package total) are applied by
validate_table. extract_rows() splits the 5 column texts into rows using x-row-boundaries and pulls each field with
its x-extract regex, so no row logic is hidden in code.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

try:  # run as a script or as a package
    from bol_parser import CHECKS
except ImportError:  # pragma: no cover
    from .bol_parser import CHECKS

HERE = Path(__file__).resolve().parent
SCHEMA_PATH = HERE / "cargo_row.schema.json"
SPEC_PATH = HERE / "spec_candidate_with_reference" / "candidate_spec.json"
FLAGS = {"m": re.M, "i": re.I, "s": re.S}


def load_schema(path: Path = SCHEMA_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _flags(text: str) -> int:
    out = 0
    for ch in text:
        out |= FLAGS[ch]
    return out


def parse_value(value: str, kind: str | None) -> Any:
    if kind == "int":
        return int(value)
    if kind == "float":
        return float(value)
    if kind == "strip_commas_int":
        return int(value.replace(",", ""))
    return re.sub(r"\s+", " ", value).strip()


def normalize_row(row: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """Map legacy names to canonical names and coerce numeric strings ('18,500' -> 18500)."""
    props = schema["properties"]
    alias = {a: name for name, p in props.items() for a in p.get("x-aliases", [])}
    out: dict[str, Any] = {}
    for key, value in row.items():
        name = alias.get(key, key)
        parse = props.get(name, {}).get("x-extract", {}).get("parse")
        if isinstance(value, str) and parse:
            try:
                value = parse_value(value, parse)
            except ValueError:
                pass  # leave as is; schema validation will report the type error
        if name == "gross_weight_kg" and isinstance(value, float) and value.is_integer():
            value = int(value)
        out[name] = value
    if "set_temp" not in out and isinstance(out.get("stowage_temp_c"), (int, float)):
        out["set_temp"] = f"{out['stowage_temp_c']:+.0f}°C"  # printed form of the numeric temperature
    return out


def validate_row(row: dict[str, Any], schema: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(errors, warnings). Like bol_parser, a failed ISO 6346 check is a warning: the fixture's own container
    numbers use category letter N, which is not a registered ISO 6346 number."""
    validator = Draft202012Validator({k: v for k, v in schema.items() if k != "$id"})
    errors = [f"{'/'.join(map(str, e.path)) or 'row'}: {e.message}" for e in validator.iter_errors(row)]
    warnings: list[str] = []
    code = row.get("container_no")
    if isinstance(code, str) and re.fullmatch(r"[A-Z]{4}\d{7}", code):
        ok, why = CHECKS["iso6346"](code)
        if not ok:
            warnings.append(f"container_no {code}: {why}")
    return errors, warnings


def validate_table(rows: list[dict[str, Any]], schema: dict[str, Any],
                   total_packages: int | None = None) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    norm = [normalize_row(r, schema) for r in rows]
    for i, row in enumerate(norm, 1):
        row_errors, row_warnings = validate_row(row, schema)
        errors += [f"row {i} {e}" for e in row_errors]
        warnings += [f"row {i} {w}" for w in row_warnings]
    for rule in schema["x-table-rules"]:
        if rule["check"] == "min_rows" and len(norm) < rule["value"]:
            errors.append(f"{rule['name']}: {len(norm)} rows")
        elif rule["check"] == "unique":
            seen = [r.get(rule["field"]) for r in norm]
            if len(seen) != len(set(seen)):
                errors.append(f"{rule['name']}: duplicate {rule['field']}")
        elif rule["check"] == "sum_equals" and total_packages is not None:
            got = sum(r.get(rule["field"], 0) for r in norm if isinstance(r.get(rule["field"]), int))
            if got != int(total_packages):
                errors.append(f"{rule['name']}: {got} != {total_packages}")
    return errors, warnings


def split_cells(cells: dict[str, str], schema: dict[str, Any]) -> dict[str, list[str]]:
    """Split each column text into one piece per row using x-row-boundaries; every column must give the same count."""
    bounds = schema["x-row-boundaries"]
    pieces: dict[str, list[str]] = {}
    for cell, rule in ((c, r) for c, r in bounds.items() if c != "description"):
        text = cells.get(cell, "")
        if "split_before" in rule:
            pieces[cell] = [p.strip() for p in re.split(f"(?={rule['split_before']})", text, flags=_flags(rule.get("flags", ""))) if p.strip()]
        elif rule.get("split") == "lines":
            pieces[cell] = [ln.strip() for ln in text.splitlines() if ln.strip()]
        elif "findall" in rule:
            pieces[cell] = re.findall(rule["findall"], text, flags=_flags(rule.get("flags", "")))
    counts = {c: len(p) for c, p in pieces.items()}
    if len(set(counts.values())) != 1:
        raise ValueError(f"columns disagree on row count: {counts}")
    return pieces


def extract_rows(cells: dict[str, str], schema: dict[str, Any]) -> list[dict[str, Any]]:
    """Read each field of each row with its x-extract regex from that row's piece of its column."""
    pieces = split_cells(cells, schema)
    n = len(next(iter(pieces.values())))
    rows = []
    for i in range(n):
        row: dict[str, Any] = {}
        for name, prop in schema["properties"].items():
            ext, col = prop.get("x-extract"), prop.get("x-column", {})
            piece = pieces.get(col.get("cell", ""))
            if not ext or piece is None:
                continue
            m = re.search(ext["find"], piece[i])
            if m:
                row[name] = parse_value(m.group(1), ext.get("parse"))
        rows.append(row)
    return rows


def to_legacy_group(schema: dict[str, Any]) -> dict[str, Any]:
    """The `containers` group in the shape bol_parser.parse reads, derived from this schema."""
    fields = []
    for name, prop in schema["properties"].items():
        ext = prop.get("x-extract")
        if not ext or prop.get("x-legacy") is False:
            continue
        field = {"name": name, "find": ext["find"]}
        if "check" in ext:
            field["check"] = ext["check"]
        if ext.get("parse") == "int":
            field["type"] = "int"
        fields.append(field)
    return {"name": "containers", "block": 6, "fields": fields}


# ---------------------------------------------------------------- model draft <-> JSON Schema ---------------------------
# A strict model response cannot carry a JSON Schema whose property names are chosen by the model, so the generator
# asks for a "draft": fixed-shape arrays. from_draft() turns it into the schema above; to_draft() is the inverse (used
# to build test responses). Empty strings mean "unused", as in the rest of generate_candidate_spec.py.

def from_draft(draft: dict[str, Any]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    for f in draft["fields"]:
        prop: dict[str, Any] = {"type": f["json_type"]}
        if f["description"]:
            prop["description"] = f["description"]
        if f["pattern"]:
            prop["pattern"] = f["pattern"]
        if f["enum_values"]:
            prop["enum"] = list(f["enum_values"])
        if f["positive"]:
            prop["minimum" if f["json_type"] == "integer" else "exclusiveMinimum"] = 1 if f["json_type"] == "integer" else 0
        column = {"cell": f["column_cell"], "header": f["column_header"]}
        if f["also_in"]:
            column["also_in"] = f["also_in"]
        prop["x-column"] = column
        if f["find"]:
            extract: dict[str, Any] = {"find": f["find"]}
            if f["check"]:
                extract["check"] = f["check"]
            if f["parse"]:
                extract["parse"] = f["parse"]
            prop["x-extract"] = extract
        if f["aliases"]:
            prop["x-aliases"] = list(f["aliases"])
        if not f["legacy"]:
            prop["x-legacy"] = False
        properties[f["name"]] = prop
    boundaries: dict[str, Any] = {"description": "Rows are not drawn on the page; each column holds all rows as text. "
                                  "The i-th piece of every column belongs to row i, and every column must give the same count."}
    for b in draft["row_boundaries"]:
        if b["mode"] == "split_before":
            rule: dict[str, Any] = {"split_before": b["regex"]}
        elif b["mode"] == "findall":
            rule = {"findall": b["regex"]}
        else:
            rule = {"split": "lines"}
        if b["flags"] and b["mode"] != "lines":
            rule["flags"] = b["flags"]
        boundaries[b["cell"]] = rule
    rules = []
    for r in draft["table_rules"]:
        rule = {"name": r["name"], "check": r["check"]}
        if r["field"]:
            rule["field"] = r["field"]
        if r["equals"]:
            rule["equals"] = r["equals"]
        if r["check"] == "min_rows":
            rule["value"] = r["value"]
        if r["message"]:
            rule["message"] = r["message"]
        rules.append(rule)
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "geha:bill-of-lading/cargo-row/candidate",
        "title": draft["title"], "description": draft["description"], "type": "object", "additionalProperties": False,
        "required": [f["name"] for f in draft["fields"] if f["required"]], "properties": properties,
        "x-row-boundaries": boundaries, "x-table-rules": rules,
    }


def to_draft(schema: dict[str, Any]) -> dict[str, Any]:
    fields = []
    for name, p in schema["properties"].items():
        ext, col = p.get("x-extract") or {}, p.get("x-column", {})
        fields.append({
            "name": name, "json_type": p["type"], "pattern": p.get("pattern", ""), "positive": "minimum" in p or "exclusiveMinimum" in p,
            "required": name in schema.get("required", []), "enum_values": list(p.get("enum", [])), "description": p.get("description", ""),
            "column_cell": col.get("cell", ""), "column_header": col.get("header", ""), "also_in": col.get("also_in", ""),
            "find": ext.get("find", ""), "check": ext.get("check", ""), "parse": ext.get("parse", ""),
            "aliases": list(p.get("x-aliases", [])), "legacy": p.get("x-legacy") is not False,
        })
    boundaries = []
    for cell, r in schema["x-row-boundaries"].items():
        if cell == "description":
            continue
        mode = "split_before" if "split_before" in r else "findall" if "findall" in r else "lines"
        boundaries.append({"cell": cell, "mode": mode, "regex": r.get("split_before") or r.get("findall") or "", "flags": r.get("flags", "")})
    rules = [{"name": r["name"], "check": r["check"], "field": r.get("field", ""), "equals": r.get("equals", ""),
              "value": r.get("value", 0), "message": r.get("message", "")} for r in schema["x-table-rules"]]
    return {"title": schema["title"], "description": schema["description"], "fields": fields,
            "row_boundaries": boundaries, "table_rules": rules}


REQUIRED_CARGO_FIELDS = ("container_no", "seal_no", "marks", "packages", "commodity", "hs_code", "set_temp",
                         "gross_weight_kg", "measurement_cbm")


def check_schema(schema: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Local review of a (model-drafted) row schema. Returns (errors, warnings)."""
    errors: list[str] = []
    warnings: list[str] = []
    props = schema.get("properties", {})
    missing = [n for n in REQUIRED_CARGO_FIELDS if n not in props]
    if missing:
        errors.append(f"row schema missing fields: {missing}")
    try:
        Draft202012Validator.check_schema({k: v for k, v in schema.items() if k != "$id"})
    except Exception as exc:  # noqa: BLE001
        errors.append(f"not a valid JSON Schema: {exc}")
    bounds = schema.get("x-row-boundaries", {})
    for name, p in props.items():
        cell = p.get("x-column", {}).get("cell")
        if p.get("x-extract") and cell not in bounds:
            errors.append(f"{name}: its column {cell!r} has no x-row-boundaries rule, so its text cannot be split into rows")
    if not any("split_before" in r for c, r in bounds.items() if c != "description"):
        errors.append("x-row-boundaries needs at least one split_before rule that starts a row")
    for cell, rule in bounds.items():
        if cell == "description":
            continue
        pattern = rule.get("split_before") or rule.get("findall")
        if pattern:
            try:
                re.compile(pattern, _flags(rule.get("flags", "")))
            except re.error as exc:
                errors.append(f"{cell}: invalid boundary regex: {exc}")
    for name, p in props.items():
        ext = p.get("x-extract")
        if not ext:
            continue
        try:
            compiled = re.compile(ext["find"])
        except re.error as exc:
            errors.append(f"{name}.find: invalid regex: {exc}")
            continue
        if compiled.groups != 1:
            errors.append(f"{name}.find must have exactly one capture group (has {compiled.groups})")
        if re.search(r"(?<![\\\w])\d{5,}", ext["find"]):
            warnings.append(f"{name}.find contains a literal run of digits; spec values should not be shipment-specific")
        if ext.get("check") and ext["check"] not in CHECKS:
            errors.append(f"{name}: unknown check {ext['check']!r}")
    for rule in schema.get("x-table-rules", []):
        if rule.get("field") and rule["field"] not in props:
            errors.append(f"table rule {rule['name']}: unknown field {rule['field']}")
    return errors, warnings


def generalization_check(schema: dict[str, Any], forms: int = 12, seed: int = 101) -> dict[str, Any]:
    """Extract rows with the schema from synthetic meridian-template forms (1-3 rows) and compare with their ground truth."""
    import pymupdf
    try:
        import generate_synthetic_bol as gen
    except ImportError:  # pragma: no cover
        from . import generate_synthetic_bol as gen
    blocks, layout = gen.load_layout()
    l, t = blocks[6][0], blocks[6][1]
    failures, by_rows = [], {}
    for index in range(1, forms + 1):
        form = gen.make_form(seed, index)
        page = gen.draw_form(form, blocks, layout)[0]
        cells = {cid: page.get_text("text", clip=pymupdf.Rect((l + a) * .5, (t + b) * .5, (l + r) * .5, (t + d) * .5)).strip()
                 for cid, (a, b, r, d) in layout[6].items()}
        want = [normalize_row({k: v for k, v in row.items() if k != "temp_c"}, schema) for row in form["containers"]]
        n = len(want)
        by_rows.setdefault(n, [0, 0])[1] += 1
        try:
            got = extract_rows(cells, schema)
        except Exception as exc:  # noqa: BLE001
            failures.append({"form": index, "rows": n, "error": str(exc)[:160]})
            continue
        bad = [(i, k) for i, (g, w) in enumerate(zip(got, want)) for k in w if k != "stowage_temp_c" and g.get(k) != w[k]]
        if len(got) != n or bad:
            failures.append({"form": index, "rows": n, "got_rows": len(got), "mismatches": bad[:4]})
        else:
            by_rows[n][0] += 1
    return {"forms": forms, "passed": forms - len(failures), "by_row_count": {str(k): f"{v[0]}/{v[1]}" for k, v in sorted(by_rows.items())},
            "failures": failures[:5]}


def _rows_from(path: Path) -> tuple[list[dict], int | None] | None:
    if path.is_dir():
        path = path / "candidate" / "bill_of_lading_fields.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("containers") or data.get("items")
    if rows is None:
        return None
    total = (data.get("fields") or {}).get("total_packages", data.get("total_packages"))
    return rows, (int(total) if str(total).isdigit() else None)


def main(argv: list[str]) -> int:
    schema = load_schema()
    if argv[:1] == ["equivalence"]:
        spec_group = json.loads(SPEC_PATH.read_text(encoding="utf-8"))["groups"][0]["fields"]
        mine = to_legacy_group(schema)["fields"]
        print("identical to candidate_spec containers group:", mine == spec_group)
        return 0 if mine == spec_group else 1
    if argv[:1] != ["check"] or len(argv) < 2:
        print(__doc__)
        return 2
    failed = 0
    for arg in argv[1:]:
        loaded = _rows_from(Path(arg))
        if loaded is None:
            print(f"skip   {arg}: no cargo rows found")
            continue
        errors, warnings = validate_table(loaded[0], schema, loaded[1])
        failed += bool(errors)
        tail = (f" -> {errors[:3]}" if errors else "") + (f" [{len(warnings)} warning(s): {warnings[0]}]" if warnings else "")
        print(f"{'FAIL' if errors else 'ok  '}   {Path(arg).name}: {len(loaded[0])} rows{tail}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
