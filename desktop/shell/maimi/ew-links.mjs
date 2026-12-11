const prefix = '/v1/connectors/ew/';
const idPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** Only employee GET pages on this installation can be offered as EW browser actions. */
export function ewPageLink(raw, gatewayOrigin, expected) {
  if (typeof raw !== 'string' || typeof gatewayOrigin !== 'string' || /[\\\s?#%]/.test(raw)) return null;
  const url = URL.parse(raw);
  if (!url || url.protocol !== 'https:' || url.origin !== gatewayOrigin || url.username || url.password ||
      raw !== url.href || !url.pathname.startsWith(prefix)) return null;
  const suffix = url.pathname.slice(prefix.length);
  if (expected !== undefined && suffix !== expected) return null;
  if (suffix === 'credentials' || suffix === 'reviews') return url.href;
  return suffix.startsWith('review/') && idPattern.test(suffix.slice(7)) ? url.href : null;
}

export function isEwPagePath(url) {
  return url.pathname.startsWith(prefix);
}
