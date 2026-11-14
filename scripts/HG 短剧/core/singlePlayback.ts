import { fetch } from "scripting"
import { Buffer } from "node:buffer"
import { createCipheriv, createHash, randomBytes } from "node:crypto"
import { HttpError } from "./http"
import { sm3 } from "./sm3"
import { getCustomPlaybackDevice } from "./customPlaybackDevice"

const ENDPOINT = "https://api5-normal-sinfonlineb.fqnovel.com/novel/player/video_model/v1/"
const REGISTER_ENDPOINT = "https://log.snssdk.com/service/2/device_register/"
const USER_AGENT = "com.phoenix.read/73532 (Linux; U; Android 16; zh_CN; 25053RT47C; Build/BP2A.250605.031.A3; Cronet/TTNetVersion:04657795 2026-01-23 QuicVersion:c67e9834 2025-09-08)"
const ARGUS_KEY = Buffer.from("ac1adaae95a7af94a5114ab3b3a97dd80050aa0a39314c40528caec95256c28c", "hex")
const WORD_MASK = (1n << 64n) - 1n

interface SingleIdentity {
  deviceId: string
  installId: string
}

let identity: SingleIdentity | undefined
let pendingIdentity: Promise<SingleIdentity> | undefined

/** 组装当前单集播放协议的设备参数，保持与匿名注册版本一致。 */
function queryValues(device?: SingleIdentity): Record<string, string> {
  return {
    aid: "8662", app_name: "novelread", version_code: "73532", version_name: "7.3.5.32",
    manifest_version_code: "73532", update_version_code: "73532", channel: "update_64",
    device_platform: "android", os: "android", ssmix: "a", device_type: "25053RT47C",
    device_brand: "Redmi", language: "zh", os_api: "36", os_version: "16",
    resolution: "1280*2772", dpi: "520", ac: "wifi",
    ...(device ? { device_id: device.deviceId, iid: device.installId } : {}),
  }
}

/** 按 Go url.Values.Encode 的键顺序和转义规则生成待签名查询串。 */
function encodeQuery(values: Record<string, string>): string {
  return Object.keys(values).sort().map(key =>
    `${encodeURIComponent(key)}=${encodeURIComponent(values[key]).replace(/\*/g, "%2A")}`
  ).join("&")
}

