"""Bounded, read-only format hints for CE submissions. Never unpack or run content."""
import os
import stat
import time
from threading import BoundedSemaphore
import zipfile


_MAX_MEMBERS = 4096
_MAX_DIRECTORY = 8 * 1024 * 1024
_SECONDS = 38
_PROTECTED = b'%TSD-Header-###%'
_OLE = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
_SLOTS = BoundedSemaphore(2)


def _counts():
    return dict(total=0, protected=0, pdf=0, xlsx=0, unknown=0, incomplete=0, unchecked=0)


def _reply(result, status, message):
    return dict(result, status=status, message=message)


def _single(result, status, key, message):
    result.update(total=1)
    result[key] = 1
    return _reply(result, status, message)


def _entry(archive, item):
    name = item.filename.lower()
    if name.endswith(('.crdownload', '.part', '.partial', '.download', '.tmp')) or item.file_size == 0:
        return 'incomplete'
    if item.flag_bits & 1:
        return 'protected'
    if item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        return 'unchecked'
    # Read just the prefix. Don't pass a password, traverse nested archives, or
    # decompress an entire entry to validate its CRC. This is a format hint.
    try:
        with archive.open(item) as entry:
            prefix = entry.read(256)
    except (OSError, EOFError, ValueError, RuntimeError, zipfile.BadZipFile):
        return 'unknown'
    if prefix.startswith(_PROTECTED):
        return 'protected'
    if name.endswith('.pdf') and prefix.startswith(b'%PDF-'):
        return 'pdf'
    if name.endswith('.xlsx') and prefix.startswith(b'PK\x03\x04'):
        return 'xlsx'
    return 'unknown'


def _archive(stream, kind, result, deadline):
    # Guard central-directory allocation before building ZipInfo objects. If
    # the runtime cannot provide its ZIP64-aware metadata, keep the original.
    end = zipfile._EndRecData(stream)
    if not end:
        return _single(result, 'incomplete', 'incomplete', '未找到完整的压缩目录，请核对文件是否已下载完成。')
    count = end[zipfile._ECD_ENTRIES_TOTAL]
    if count > _MAX_MEMBERS or end[zipfile._ECD_SIZE] > _MAX_DIRECTORY:
        result.update(total=count, unchecked=count)
        return _reply(result, 'limited', '压缩目录较大，未逐项核验。原件已保留。')
    stream.seek(0)
    with zipfile.ZipFile(stream) as archive:
        entries = [item for item in archive.infolist() if not item.is_dir()]
        if not entries:
            return _single(result, 'incomplete', 'incomplete', '文件内没有可核对的内容，请检查原件。')
        if kind == 'xlsx':
            if any(item.flag_bits & 1 for item in entries):
                return _single(result, 'protected', 'protected', '工作簿内容受保护，未读取正文。')
            names = set(archive.namelist())
            if not {'[Content_Types].xml', 'xl/workbook.xml'} <= names or not any(
                    name.startswith('xl/worksheets/') and name.endswith('.xml') for name in names):
                return _single(result, 'unknown', 'unknown', '没有识别到 Excel 工作表结构，请核对文件格式。')
            return _single(result, 'recognized', 'xlsx', '已识别 Excel 工作簿结构，尚未校验表内数据。')
        result['total'] = len(entries)
        for index, item in enumerate(entries):
            if index >= _MAX_MEMBERS or time.monotonic() >= deadline:
                result['unchecked'] += len(entries) - index
                break
            result[_entry(archive, item)] += 1
    if result['protected'] == result['total']:
        status = 'protected'
    elif result['unchecked']:
        status = 'limited'
    elif result['unknown'] or result['protected'] or result['incomplete']:
        status = 'mixed'
    else:
        status = 'recognized'
    message = ('共 {total} 份，识别到 PDF 文件头 {pdf} 份、Excel 压缩文件头 {xlsx} 份、'
               '受保护 {protected} 份、疑似未完成 {incomplete} 份、其他或未识别 {unknown} 份、'
               '未检查 {unchecked} 份。仅检查文件头，未核验正文。').format(**result)
    return _reply(result, status, message)


def inspect_file(path, kind):
    """Return small aggregate labels only. Caller controls identity and file selection."""
    result = _counts()
    if not _SLOTS.acquire(blocking=False):
        return _reply(result, 'limited', '当前有其他文件正在核验，请稍后重新检查。')
    try:
        deadline = time.monotonic() + _SECONDS
        with path.open('rb') as fp:
            info = os.fstat(fp.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
                return _single(result, 'incomplete', 'incomplete', '文件为空或未保存完整。')
            prefix = fp.read(256)
            if prefix.startswith(_PROTECTED):
                return _single(result, 'protected', 'protected', '收到的仍是企业保护原件，未读取正文。如需分析，请提供公司批准的可读副本。')
            if kind == 'pdf' and prefix.startswith(b'%PDF-'):
                fp.seek(max(0, info.st_size - 4096))
                footer = fp.read(4096)
                if b'%%EOF' not in footer:
                    return _single(result, 'incomplete', 'incomplete', '未找到 PDF 结束标志，请核对是否下载完整。')
                if b'/Encrypt' in footer:
                    return _single(result, 'protected', 'protected', 'PDF 包含保护标记，未读取正文。')
                return _single(result, 'recognized', 'pdf', '已识别 PDF 文件头和结束标志，尚未核验正文。')
            if kind == 'xlsx' and prefix.startswith(_OLE):
                return _single(result, 'unknown', 'unknown', '可能是旧格式或受保护的工作簿，未读取正文。')
            if kind in ('zip', 'xlsx') and prefix.startswith((b'PK\x03\x04', b'PK\x05\x06')):
                return _archive(fp, kind, result, deadline)
            return _single(result, 'unknown', 'unknown', '实际文件头与所选类型不符，原件已保留，请核对文件。')
    except (zipfile.BadZipFile, ValueError, EOFError, RuntimeError):
        return _single(_counts(), 'incomplete', 'incomplete', '压缩目录不完整或格式不支持，原件已保留。')
    finally:
        _SLOTS.release()
