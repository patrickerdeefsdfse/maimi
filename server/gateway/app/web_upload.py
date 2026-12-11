"""Bounded single-file browser multipart adapter for the native raw upload API.

No file paths, storage, decryption, network calls or authentication live here.
The caller retains its existing actor/Host/lease checks and native receipt.
"""
import logging
import re
import threading
import time

# The second value is the company's explicitly requested gateway alias.
# Both outer types retain the same strict single-file MIME body validation.
MULTIPART_TYPES = frozenset(('multipart/form-data', 'multipart/from-data'))

MAX_BODY = 32 * 1024 * 1024
TRANSFER_BLOCK = 256 * 1024
MAX_HEADERS = 8192
MAX_CONTENT_TYPE = 512
TSD_HEADER = b'%TSD-Header-###%'
TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
BOUNDARY = re.compile(r"[0-9A-Za-z'()+_,./:=?-]{1,70}")
FORMATS = frozenset(('ZIP', 'OLE', 'PDF', 'TSD', 'OTHER'))
PROTOCOLS = frozenset(('RAW', 'MULTIPART'))
RESULTS = frozenset(('ACCEPTED', 'INVALID_MULTIPART', 'STILL_ENCRYPTED'))


class UploadError(Exception):
    def __init__(self, code, status, protocol='MULTIPART', file_format='OTHER'):
        self.code = code
        self.status = status
        self.protocol = protocol
        self.file_format = file_format
        super().__init__(code)


def invalid():
    raise UploadError('personal_cloud_upload_invalid', 400)


def parameters(value):
    """Strict small MIME parameter grammar; no folding or duplicate keys."""
    if not isinstance(value, str) or not value or len(value) > MAX_HEADERS or any(ord(c) < 32 or ord(c) == 127 for c in value):
        invalid()
    first, separator, rest = value.partition(';')
    main = first.strip().lower()
    result = {}
    while separator:
        rest = rest.lstrip(' ')
        match = TOKEN.match(rest)
        if not match:
            invalid()
        key = match.group().lower()
        rest = rest[match.end():].lstrip(' ')
        if not rest.startswith('=') or key in result:
            invalid()
        rest = rest[1:].lstrip(' ')
        if rest.startswith('"'):
            text = []
            offset = 1
            while offset < len(rest):
                character = rest[offset]
                if character == '"':
                    offset += 1
                    break
                if character == '\\':
                    offset += 1
                    if offset >= len(rest):
                        invalid()
                    character = rest[offset]
                text.append(character)
                offset += 1
            else:
                invalid()
            result[key] = ''.join(text)
            rest = rest[offset:].lstrip(' ')
        else:
            match = TOKEN.match(rest)
            if not match:
                invalid()
            result[key] = match.group()
            rest = rest[match.end():].lstrip(' ')
        if rest:
            if not rest.startswith(';'):
                invalid()
            rest = rest[1:]
            separator = ';'
        else:
            separator = ''
    return main, result


def filename_parameter(params):
    # Filename is checked only as MIME metadata. Native query.name remains the
    # display-name authority; no filename is returned, logged or used as a path.
    # RFC 7578 section 4.2 forbids filename* for multipart/form-data. Browser
    # FormData uses filename, including UTF-8 or percent-encoded characters.
    if 'filename' not in params or 'filename*' in params:
        invalid()
    filename = params['filename']
    if not filename or len(filename) > 1024 or any(ord(c) < 32 or ord(c) == 127 for c in filename):
        invalid()


