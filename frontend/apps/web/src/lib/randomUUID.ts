// crypto.randomUUID는 보안 컨텍스트(HTTPS·localhost)에서만 있어 http://IP 운영 접속에서는 없다.
// getRandomValues(어디서나 있음)로 같은 v4 UUID를 만들어 채운다. HTTPS를 붙이면 이 파일은 할 일이 없어진다.
export function randomUUIDFallback(): `${string}-${string}-${string}-${string}-${string}` {
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6]! & 0x0f) | 0x40; // 버전 4
  b[8] = (b[8]! & 0x3f) | 0x80; // RFC 4122 변형
  const h = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

if (typeof crypto.randomUUID !== 'function') crypto.randomUUID = randomUUIDFallback;
