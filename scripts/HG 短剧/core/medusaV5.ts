import { Buffer } from "node:buffer"
import { createHash, randomBytes } from "node:crypto"
import { gunzipSync } from "node:zlib"
import { Script } from "scripting"
import { f13Digest, parseSymbolTable } from "./f13vm"
import { sm3 } from "./sm3"

// Protocol constants recovered from desktop 1.2.21; these are not device credentials.
const SBOX = Buffer.from("53290fe9e51f316f90f74a7e034d367784ab49237cd0135cdc632c322fd3be0e2624a417ecd9151a7ff64f60730a87f9445ec6ada2f865d22b696c4188f24c0df37b75510b939f6bc2fe6883e68bc8c722181ba0bdb08c9871b50c9a16b46eea8eed20ba4b8a14e0fcf1468dbbef05a93e5a9d7dcf06898635c1fd99f5de287a80c594daaab19b6279fbd75070cb52eb2555c456e39e7839853874e2f0013ac0b64742d8ca10e4b79c955de8b843ce4ed464a6a72ed508091c92e7b3eedd1e1dd12afac321618fa3d65f9167c982f43d66a53c6a1997585b346dbf9672ff37cdbc073b2dae11453304df00815476b2a13fccdb30b957a8acafe127400248591238922563e36406d37a24100b7902a028044e218453c2a399199c9d13dc40c55ba67e502273850ebdc1a2e2188b8f2d9e3cb909b8c46a2a9f4a6dd93007eafa65b7b3a881aa908cc74f0ad76bbbb58617c37012ca05a469fd44e62eecf1e4272ce860c0ae5eadf99b20d8f0234174006f3f110d7657d01645d4eff8f71471cbfe1cb2f52648727bf3c9de55153e031b4d61757db63dbf7782eeafe9018a8891362fb14759ac32bab03b349aeb5a377c5156be4c8dfbe13a684bda39cf836697c894545fe0f2491acea9fc6252f4ff1e0fe72bd2df6e67a7f635e5bcc6d1a5dd951d89960887a18eb40c785cdb1f80ed42299333ab98cdd67f316cd54346585dccd759fb722789b08807cc0fda293f7e5e1819bb0353517020b31d3d00374952bea2c421e862040a9ec892a05b266b7a0d0cc316f483b81af39715657ffe32ad8de0c13077646035236ee5363e5f900e9a7cf850a81cd9960b6df73317226f99eaa6fff15cec34acb98246639b918ab2851466a7cdfc4ad1b52c2ae95a58d3734e47ddd5b7560193f644ef9c408b7dee39b4d6aabf4de761e3252d4c7ba3843187745d55e6a5db05d42b45caed43c0c5d0b64bfa9d94a4a9d8f2f0e1a108dcfd288fd2bc1fc7bd675412138169cb09249875ba3b68cfb11180afae104fc9789571c6dfce02413886796ae21e3c488cc21b9f423a066c2eabf98e2fdeeb5776e4f5d09a515ba58cbbab3e37b09fd4f6d9244df80512e84cd7956be301cf64f1429d58577cc241f3a2c655144f81aaf95a4e108da894b38970561ae9002619fbbac91fa922ed202bfc62cb08e0de2a7f3631435f8b47c8a3c563b4db4071ce74c46da6fa696a9e282d1e825d663b93bfd56c48dce1884bb10fccea063929f746443fd830a4232e53da21a1f2d1bdfebc3a02c10a1b8ad31d04fd616590d272ac737e98eb33af60528716bee78ec0ee8699031177277d9cff32542c67caf5f44591681335ae0e178f3409a7803db83892dde5b9b7f0c750e24aef077badd678a09b850b84ec1597e4963cb5e675df1c0d6fb618496ecd76c35c798325590c2fb27a5e", "hex")

export const SIGN_KEY = Buffer.from("b23c2a470a20d105dc3f8c4438f8272ed46d6c89ffdcdedd5108698d26e9489d", "hex")
export const MAGIC = Buffer.from("2d4b4fca49750d433fb5ae2c226dcc56", "hex")
let metasecImage: Uint8Array | undefined
let metasecSymbols: Map<number, bigint> | undefined

