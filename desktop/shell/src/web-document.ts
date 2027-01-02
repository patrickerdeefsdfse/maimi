/** Local Web document and authenticated HTTP forwarding for the application window. */
import { readFile } from 'node:fs/promises'
import { createHash } from 'node:crypto'
import { extname, resolve, sep } from 'node:path'

const MIME: Readonly<Record<string, string>> = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml', '.json': 'application/json',
  '.woff2': 'font/woff2', '.png': 'image/png', '.webp': 'image/webp', '.ico': 'image/x-icon',
  '.mjs': 'text/javascript; charset=utf-8', '.wasm': 'application/wasm', '.webmanifest': 'application/manifest+json',
}
const BOOT_SOURCE = 'globalThis.__DSH_BOOT_READY__ = Promise.withResolvers()'
const BOOT = '<script>' + BOOT_SOURCE + '</script>'
const BOOT_HASH = createHash('sha256').update(BOOT_SOURCE).digest('base64')
const MAIMI_PALETTE = '<link rel="stylesheet" href="/maimi-light.css">'
const MAIMI_WORKSPACE = '<link rel="stylesheet" href="/maimi-shell.css"><link rel="stylesheet" href="/maimi-home.css">'

function applicationPolicy(hostUrl: string | undefined, injections: readonly unknown[]): string {
  const host = hostUrl ? new URL(hostUrl) : undefined
  const stream = host?.hostname === '127.0.0.1' && host.port && ['http:', 'https:'].includes(host.protocol)
    ? ' ' + host.origin + ' ' + host.origin.replace(/^http/, 'ws') : ''
  // The local Host passes startup scripts to the renderer over the boot IPC.
  // Allow those exact script texts only, never inline HTML or script URLs.
  const hashes = new Set([BOOT_HASH])
  for (const item of injections) {
    if (typeof item !== 'object' || item === null || !('kind' in item) || item.kind !== 'script'
        || !('text' in item) || typeof item.text !== 'string') continue
    hashes.add(createHash('sha256').update(item.text).digest('base64'))
  }
  const bootScripts = Array.from(hashes, hash => "'sha256-" + hash + "'").join(' ')
  return [
    "default-src 'self'", "base-uri 'none'", "object-src 'none'", "frame-ancestors 'none'",
    // The shipped DSH UI constructs its expression evaluator with new Function
    // during module initialization. Keep scripts local and hash the bootstrap.
    "script-src 'self' " + bootScripts + " 'unsafe-eval'", "style-src 'self' 'unsafe-inline'",
    "connect-src 'self' https: blob: data:" + stream, "worker-src 'self' blob:",
    "img-src 'self' https: data: blob:", "media-src 'self' https: blob: data:",
    "font-src 'self' data: blob:", "frame-src 'self' https: blob: data:", "form-action 'self'",
  ].join('; ')
}

/**
 * Read an application-owned static asset; the index waits for asynchronous Host injections.
 * @param request - Local application request.
 * @param root - Packaged Web dist directory.
 * @param hostUrl - The workspace's local Host URL, once available.
 * @param injections - Startup records provided by that same Host.
 * @returns Static response, or a missing/invalid path response.
 */
export async function serveWebDocument(request: Request, root: string, hostUrl?: string, injections: readonly unknown[] = []): Promise<Response> {
  const headers = new Headers({ 'x-content-type-options': 'nosniff', 'referrer-policy': 'no-referrer' })
  const failure = (status: number): Response => new Response(null, { status, headers })
  if (!['GET', 'HEAD'].includes(request.method)) return failure(405)
  const url = new URL(request.url)
  let pathname: string
  try { pathname = decodeURIComponent(url.pathname) } catch { return failure(400) }
  if (/[\0\\:]/.test(pathname)) return failure(400)
  const target = resolve(root, '.' + (pathname === '/' ? '/index.html' : pathname))
  const directory = resolve(root)
  if (!target.startsWith(directory + sep)) return failure(403)
  let body: Buffer
  try { body = await readFile(target) } catch (error) {
    const code = (error as NodeJS.ErrnoException).code
    if (['ENOENT', 'ENOTDIR', 'EISDIR'].includes(code ?? '')) return failure(404)
    if (code === 'EPERM' || code === 'EACCES') return failure(403)
    if (code === 'ENAMETOOLONG') return failure(414)
    throw error
  }
  let html: string | undefined
  if (pathname === '/' || pathname === '/index.html') {
    // Only the app-owned HTML shell is branded here. Never transform chat,
    // model requests or forwarded third-party documents.
    html = body.toString().replace('<head>', '<head>' + BOOT)
      .replace('<title>DeepSeek Harness</title>', '<title>麦格米特 MEGMEET</title>')
      .replace(/<link rel="(?:icon|apple-touch-icon|manifest)"[^>]*>/gu, '')
      .replace('<meta name="apple-mobile-web-app-title" content="DSH" />', '')
      .replace('</head>', '<link rel="icon" href="/maimi-icon.png">' + MAIMI_PALETTE + MAIMI_WORKSPACE + '</head>')
  } else if (url.hostname === 'shell' && ['/update-dialog.html', '/mandatory-update.html'].includes(pathname)) {
    html = body.toString().replace('</head>', MAIMI_PALETTE + '</head>')
  }
  const extension = extname(target).toLowerCase()
  headers.set('content-type', MIME[extension] ?? 'application/octet-stream')
  // The standalone shell can navigate before any local Host exists. Its boot
  // scripts cannot be identified until that Host replies. Company workspaces
  // navigate only after startup has supplied the Host and injections together.
  if (url.hostname === 'app' && extension === '.html' && hostUrl !== undefined) {
    headers.set('content-security-policy', applicationPolicy(hostUrl, injections))
  }
  return new Response(request.method === 'HEAD' ? null : html ?? new Uint8Array(body), { headers })
}

