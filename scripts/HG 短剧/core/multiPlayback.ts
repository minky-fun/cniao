import { fetch } from "scripting"
import { fetchSessionVideoModel } from "./sessionPlayback"
import { HttpError } from "./http"
import { getCustomPlaybackDevice } from "./customPlaybackDevice"
import { signPlaybackV5 } from "./medusaV5"

const ENDPOINT = "https://api5-normal-sinfonlineb.fqnovel.com/novel/player/multi_video_model/player/v1"
const USER_AGENT = "com.phoenix.read/71332 (Linux; U; Android 16; zh_CN; 25053RT47C; Build/BP2A.250605.031.A3; Cronet/TTNetVersion:04657795 2026-01-23 QuicVersion:c67e9834 2025-09-08)"
const QUERY: Record<string, string> = {
  ac: "wifi", aid: "8662", app_name: "novelread", channel: "update_64",
  device_brand: "Redmi", device_platform: "android", device_type: "25053RT47C",
  dpi: "520", language: "zh", manifest_version_code: "71332", os: "android",
  os_api: "36", os_version: "16", resolution: "1280*2772", ssmix: "a",
  update_version_code: "71332", version_code: "71332", version_name: "7.4.3.32",
}

/** 优先使用已配置设备；默认设备通过新版 SDI 会话获取播放模型。 */
export async function fetchMultiVideoModel(videoId: string): Promise<string> {
  const custom = getCustomPlaybackDevice()
  let lastError = new HttpError("视频接口返回空响应，请稍后重试", 0)
  for (let attempt = 0; attempt < (custom ? 2 : 1); attempt++) {
    if (!custom || attempt > 0) return fetchSessionVideoModel(videoId)
    const device = { deviceId: custom.did, installId: custom.iid }
    const body = JSON.stringify({
      biz_param: { detail_page_version: 0, device_level: 4, disable_digg_stat: false,
        need_all_video_definition: true, need_mp4_align: false, use_os_player: false,
        use_server_dns: false, video_platform: 1024 },
      dr_scene: "player", mixed_video_id_map: { "1004": [videoId] },
    })
    const signed = signPlaybackV5({ ...QUERY, device_id: device.deviceId, iid: device.installId }, body)
    let response: Awaited<ReturnType<typeof fetch>>
    try {
      response = await fetch(`${ENDPOINT}?${signed.query}`, {
        method: "POST", body, timeout: 8,
        headers: { ...signed.headers, "User-Agent": USER_AGENT,
          Accept: "application/json; charset=utf-8,application/x-protobuf",
          "Content-Type": "application/json; charset=utf-8", "X-Xs-From-Web": "0",
          "Sdk-Version": "2", "X-Vc-Bdturing-Sdk-Version": "4.0.3.cn",
          "Passport-Sdk-Version": "5051452", Lc: "101", "X-Ss-Dp": "8662",
          "X-Tt-Store-Region": "cn", "X-Tt-Store-Region-Src": "did" },
      })
    } catch {
      lastError = new HttpError("视频接口连接失败，请检查网络后重试", 0)
      continue
    }
    if (!response.ok) {
      lastError = new HttpError(`视频接口返回 HTTP ${response.status}`, response.status)
      continue
    }
    const raw = await response.text()
    if (!raw.trim()) continue
    let envelope: { code?: number; data?: Record<string, { video_model?: string }> }
    try { envelope = JSON.parse(raw) } catch {
      lastError = new HttpError("视频接口返回了非 JSON 内容", 0)
      continue
    }
    if (envelope.code !== 0) {
      lastError = new HttpError(`视频接口错误（code ${envelope.code}）`, 0)
      continue
    }
    const model = envelope.data?.[videoId]?.video_model
    if (typeof model === "string" && model.trim()) return model
    lastError = new HttpError("该集未返回有效的视频模型", 0)
  }
  throw lastError
}
