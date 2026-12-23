import { randomUUID } from 'node:crypto'
import { lstat, open, readFile, rename, unlink } from 'node:fs/promises'

async function marker(path: string): Promise<number | undefined> {
  try {
    const file = await lstat(path)
    if (!file.isFile() || file.isSymbolicLink()) throw new Error('Invalid close preference')
    return file.size
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return undefined
    throw error
  }
}

export async function readClosePreference(path: string): Promise<boolean> {
  try {
    const size = await marker(path)
    return size !== undefined && size <= 16 && (await readFile(path, 'utf8')).trim() === 'exit'
  } catch { return false }
}

export async function saveClosePreference(path: string, enabled: boolean): Promise<void> {
  const size = await marker(path)
  if (!enabled) {
    if (size === undefined) return
    try { await unlink(path) }
    catch (error) { if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error }
    return
  }
  const temporary = path + '.' + randomUUID() + '.tmp'
  const file = await open(temporary, 'wx', 0o600)
  try {
    try { await file.writeFile('exit') } finally { await file.close() }
    await rename(temporary, path)
  } catch (error) {
    await unlink(temporary).catch(() => {})
    throw error
  }
}
