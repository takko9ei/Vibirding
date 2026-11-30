export const requestIdHeader = 'X-Request-ID'

const uuid4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/u

export function isRequestId(value: unknown): value is string {
  return typeof value === 'string' && value.length === 36 && uuid4.test(value)
}

export function createUuid(): string {
  if (globalThis.crypto.randomUUID) return globalThis.crypto.randomUUID()
  // randomUUID requires a secure context, but getRandomValues also works over HTTP.
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-')
}
