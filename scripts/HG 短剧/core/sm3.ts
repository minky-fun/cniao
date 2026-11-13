import { Buffer } from "node:buffer"

/** 计算单集 Argus 使用的 SM3 摘要。 */
export function sm3(input: ArrayLike<number>): Buffer {
  /** 将 32 位字循环左移。 */
  const rotate = (word: number, bits: number): number => {
    bits &= 31
    return ((word << bits) | (word >>> ((32 - bits) & 31))) >>> 0
  }
  /** 将 32 位字写入网络字节序。 */
  const writeBig = (bytes: Buffer, value: number, offset: number): void => {
    new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength).setUint32(offset, value)
  }

  const padded = Buffer.alloc(Math.ceil((input.length + 9) / 64) * 64)
  padded.set(input)
  padded[input.length] = 0x80
  writeBig(padded, Math.floor(input.length / 0x20000000), padded.length - 8)
  writeBig(padded, (input.length * 8) >>> 0, padded.length - 4)
  const state = [0x7380166f, 0x4914b2b9, 0x172442d7, 0xda8a0600,
    0xa96f30bc, 0x163138aa, 0xe38dee4d, 0xb0fb0e4e]
  const words = new Uint32Array(68)
  for (let offset = 0; offset < padded.length; offset += 64) {
    for (let j = 0; j < 16; j++) words[j] = padded.readUInt32BE(offset + j * 4)
    for (let j = 16; j < 68; j++) {
      const x = words[j - 16] ^ words[j - 9] ^ rotate(words[j - 3], 15)
      words[j] = x ^ rotate(x, 15) ^ rotate(x, 23) ^ rotate(words[j - 13], 7) ^ words[j - 6]
    }
    let [a, b, c, d, e, f, g, h] = state
    for (let j = 0; j < 64; j++) {
      const first = j < 16 ? a ^ b ^ c : (a & b) | (a & c) | (b & c)
      const second = j < 16 ? e ^ f ^ g : (e & f) | (~e & g)
      const s1 = rotate((rotate(a, 12) + e + rotate(j < 16 ? 0x79cc4519 : 0x7a879d8a, j)) >>> 0, 7)
      const t1 = (first + d + (s1 ^ rotate(a, 12)) + (words[j] ^ words[j + 4])) >>> 0
      const t2 = (second + h + s1 + words[j]) >>> 0
      d = c; c = rotate(b, 9); b = a; a = t1
      h = g; g = rotate(f, 19); f = e
      e = (t2 ^ rotate(t2, 9) ^ rotate(t2, 17)) >>> 0
    }
    for (const [j, value] of [a, b, c, d, e, f, g, h].entries()) state[j] = (state[j] ^ value) >>> 0
  }
  const output = Buffer.alloc(32)
  for (let j = 0; j < 8; j++) writeBig(output, state[j], j * 4)
  return output
}