def single_file_span(content_type, read, size):
    """Validate the complete browser envelope with bounded reads and return its payload span."""
    if len(content_type) > MAX_CONTENT_TYPE:
        invalid()
    media, options = parameters(content_type)
    if media not in MULTIPART_TYPES or set(options) != {'boundary'} or not BOUNDARY.fullmatch(options['boundary']):
        invalid()
    boundary = options['boundary'].encode('ascii')
    opening = b'--' + boundary + b'\r\n'
    prefix = read(0, len(opening) + MAX_HEADERS + 4)
    if not prefix.startswith(opening):
        invalid()
    header_end = prefix.find(b'\r\n\r\n', len(opening))
    if header_end < 0 or header_end - len(opening) > MAX_HEADERS:
        invalid()
    raw_headers = prefix[len(opening):header_end]
    try:
        text = raw_headers.decode('utf-8', 'strict')
    except UnicodeError:
        invalid()
    headers = {}
    for line in text.split('\r\n'):
        if not line or line[0] in ' \t' or '\r' in line or '\n' in line:
            invalid()
        key, separator, value = line.partition(':')
        key = key.lower()
        if not separator or key not in {'content-disposition', 'content-type'} or key in headers:
            invalid()
        headers[key] = value.strip(' ')
    if 'content-disposition' not in headers:
        invalid()
    disposition, options = parameters(headers['content-disposition'])
    if disposition != 'form-data' or options.get('name') != 'file' or set(options) - {'name', 'filename'}:
        invalid()
    filename_parameter(options)
    if 'content-type' in headers:
        media, _ = parameters(headers['content-type'])
        if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9a-z-]+/[!#$%&'*+.^_`|~0-9a-z-]+", media) or media.startswith('multipart/'):
            invalid()
    start = header_end + 4
    marker = b'\r\n--' + boundary
    delimiter = re.compile(re.escape(marker) + rb'(?=\r\n|--)')
    carry = b''
    offset = start
    while offset < size:
        chunk = read(offset, min(TRANSFER_BLOCK, size - offset))
        if not chunk:
            invalid()
        window = carry + chunk
        found = delimiter.search(window)
        if found is not None:
            end = offset - len(carry) + found.start()
            tail = end + len(marker)
            if size - tail in (2, 4) and read(tail, 4) in (b'--', b'--\r\n'):
                return start, end - start
            invalid()
        # Include the two-byte suffix in delimiter detection across reads.
        carry = window[-(len(marker) + 1):]
        offset += len(chunk)
    invalid()


def single_file(content_type, body):
    start, length = single_file_span(content_type, lambda pos, n: body[pos:pos + n], len(body))
    return bytes(memoryview(body)[start:start + length])


def file_format(data):
    prefix = data[:32]
    if prefix.startswith(TSD_HEADER):
        return 'TSD'
    if prefix[:4] in (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08'):
        return 'ZIP'
    if prefix.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'):
        return 'OLE'
    if prefix.startswith(b'%PDF-'):
        return 'PDF'
    return 'OTHER'


def prepare_upload(content_type, body):
    """Return native bytes and fixed diagnostic labels; never enforce URL size."""
    if not isinstance(body, (bytes, bytearray)) or len(body) > MAX_BODY:
        raise UploadError('personal_cloud_request_too_large', 413, 'RAW')
    media = content_type.split(';', 1)[0].strip().lower()
    protocol = 'MULTIPART' if media in MULTIPART_TYPES else 'RAW'
    if protocol == 'MULTIPART':
        body = single_file(content_type, body)
        content_type = 'application/octet-stream'
    category = file_format(body)
    if category == 'TSD':
        raise UploadError('personal_cloud_upload_still_encrypted', 422, protocol, 'TSD')
    return body, content_type, protocol, category


def prepare_file(content_type, stream, size):
    """Position a private seekable spool at the validated native payload."""
    def read(position, length):
        stream.seek(position)
        return stream.read(length)

    protocol = 'RAW'
    start, length = 0, size
    if content_type.split(';', 1)[0].strip().lower() in MULTIPART_TYPES:
        protocol = 'MULTIPART'
        start, length = single_file_span(content_type, read, size)
        content_type = 'application/octet-stream'
    category = file_format(read(start, min(length, 32)))
    if category == 'TSD':
        raise UploadError('personal_cloud_upload_still_encrypted', 422, protocol, category)
    stream.seek(start)
    return length, content_type, protocol, category


_rate_lock = threading.Lock()
_rate_start = 0.0
_rate_counts = {}
_sample_limits = {'ACCEPTED': 4, 'STILL_ENCRYPTED': 1, 'INVALID_MULTIPART': 1}


def observe_upload(protocol, filename_present, size_present, category, result):
    """At most six anonymous fixed-field rows per minute; logging cannot fail work."""
    global _rate_start
    try:
        instant = time.monotonic()
        with _rate_lock:
            if instant - _rate_start >= 60 or instant < _rate_start:
                _rate_start = instant
                _rate_counts.clear()
            result = result if result in RESULTS else 'INVALID_MULTIPART'
            count = _rate_counts.get(result, 0)
            if count >= _sample_limits[result]:
                return
            _rate_counts[result] = count + 1
        logging.getLogger('megmeet.web-upload').warning(
            'MEGMEET_WEB_UPLOAD protocol=%s filename_present=%s size_present=%s format=%s result=%s',
            protocol if protocol in PROTOCOLS else 'RAW', int(filename_present is True), int(size_present is True),
            category if category in FORMATS else 'OTHER', result)
    except Exception:
        pass
