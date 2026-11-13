import { fetchDetail, fetchHome } from "./api"
import { verifyCustomPlaybackIID } from "./singlePlayback"

const MAX_SIGNED_ID = 9223372036854775807n

/** 按桌面端候选规则推导 iid，并用推荐剧的一集验证后才返回可用值。 */
export async function findCustomPlaybackIID(did: string): Promise<string | null> {
  if (!/^[1-9][0-9]{0,18}$/.test(did)) return null
  const id = BigInt(did)
  if (id > MAX_SIGNED_ID) return null
  const candidates = [id + 4096n, id - 4096n]
    .filter(value => value > 0n && value <= MAX_SIGNED_ID)
    .map(value => value.toString())
  if (!candidates.length) return null

  const home = await fetchHome()
  for (const section of home.homeSections) {
    for (const series of section.video_list) {
      if (!series.series_id) continue
      let detail
      try {
        detail = (await fetchDetail(series.series_id)).detail
      } catch {
        continue
      }
      const videoId = detail.vid_list[0]
      if (!videoId) continue
      for (const iid of candidates) {
        if (await verifyCustomPlaybackIID(videoId, did, iid)) return iid
      }
      return null
    }
  }
  return null
}
