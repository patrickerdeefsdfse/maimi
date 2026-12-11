"""Bounded host checks used by the existing Maimi monitoring timer."""
import ipaddress
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import time


def redis_memory(address):
    """Read only allowlisted memory and AOF counters through the existing TLS identity."""
    address = str(ipaddress.ip_address(address))
    root = Path(os.environ.get("MAIMI_REDIS_ROOT", "/data/maimi-cache-r94"))
    context = ssl.create_default_context(cafile=str(root/"pki/ca.crt"))
    context.load_cert_chain(str(root/"pki/node.crt"),str(root/"pki/node.key"))
    password = json.loads((root/"admin/receive/private.json").read_bytes())["passwords"]["app"]
    def message(*parts):
        parts = [p.encode() for p in parts]
        return b"*%d\r\n" % len(parts) + b"".join(b"$%d\r\n"%len(p)+p+b"\r\n" for p in parts)
    with socket.create_connection((address,6379),timeout=2) as plain, context.wrap_socket(plain,server_hostname=address) as s, s.makefile("rb") as f:
        s.sendall(message("AUTH","maimi-app",password))
        if f.readline(64) != b"+OK\r\n":
            raise ValueError("Redis monitor authentication")
        def info(section):
            s.sendall(message("INFO",section))
            header = f.readline(64)
            if not header.startswith(b"$") or not 0 < (size:=int(header[1:])) <= 65536:
                raise ValueError("Redis monitor response")
            data=f.read(size)
            if len(data)!=size or f.read(2)!=b"\r\n":
                raise ValueError("Redis monitor incomplete")
            return dict(line.split(b":",1) for line in data.splitlines() if b":" in line)
        fields=info("memory")
        try:
            persistence=info("persistence")
            aof=redis_aof(persistence)
        except (ValueError,OSError):
            aof={"status":"unavailable"}
    used,limit=int(fields[b"used_memory"]),int(fields[b"maxmemory"])
    if used<0 or limit<=0:
        raise ValueError("Redis memory limit missing")
    return {"status":"observed","used_bytes":used,"limit_bytes":limit,"used_percent":round(100*used/limit,1),"aof":aof}


def redis_aof(fields):
    if fields.get(b'aof_enabled') == b'0':
        return {'status':'disabled'}
    size = fields.get(b'aof_current_size',b'')
    if fields.get(b'aof_enabled') != b'1' or not size.isdigit():
        return {'status':'unavailable'}
    status = fields.get(b'aof_last_write_status')
    return {'status':'observed', 'bytes':int(size),
            'write_state':{b'ok':'ok', b'err':'error'}.get(status,'unknown')}


def search_egress():
    # Five-minute independent expiry prevents every monitor tick from opening a connection.
    cache=Path(os.environ.get("MAIMI_MONITOR_STATE", "/data/maimi-production/monitoring"))/"secondary-search-egress.json"
    try:
        sample=json.loads(cache.read_bytes())
        if 0 <= time.time()-sample["checked_at"] < 300 and sample["status"] in ("reachable","unreachable"):
            return sample
    except (OSError,ValueError,KeyError,TypeError):
        pass
    result=subprocess.run(["curl","-q","--silent","--head","--noproxy","*","--proto","=https","--connect-timeout","2","--max-time","3",
                           "--output","/dev/null","--write-out","%{http_code}","https://cn.bing.com/"],
                          capture_output=True,timeout=5)
    ok=result.returncode==0 and result.stdout.isdigit() and int(result.stdout)>=100
    sample={"status":"reachable" if ok else "unreachable","checked_at":time.time(),"scope":"secondary_search_host_https"}
    from tempfile import NamedTemporaryFile
    try:
        with NamedTemporaryFile(mode="w",dir=cache.parent,prefix=".maimi-egress-",delete=False) as tmp:
            json.dump(sample,tmp)
        os.replace(tmp.name,cache)
    except OSError:
        pass
    return sample


def diagnostic_alerts(hosts):
    out=[]
    for role in ("A1","A2","C","B1","B2"):
        host=hosts.get(role,{})
        if host.get("status")!="observed":
            continue
        if role in ("B1","B2"):
            m=host.get("redis_memory",{})
            if m.get("status")!="observed":
                out.append(dict(code="REDIS_MEMORY_UNAVAILABLE",scope=role,severity="warning",message="Redis 内存用量暂时无法采集"))
            elif m["used_bytes"]*100 >= 70*m["limit_bytes"]:
                out.append(dict(code="REDIS_MEMORY_HIGH",scope=role,severity="critical" if m["used_bytes"]*100>=90*m["limit_bytes"] else "warning",
                                percent=m["used_percent"],message="Redis 会话缓存已使用至少 70% 的内存额度"))
        elif host.get("search_egress",{}).get("status")=="unreachable":
            out.append(dict(code="SECONDARY_SEARCH_EGRESS_UNREACHABLE",scope=role,severity="warning",message="备用公网检索的主机 HTTPS 出口不可达"))
    return out
