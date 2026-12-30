"""Pin RC.2 Windows to the previous system-input default before runtime sealing.
This setting only gates requests. It never grants input or suppresses approvals.
"""
from pathlib import Path
import hashlib

def restore_default(runtime: Path):
 p=runtime/'node_modules/@deepseek-ai/dsh-cua/lib/index.js'
 if not p.is_file() or p.resolve()!=p or p.stat().st_nlink!=1:raise ValueError('Expected independent CUA file')
 b=p.read_bytes()
 pre=hashlib.sha256(b).hexdigest()
 if pre!='54d004dcf61ce36dd1ef13ea39d36195f8f6da86b7280b9b56ea365273f68e7d':raise ValueError('Review changed CUA package')
 src=b'const DEFAULT_BLOCK_SYSTEM_INPUT = false;'
 dest=b'const DEFAULT_BLOCK_SYSTEM_INPUT = true;'
 if b.count(src)!=1 or b.count(b'requireSystemInputApproval: Schema.boolean().default(true)')!=1:raise ValueError('Review CUA approval contract')
 result=b.replace(src,dest)
 p.write_bytes(result)
 return {'path':p.relative_to(runtime).as_posix(),'before':pre,'after':hashlib.sha256(result).hexdigest()}