/** Join protocol buffers using byte views supported by Scripting's Buffer declarations. */
export function join(chunks: ArrayLike<number>[]): Buffer {
  const output = Buffer.alloc(chunks.reduce((sum, chunk) => sum + chunk.length, 0))
  let offset = 0
  for (const chunk of chunks) { output.set(chunk, offset); offset += chunk.length }
  return output
}

/** Write a big-endian word through the standard DataView interface. */
function writeBig(bytes: Buffer, value: number, offset: number): void {
  new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength).setUint32(offset, value)
}

/** Rotate a protocol word, including negative right rotations. */
function rotate(word: number, bits: number): number {
  bits &= 31
  return ((word << bits) | (word >>> ((32 - bits) & 31))) >>> 0
}

/** Encode a little-endian protocol word. */
export function little(word: number): Buffer {
  const result = Buffer.alloc(4)
  result.writeUInt32LE(word >>> 0, 0)
  return result
}

/** 判断当前查询串能否进入已验证的 F13 分支。 */
export function signatureBranch(queryHash: Buffer, bodyHash: Buffer, seconds: number): number {
  let result = 0x20230928
  for (const bytes of [queryHash, bodyHash, little(seconds)]) {
    for (let i = 0; i < bytes.length; i++) {
      result = (i & 1 ? ~((result >>> 7) ^ result ^ (bytes[i] | (result << 12)))
        : (result >>> 4) ^ result ^ (result << 6) ^ bytes[i]) >>> 0
    }
  }
  return result & 15
}

/** Append a protobuf varint without truncating millisecond values to 32 bits. */
function varint(output: number[], value: number): void {
  while (value > 127) {
    output.push((value & 127) | 128)
    value = Math.floor(value / 128)
  }
  output.push(value)
}

/** Encode the signed integer fields used by the desktop's protobuf schema. */
function integer(output: number[], field: number, value: number): void {
  varint(output, field * 8)
  varint(output, value < 0 ? -value * 2 - 1 : value * 2)
}

/** Encode a protobuf byte or UTF-8 string field. */
function blob(output: number[], field: number, value: Buffer | Uint8Array | string): void {
  const bytes = typeof value === "string" ? Buffer.from(value) : value
  if (!bytes.length) return
  varint(output, field * 8 + 2)
  varint(output, bytes.length)
  output.push(...bytes)
}

