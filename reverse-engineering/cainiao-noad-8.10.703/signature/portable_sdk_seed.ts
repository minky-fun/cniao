/** Advance the verified 32-bit SDK state and derive its one-byte decode value. */
export function nextSdkDecodeByte(previous: number, random: number): {state: number; byte: number} {
  for (const value of [previous, random]) {
    if (!Number.isInteger(value) || value < 0 || value > 0xffffffff) throw new Error('SDK seed input outside uint32')
  }
  let state = ((previous & 1) === 0 ? Math.imul(previous, 5) + 7 : Math.imul(previous, 3) + 0x13) >>> 0
  if (state === 0xffffffff) state = 0
  return {state, byte: (((state + random) >>> 0) & 0x7f) + 0x3c}
}
