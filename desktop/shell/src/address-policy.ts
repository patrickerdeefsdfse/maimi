import { BlockList, isIP } from 'node:net'

function host(value: string): string {
  return value.toLowerCase().replace(/^\[|\]$/g, '').replace(/\.+$/, '')
}

const local = new BlockList()
local.addSubnet('0.0.0.0', 8)
local.addSubnet('127.0.0.0', 8)
local.addAddress('::', 'ipv6')
local.addAddress('::1', 'ipv6')

/** Sidebar sites may be on the company network, but never on this computer. */
export function isLocalAddress(input: string): boolean {
  const address = host(input)
  if (!address || address === 'localhost' || address.endsWith('.localhost')) return true
  const family = isIP(address)
  return family !== 0 && local.check(address, family === 6 ? 'ipv6' : 'ipv4')
}

const internal = new BlockList()
for (const [base, prefix] of [
  ['10.0.0.0', 8], ['100.64.0.0', 10], ['169.254.0.0', 16], ['172.16.0.0', 12],
  ['192.0.0.0', 24], ['192.0.2.0', 24], ['192.88.99.0', 24], ['192.168.0.0', 16],
  ['198.18.0.0', 15], ['198.51.100.0', 24], ['203.0.113.0', 24], ['224.0.0.0', 3],
] as const) internal.addSubnet(base, prefix)
internal.addSubnet('2001::', 23, 'ipv6')
internal.addSubnet('2001:db8::', 32, 'ipv6')
internal.addSubnet('2002::', 16, 'ipv6')
internal.addSubnet('3fff::', 20, 'ipv6')
const globalV6 = new BlockList()
globalV6.addSubnet('2000::', 3, 'ipv6')

/** The main-process clipboard fallback accepts only public unicast destinations. */
export function isPublicAddress(input: string): boolean {
  const address = host(input)
  if (isLocalAddress(address)) return false
  if (isIP(address) === 4) return !internal.check(address)
  return isIP(address) === 6 && globalV6.check(address, 'ipv6') && !internal.check(address, 'ipv6')
}