/** Serialize the device and environment fields observed in desktop 1.2.27. */
function protocol(seconds: number, random32: number, deviceId: string,
  queryHash: Buffer, f13: Uint8Array, environmentRandom: number, timeoutRandom: number): Buffer {
  const device: number[] = [], report: number[] = [], environment: number[] = [], count: number[] = [], root: number[] = []
  integer(device, 1, 1); integer(device, 2, 2)
  blob(device, 3, "8662"); blob(device, 4, deviceId)
  blob(device, 5, "Ai6svO3PyrwDOUSmO6ZcResxu"); blob(device, 6, "!noperm!")
  integer(device, 7, -888888); integer(device, 8, -888888)
  integer(device, 9, 3); integer(device, 10, -888888); blob(device, 11, "!notset!"); blob(device, 12, "Asia/Shanghai,8")
  blob(device, 13, "zh_CN"); integer(device, 14, 4)
  for (const [i, value] of [255.24993896484375, 35.58599090576172, 3.467449188232422,
    3.467449188232422, 255.1754913330078, 42.17544174194336].entries()) {
    varint(device, (16 + i) * 8 + 5)
    const bytes = Buffer.alloc(4)
    bytes.writeFloatLE(value, 0)
    device.push(...bytes)
  }
  blob(device, 22, "16"); integer(device, 23, 41); integer(device, 24, 36)
  for (let i = 25; i <= 28; i++) integer(device, i, 1728388016635 + (i === 28 ? 2 : 0))
  integer(device, 29, -1)
  for (const [i, text] of ["25053RT47C", "Redmi", "25053RT47C", "25053RT47C", "Xiaomi", "Redmi", "Redmi"].entries()) blob(device, 30 + i, text)
  integer(device, 38, 31)
  integer(report, 1, seconds); integer(report, 2, -2); integer(report, 4, 200)
  integer(environment, 1, environmentRandom); integer(environment, 2, 494471198)
  integer(environment, 3, 494471192); integer(environment, 5, 14)
  blob(environment, 6, "v04.10.03.04-bugfix"); integer(environment, 7, timeoutRandom)
  blob(environment, 8, "xiaomi_8662_64"); blob(environment, 12, Buffer.from(device))
  blob(environment, 13, Buffer.from(report)); blob(environment, 14, "7.4.3.32")
  integer(environment, 15, 1610); integer(environment, 16, 2)
  integer(environment, 17, 3310); integer(environment, 18, 3889278878)
  integer(environment, 19, seconds); integer(environment, 20, 285 * seconds + 1)
  integer(environment, 22, 1561828021); integer(environment, 23, 1561828021)
  integer(count, 1, 1074); integer(count, 2, 10)
  integer(count, 3, 1388734); integer(count, 5, random32)
  blob(root, 1, MAGIC); integer(root, 2, 5); integer(root, 3, random32)
  blob(root, 4, "8662"); blob(root, 5, deviceId); blob(root, 6, "646637794")
  blob(root, 7, "7.4.3.32"); blob(root, 8, "v04.10.03-ml-android")
  integer(root, 9, 67764992); blob(root, 10, Buffer.from("0080000000000000", "hex"))
  integer(root, 12, seconds); blob(root, 13, f13); blob(root, 14, queryHash.subarray(0, 6))
  blob(root, 15, Buffer.from(count)); blob(root, 16, "A7FYrewKZsafeb7tSezALbte7")
  integer(root, 17, seconds); blob(root, 20, "none"); integer(root, 21, 369)
  blob(root, 23, Buffer.from(environment))
  blob(root, 24, '{"cmr":16777216,"cmr2":16777216,"un_h":1904058224,"vpn":0,"kd":0,"fkd":2875633904,"pd":-1948848863,"dyn":"","do":0,"tk":true}')
  return Buffer.from(root)
}

/** Rotate an eight-bit protocol byte. */
function rotateByte(byte: number, bits: number): number {
  return ((byte << bits) | (byte >>> (8 - bits))) & 255
}

/** Apply the Medusa reverse/XOR diffusion before the custom block transform. */
export function diffuse(input: Buffer, key: Buffer): Buffer {
  const output = Buffer.alloc(input.length)
  for (let i = 0; i < input.length; i++) {
    const index = (i * 4) & 28, a = key[index], b = key[index + 1]
    const first = (~(rotateByte(input[i], 4) + a) ^ b) & 255
    output[input.length - 1 - i] = ~(((rotateByte(first, 3) + b) & 255) ^ a) & 255
  }
  const flag = output[output.length - 1] ^ output[output.length - 2], old = output[0]
  output[0] += ~flag
  output[1] += output[0] ^ output[output.length - 1] ^ 254
  output[2] += (flag - old) ^ rotateByte(output[1], 3) ^ 2
  for (let i = 3; i < output.length - 1; i++) output[i] += ~(rotateByte(output[i - 1], 3) ^ output[i - 2] ^ i)
  output[output.length - 1] ^= output[output.length - 2]
  let sum = 0
  for (let i = 1; i < output.length; i++) sum += output[i]
  output[0] = (output[0] ^ output[1]) + sum
  return output
}