/**
 * Exchange the Host launch URL for an authority-bound browser cookie.
 * @param url - Authenticated URL reported by the owned Host process.
 * @returns Cookie header for requests forwarded to that Host.
 */
export async function authenticateWebHost(url: string): Promise<string> {
  const response = await fetch(url, { redirect: 'manual' })
  const cookie = response.headers.get('set-cookie')
  await response.body?.cancel()
  if (response.status !== 303 || cookie === null) throw new Error('Desktop Host authentication failed')
  const end = cookie.indexOf(';')
  return end < 0 ? cookie : cookie.slice(0, end)
}

/** Cookie store operations used to remove legacy Host authentication cookies. */
export interface HostCookieStore {
  get(filter: { url: string }): Promise<readonly { readonly name: string }[]>
  remove(url: string, name: string): Promise<void>
}

/**
 * Remove every `dsh-auth-*` cookie that earlier releases left in a cookie store for the Host's hostname.
 * Cookies ignore ports, so cookies from earlier random-port Hosts would otherwise travel with every
 * request to that hostname until they expire.
 * @param cookies - Electron session cookie store.
 * @param url - Host URL; cookies for its hostname on every port are removed.
 */
export async function removeLegacyHostCookies(cookies: HostCookieStore, url: string): Promise<void> {
  const origin = new URL(url).origin
  for (const { name } of await cookies.get({ url: origin })) {
    if (name.startsWith('dsh-auth-')) await cookies.remove(origin, name)
  }
}

/**
 * Response headers not relayed to the renderer. `set-cookie` would hand the
 * Host's authentication cookie to the page's cookie jar, which the shell owns
 * instead; the rest describe the Node `fetch` connection (its encoding, length,
 * and hop-by-hop transport), which Chromium never sees.
 */
const WITHHELD_RESPONSE_HEADERS = [
  'set-cookie',
  'content-encoding', 'content-length',
  'transfer-encoding', 'connection', 'keep-alive', 'te', 'trailer', 'upgrade', 'proxy-authenticate', 'proxy-authorization',
]

/** Host routes whose responses carry immutable cache headers keyed by a per-process revision. */
const PLUGIN_BUNDLE_PATH = /^\/plugins\//u

/**
 * Forward local application requests to its authenticated Host, preserving streaming and cancellation.
 * Plugin bundle responses lose their `cache-control` for `no-store`: the Host marks them immutable
 * under a revision that changes every launch, so Chromium's disk cache would only accumulate bundles
 * no later launch can reuse.
 * @param request - Request from the application origin.
 * @param host - Owned Host URL.
 * @param cookie - Host-issued authentication cookie.
 * @returns Host response without connection-level headers.
 */
function isAppOriginUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw)
    return parsed.protocol === 'dsh-app:' && parsed.host === 'app' && !parsed.username && !parsed.password
  } catch {
    return false
  }
}

export async function forwardWebRequest(request: Request, host: string, cookie: string): Promise<Response> {
  const source = new URL(request.url)
  const origin = request.headers.get('origin')
  if (origin !== null && origin !== 'dsh-app://app') return new Response(null, { status: 403 })
  const referer = request.headers.get('referer')
  if (referer !== null && !isAppOriginUrl(referer)) return new Response(null, { status: 403 })
  const fetchSite = request.headers.get('sec-fetch-site')
  if (fetchSite !== null && fetchSite !== 'same-origin') {
    const safeNonApiNone = fetchSite === 'none'
      && (request.method === 'GET' || request.method === 'HEAD')
      && !source.pathname.startsWith('/api/')
      && origin === null
      && referer === null
    if (!safeNonApiNone) return new Response(null, { status: 403 })
  }
  const target = new URL(host)
  target.pathname = source.pathname
  target.search = source.search
  const headers = new Headers(request.headers)
  for (const name of ['host', 'origin', 'cookie']) headers.delete(name)
  if (fetchSite !== null) headers.set('sec-fetch-site', 'same-origin')
  headers.set('cookie', cookie)
  const init = { method: request.method, headers, body: request.body, signal: request.signal, duplex: 'half', redirect: 'manual' as const }
  // A stale keep-alive socket can drop one of the many parallel static UI
  // loads. Recover once for immutable module assets only. Never replay API
  // requests, uploads, streams, cancellations or HTTP errors.
  const response = await fetch(target, init).catch((error: unknown) => {
    const code = (error as { cause?: { code?: string } })?.cause?.code
    if (request.method !== 'GET' || request.body !== null || request.signal.aborted
        || !/^\/plugins\/[^?]+\.(?:js|css|woff2|svg|png)$/u.test(source.pathname)
        || (code !== 'ECONNRESET' && code !== 'UND_ERR_SOCKET')) throw error
    return fetch(target, init)
  })
  const outgoing = new Headers(response.headers)
  for (const name of WITHHELD_RESPONSE_HEADERS) outgoing.delete(name)
  if (PLUGIN_BUNDLE_PATH.test(source.pathname)) outgoing.set('cache-control', 'no-store')
  return new Response(response.body, { status: response.status, headers: outgoing })
}
