/** Microphone access belongs to the primary application frame and the operating system. */
import { systemPreferences, type Session, type WebContents } from 'electron'

function applicationFrame(url: string): boolean {
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'dsh-app:' && parsed.host === 'app' && !parsed.username && !parsed.password
  } catch (_error) { return false /* Invalid frame URLs cannot request microphone access. */ }
}

/**
 * Grant only the primary application frame its copy, fullscreen and microphone permissions.
 * @param session - application's browser session.
 * @param primary - current primary window contents, absent while no window is open.
 */
export function installMicrophonePermissions(session: Pick<Session, 'setPermissionCheckHandler' | 'setPermissionRequestHandler'
  | 'setDevicePermissionHandler' | 'setDisplayMediaRequestHandler'>, primary: () => WebContents | undefined): void {
  const owns = (contents: WebContents | null, frame: boolean, origin: string): boolean =>
    frame === true && contents != null && contents === primary() && !contents.isDestroyed()
      && applicationFrame(origin) && applicationFrame(contents.getURL())
  const basic = (permission: string): boolean => permission === 'clipboard-sanitized-write' || permission === 'fullscreen'
  session.setDevicePermissionHandler(() => false)
  session.setDisplayMediaRequestHandler((_request, callback) => { callback({}) })
  session.setPermissionCheckHandler((contents, permission, origin, details) => {
    if (!owns(contents, details.isMainFrame, origin)) return false
    if (permission !== 'media') return basic(permission)
    return details.mediaType === 'audio'
      && (process.platform !== 'darwin' || systemPreferences.getMediaAccessStatus('microphone') === 'granted')
  })
  session.setPermissionRequestHandler((contents, permission, callback, details) => {
    const owner = (): boolean => owns(contents, details.isMainFrame, details.requestingUrl)
    if (!owner()) { callback(false); return }
    if (permission !== 'media') { callback(basic(permission)); return }
    const allowed = 'mediaTypes' in details && details.mediaTypes?.length === 1 && details.mediaTypes[0] === 'audio'
    if (!allowed) { callback(false); return }
    if (process.platform !== 'darwin') { callback(true); return }
    void systemPreferences.askForMediaAccess('microphone').then(granted => callback(granted && owner()), () => { callback(false) })
  })
}
