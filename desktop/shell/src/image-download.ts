import { lookup, type LookupAddress } from 'node:dns'
import { get } from 'node:https'
import type { IncomingMessage } from 'node:http'
import { isIP } from 'node:net'
import { isLocalAddress, isPublicAddress } from './address-policy.ts'

export function imageSource(value: string, hostUrl?: string): URL {
  const url = new URL(value)
  const hostname = url.hostname.replace(/^\[|\]$/g, '').replace(/\.+$/, '')
  if (url.protocol !== 'https:' || url.username || url.password || isLocalAddress(hostname)
    || (isIP(hostname) && !isPublicAddress(hostname))
    || (hostUrl && hostname === new URL(hostUrl).hostname.replace(/\.+$/, ''))) throw new Error('Invalid image URL')
  return url
}

export function imageAddress(records: LookupAddress[]): LookupAddress {
  if (!records.length || records.some(item => !isPublicAddress(item.address) || isIP(item.address) !== item.family)) {
    throw new Error('Image address unavailable')
  }
  return records.find(item => item.family === 4) ?? records[0]!
}

// The socket uses the checked answer directly. TLS and Host retain the original name.
function connect(url: URL, signal: AbortSignal): Promise<IncomingMessage> {
  return new Promise((resolve, reject) => {
    get(url, {
      signal, agent: false, autoSelectFamily: false, rejectUnauthorized: true,
      headers: { Accept: 'image/png,image/jpeg,image/webp,image/gif,image/bmp', 'Accept-Encoding': 'identity' },
      lookup(hostname, _options, done) {
        lookup(hostname, { all: true }, (error, records) => {
          if (error) { done(error, '', 0); return }
          let selected: LookupAddress
          try { selected = imageAddress(records) }
          catch { done(new Error('Image address unavailable'), '', 0); return }
          done(null, selected.address, selected.family)
        })
      },
    }, resolve).once('error', reject)
  })
}

export function matchesImageType(bytes: Buffer, type: string): boolean {
  switch (type) {
    case 'image/png': return bytes.subarray(0, 8).toString('hex') === '89504e470d0a1a0a'
    case 'image/jpeg': return bytes.subarray(0, 3).toString('hex') === 'ffd8ff'
    case 'image/gif': return ['GIF87a', 'GIF89a'].includes(bytes.toString('latin1', 0, 6))
    case 'image/webp': return bytes.toString('latin1', 0, 4) === 'RIFF' && bytes.toString('latin1', 8, 12) === 'WEBP'
    case 'image/bmp': return bytes.toString('latin1', 0, 2) === 'BM'
    default: return false
  }
}

export async function readClipboardImage(value: string, host: string | undefined, maxBytes: number, signal: AbortSignal) {
  let url = imageSource(value, host)
  for (let redirects = 0; ; redirects++) {
    signal.throwIfAborted()
    const response = await connect(url, signal)
    try {
      if ([301, 302, 303, 307, 308].includes(response.statusCode ?? 0)) {
        const location = response.headers.location
        if (redirects >= 5 || !location) throw new Error('Invalid image redirect')
        url = imageSource(new URL(location, url).href, host)
        continue
      }
      const mediaType = response.headers['content-type']?.split(';')[0]?.trim().toLowerCase() ?? ''
      if (response.statusCode !== 200 || !/^image\/(png|jpeg|webp|gif|bmp)$/.test(mediaType)) throw new Error('Image format unavailable')
      const chunks: Buffer[] = []
      let size = 0
      if (Number(response.headers['content-length']) > maxBytes) throw new Error('Image too large')
      for await (const part of response) {
        size += part.length
        if (size > maxBytes) throw new Error('Image too large')
        chunks.push(part)
      }
      signal.throwIfAborted()
      const buffer = Buffer.concat(chunks, size)
      if (!response.complete || !matchesImageType(buffer, mediaType)) throw new Error('Image format unavailable')
      return { bytes: new Uint8Array(buffer.buffer, buffer.byteOffset, buffer.byteLength), mediaType }
    } finally { response.destroy() }
  }
}

/** Unrecognized file types require the same explicit confirmation as Save As. */
export function needsSaveDialog(name: string): boolean {
  return !/\.(?:txt|md|csv|tsv|json|pdf|docx|xlsx|pptx|png|jpg|jpeg|gif|webp|bmp|mp3|mp4|wav|webm)$/i.test(name)
    || /[\p{Cf}/\\:]/u.test(name)
}