/** Perform the desktop's timestamp-selected two-round block transform. */
export function transform(input: Buffer, seconds: number): Buffer {
  const branch = seconds & 3
  const box = SBOX.subarray(branch * 256, branch * 256 + 256)
  const columns = [[2, 0, 3, 1], [1, 3, 2, 0], [3, 2, 1, 0], [2, 3, 1, 0]][branch]
  const order = [[0, 9, 14, 15, 4, 13, 2, 7, 8, 1, 6, 3, 12, 5, 10, 11],
    [0, 9, 14, 11, 4, 13, 2, 3, 8, 1, 6, 15, 12, 5, 10, 7],
    [0, 9, 14, 3, 4, 13, 2, 15, 8, 1, 6, 11, 12, 5, 10, 7],
    [0, 9, 14, 15, 4, 13, 2, 3, 8, 1, 6, 11, 12, 5, 10, 7]][branch]
  const initial = [0xbbb5de72, 0xd4638d5b, 0x92a5f73b, 0x89f8a1c9][branch]
  const expanded = Buffer.alloc(48), key = createHash("md5").update(Uint8Array.from(SIGN_KEY.subarray(0, 16))).digest()
  for (let i = 0; i < 16; i++) expanded[i] = key[i] ^ (initial >>> ((i & 3) * 8))
  for (let word = 4; word < 12; word++) {
    let previous = Buffer.from(expanded.subarray(word * 4 - 4, word * 4))
    if (word % 4 === 0) previous = Buffer.from([
      ((initial >>> ((8 + (word - 4) * 2) & 24)) & 255) ^ box[previous[1]],
      box[previous[2]], box[previous[3]], box[previous[0]],
    ])
    for (let i = 0; i < 4; i++) expanded[word * 4 + i] = previous[i] ^ expanded[word * 4 + i - 16]
  }
  /** Encrypt one block with the protocol's nonstandard substitution/permutation. */
  function block(source: Buffer): Buffer {
    const output = Buffer.from(source)
    for (let round = 0; round < 3; round++) {
      if (round > 0) {
        const previous = Buffer.from(output)
        for (let i = 0; i < 16; i++) output[i] = box[previous[columns[order[i] >>> 2] * 4 + (order[i] & 3)]]
        if (round === 1) {
          const copy = Buffer.from(output)
          for (let i = 0; i < 16; i++) output[i] = copy[(i & ~3) + columns[i & 3]]
          for (let column = 0; column < 4; column++) {
            const values = [output[column], output[4 + column], output[8 + column], output[12 + column]]
            const total = values[0] ^ values[1] ^ values[2] ^ values[3]
            for (let row = 0; row < 4; row++) {
              const x = values[row] ^ values[(row + 1) & 3]
              output[row * 4 + column] ^= total ^ ((x << 1) ^ (x & 128 ? 0x1b : 0))
            }
          }
        }
      }
      for (let i = 0; i < 16; i++) output[i] ^= expanded[round * 16 + (i & ~3) + columns[i & 3]]
    }
    for (let i = 0; i < 16; i++) output[i] ^= expanded[16 + i]
    return output
  }
  const selected = Buffer.alloc(32)
  for (let i = 0; i < 31; i++) {
    const at = i * 8
    const d = input.subarray(at, at + 8)
    selected[i] = ((d[5] >>> 7) & 1) | (((d[0] >>> 6) & 1) << 1)
      | (((d[4] >>> 2) & 1) << 2) | (((d[2] >>> 3) & 1) << 3)
      | (((d[6] >>> 1) & 1) << 4) | ((d[7] & 1) << 5)
      | (((d[3] >>> 4) & 1) << 6) | (((d[1] >>> 5) & 1) << 7)
  }
  selected[31] = 1
  let previous = createHash("md5").update(Uint8Array.from(SIGN_KEY.subarray(16))).digest()
  const encrypted = Buffer.alloc(32)
  for (let at = 0; at < 32; at += 16) {
    for (let i = 0; i < 16; i++) selected[at + i] ^= previous[i]
    previous = block(selected.subarray(at, at + 16))
    encrypted.set(previous, at)
  }
  const output = join([Buffer.from([encrypted[31]]), input])
  const positions = [6, 5, 3, 4, 2, 7, 1, 0], sourceBits = [1, 7, 3, 6, 2, 0, 4, 5]
  for (let i = 0; i < 31; i++) {
    for (let j = 0; j < 8; j++) {
      const offset = 1 + i * 8 + j, mask = 1 << positions[j]
      output[offset] = (output[offset] & ~mask) | (((encrypted[i] >>> sourceBits[j]) & 1) << positions[j])
    }
  }
  return output
}

