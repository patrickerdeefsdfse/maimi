/** Only hand off a verified, single-file Windows update for the current user. */
import { execFile, spawn } from 'node:child_process'
import { promisify } from 'node:util'
import { createHash } from 'node:crypto'
import { createReadStream } from 'node:fs'
import { lstat, mkdtemp, rmdir, statfs } from 'node:fs/promises'
import { dirname, isAbsolute, join, win32 } from 'node:path'
import { once } from 'node:events'

const installKey = 'HKCU\\Software\\2a710ff3-4201-5fc9-ab4a-2cdef9bd0df1'
const coreFiles = ['Maimi.exe', 'Uninstall Maimi.exe', 'resources/app/package.json',
  'resources/app/lib/main.js', 'resources/app/dsh/desktop-runtime.json']
const warnings = {
  registration: '当前麦米与此账号登记的安装位置不一致，或无法核对登记。请从开始菜单打开已安装的麦米，仍有问题请联系公司 IT。',
  path: '当前安装路径过长，无法自动更新。请联系公司 IT 协助迁移，保留原目录。',
  files: '麦米安装文件缺失或目录异常，已暂停更新。请保留原目录并联系公司 IT 修复。',
  write: '当前账号无法在安装位置创建临时目录。请检查目录权限或联系公司 IT。',
  space: '安装盘可用空间不足。请至少留出 2 GB 空间再重试。',
} as const

export function installWarning(message?: string): string | undefined {
  return Object.values(warnings).find(text => text === message)
}

// reg.exe output follows the system code page. Compare the entire value, never
// the query exit code (a successful lookup alone does not establish a match).
export function matchesInstallLocation(output: Buffer, directory: string): boolean {
  for (const encoding of ['utf-8', 'gb18030', 'windows-1252']) {
    try {
      const value = /^[ \t]*InstallLocation[ \t]+REG_SZ[ \t]+([^\r\n]+)$/im.exec(
        new TextDecoder(encoding, { fatal: true }).decode(output))?.[1]
      if (value && win32.isAbsolute(value) && win32.resolve(value).toLowerCase() === win32.resolve(directory).toLowerCase()) return true
    } catch { /* Try the next supported code page. */ }
  }
  return false
}

async function registered(directory: string): Promise<boolean> {
  const root = process.env.SystemRoot
  if (!root || !isAbsolute(root)) return false
  const result = await promisify(execFile)(join(root, 'System32', 'reg.exe'),
    ['query', installKey, '/v', 'InstallLocation', '/reg:64'],
    { windowsHide: true, timeout: 5000, maxBuffer: 32768, encoding: 'buffer' })
  return matchesInstallLocation(result.stdout, directory)
}

// Mirror the NSIS repair boundary before stopping any running work. NSIS
// independently rechecks ownership and writability at replacement time.
export async function checkInstallLocation(directory = dirname(process.execPath), check = registered,
  freeBytes = async (path: string) => { const fs = await statfs(path); return fs.bavail * fs.bsize }): Promise<void> {
  if (directory.length > 180) throw new Error(warnings.path)
  if (!await check(directory).catch(() => false)) throw new Error(warnings.registration)
  try {
    if (!(await lstat(directory)).isDirectory()) throw new Error()
    let missing = 0
    for (const name of coreFiles) {
      try {
        if (!(await lstat(join(directory, name))).isFile()) throw new Error()
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'ENOENT' || ++missing > 1) throw error
      }
    }
  } catch { throw new Error(warnings.files) }
  if (await freeBytes(directory).catch(() => Infinity) < 2 * 1024 ** 3) throw new Error(warnings.space)
  try {
    const probe = await mkdtemp(join(dirname(directory), '.maimi-check-'))
    await rmdir(probe)
  } catch { throw new Error(warnings.write) }
}

// Pinned electron-updater 6.8.9 cache. Keep download, signature and feed validation
// in the updater. Its NSIS handoff can request elevation on launch failure.
type PendingUpdate = {
  file: string | null
  packageFile: string | null
  cacheDirForPendingUpdate: string
  downloadedFileInfo: { fileName: string; sha512: string; isAdminRightsRequired?: boolean } | null
}

export class InvalidPendingUpdateError extends Error {
  constructor() { super('更新包校验失败。请重新检查更新或联系公司 IT。') }
}

// Invalidate only the in-process reference. On the next download, the pinned
// updater must validate the disk cache again rather than just check existence.
export function invalidatePendingUpdate(owner: unknown): void {
  const pending = (owner as { downloadedUpdateHelper?: object }).downloadedUpdateHelper
  if (pending) Object.assign(pending, {
    _file: null, _packageFile: null, _downloadedFileInfo: null, fileInfo: null, versionInfo: null,
  })
}

export async function installPerUser(
  owner: unknown, version: string, expected: string | undefined,
  launch: typeof spawn = spawn,
): Promise<void> {
  const pending = (owner as { downloadedUpdateHelper?: PendingUpdate }).downloadedUpdateHelper
  const info = pending?.downloadedFileInfo
  const name = 'Maimi-Setup-' + version + '-x64.exe'
  const invalid = () => new InvalidPendingUpdateError()
  if (info?.isAdminRightsRequired) throw new Error('此更新需要管理员部署，请联系公司 IT。')
  if (!pending?.file || !info || pending.packageFile != null ||
    !/^\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?$/.test(version) ||
    !expected || info.sha512 !== expected || info.fileName !== name ||
    !pending.cacheDirForPendingUpdate || !isAbsolute(pending.cacheDirForPendingUpdate) ||
    pending.file !== join(pending.cacheDirForPendingUpdate, name)) throw invalid()
  const installer = pending.file
  try {
    const before = await lstat(installer)
    if (!before.isFile() || before.size === 0) throw invalid()
    const hash = createHash('sha512')
    for await (const block of createReadStream(installer)) hash.update(block)
    const after = await lstat(installer)
    if (hash.digest('base64') !== expected || !after.isFile() || before.ino !== after.ino ||
        before.size !== after.size || before.mtimeMs !== after.mtimeMs ||
        pending.file !== installer || pending.downloadedFileInfo !== info) throw invalid()
  } catch { throw invalid() }
  try {
    const child = launch(installer, ['--updated', '/S', '--force-run'], {
      detached: true, stdio: 'ignore', shell: false, windowsHide: true,
    })
    await once(child, 'spawn')
    child.unref()
  } catch (error) {
    const code = (error as NodeJS.ErrnoException)?.code
    if (code === 'ENOENT') throw invalid()
    if (code === 'EACCES' || code === 'EPERM' || code === 'UNKNOWN') {
      throw new Error('当前账号无法启动更新程序。请联系公司 IT 确认安装权限。')
    }
    throw new Error('更新程序未能启动，请重新检查更新。')
  }
}
