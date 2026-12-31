import {createHash} from 'node:crypto'
import {extname} from 'node:path'

/** Leave room for Chromium's intermediate .crdownload and duplicate suffixes.
 * Input has already been cleaned by DSH. Never shorten a name to a device name. */
export function downloadLeaf(directory: string, name: string, index: number, windows = process.platform === 'win32'): string {
  const ext = extname(name)
  const duplicate = index ? ' (' + index + ')' : ''
  const stem = name.slice(0, name.length - ext.length)
  const suffix = duplicate + ext
  const maxUnits = windows ? 259 - directory.length - 1 - 16 : Infinity
  const fits = (s: string) => windows ? s.length <= maxUnits : Buffer.byteLength(s) <= 239
  if (fits(stem + suffix)) return stem + suffix
  const tag = '~' + createHash('sha256').update(name).digest('hex').slice(0, 10) + suffix
  if (!fits(tag)) throw new Error('下载目录路径过长，请使用“另存为”选择较短的目录。')
  let text = ''
  for (const char of stem) {
    if (!fits(text + char + tag)) break
    text += char
  }
  return text + tag
}