/** Load the bundled F13 image as a native Buffer; Scripting zlib rejects a plain byte array. */
export function imageAndSymbols(): { image: Uint8Array; symbols: Map<number, bigint> } {
  if (!metasecImage || !metasecSymbols) {
    metasecImage = Uint8Array.from(gunzipSync(Buffer.from(FileManager.readAsBytesSync(`${Script.directory}/assets/metasec-image.bin.gz`)) as unknown as Uint8Array))
    metasecSymbols = parseSymbolTable(metasecImage)
  }
  return { image: metasecImage, symbols: metasecSymbols }
}

/** Build the full V5 Medusa value from the transmitted request bytes. */
export function medusaV5(query: string, body: string, seconds: number, deviceId: string): string {
  const queryHash = sm3(Buffer.from(query))
  const bodyHash = createHash("md5").update(body).digest()
  const { image, symbols } = imageAndSymbols()
  const f13 = f13Digest(image, symbols, queryHash, bodyHash, seconds)
  if (!f13) throw new Error("V5 F13 签名生成失败")
  const random = randomBytes(12)
  const random1 = random.readUInt32LE(0), random2 = random.readUInt32LE(4)
  const random32 = random.readUInt32LE(8)
  const environmentRandom = 1400 + randomBytes(2).readUInt16LE(0) % 21
  const timeoutRandom = 10000 + randomBytes(2).readUInt16LE(0) % 20000
  const key = sm3(join([SIGN_KEY, little(random1), SIGN_KEY]))
  const profile = protocol(seconds, random32, deviceId, queryHash, f13, environmentRandom, timeoutRandom)
  const mixed = join([Buffer.from("0080000000000000", "hex"), diffuse(profile, key)]).reverse()
  const byte = (random1 >>> 16) & 255
  const seed = little(~(((byte << 11) | (random1 >>> 24)) ^ (byte >>> 5) ^ byte))
  for (let i = 0; i < mixed.length; i++) mixed[i] ^= seed[(~i) & 3]
  const check = (0x18000001 | ((queryHash[0] & 63) << 14) | ((f13[0] & 63) << 8)) >>> 0
  const raw = join([Buffer.from([0xca]), little(random2), little(check), mixed, Buffer.from([random1 >>> 16, random1 >>> 24])])
  const header = join([little(5), MAGIC])
  for (let i = 0; i < header.length; i += 4) header.writeUInt32LE((header.readUInt32LE(i) ^ seconds) >>> 0, i)
  return join([header, Buffer.from([random1 & 255, (random1 >>> 8) & 255]), Buffer.from([0, 1]), transform(raw, seconds)]).toString("base64")
}

/** Encrypt the Helios time payload with the desktop's 34-round Speck schedule. */
export function helios(seconds: number): string {
  const nonce = randomBytes(4)
  const key = Buffer.from(createHash("md5").update(Uint8Array.from(join([nonce, Buffer.from("8662")]))).digest("hex"))
  const mask = (1n << 64n) - 1n
  /** Rotate a 64-bit Speck word without signed JavaScript bitwise conversion. */
  function rotate64(value: bigint, count: bigint): bigint {
    return ((value << count) | (value >> (64n - count))) & mask
  }
  /** Read an unsigned little-endian 64-bit word using the documented Buffer subset. */
  function read64(bytes: Buffer, offset: number): bigint {
    return BigInt(bytes.readUInt32LE(offset)) | (BigInt(bytes.readUInt32LE(offset + 4)) << 32n)
  }
  const pending = [read64(key, 8), read64(key, 16), read64(key, 24)], rounds = [read64(key, 0)]
  for (let i = 0; i < 33; i++) {
    const word = ((rotate64(pending.shift()!, 56n) + rounds[i]) & mask) ^ BigInt(i)
    pending.push(word)
    rounds.push(word ^ rotate64(rounds[i], 3n))
  }
  const text = Buffer.from(`${seconds}-646637794-8662`), pad = 16 - text.length % 16
  const plain = join([text, Buffer.alloc(pad, pad)]), output = Buffer.alloc(4 + plain.length)
  output.set(nonce)
  for (let at = 0; at < plain.length; at += 16) {
    let a = read64(plain, at), b = read64(plain, at + 8)
    for (const round of rounds) {
      b = round ^ ((a + rotate64(b, 56n)) & mask)
      a = b ^ rotate64(a, 3n)
    }
    for (const [i, value] of [a, b].entries()) {
      output.writeUInt32LE(Number(value & 0xffffffffn), 4 + at + i * 8)
      output.writeUInt32LE(Number(value >> 32n), 8 + at + i * 8)
    }
  }
  return output.toString("base64")
}

