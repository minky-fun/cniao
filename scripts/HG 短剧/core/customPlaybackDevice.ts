const STORAGE_KEY = "hongguo-custom-playback-device"

export interface CustomPlaybackDevice {
  did: string
  iid: string
  uid: string
}

/** 读取仅供播放地址失败时使用的手机设备号。 */
export function getCustomPlaybackDevice(): CustomPlaybackDevice | null {
  const value = Storage.get<CustomPlaybackDevice>(STORAGE_KEY)
  if (!value) return null
  if (typeof value.did !== "string" || !/^[0-9]{1,32}$/.test(value.did) || value.did === "0"
    || typeof value.iid !== "string" || (value.iid !== "" && (!/^[0-9]{1,32}$/.test(value.iid) || value.iid === "0"))
    || typeof value.uid !== "string" || (value.uid !== "" && (!/^[0-9]{1,32}$/.test(value.uid) || value.uid === "0"))) {
    throw new Error("已保存的手机设备号格式无效，请重新设置")
  }
  return value
}

/** 校验并保存手机 did、可选 iid 和 uid，不覆盖匿名播放身份。 */
export function setCustomPlaybackDevice(did: string, iid: string, uid: string): void {
  const value = { did: did.trim(), iid: iid.trim(), uid: uid.trim() }
  if (!/^[0-9]{1,32}$/.test(value.did) || value.did === "0") {
    throw new Error("手机设备号 did 格式无效，请输入 1 至 32 位数字")
  }
  if (value.iid && (!/^[0-9]{1,32}$/.test(value.iid) || value.iid === "0")) {
    throw new Error("手机安装号 iid 格式无效，请输入 1 至 32 位数字")
  }
  if (value.uid && (!/^[0-9]{1,32}$/.test(value.uid) || value.uid === "0")) {
    throw new Error("手机设备号 uid 格式无效，请输入 1 至 32 位数字")
  }
  if (!Storage.set(STORAGE_KEY, value)) throw new Error("手机设备号保存失败，请重试")
}

/** 清除用户填写的播放兜底设备号。 */
export function clearCustomPlaybackDevice(): void {
  Storage.remove(STORAGE_KEY)
}
