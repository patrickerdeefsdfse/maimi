"""Read only bounded, explicitly allowed local attachments. Never fetch arbitrary URLs."""
import base64
import hashlib
import io
import json
import math
import os
from tempfile import NamedTemporaryFile
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from PIL import Image, ImageOps
from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel
from pypdf import PdfReader
import pypdfium2 as pdfium
from .config import Settings

Image.MAX_IMAGE_PIXELS = 45_000_000
EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp", ".pdf", ".xlsx", ".xlsm", ".docx"}

@dataclass
class Prepared:
    text: str
    images: list[tuple[str, str]] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

def allowed_file(path: str, settings: Settings) -> Path:
    p = Path(path).expanduser().resolve()
    roots = (*settings.input_roots, settings.data_dir.resolve() / "uploads")
    if not any(p.is_relative_to(root.resolve()) for root in roots):
        raise ValueError("文件不在允许读取的订单目录内。请放入上传目录或配置 ORDER_INPUT_ROOTS。")
    if not p.is_file() or p.suffix.lower() not in EXTENSIONS:
        raise ValueError("支持图片、PDF、XLSX、DOCX；旧 XLS/DOC 请另存为新格式。")
    if p.stat().st_size > settings.max_bytes:
        raise ValueError("文件超过 30 MB，请拆分后上传。")
    return p

def upload(name: str, content: str, settings: Settings) -> Path:
    suffix = Path(name).suffix.lower()
    if suffix not in EXTENSIONS or len(content) > settings.max_bytes * 4 // 3 + 8:
        raise ValueError("上传类型不支持或超过 30 MB。")
    raw = base64.b64decode(content, validate=True)
    if len(raw) > settings.max_bytes:
        raise ValueError("文件超过 30 MB。")
    folder = settings.data_dir / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / (hashlib.sha256(raw).hexdigest() + suffix)
    publish_bytes(p,raw)
    return p

def publish_bytes(path: Path, raw: bytes):
    if path.exists():
        return
    with NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        name=Path(tmp.name)
    try:
        name.write_bytes(raw)
        os.replace(name,path)
    finally:
        name.unlink(missing_ok=True)

def image_url(im: Image.Image) -> str:
    if im.width * im.height > 45_000_000:
        raise ValueError("单张图片超过 4500 万像素，请缩小或分割后上传。")
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((3072, 3072))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=95)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()

def embedded_image(result, source, name, read):
    try:
        with Image.open(io.BytesIO(read())) as im:
            data = image_url(im)
    except (OSError, NotImplementedError):
        # Pillow can identify an EMF/WMF thumbnail but have no decoder for it.
        # Keep the remaining text and images, with an explicit review warning.
        result.warnings.append(f"{source} 的内嵌图片 {name} 无法解码，请核对原件或另存 PDF。")
        return
    if len(result.images) >= 30:
        raise ValueError("内嵌图片超过 30 张，请拆分文件。")
    result.images.append((source, data))


