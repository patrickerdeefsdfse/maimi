"""Show a changed transfer in the pinned desktop DSH settings indicator."""
import hashlib
from pathlib import Path
import sys

ORIGINAL = '2eefc721bfb3404ccbdc93d9611aa419640897673eb42714cbb0248a5fe98ce9'
PATCHED = '00be89fa9b75a45a58bd6e1657dec6d76d6ef2d8184b9f7dd5e48c95f490208c'


def patch_transfer(runtime: Path):
    path = runtime / 'node_modules/@deepseek-ai/dsh-client-ui-settings-general/lib/client.js'
    if path.resolve(strict=True) != path.absolute() or path.stat().st_nlink != 1:
        raise ValueError('Need an independent settings client')
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest == PATCHED:
        return digest
    anchor = 'function updateCopy(state,t){'
    text = data.decode('utf8')
    if digest != ORIGINAL or text.count(anchor) != 1 or text.count('percent:state.percent??0') != 2:
        raise ValueError('Recheck DSH updater copy against this version')
    code = ('const transferLabel=state.segment>1?'
            '(/[一-龥]/.test(t(`desktop.update.checking`))?"第 "+state.segment+" 段 · ":"↻ "+state.segment+" · "):"";')
    text = text.replace(anchor, anchor + code)
    text = text.replace("downloading:t(`desktop.update.progress`", "downloading:transferLabel+t(`desktop.update.progress`")
    text = text.replace("detail:t(`desktop.update.downloadDetail`", "detail:transferLabel+t(`desktop.update.downloadDetail`")
    data = text.encode('utf8')
    digest = hashlib.sha256(data).hexdigest()
    if digest != PATCHED:
        raise ValueError('Unverified transfer label ' + digest)
    path.write_bytes(data)
    return digest


if __name__ == '__main__':
    print(patch_transfer(Path(sys.argv[1])))