/** 生成设备注册所需的随机 UUID，不写入脚本源码或日志。 */
function deviceUuid(): string {
  const bytes = randomBytes(16)
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  const hex = bytes.toString("hex")
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

/** 用专用 7.3.5.32 配置注册游客身份，避免混用旧播放协议的身份。 */
async function registerIdentity(): Promise<SingleIdentity> {
  const stamp = Date.now()
  const header = {
    display_name: "红果免费短剧", aid: 8662, app_version: "7.3.5.32", version_code: 73532,
    manifest_version_code: 73532, update_version_code: 73532, channel: "update_64",
    package: "com.phoenix.read", app_language: "zh", os: "Android", os_version: "16",
    os_api: 36, device_model: "25053RT47C", device_brand: "Redmi",
    device_manufacturer: "Xiaomi", cpu_abi: "arm64-v8a", density_dpi: 520,
    display_density: "xxhdpi", resolution: "2772x1280", language: "zh", timezone: 8,
    access: "wifi", openudid: randomBytes(8).toString("hex"), clientudid: deviceUuid(),
    cdid: deviceUuid(), region: "CN", tz_name: "Asia/Shanghai", tz_offset: 28800,
    sim_region: "cn", device_platform: "android", not_request_sender: 0, is_system_app: 0,
    sdk_flavor: "china", rom: "OS2.0", rom_version: "BP2A.250605.031.A3",
  }
  const query = encodeQuery({ ...queryValues(), req_id: deviceUuid(), _rticket: String(stamp) })
  let response: Awaited<ReturnType<typeof fetch>>
  try {
    response = await fetch(`${REGISTER_ENDPOINT}?${query}`, {
      method: "POST", body: JSON.stringify({ magic_tag: "ss_app_log", header, _gen_time: stamp }),
      timeout: 8, headers: { "User-Agent": USER_AGENT, "Content-Type": "application/json; charset=utf-8",
        Accept: "application/json" },
    })
  } catch {
    throw new HttpError("游客设备注册连接失败，请检查网络后重试", 0)
  }
  if (!response.ok) throw new HttpError(`游客设备注册失败（HTTP ${response.status}）`, response.status)
  const raw = await response.text()
  // 注册接口可返回 JSON 数字形式的大整数；先转成字符串，避免 JavaScript 浮点舍入。
  const safe = raw.replace(/"(device_id|install_id)"\s*:\s*(\d+)/g, '"$1":"$2"')
  let data: { device_id_str?: string; device_id?: string; install_id_str?: string; install_id?: string }
  try { data = JSON.parse(safe) } catch { throw new HttpError("游客设备注册响应无效", 0) }
  const deviceId = data.device_id_str ?? data.device_id
  const installId = data.install_id_str ?? data.install_id
  if (!deviceId || !/^[1-9]\d{0,19}$/.test(deviceId) || !installId || !/^[1-9]\d{0,19}$/.test(installId)) {
    throw new HttpError("游客设备注册未返回完整身份", 0)
  }
  return { deviceId, installId }
}

/** 合并并发注册请求，并仅在确认空响应后更新本次运行的游客身份。 */
export async function getIdentity(failed?: SingleIdentity): Promise<SingleIdentity> {
  if (pendingIdentity) return pendingIdentity
  if (identity && (!failed || failed !== identity)) return identity
  pendingIdentity = registerIdentity().then(value => { identity = value; return value })
  try { return await pendingIdentity } finally { pendingIdentity = undefined }
}

/** 将有限范围的正整数编码为 Protobuf varint。 */
function varint(out: number[], value: number): void {
  do {
    let byte = value % 128
    value = Math.floor(value / 128)
    if (value) byte |= 128
    out.push(byte)
  } while (value)
}

/** 写入单集 Argus 的整数域。 */
function integer(out: number[], field: number, value: number): void {
  varint(out, field * 8)
  varint(out, value)
}

/** 写入单集 Argus 的字节或文本域，包括协议要求的空文本。 */
function blob(out: number[], field: number, value: ArrayLike<number> | string): void {
  const bytes = typeof value === "string" ? Buffer.from(value) : value
  varint(out, field * 8 + 2)
  varint(out, bytes.length)
  for (let i = 0; i < bytes.length; i++) out.push(bytes[i])
}

/** 将字节数组补齐至 AES 分组长度。 */
function pad(bytes: ArrayLike<number>): Buffer {
  const count = 16 - bytes.length % 16
  const out = Buffer.alloc(bytes.length + count, count)
  for (let i = 0; i < bytes.length; i++) out[i] = bytes[i]
  return out
}

/** 拼接协议字节，避免依赖桌面 Node 与 Scripting 的 Buffer 泛型差异。 */
function join(chunks: ArrayLike<number>[]): Buffer {
  const out = Buffer.alloc(chunks.reduce((sum, chunk) => sum + chunk.length, 0))
  let offset = 0
  for (const chunk of chunks) {
    for (let i = 0; i < chunk.length; i++) out[offset + i] = chunk[i]
    offset += chunk.length
  }
  return out
}

/** 对 64 位字执行循环左移，保持 BigInt 的无符号范围。 */
function rotate64(value: bigint, count: number): bigint {
  const shift = ((count % 64) + 64) % 64
  return shift ? ((value << BigInt(shift)) | (value >> BigInt(64 - shift))) & WORD_MASK : value & WORD_MASK
}

/** 按独立单集协议生成 Argus，绑定查询、正文、时间和随机数。 */
export function singleArgus(query: string, body: string, seconds: number, nonce: number): string {
  const fields: number[] = [], counters: number[] = [], environment: number[] = []
  integer(fields, 1, 1077940818); integer(fields, 2, 2); integer(fields, 3, nonce & 0x7fffffff)
  const params = new URLSearchParams(query)
  blob(fields, 4, "8662"); blob(fields, 5, params.get("device_id") ?? "")
  blob(fields, 6, "1611921764"); blob(fields, 7, "7.3.5.32")
  blob(fields, 8, "v04.07.01-ml-android"); integer(fields, 9, 135135744)
  blob(fields, 10, new Uint8Array(8)); integer(fields, 11, 0); integer(fields, 12, (seconds << 1) >>> 0)
  blob(fields, 13, sm3(createHash("md5").update(body).digest()).subarray(0, 6))
  blob(fields, 14, sm3(Buffer.from(query)).subarray(0, 6))
  integer(counters, 1, 1); integer(counters, 2, 1); integer(counters, 3, 1); integer(counters, 7, 3348294860)
  blob(fields, 15, Uint8Array.from(counters)); blob(fields, 16, "")
  blob(fields, 20, "none"); integer(fields, 21, 738)
  blob(environment, 1, "25053RT47C"); blob(environment, 2, "16")
  blob(environment, 3, "update_64"); integer(environment, 4, 2147483648)
  blob(fields, 23, Uint8Array.from(environment)); integer(fields, 25, 2)

  const data = pad(Uint8Array.from(fields))
  const seed = Buffer.alloc(ARGUS_KEY.length * 2 + 4)
  seed.set(ARGUS_KEY); seed.set([0x3c, 0xcc, 0x56, 0x7b], ARGUS_KEY.length)
  seed.set(ARGUS_KEY, ARGUS_KEY.length + 4)
  const raw = sm3(seed)
  const keys: bigint[] = []
  for (let i = 0; i < 4; i++) keys.push(raw.readBigUInt64LE(i * 8))
  for (let i = 4; i < 72; i++) {
    const x = rotate64(keys[i - 1], -3) ^ keys[i - 3]
    keys.push((~keys[i - 4] ^ x ^ rotate64(x, -1) ^ ((0x3dc94c3a046d678bn >> BigInt((i - 4) % 62)) & 1n) ^ 3n) & WORD_MASK)
  }
  const words = new DataView(data.buffer, data.byteOffset, data.byteLength)
  for (let at = 0; at < data.length; at += 16) {
    let a = words.getBigUint64(at, true), b = words.getBigUint64(at + 8, true)
    for (const key of keys) {
      const next = (a ^ (rotate64(b, 1) & rotate64(b, 8)) ^ rotate64(b, 2) ^ key) & WORD_MASK
      a = b; b = next
    }
    words.setBigUint64(at, a, true); words.setBigUint64(at + 8, b, true)
  }
  const mask = Buffer.from("d04ffdffd04ffdff", "hex")
  for (let i = 0; i < data.length; i++) data[i] ^= mask[i % 8]
  const frame = Buffer.alloc(8 + data.length)
  frame.set(mask); frame.set(data, 8)
  frame.reverse()
  const prefixed = pad(join([Buffer.from("a6e783ee7001100918", "hex"), frame, Buffer.from("567b", "hex")]))
  const key = createHash("md5").update(Uint8Array.from(ARGUS_KEY.subarray(0, 16))).digest()
  const iv = createHash("md5").update(Uint8Array.from(ARGUS_KEY.subarray(16))).digest()
  const cipher = createCipheriv("aes-128-cbc", Uint8Array.from(key), Uint8Array.from(iv))
  cipher.setAutoPadding(false)
  return join([Buffer.from([0x3c, 0xcc]), cipher.update(Uint8Array.from(prefixed)), cipher.final()]).toString("base64")
}

/** 按 7.3.5.32 单集协议生成 Gorgon。 */
export function singleGorgon(query: string, body: string, seconds: number): string {
  const data = Buffer.alloc(20)
  data.set(createHash("md5").update(query).digest().subarray(0, 4))
  data.set(createHash("md5").update(body).digest().subarray(0, 4), 4)
  data.set([0, 6, 11, 28], 12)
  new DataView(data.buffer, data.byteOffset, data.byteLength).setUint32(16, seconds)
  const key = Buffer.from("44b9b9d9a4aef9fca493aa757ca3c2c4a496938f", "hex")
  for (let i = 0; i < data.length; i++) data[i] ^= key[i]
  for (let i = 0; i < data.length; i++) {
    const byte = ((data[i] << 4) | (data[i] >>> 4)) & 255
    const mixed = byte ^ data[(i + 1) % data.length]
    let reversed = 0
    for (let bit = 0; bit < 8; bit++) reversed |= ((mixed >>> bit) & 1) << (7 - bit)
    data[i] = reversed ^ 0xff ^ 20
  }
  return join([Buffer.from([0x84, 4, 0x40, 0x1c, 0, 0]), data]).toString("hex")
}

/** 按 34 轮 Speck 变体生成单集 Ladon。 */
export function singleLadon(seconds: number, nonce: number): string {
  const seed = Buffer.alloc(4)
  seed.writeUInt32LE(nonce >>> 0, 0)
  const hexKey = Buffer.from(createHash("md5").update(Uint8Array.from(join([seed, Buffer.from("8662")]))).digest("hex"))
  const keyWords = new DataView(hexKey.buffer, hexKey.byteOffset, hexKey.byteLength)
  const pending = [keyWords.getBigUint64(8, true), keyWords.getBigUint64(16, true), keyWords.getBigUint64(24, true)]
  const rounds: bigint[] = [keyWords.getBigUint64(0, true)]
  for (let i = 0; i < 33; i++) {
    const next = ((rotate64(pending.shift()!, -8) + rounds[i]) & WORD_MASK) ^ BigInt(i)
    pending.push(next)
    rounds.push(next ^ rotate64(rounds[i], 3))
  }
  const data = pad(Buffer.from(`${seconds}-1611921764-8662`))
  const words = new DataView(data.buffer, data.byteOffset, data.byteLength)
  for (let at = 0; at < data.length; at += 16) {
    let a = words.getBigUint64(at, true), b = words.getBigUint64(at + 8, true)
    for (const key of rounds) {
      b = (key ^ ((a + rotate64(b, -8)) & WORD_MASK)) & WORD_MASK
      a = b ^ rotate64(a, 3)
    }
    words.setBigUint64(at, a, true); words.setBigUint64(at + 8, b, true)
  }
  return join([seed, data]).toString("base64")
}

/** 用指定设备请求单集模型；默认身份仅在空正文时更新一次。 */
async function fetchSingleVideoModelWithDevice(videoId: string, custom?: SingleIdentity): Promise<string> {
  let device = custom ?? await getIdentity()
  for (let attempt = 0; attempt < (custom ? 1 : 2); attempt++) {
    const body = JSON.stringify({ biz_param: { need_all_video_definition: true, video_platform: 3 },
      content_type: 1, video_id: videoId })
    const stamp = Date.now(), seconds = Math.floor(stamp / 1000)
    const query = encodeQuery({ ...queryValues(device), _rticket: String(stamp) })
    const argusNonce = randomBytes(4).readUInt32LE(0)
    const ladonNonce = randomBytes(4).readUInt32LE(0)
    let response: Awaited<ReturnType<typeof fetch>>
    try {
      response = await fetch(`${ENDPOINT}?${query}`, {
        method: "POST", body, timeout: 8,
        headers: { "User-Agent": USER_AGENT, "Content-Type": "application/json; charset=utf-8",
          Accept: "application/json", "X-XS-From-Web": "0", "Sdk-Version": "2",
          "X-Khronos": String(seconds), "X-SS-Req-Ticket": String(stamp),
          "X-SS-STUB": createHash("md5").update(body).digest("hex").toUpperCase(),
          "X-Gorgon": singleGorgon(query, body, seconds),
          "X-Argus": singleArgus(query, body, seconds, argusNonce),
          "X-Ladon": singleLadon(seconds, ladonNonce),
        },
      })
    } catch {
      throw new HttpError("视频接口连接失败，请检查网络后重试", 0)
    }
    if (!response.ok) throw new HttpError(`视频接口返回 HTTP ${response.status}`, response.status)
    const raw = await response.text()
    if (!raw.trim()) {
      if (!custom && attempt === 0) { device = await getIdentity(device); continue }
      throw new HttpError("视频接口返回空响应，请稍后重试", 0)
    }
    let envelope: { code?: number; data?: { video_model?: unknown; video_list?: unknown } } | null
    try { envelope = JSON.parse(raw) } catch { throw new HttpError("视频接口返回了非 JSON 内容", 0) }
    if (!envelope || typeof envelope !== "object" || Array.isArray(envelope)) {
      throw new HttpError("视频接口返回格式异常", 0)
    }
    if (envelope.code !== 0) throw new HttpError(`视频接口错误（code ${envelope.code}）`, 0)
    if (!envelope.data || typeof envelope.data !== "object" || Array.isArray(envelope.data)) {
      throw new HttpError("视频接口未返回有效的视频数据", 0)
    }
    const model = envelope.data.video_model ?? (envelope.data.video_list ? envelope.data : undefined)
    if (typeof model === "string") {
      if (model.trim().startsWith("{")) return model
      try { return Buffer.from(model, "base64").toString("utf8") } catch { /* 格式检查交给调用方。 */ }
    }
    if (model && typeof model === "object") return JSON.stringify(model)
    throw new HttpError("该集未返回有效的视频模型", 0)
  }
  throw new HttpError("视频接口返回空响应，请稍后重试", 0)
}

/** 用指定的手机 did 和候选 iid 验证单集接口是否返回有效视频模型。 */
export async function verifyCustomPlaybackIID(videoId: string, did: string, iid: string): Promise<boolean> {
  try {
    await fetchSingleVideoModelWithDevice(videoId, { deviceId: did, installId: iid })
    return true
  } catch {
    return false
  }
}

/** 用户配置设备号时先尝试该身份，失败后沿用已验证的匿名播放流程。 */
export async function fetchSingleVideoModel(videoId: string): Promise<string> {
  try {
    const custom = getCustomPlaybackDevice()
    if (custom) {
      try {
        return await fetchSingleVideoModelWithDevice(videoId, { deviceId: custom.did, installId: custom.iid })
      } catch {
        // 手机设备号失败后继续尝试原有匿名播放身份。
      }
    }
  } catch {
    // 已保存的设备号格式异常时，原有播放流程仍可使用。
  }
  return fetchSingleVideoModelWithDevice(videoId)
}
