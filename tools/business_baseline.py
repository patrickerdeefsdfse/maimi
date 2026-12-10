"""Repeatable sales-file intake, meeting Word and company PowerPoint acceptance.

Run on the installed service stack, or a checkout with its pinned dependencies.
The default is offline. --live-orders sends only these synthetic fixtures to the
configured extractor, never to the order submission API.
"""
import argparse
import asyncio
import importlib.util
import io
import json
import os
import re
import statistics
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PPT = ROOT / "server/worker/dsh/company-ppt-template/skills/company-ppt-template"
sys.path[:0] = [str(ROOT / "integrations/sales-order-mcp"), str(ROOT / "server/gateway/maimi_projects")]
CUSTOMER = "SYNTHETIC EXAMPLE CUSTOMER"
PO = "TEST-7001"
ITEM = "DEMO-100"


def check(condition, name):
    if not condition:
        raise ValueError(name)


def order_fixture(fmt):
    from openpyxl import Workbook
    from PIL import Image, ImageDraw
    stream = io.BytesIO()
    if fmt == "xlsx":
        book = Workbook()
        book.active.append(["Customer", "PO", "Customer item", "Qty", "Unit price", "Currency"])
        book.active.append([CUSTOMER, PO, ITEM, 2, 12.5, "CNY"])
        book.save(stream)
        book.close()
    else:
        image = Image.new("RGB", (900, 320), "white")
        draw = ImageDraw.Draw(image)
        rows = ["SYNTHETIC PURCHASE ORDER", f"Customer: {CUSTOMER}", f"Purchase order: {PO}",
                f"Customer item: {ITEM}", "Quantity: 2", "Unit price: CNY 12.50"]
        for i, line in enumerate(rows):
            draw.text((24, 12 + i * 46), line, fill="black", font_size=23)
        image.save(stream, format=fmt.upper(), resolution=96)
    return stream.getvalue()


def order_case(fmt, path, live):
    from order_mcp.config import Settings
    from order_mcp.ingest import prepare
    path.write_bytes(order_fixture(fmt))
    if live:
        from order_mcp.fastapi_extract import FastAPIExtractor
        from order_mcp.fastapi_rows import mapped_orders
        principal = os.environ.get("MAIMI_EVAL_EMPLOYEE", "")
        check(re.fullmatch(r"M[0-9]{8}", principal), "set_authorized_evaluation_employee")
        result = asyncio.run(asyncio.wait_for(FastAPIExtractor.configured().extract(
            path.name, path.read_bytes(), principal, "Synthetic acceptance"), timeout=95))
        groups = mapped_orders(result["rows"])
        check(len(groups) == 1, "order_count")
        order, _, _ = groups[0]
        check(len(order.lines) == 1, "line_count")
        line = order.lines[0]
        checks = {"customer": (order.customer_name or "").strip().upper() == CUSTOMER,
                  "po": order.customer_po == PO, "customer_item": line.customer_item == ITEM,
                  "quantity": line.quantity == 2, "price": line.unit_price == 12.5}
        return checks, None
    prepared = prepare(path, Settings(input_roots=(path.parent,), data_dir=path.parent))
    if fmt == "xlsx":
        cells = json.loads(prepared.text.split("\n", 2)[-1])
        values = {c["cell"]: c["value"] for c in cells}
        checks = {"customer": values.get("A2") == CUSTOMER, "po": values.get("B2") == PO,
                  "item": values.get("C2") == ITEM, "qty": values.get("D2") == 2, "price": values.get("E2") == 12.5}
    else:
        checks = {"one_page": len(prepared.sources) == 1, "model_image": len(prepared.images) == 1
                  and prepared.images[0][1].startswith("data:image/jpeg;base64,")}
    return checks, 0


