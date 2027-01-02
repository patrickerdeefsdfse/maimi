import {createHash} from 'node:crypto'
import {extname, join} from 'node:path'

export class DownloadPathTooLong extends Error {}

// A generic transport type is not evidence that an archive or Office file
// is binary data without a usable suffix. This does not enable direct saving.
export function keepOpaqueSuffix(name: string): boolean {
  return /\.(?:zip|7z|rar|tar|gz|bz2|xz|doc|xls|ppt|wps|et|dps|odt|ods|odp|rtf)$/i.test(name)
    && !/[\p{Cf}/\\:\u0000-\u001f\u007f]/u.test(name)
}

const WINDOWS_RESERVED = /^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$/iu

/** Leave room for Chromium's intermediate .crdownload and duplicate suffixes.
 * Input has already been cleaned by DSH. Never shorten a name to a device name. */
export function downloadLeaf(directory: string, name: string, index: number, windows = process.platform === 'win32'): string {
  const ext = extname(name)
  const duplicate = index ? ' (' + index + ')' : ''
  let stem = name.slice(0, name.length - ext.length)
  if (windows && WINDOWS_RESERVED.test(stem.split('.', 1)[0] ?? '')) stem = '_' + stem
  const suffix = duplicate + ext
  const maxUnits = windows ? 259 - directory.length - 1 - 16 : Infinity
  const fits = (s: string) => windows ? s.length <= maxUnits : Buffer.byteLength(s) <= 239
  if (fits(stem + suffix)) return stem + suffix
  const tag = '~' + createHash('sha256').update(name).digest('hex').slice(0, 10) + suffix
  if (!fits(tag)) throw new DownloadPathTooLong('下载目录路径过长，请使用“另存为”选择较短的目录。')
  let text = ''
  for (const char of stem) {
    if (!fits(text + char + tag)) break
    text += char
  }
  const candidate = text + tag
  if (windows && WINDOWS_RESERVED.test(candidate.split('.', 1)[0] ?? '')) return '_' + candidate
  return candidate
}

/** A Save As suggestion is never used for a direct write. Drop the directory
 * before shortening the type. Never offer a truncated extension as a new type. */
export function saveDialogPath(directory: string, name: string, windows = process.platform === 'win32'): string {
  if (!name || /[<>:"/\\|?*\p{Cf}\u0000-\u001f\u007f]|[. ]$/u.test(name)) return '下载文件.bin'
  if (directory && (!windows || directory.length < 210)) {
    try { return join(directory, downloadLeaf(directory, name, 0, windows)) }
    catch (error) { if (!(error instanceof DownloadPathTooLong)) throw error }
  }
  try { return downloadLeaf('', name, 0, windows) }
  catch (error) {
    if (!(error instanceof DownloadPathTooLong)) throw error
    return '下载文件.bin'
  }
}