/** Sign Gorgon with the request context flags shared by its RC4 key and wire header. */
export function signGorgon(query: string, body: Buffer | Uint8Array, seconds: number, flags: readonly number[] = [0x40, 1]): string {
  const nonce = randomBytes(2), data = Buffer.alloc(20)
  data.set(createHash("md5").update(query).digest().subarray(0, 4))
  if (body.length) data.set(createHash("md5").update(Uint8Array.from(body)).digest().subarray(0, 4), 4)
  data.writeUInt32LE(67503104, 12); writeBig(data, seconds >>> 0, 16)
  const key = [0x4a, flags[0], 0x16, nonce[1], 0x47, 0x6c, flags[1], nonce[0]]
  const state = Uint8Array.from({ length: 256 }, (_, i) => i)
  let j = 0
  for (let i = 0; i < 256; i++) {
    j = (j + state[i] + key[i & 7]) & 255
    const old = state[i]; state[i] = state[j]; state[j] = old
  }
  j = 0
  for (let i = 0; i < data.length; i++) {
    const at = i + 1
    j = (j + state[at]) & 255
    const old = state[at]; state[at] = state[j]; state[j] = old
    data[i] ^= state[(state[at] + state[j]) & 255]
  }
  for (let i = 0; i < data.length; i++) {
    data[i] = rotateByte(data[i], 4)
    const value = data[i] ^ data[(i + 1) % data.length]
    let reversed = 0
    for (let bit = 0; bit < 8; bit++) reversed |= ((value >>> bit) & 1) << (7 - bit)
    data[i] = ~(reversed ^ 20) & 255
  }
  return join([Buffer.from([0x84, 4, nonce[0], nonce[1], flags[0], flags[1]]), data]).toString("hex")
}

/** Sign one desktop V5 playback request with matched query, body and timestamp. */
export function signPlaybackV5(params: Record<string, string>, body: string, stamp = Date.now()): {
  query: string; headers: Record<string, string>
} {
  const bytes = Buffer.from(body)
  const bodyHash = createHash("md5").update(Uint8Array.from(bytes)).digest()
  for (let attempt = 0; attempt < 256; attempt++) {
    const ticket = stamp + attempt, seconds = Math.floor(ticket / 1000)
    const values: Record<string, string> = { ...params, _rticket: String(ticket) }
    const query = Object.keys(values).sort().map(key =>
      `${encodeURIComponent(key)}=${encodeURIComponent(values[key]).replace(/\*/g, "%2A")}`
    ).join("&") + `&ts=${seconds}`
    const branch = signatureBranch(sm3(Buffer.from(query)), bodyHash, seconds)
    if (branch < 2 || branch > 14 || branch % 3 !== 2) continue
    const trace = (ticket >>> 0).toString(16).padStart(8, "0") + "10" + randomBytes(8).toString("hex")
    const ladon = Buffer.alloc(4)
    writeBig(ladon, seconds, 0)
    return { query, headers: {
      "X-Khronos": String(seconds), "X-Ss-Req-Ticket": String(ticket),
      "X-Ss-Stub": bodyHash.toString("hex").toUpperCase(),
      "X-Argus": little(seconds).toString("base64"), "X-Ladon": ladon.toString("base64"),
      "X-Helios": helios(seconds), "X-Medusa": medusaV5(query, body, seconds, params.device_id),
      "X-Gorgon": signGorgon(query, bytes, seconds),
      "X-Tt-Trace-Id": `00-${trace}-${trace.slice(0, 16)}-01`,
    } }
  }
  throw new Error("V5 签名没有找到可用的 F13 分支")
}
