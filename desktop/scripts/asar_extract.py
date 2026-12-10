"""Materialize the cryptographically pinned upstream Desktop package for company staging."""
import hashlib
import json
import re
import struct
from pathlib import Path

def verified_unpacked(src, node):
    """Verify unpacked members; publishers sign native PE modules after ASAR indexing."""
    if not src.is_file() or src.is_symlink():
        raise ValueError('missing or linked ASAR payload: '+src.name)
    data=src.read_bytes()
    expected=node['size']
    integrity=node.get('integrity')
    if len(data)==expected:
        verified=data
    else:
        if src.suffix.lower() not in ('.node','.dll','.exe') or expected<128 or len(data)<=expected or data[:2]!=b'MZ':
            raise ValueError('ASAR payload length differs: '+src.name)
        pe=struct.unpack_from('<I',data,60)[0]
        if pe+24+152>expected or data[pe:pe+4]!=b'PE\0\0':
            raise ValueError('invalid PE payload: '+src.name)
        opt=pe+24
        magic=struct.unpack_from('<H',data,opt)[0]
        if magic not in (267,523):
            raise ValueError('invalid PE header: '+src.name)
        security=opt+(112 if magic==523 else 96)+32
        offset,size=struct.unpack_from('<II',data,security)
        if offset!=expected or size<8 or offset+size!=len(data) or not integrity:
            raise ValueError('unexpected PE certificate range: '+src.name)
        unsigned=bytearray(data[:expected])
        unsigned[opt+64:opt+68]=bytes(4)
        unsigned[security:security+8]=bytes(8)
        verified=unsigned
    if integrity and (integrity['algorithm']!='SHA256' or hashlib.sha256(verified).hexdigest()!=integrity['hash']):
        raise ValueError('ASAR payload digest mismatch: '+src.name)
    return data


def extract(official, target, version):
    target.mkdir(parents=True, exist_ok=False)
    unpacked = official.with_name('app.asar.unpacked')
    with official.open('rb') as archive:
        size, header_size, payload_size, json_size = struct.unpack('<IIII',archive.read(16))
        assert size == 4 and 0 < json_size < payload_size <= header_size < official.stat().st_size
        header = json.loads(archive.read(json_size))
        content_start = 8 + header_size
        count = 0
        def extract(members, prefix):
            nonlocal count
            for name,node in members.items():
                if name in ('.','..') or re.search(r'[\\/:]',name):
                    raise ValueError('unsafe ASAR member')
                rel=prefix/name
                dest=target/rel
                if 'files' in node:
                    dest.mkdir()
                    extract(node['files'],rel)
                    continue
                if 'link' in node:
                    raise ValueError('linked ASAR member: '+str(rel))
                if node.get('unpacked'):
                    src=unpacked/rel
                    dest.write_bytes(verified_unpacked(src, node))
                else:
                    start=content_start+int(node['offset'])
                    assert start>=content_start and start+node['size']<=official.stat().st_size
                    archive.seek(start)
                    data=archive.read(node['size'])
                    assert len(data)==node['size']
                    if integrity:=node.get('integrity'):
                        assert integrity['algorithm']=='SHA256' and hashlib.sha256(data).hexdigest()==integrity['hash']
                    dest.write_bytes(data)
                count+=1
        extract(header['files'],Path())
    for name in ('dsh','dsh-app-boot','dsh-office-kit','dsh-web-app','dsh-desktop-host'):
        assert json.loads((target/'dsh/node_modules/@deepseek-ai'/name/'package.json').read_text(encoding='utf-8'))['version']==version
    print('Verified',count,'ASAR members and pinned release packages')
