"""Generate synthetic Meridian-style bill-of-lading PDFs with PyMuPDF, plus ground-truth JSON for each.

    python generate_synthetic_bol.py OUT_DIR --count 1000 --seed 7 [--mode vector|image-only] [--workers 4]

Every form uses the same eight-block layout as the fixture (BLOCKS/CELLS from gpt4o_only_8block_ocr.py, which is on a
2136 x 3584 canvas, i.e. exactly 2x the 1068 x 1792 pt page), so the existing segmentation, OCR, parser and geometry
checks apply unchanged. Content is random but constrained so the parser rules hold: container numbers carry a valid
ISO 6346 check digit, package totals add up, the originals count matches its word, and dates are real.

Modes: `vector` keeps a text layer; `image-only` rasterizes each page (like the original jsPDF scan) so the vision
path is exercised. Form N is fully determined by (seed, N), so any form can be regenerated.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import random
import string
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
PAGE_W, PAGE_H = 1068, 1792
K = 0.5  # canvas px -> points
INK, GRID, LIGHT = (0.07, 0.09, 0.15), (0.12, 0.16, 0.22), (0.95, 0.96, 0.97)
BLUE = (0.15, 0.38, 0.58)


def load_layout() -> tuple[dict, dict]:
    spec = importlib.util.spec_from_file_location("bol_layout", HERE / "gpt4o_only_8block_ocr.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.BLOCKS, module.CELLS


# ---------------------------------------------------------------- data ---------------------------------------------
COMPANIES = [
    ("FRUTAS DEL SOL S.A.", "Av. de los Incas 456, Buenos Aires, Argentina", "+54 11 4789 1234", "frutasdelsol.com.ar"),
    ("AGRO ANDINA LTDA.", "Calle Alameda 880, Santiago, Chile", "+56 2 2345 6789", "agroandina.cl"),
    ("TROPICAL HARVEST CO.", "Rua das Palmeiras 12, Santos, Brazil", "+55 13 3456 7890", "tropicalharvest.com.br"),
    ("VALLE VERDE EXPORT S.A.S.", "Carrera 7 No. 45-12, Bogota, Colombia", "+57 1 345 6789", "valleverde.co"),
    ("CAPE ORCHARDS (PTY) LTD", "14 Harbour Road, Cape Town, South Africa", "+27 21 555 0148", "capeorchards.co.za"),
]
CONSIGNEES = [
    ("FRESH FRUIT IMPORTERS B.V.", "Handelsweg 12, 2988 DB Ridderkerk, Netherlands", "+31 10 123 4567", "billing@ffimporters.nl"),
    ("NORDIC PRODUCE A/S", "Havnegade 5, 2100 Copenhagen, Denmark", "+45 33 12 34 56", "orders@nordicproduce.dk"),
    ("EURO FRESH GMBH", "Hafenstrasse 44, 20457 Hamburg, Germany", "+49 40 5555 1212", "import@eurofresh.de"),
    ("ATLANTIC GROCERS LTD", "Dock Road 9, Felixstowe IP11 3SY, United Kingdom", "+44 1394 555 010", "buying@atlanticgrocers.co.uk"),
]
AGENTS = [("LogiTrans Global", "88 Harbor Road, Rotterdam, 3011 AA", "+31 10 123 4567", "dispatch@logitrans.com"),
          ("PortLink Agency", "Kaaistraat 3, Antwerp, 2000", "+32 3 555 0101", "ops@portlink.be")]
PORTS_LOAD = ["BUENOS AIRES, ARGENTINA", "SANTOS, BRAZIL", "VALPARAISO, CHILE", "CARTAGENA, COLOMBIA", "CAPE TOWN, SOUTH AFRICA"]
PORTS_DISCH = ["ROTTERDAM, NETHERLANDS", "HAMBURG, GERMANY", "ANTWERP, BELGIUM", "FELIXSTOWE, UNITED KINGDOM", "VALENCIA, SPAIN"]
VESSELS = ["MERIDIAN LABREA", "MERIDIAN ESTRELLA", "OCEANIC AURORA", "ATLANTIC PIONEER", "SOUTHERN CROSS"]
CARRIERS = ["Oceanic Meridian Lines", "Atlantic Reefer Services", "Pacific Cold Chain"]
ISSUE_PLACES = ["Antwerp", "Rotterdam", "Hamburg", "Valencia", "Felixstowe"]
COMMODITIES = [  # (name, hs, temp C)
    ("FRESH APPLES", "08081080", 2.0), ("FRESH PEARS", "08083090", 1.0), ("FRESH ORANGES", "08051022", 4.0),
    ("FRESH LEMONS", "08055010", 6.0), ("FRESH GRAPES", "08061010", 0.0), ("FRESH BLUEBERRIES", "08104050", 1.0),
    ("FRESH AVOCADOS", "08044000", 5.0), ("FRESH KIWIFRUIT", "08105000", 0.0),
]
NUMBER_WORDS = {1: "ONE", 2: "TWO", 3: "THREE", 4: "FOUR"}


def iso6346_check(prefix: str) -> int:
    values, v = {}, 10
    for ch in string.ascii_uppercase:
        if v % 11 == 0:
            v += 1
        values[ch] = v
        v += 1
    total = sum((values[c] if c.isalpha() else int(c)) * (2 ** i) for i, c in enumerate(prefix))
    return total % 11 % 10


def container(rng: random.Random, owner: str) -> str:
    body = owner + "".join(rng.choice(string.digits) for _ in range(6))
    return body + str(iso6346_check(body))


def make_form(seed: int, index: int) -> dict:
    rng = random.Random(f"{seed}-{index}")
    shipper, consignee, agent = rng.choice(COMPANIES), rng.choice(CONSIGNEES), rng.choice(AGENTS)
    owner = "".join(rng.choice(string.ascii_uppercase) for _ in range(3)) + "U"
    n_items = rng.choice([1, 2, 2, 3])
    items = []
    for name, hs, temp in rng.sample(COMMODITIES, n_items):
        pallets = rng.choice([10, 12, 16, 18, 20, 22, 24])
        items.append({
            "container_no": container(rng, owner), "seal_no": "MSK" + "".join(rng.choice(string.digits) for _ in range(6)),
            "marks": "PALLETIZED", "packages": pallets, "commodity": name, "hs_code": hs,
            "set_temp": f"{temp:+.0f}°C", "temp_c": temp,
            "gross_weight_kg": f"{rng.randrange(14, 26) * 1000 + rng.randrange(0, 10) * 100:,}",
            "measurement_cbm": f"{rng.uniform(24, 33):.2f}",
        })
    issue = date(2026, 1, 1) + timedelta(days=rng.randrange(0, 330))
    originals = rng.choice([2, 3, 3, 3])
    return {
        "index": index, "seed": seed,
        "bl_number": "BL" + "".join(rng.choice(string.digits) for _ in range(9)), "scac": owner[:3] + "N",
        "booking_ref": "BKG" + "".join(rng.choice(string.digits) for _ in range(7)),
        "shipper_ref": "EXP-" + "".join(rng.choice(string.digits) for _ in range(5)),
        "shipper": list(shipper), "consignee": list(consignee), "notify_party": list(consignee) if rng.random() < .5 else list(agent),
        "delivery_agent": list(agent), "pre_carriage_by": rng.choice(CARRIERS),
        "place_of_receipt": rng.choice(PORTS_LOAD), "port_of_loading": rng.choice(PORTS_LOAD),
        "port_of_discharge": rng.choice(PORTS_DISCH),
        "vessel_voyage": f"{rng.choice(VESSELS)} / {rng.randrange(100, 999)}{rng.choice('NSEW')}",
        "freight_terms": rng.choice(["COLLECT", "PREPAID"]), "containers": items,
        "total_packages": sum(i["packages"] for i in items),
        "place_of_issue": rng.choice(ISSUE_PLACES), "date_of_issue": issue.isoformat(),
        "original_bls": f"{NUMBER_WORDS[originals]} ({originals})",
        "footer": f"{shipper[0]} · {shipper[2]} · info@{shipper[3]}",
    }


# ---------------------------------------------------------------- drawing ------------------------------------------
def fit(page, rect, text, font, size, color=INK, align=0, min_size=6):
    while size >= min_size:
        if page.insert_textbox(rect, text, fontsize=size, fontname=font, color=color, align=align) >= 0:
            return size
        # insert_textbox draws nothing on overflow, so retry smaller
        size -= 0.5
    page.insert_textbox(rect, text, fontsize=min_size, fontname=font, color=color, align=align)
    return min_size


def box(page, r, fill=None, width=1.2):
    page.draw_rect(r, color=GRID, fill=fill, width=width)


def draw_form(form: dict, blocks: dict, cells: dict) -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    cell_rects: dict[tuple[int, str], pymupdf.Rect] = {}
    for n, (l, t, r, b) in blocks.items():
        for cid, (cl, ct, cr, cb) in cells[n].items():
            cell_rects[(n, cid)] = pymupdf.Rect((l + cl) * K, (t + ct) * K, (l + cr) * K, (t + cb) * K)

    def label_value(n, cid, label, lines, vsize=12.5, pad=10, mono=False):
        r = cell_rects[(n, cid)]
        page.insert_textbox(pymupdf.Rect(r.x0 + pad, r.y0 + 8, r.x1 - pad, r.y0 + 24), label, fontsize=8.5,
                            fontname="hebo", color=INK)
        fit(page, pymupdf.Rect(r.x0 + pad, r.y0 + 26, r.x1 - pad, r.y1 - 6), "\n".join(lines), "cobo" if mono else "hebo",
            vsize)

    for key, r in cell_rects.items():
        if key[1] in ("carrier_header",):
            continue
        box(page, r, fill=LIGHT if key[0] in (3, 5, 7) or key[1] in ("signature",) else None)

    # block 1: logo, carrier, bill-of-lading box
    r = cell_rects[(1, "carrier_header")]
    logo = pymupdf.Rect(r.x0 + 12, r.y0 + 24, r.x0 + 78, r.y0 + 90)
    page.draw_rect(logo, color=INK, width=3)
    page.insert_text((logo.x0 + 14, logo.y1 - 14), "M", fontsize=46, fontname="tibo", color=INK)
    page.insert_text((r.x0 + 100, r.y0 + 62), "MERIDIAN SHIPPING", fontsize=34, fontname="hebo", color=INK)
    page.insert_text((r.x0 + 100, r.y0 + 88), "GLOBAL SHIPPING & LOGISTICS", fontsize=12, fontname="hebo", color=INK)
    r = cell_rects[(1, "bill_of_lading_box")]
    page.insert_textbox(pymupdf.Rect(r.x0 + 20, r.y0 + 22, r.x1 - 20, r.y0 + 70), "BILL OF LADING", fontsize=28,
                        fontname="hebo", color=INK, align=1)
    page.draw_line((r.x0 + 18, r.y0 + 76), (r.x1 - 18, r.y0 + 76), color=GRID, width=2.5)
    page.insert_text((r.x0 + 20, r.y0 + 112), "B/L NO.", fontsize=11, fontname="hebo", color=INK)
    fit(page, pymupdf.Rect(r.x0 + 120, r.y0 + 94, r.x1 - 20, r.y0 + 126), form["bl_number"], "hebo", 16, align=2)
    page.insert_text((r.x0 + 20, r.y0 + 150), "SCAC", fontsize=11, fontname="hebo", color=INK)
    page.insert_textbox(pymupdf.Rect(r.x0 + 120, r.y0 + 136, r.x1 - 20, r.y0 + 158), form["scac"], fontsize=13,
                        fontname="hebo", color=INK, align=2)

    # block 2
    party = lambda p: [p[0], p[1], f"TEL: {p[2]} | EMAIL: {p[3] if '@' in p[3] else 'info@' + p[3]}"]
    label_value(2, "shipper", "SHIPPER", party(form["shipper"]))
    label_value(2, "consignee", 'CONSIGNEE (NEGOTIABLE ONLY IF CONSIGNED "TO ORDER")', party(form["consignee"]))
    label_value(2, "notify_party", "NOTIFY PARTY (NO RESPONSIBILITY FOR FAILURE TO NOTIFY)", party(form["notify_party"]))
    label_value(2, "booking_ref", "BOOKING REF.", [form["booking_ref"]], vsize=16)
    label_value(2, "shipper_ref", "SHIPPER'S REF.", [form["shipper_ref"]])
    label_value(2, "pre_carriage", "PRE-CARRIAGE BY", [form["pre_carriage_by"]])
    label_value(2, "place_of_receipt", "PLACE OF RECEIPT", [form["place_of_receipt"]])
    label_value(2, "delivery_agent", "DELIVERY AGENT", [form["delivery_agent"][0], form["delivery_agent"][1],
                                                          f"Tel: {form['delivery_agent'][2]} | {form['delivery_agent'][3]}"])
    # block 3 / 4
    label_value(3, "vessel_voyage", "OCEAN VESSEL / VOYAGE", [form["vessel_voyage"]], vsize=15)
    label_value(3, "port_loading", "PORT OF LOADING", [form["port_of_loading"]])
    label_value(3, "port_discharge", "PORT OF DISCHARGE", [form["port_of_discharge"]])
    r = cell_rects[(4, "particulars_notice")]
    page.insert_textbox(r, "PARTICULARS FURNISHED BY SHIPPER - CARRIER NOT RESPONSIBLE", fontsize=11, fontname="hebo",
                        color=INK, align=1)
    # block 5 headers
    for cid, text in (("container_header", "CONTAINER NO. / SEAL NO."), ("packages_header", "NO. PKGS"),
                      ("description_header", "DESCRIPTION OF GOODS"), ("gross_weight_header", "GROSS WT."),
                      ("measurement_header", "MEASUREMENT")):
        rr = cell_rects[(5, cid)]
        fit(page, pymupdf.Rect(rr.x0 + 8, rr.y0 + 10, rr.x1 - 4, rr.y1 - 4), text, "hebo", 9)

    # block 6: stacked cargo rows
    items = form["containers"]
    body = cell_rects[(6, "container_column")]
    banner_h = 70
    row_h = min(200.0, (body.height - banner_h - 20) / len(items))
    for i, it in enumerate(items):
        top = body.y0 + 14 + i * row_h

        def put(cid, lines, size, font="cobo", align=0, pad=10):
            rr = cell_rects[(6, cid)]
            fit(page, pymupdf.Rect(rr.x0 + pad, top, rr.x1 - pad, top + row_h - 6), "\n".join(lines), font, size, align=align)
        put("container_column", [it["container_no"], f"SEAL: {it['seal_no']}", "", "MARKS:", it["marks"]], 14)
        put("packages_column", [str(it["packages"])], 16, align=1)
        put("description_column", [f"{it['packages']} PALLETS STC:", "FRESH FRUIT", "", it["commodity"],
                                   f"STOWAGE AT {it['temp_c']:+.1f} DEGREES CELSIUS", "Packaging: PALLETS", "",
                                   f"HS CODE: {it['hs_code']}", f"SET TEMP: {it['set_temp']}"], 12)
        put("gross_weight_column", [it["gross_weight_kg"], "KGS"], 13, align=1)
        put("measurement_column", [it["measurement_cbm"], "CBM"], 13, align=1)
    rr = cell_rects[(6, "description_column")]
    y = rr.y1 - banner_h
    page.draw_line((rr.x0 + 14, y), (rr.x1 - 14, y), color=INK, width=1.2)
    page.draw_line((rr.x0 + 14, rr.y1 - 14), (rr.x1 - 14, rr.y1 - 14), color=INK, width=1.2)
    page.insert_textbox(pymupdf.Rect(rr.x0, y + 8, rr.x1, rr.y1 - 16), f"FREIGHT {form['freight_terms']}", fontsize=20,
                        fontname="cobo", color=INK, align=1)

    # block 7
    r = cell_rects[(7, "charges_header")]
    fit(page, pymupdf.Rect(r.x0 + 10, r.y0 + 10, r.x1 - 10, r.y1 - 4), "FREIGHT & CHARGES", "hebo", 9)
    r = cell_rects[(7, "charges_values")]
    page.insert_text((r.x0 + 14, r.y0 + 30), "OCEAN FREIGHT", fontsize=12, fontname="hebo", color=INK)
    page.insert_text((r.x1 - 120, r.y0 + 30), form["freight_terms"], fontsize=12, fontname="hebo", color=INK)
    page.insert_text((r.x0 + 14, r.y0 + 56), "THC", fontsize=12, fontname="hebo", color=INK)
    r = cell_rects[(7, "total_packages")]
    page.insert_textbox(pymupdf.Rect(r.x0 + 10, r.y0 + 8, r.x1 - 10, r.y0 + 24), "TOTAL NUMBER OF PACKAGES", fontsize=8.5,
                        fontname="hebo", color=INK)
    page.insert_textbox(pymupdf.Rect(r.x0, r.y0 + 60, r.x1, r.y1 - 10), str(form["total_packages"]), fontsize=34,
                        fontname="hebo", color=INK, align=1)
    # block 8
    r = cell_rects[(8, "legal_and_originals")]
    legal = ("RECEIVED by the Carrier in apparent good order and condition (unless otherwise stated herein) the total "
             "number or quantity of Containers or other packages or units indicated in the box entitled \"Total Number "
             "of Packages\" for carriage subject to all the terms and conditions hereof from the Place of Receipt or Port "
             "of Loading to the Port of Discharge or Place of Delivery, whichever is applicable.\n\nIN ACCEPTING THIS BILL "
             "OF LADING THE MERCHANT EXPRESSLY ACCEPTS AND AGREES TO ALL THE TERMS AND CONDITIONS, WHETHER PRINTED, "
             "STAMPED OR OTHERWISE INCORPORATED ON THIS SIDE AND ON THE REVERSE SIDE OF THIS BILL OF LADING AND THE TERMS "
             "AND CONDITIONS OF THE CARRIER'S APPLICABLE TARIFF AS IF THEY WERE ALL SIGNED BY THE MERCHANT.")
    fit(page, pymupdf.Rect(r.x0 + 10, r.y0 + 8, r.x1 - 10, r.y1 - 40), legal, "helv", 7.5)
    page.draw_line((r.x0 + 30, r.y1 - 34), (r.x1 - 30, r.y1 - 34), color=INK, width=1.2)
    page.insert_textbox(pymupdf.Rect(r.x0, r.y1 - 30, r.x1, r.y1 - 6),
                        f"NUMBER OF ORIGINAL B/L'S: {form['original_bls']}", fontsize=9, fontname="hebo", color=INK, align=1)
    label_value(8, "place_issue", "PLACE OF ISSUE", [form["place_of_issue"]])
    label_value(8, "date_issue", "DATE OF ISSUE", [form["date_of_issue"]])
    r = cell_rects[(8, "carrier_signature")]
    page.insert_textbox(pymupdf.Rect(r.x0 + 10, r.y0 + 8, r.x1 - 10, r.y0 + 24), "SIGNED FOR THE CARRIER", fontsize=8.5,
                        fontname="hebo", color=INK)
    fit(page, pymupdf.Rect(r.x0, r.y0 + 30, r.x1 - 16, r.y1 - 4), "Authorized Signature", "helv", 26, align=2)
    page.insert_textbox(pymupdf.Rect(33, PAGE_H - 70, PAGE_W - 33, PAGE_H - 30), form["footer"], fontsize=13,
                        fontname="helv", color=(0.4, 0.43, 0.5), align=1)
    return doc


def build_one(args: tuple) -> dict:
    out_dir, seed, index, mode = args
    blocks, cells = load_layout()
    form = make_form(seed, index)
    doc = draw_form(form, blocks, cells)
    name = f"bol-{index:04d}"
    path = Path(out_dir) / f"{name}.pdf"
    if mode == "image-only":
        png = doc[0].get_pixmap(dpi=180).tobytes("png")
        flat = pymupdf.open()
        flat.new_page(width=PAGE_W, height=PAGE_H).insert_image(pymupdf.Rect(0, 0, PAGE_W, PAGE_H), stream=png)
        flat.save(path, deflate=True)
    else:
        doc.save(path, deflate=True)
    (Path(out_dir) / f"{name}.json").write_text(json.dumps(form, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"file": path.name, "index": index, "bl_number": form["bl_number"], "rows": len(form["containers"]),
            "total_packages": form["total_packages"], "mode": mode,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--mode", choices=("vector", "image-only"), default="vector")
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    jobs = [(str(args.out_dir), args.seed, i, args.mode) for i in range(args.start, args.start + args.count)]
    if args.workers > 1:
        with ProcessPoolExecutor(args.workers) as pool:
            rows = list(pool.map(build_one, jobs, chunksize=20))
    else:
        rows = [build_one(j) for j in jobs]
    (args.out_dir / "manifest.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    print(f"wrote {len(rows)} forms to {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
