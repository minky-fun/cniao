import { fetch } from "scripting"

// 公告 JSON 放在 loon-scripts 仓库，格式：{ "version": "1", "title": "标题", "message": "内容" }
const ANNOUNCEMENT_URL = "https://raw.githubusercontent.com/minky-fun/loon-scripts/main/scripts/hongguo-announcement.json"
const STORAGE_KEY = "hongguo-announcement-seen-v1"

export interface Announcement {
  version: string
  title: string
  message: string
}

/** 拉取公告；网络失败、格式不对或已读时返回 null，不打扰用户。 */
export async function fetchAnnouncement(): Promise<Announcement | null> {
  try {
    // 时间戳参数绕开脚本 fetch 与 GitHub raw 的 HTTP 缓存，公告更新后立即生效。
    const response = await fetch(`${ANNOUNCEMENT_URL}?t=${Date.now()}`, { timeout: 8 })
    if (!response.ok) return null
    const data = JSON.parse(await response.text()) as Partial<Announcement>
    const version = typeof data.version === "number" ? String(data.version) : data.version
    if (typeof version !== "string" || !version) return null
    if (typeof data.message !== "string" || !data.message) return null
    if (version === Storage.get<string>(STORAGE_KEY)) {
      console.log("[公告] 版本已读，跳过")
      return null
    }
    return { version, title: data.title || "公告", message: data.message }
  } catch {
    console.log("[公告] 拉取失败，跳过")
    return null
  }
}

/** 弹窗关闭后记录已读版本，同一版本不再重复弹出。 */
export function markAnnouncementSeen(version: string): void {
  Storage.set(STORAGE_KEY, version)
}