def prepare(path: Path, settings: Settings, sheets: list[str] | None = None) -> Prepared:
    suffix = path.suffix.lower()
    result = Prepared(text="")
    if suffix == ".pdf":
        with path.open("rb") as f:
            if not f.read(8).startswith(b"%PDF-"):
                raise ValueError("不是可读取的标准 PDF（可能带企业加密封装），请导出解密后的 PDF。")
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise ValueError("PDF 已加密，请提供可读取的副本。")
        if len(reader.pages) > settings.max_pages:
            raise ValueError("PDF 超过 30 页，请按订单拆分；不会静默截断。")
        doc = pdfium.PdfDocument(str(path))
        try:
            for index, page in enumerate(reader.pages):
                source = f"page:{index + 1}"
                result.sources.append(source)
                result.text += f"\n[{source}]\n{page.extract_text() or ''}\n"
                rendered = doc[index]
                try:
                    size = rendered.get_size()
                    if not all(math.isfinite(v) and v > 0 for v in size):
                        raise ValueError(f"PDF 第 {index + 1} 页尺寸无效，请重新导出。")
                    bitmap = rendered.render(scale=min(3, 3072 / max(size)))
                    try:
                        result.images.append((source, image_url(bitmap.to_pil())))
                    finally:
                        bitmap.close()
                finally:
                    rendered.close()
        finally:
            doc.close()
    elif suffix == ".docx":
        with path.open("rb") as f:
            head = f.read(8)
        if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise ValueError("Word 文档已加密或带有密码/WPS 加密保护，请先解密或另存为未加密 DOCX 后再上传。")
        try:
            zf = zipfile.ZipFile(path)
        except zipfile.BadZipFile:
            raise ValueError("不是可读取的标准 DOCX 文件（可能已加密或损坏），请导出未加密副本后再上传。") from None
        with zf as z:
            if sum(i.file_size for i in z.infolist()) > 100 * 1024 * 1024:
                raise ValueError("Word 解压体积过大。")
            source = "document:body"
            result.sources.append(source)
            try:
                root = ET.fromstring(z.read("word/document.xml"))
            except (KeyError, ET.ParseError):
                raise ValueError("Word 正文缺失或损坏，请重新导出 DOCX。") from None
            ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            body = "\n".join(" | ".join(n.text or "" for n in p.iter(ns + "t")) for p in root.iter(ns + "p"))
            result.text = "[document:body]\n" + body if body.strip() else ""
            for name in z.namelist():
                if name.startswith("word/media/") and not name.endswith("/"):
                    embedded_image(result, source, name, lambda: z.read(name))
        result.warnings.append("Word 使用正文及内嵌图片提取；复杂浮动布局请另存 PDF 复核。")
    elif suffix in {".xlsx", ".xlsm"}:
        with path.open("rb") as f:
            head = f.read(8)
        if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise ValueError("Excel 工作簿已加密或带有密码/WPS 加密保护，请先解密或另存为未加密 XLSX 后再上传。")
        # Bound expanded bytes before parsing XML or embedded images.
        try:
            zf = zipfile.ZipFile(path)
        except zipfile.BadZipFile:
            raise ValueError("不是可读取的标准 XLSX/XLSM 文件（可能已加密或损坏），请导出未加密副本后再上传。") from None
        with zf as z:
            if sum(i.file_size for i in z.infolist()) > 100 * 1024 * 1024:
                raise ValueError("Excel 解压体积过大。")
            if any(n.startswith("xl/media/") and Path(n).suffix.lower() in {".wmf", ".emf", ".svg"} for n in z.namelist()):
                result.warnings.append("工作簿包含矢量图片，部分图形可能未参与识别，请核对原件或另存 PDF。")
        wb = load_workbook(path, data_only=True, read_only=False)
        formulas = load_workbook(path, data_only=False, read_only=True)
        try:
            if sheets and not set(sheets).issubset(wb.sheetnames):
                raise ValueError("指定的工作表不存在。可用：" + ", ".join(wb.sheetnames))
            selected = sheets or wb.sheetnames
            for name in selected:
                ws = wb[name]
                if not ws._cells and not ws._images:
                    continue
                if ws.max_row * ws.max_column > 100_000:
                    raise ValueError("工作表过大，请仅导出订单区域。")
                cells = []
                # Random access on a read-only worksheet reparses its XML for
                # every cell. Explicit bounds also handle stale sheet dimensions.
                formula_rows = formulas[name].iter_rows(min_row=1, min_col=1, max_row=ws.max_row, max_col=ws.max_column)
                for row, formula_row in zip(ws.iter_rows(min_row=1, min_col=1, max_row=ws.max_row, max_col=ws.max_column), formula_rows, strict=True):
                    for cell, formula in zip(row, formula_row, strict=True):
                        value = cell.value
                        if formula.data_type == "f" and value is None:
                            result.warnings.append(f"{name}!{cell.coordinate} 公式无缓存值，请用 Excel 重算并保存。")
                        if value is None:
                            continue
                        if isinstance(value, (datetime, date)):
                            value = value.isoformat()[:10]
                        elif isinstance(value, (int, float)):
                            # Header context helps interpret unformatted Excel serial dates.
                            headers = " ".join(str(ws.cell(r, cell.column).value or "") for r in range(1, min(cell.row, 9)))
                            if 20000 < value < 80000 and re.search(r"日期|交期|DEL DATE", headers, re.I):
                                value = {"raw": value, "excel_date": from_excel(value, wb.epoch).date().isoformat()}
                            elif re.fullmatch(r"0+", cell.number_format) and cell.number_format != "0":
                                value = str(int(value)).zfill(len(cell.number_format))
                            elif isinstance(value, float) and value.is_integer():
                                value = str(int(value))
                        cells.append({"cell": cell.coordinate, "value": value})
                if not cells and not ws._images:
                    continue
                source = f"sheet:{name}"
                result.sources.append(source)
                result.text += f"\n[{source}]\n" + json.dumps(cells, ensure_ascii=False, default=str)
                for idx, img in enumerate(ws._images):
                    embedded_image(result, source, str(idx + 1), img._data)
            if len(selected) > 1:
                result.warnings.append("包含多个工作表；每个独立 PO 分别返回，严禁合并客户、旧模板或送货单。")
        finally:
            wb.close()
            formulas.close()
    else:
        with Image.open(path) as im:
            frames = getattr(im, "n_frames", 1)
            if frames > settings.max_pages:
                raise ValueError("图片页数超过 30，请拆分。")
            for i in range(frames):
                im.seek(i)
                source = f"page:{i + 1}"
                result.sources.append(source)
                result.images.append((source, image_url(im)))
    if len(result.text) > 160_000 or len(result.images) > 30:
        raise ValueError("内容超出单次识别限制，请拆分文件或指定工作表；不会截断。")
    if not result.text.strip() and not result.images:
        raise ValueError("没有可识别的正文或图片，请检查原件或另存 PDF。")
    return result