def meeting_case(folder):
    from docx import Document
    from openpyxl import Workbook
    from meeting_source import board_signatures as board
    book = Workbook()
    sheet = book.active
    sheet.title = "三会议案清单"
    for address, value in {"A1": "合成验收样例", "A5": 1, "B5": "合成议案", "D2": datetime(2026, 1, 5),
                           "D3": datetime(2026, 1, 12, 10), "D4": "第六届董事会第三次会议", "D5": 1}.items():
        sheet[address] = value
    source = folder / "agenda.xlsx"
    book.save(source)
    book.close()
    package = board.parse_board_excel(source)
    template = Document()
    template.add_paragraph("第【】届董事会第【】次会议")
    template.add_paragraph("会议时间：【】年【】月【】日")
    path = folder / "template.docx"
    template.save(path)
    target = folder / "result.docx"
    changed = board._rewrite_docx(path, target, package)
    with zipfile.ZipFile(target) as document_zip:
        check(document_zip.testzip() is None, "invalid_word_container")
    lines = [p.text for p in Document(target).paragraphs]
    return {"agenda": package.meetings["board"].agendas[0].title == "合成议案",
            "meeting": lines[0] == "第六届董事会第三次会议", "date": lines[1] == "会议时间：2026年1月12日",
            "editable_docx": changed > 0 and board._placeholder_count(target) == 0}, 0


def presentation_case(folder, template):
    module = importlib.util.spec_from_file_location("company_ppt_eval", PPT / "scripts/company_ppt.py")
    tool = importlib.util.module_from_spec(module)
    module.loader.exec_module(tool)
    shapes = tool.inspect_template(template, {3})["slides"][0]["text_shapes"]
    check(bool(shapes), "missing_editable_shapes")
    changes = [{"shape_id": s["shape_id"], "runs": ["Synthetic acceptance"] + [""] * (len(s["runs"]) - 1)} for s in shapes]
    slide = {"source_page": 3, "replace": changes}
    output = folder / "result.pptx"
    tool.compose(template, {"schema": "maimi-company-ppt-plan-v1", "slides": [slide]}, output)
    parts = tool.archive(output)
    status = tool.validate_parts(parts, 1)
    slide_part = tool.slide_order(parts)[0]
    texts = [t.text for t in ET.fromstring(parts[slide_part]).iter(f"{{{tool.A}}}t")]
    return {"one_slide": status["slide_count"] == 1, "editable_text": "Synthetic acceptance" in texts,
            "master": any(p.startswith("ppt/slideMasters/slideMaster") for p in parts)}, 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--live-orders", action="store_true", help="score five extracted fields per format")
    parser.add_argument("--ppt-template", type=Path, default=PPT / "assets/company-template-v5.3.pptx")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    results = {}
    for name in ("xlsx", "pdf", "png", "meeting_word", "company_ppt"):
        passes, durations, errors, scores, tokens = 0, [], [], [], []
        for _ in range(args.repeat):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)
                start = time.perf_counter()
                try:
                    if name == "company_ppt":
                        checks, usage = presentation_case(path, args.ppt_template)
                    elif name == "meeting_word":
                        checks, usage = meeting_case(path)
                    else:
                        checks, usage = order_case(name, path / ("order." + name), args.live_orders)
                    failures = [key for key, ok in checks.items() if not ok]
                    scores.append({"passed": len(checks) - len(failures), "total": len(checks)})
                    tokens.append(usage)
                    if failures:
                        errors.extend(failures)
                    else:
                        passes += 1
                        durations.append((time.perf_counter() - start) * 1000)
                except Exception as exc:
                    # Only exception classes may reach the receipt.
                    errors.append(type(exc).__name__)
        results[name] = {"attempted": args.repeat, "passed": passes, "successful_p50_ms":
                         round(statistics.median(durations), 2) if durations else None,
                         "checks": scores, "errors": sorted(set(errors)),
                         "tokens": sum(tokens) if len(tokens) == args.repeat and None not in tokens else None}
    passed = sum(r["passed"] for r in results.values())
    report = {"schema": "maimi-business-baseline-v1", "utc": datetime.now(timezone.utc).isoformat(),
              "order_stage": "recognition_service" if args.live_orders else "offline_input_preparation",
              "meeting_stage": "excel_to_editable_word_signature", "ppt_stage": "company_template_editable_structure",
              "passed": passed, "attempted": 5 * args.repeat, "pass_rate": passed / (5 * args.repeat), "cases": results}
    text = json.dumps(report, ensure_ascii=True, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return int(passed != 5 * args.repeat)


if __name__ == "__main__":
    raise SystemExit(main())
