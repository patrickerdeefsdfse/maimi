/** Trusted-window Chromium downloads and clipboard fallback reads. */
import { app, ipcMain, session } from 'electron'
import type { BrowserWindow, IpcMainInvokeEvent } from 'electron'
import { closeSync, fstatSync, lstatSync, openSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { DownloadPathTooLong, downloadLeaf, keepOpaqueSuffix, saveDialogPath } from './download-leaf.ts'
import { resolveDragFileName } from '@deepseek-ai/dsh-util-file-drag'
import { randomUUID } from 'node:crypto'
import type { FileSaveResult } from '@deepseek-ai/dsh-client-ui-file-actions/types'
import { DESKTOP_IPC } from './ipc.ts'
import { needsSaveDialog, readClipboardImage } from './image-download.ts'
import { resolveDurationMs } from './duration-env.ts'

class InterruptedDownload extends Error {}

/** @param value - untrusted IPC input. @returns captured URL and destination policy. */
function saveRequest(value: unknown): { url: URL; name?: string; mediaType?: string; mode: 'download' | 'saveAs' } {
  if (typeof value !== 'object' || value === null
    || !('url' in value) || typeof value.url !== 'string'
    || ('name' in value && typeof value.name !== 'string')
    || ('mediaType' in value && typeof value.mediaType !== 'string')
    || !('mode' in value) || (value.mode !== 'download' && value.mode !== 'saveAs')) throw new Error('Invalid file save request')
  const url = new URL(value.url)
  if (!['https:', 'http:', 'blob:', 'data:'].includes(url.protocol) || url.username || url.password) throw new Error('Unsupported file source')
  return { url, mode: value.mode,
    ...'name' in value ? { name: value.name as string } : {},
    ...'mediaType' in value ? { mediaType: value.mediaType as string } : {},
  }
}

/**
 * Install trusted-window original-file operations.
 * @param assertOwner - rejects shell pages, subframes, and unowned windows.
 * @param hostUrl - current application Host excluded from image reads.
 * @param offerSaveAs - true for one explicit retry, false on cancel, undefined if no prompt was available.
 */
export function installFileActions(
  assertOwner: (event: IpcMainInvokeEvent) => BrowserWindow, hostUrl: () => string | undefined = () => undefined,
  offerSaveAs?: (owner: BrowserWindow, message: string) => Promise<boolean | undefined>,
): void {
  const timeoutMs = resolveDurationMs(process.env, 'DSH_DESKTOP_IMAGE_READ_TIMEOUT_MS', 30_000)
  const maxBytes = Number(process.env.DSH_DESKTOP_IMAGE_READ_MAX_BYTES ?? 64 * 1024 * 1024)
  if (!Number.isSafeInteger(maxBytes) || maxBytes < 1) throw new Error('DSH_DESKTOP_IMAGE_READ_MAX_BYTES must be a positive integer')
  const pending = new Map<string, {
    event: IpcMainInvokeEvent
    owner: BrowserWindow
    request: ReturnType<typeof saveRequest>
    finish: (result: FileSaveResult | Error) => void
    started: () => void
    item?: Electron.DownloadItem
  }>()
  session.defaultSession.on('will-download', (_event, item, contents) => {
    const url = item.getURLChain()[0]
    if (url === undefined || !new URL(url).hash.startsWith('#dsh-download=')) return
    const entry = pending.get(url)
    if (entry === undefined || entry.item || entry.owner.webContents !== contents) { item.cancel(); return }
    entry.item = item
    entry.started()
    let reserved: {path:string, ino:bigint, dev:bigint} | undefined
    const discardPlaceholder = (): void => {
      if (!reserved) return
      try {
        const st = lstatSync(reserved.path, {bigint:true, throwIfNoEntry:false})
        if (st?.isFile() && st.ino === reserved.ino && st.dev === reserved.dev && st.size === 0n && st.nlink === 1n)
          rmSync(reserved.path, {force:true})
      } catch { /* Antivirus/indexer lock on a 0-byte placeholder must not suppress user recovery UI. */ }
    }
    try {
      assertOwner(entry.event)
      // An opaque transport MIME says nothing about the underlying file type.
      // Keep the proposed safe suffix, but still require explicit Save As confirmation.
      const actual = item.getMimeType().split(';')[0]?.trim().toLowerCase()
      const generic = actual === 'application/octet-stream'
      const suggested = entry.request.name ?? item.getFilename()
      const name = resolveDragFileName({
        name: suggested,
        mediaType: generic && (!needsSaveDialog(suggested) || keepOpaqueSuffix(suggested)) ? '' : actual || entry.request.mediaType || '',
      })
      let folder = ''
      try { folder = app.getPath('downloads') } catch { /* Let the employee choose a folder. */ }
      if (folder && entry.request.mode === 'download' && !generic && !needsSaveDialog(name)) {
        for (let index = 0; index < 1000; index++) {
          try {
            const destination = join(folder, downloadLeaf(folder, name, index))
            const fd = openSync(destination, 'wx')
            try {
              const {ino, dev} = fstatSync(fd,{bigint:true})
              reserved = {path:destination, ino, dev}
            } finally { closeSync(fd) }
            break
          } catch (error) {
            const code = (error as NodeJS.ErrnoException).code
            if (code === 'EEXIST') continue
            if (!reserved && (error instanceof DownloadPathTooLong ||
                ['ENAMETOOLONG','ENOENT','ENOTDIR','EACCES','EPERM','EROFS','ENOSPC'].includes(code ?? ''))) break
            throw error
          }
        }
        if (!reserved) folder = ''
      }
      if (reserved) item.setSavePath(reserved.path)
      else item.setSaveDialogOptions({
        defaultPath: saveDialogPath(folder, name),
        ...(!folder ? { title: '下载目录不可用，请选择其他位置另存为' } : {}),
        properties: ['showOverwriteConfirmation', 'createDirectory'],
      })
      item.once('done', (_event, state) => {
        try {
          if (state !== 'completed') {
            discardPlaceholder()
            entry.finish(state === 'cancelled' ? { status: 'cancelled' } : new InterruptedDownload('下载中断，请检查网络、磁盘空间和保存位置。'))
            return
          }
          if (!pending.has(url)) return
          assertOwner(entry.event)
          entry.finish({ status: 'saved', path: item.getSavePath() })
        } catch (error) { entry.finish(error instanceof Error ? error : new Error('File download unavailable')) }
      })
    } catch (error) {
      item.cancel()
      try { discardPlaceholder() }
      catch (cleanupError) {
        entry.finish(new AggregateError([error, cleanupError], 'File download failed and its partial file could not be removed'))
        return
      }
      entry.finish(error instanceof Error ? error : new Error('File download unavailable'))
    }
  })
  const downloadTimeoutMs = resolveDurationMs(process.env, 'DSH_DESKTOP_FILE_DOWNLOAD_TIMEOUT_MS', 300_000)
  const transfer = (event: IpcMainInvokeEvent, request: ReturnType<typeof saveRequest>): Promise<FileSaveResult> => {
    const owner = assertOwner(event)
    // Fragments do not change the fetched resource; each native request has its own completion identity.
    request.url.hash = `dsh-download=${randomUUID()}`
    const url = request.url.href
    return new Promise((resolve, reject) => {
      const contents = owner.webContents
      const finish = (result: FileSaveResult | Error): void => {
        const pendingItem = pending.get(url)?.item
        if (!pending.delete(url)) return
        pendingItem?.removeListener('updated', progress)
        clearTimeout(timer)
        owner.removeListener('closed', cancel)
        contents.removeListener('did-start-navigation', navigate)
        if (result instanceof Error) reject(result)
        else resolve(result)
      }
      const cancel = (): void => {
        const item = pending.get(url)?.item
        finish({ status: 'cancelled' })
        item?.cancel()
      }
      const navigate = (_event: Electron.Event, _url: string, inPlace: boolean, mainFrame: boolean): void => {
        if (mainFrame && !inPlace) cancel()
      }
      // An active transfer may legitimately exceed the connection timeout.
      // Reset the idle deadline only on byte progress. A paused transfer or an
      // unanswered native Save As dialog is waiting for the employee.
      let received = 0
      const progress = (): void => {
        const item = pending.get(url)?.item
        if (!item) return
        const n = item.getReceivedBytes()
        if (n > received) { received = n; timer.refresh() }
      }
      const timer = setTimeout(() => {
        const item = pending.get(url)?.item
        if (item && (item.isPaused() || !item.getSavePath())) { timer.refresh(); return }
        if (item && item.getReceivedBytes() > received) { progress(); return }
        finish(new InterruptedDownload('下载超时，请检查网络连接。'))
        item?.cancel()
      }, downloadTimeoutMs)
      pending.set(url, { event, owner, request, finish, started: () => { timer.refresh(); pending.get(url)?.item?.on('updated', progress) } })
      owner.once('closed', cancel)
      contents.on('did-start-navigation', navigate)
      try { contents.downloadURL(url) }
      catch { finish(new InterruptedDownload('未能开始下载，请确认原文件仍可访问。')) }
    })
  }
  ipcMain.handle(DESKTOP_IPC.fileSave, async (event, value: unknown): Promise<FileSaveResult> => {
    const owner = assertOwner(event)
    const request = saveRequest(value)
    try { return await transfer(event, request) }
    catch (error) {
      // DSH keeps the original blob alive until this call settles. Never
      // replay automatically, or use an old document's request after navigation.
      if (!(error instanceof InterruptedDownload) || !offerSaveAs || assertOwner(event) !== owner) throw error
      let left = false
      const contents = owner.webContents
      const navigate = (_event: Electron.Event, _url: string, inPlace: boolean, mainFrame: boolean): void => {
        if (mainFrame && !inPlace) left = true
      }
      contents.on('did-start-navigation', navigate)
      try {
        const retry = await offerSaveAs(owner, error.message)
        if (retry === undefined) throw error
        if (!retry || left) return { status: 'cancelled' }
        if (assertOwner(event) !== owner) throw new Error('File download unavailable')
        return transfer(event, { ...request, mode: 'saveAs' })
      } finally { contents.removeListener('did-start-navigation', navigate) }
    }
  })
  ipcMain.handle(DESKTOP_IPC.clipboardImageRead, async (event, value: unknown) => {
    const owner = assertOwner(event)
    if (typeof value !== 'string') throw new Error('Invalid image URL')
    const contents = owner.webContents
    const lifetime = new AbortController()
    const abort = (): void => { lifetime.abort() }
    owner.once('closed', abort)
    const navigate = (_event: Electron.Event, _url: string, inPlace: boolean, mainFrame: boolean): void => {
      if (mainFrame && !inPlace) abort()
    }
    contents.on('did-start-navigation', navigate)
    try {
      const signal = AbortSignal.any([lifetime.signal, AbortSignal.timeout(timeoutMs)])
      const image = await readClipboardImage(value, hostUrl(), maxBytes, signal)
      assertOwner(event)
      signal.throwIfAborted()
      return image
    } finally {
      owner.removeListener('closed', abort)
      contents.removeListener('did-start-navigation', navigate)
    }
  })
}
