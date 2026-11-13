import { Button, HStack, Image, ScrollView, Spacer, Text, VStack, useState } from "scripting"
import { BRAND_COLOR, FILL_LEADING, PAGE_FRAME } from "./Common"
import { clearCustomPlaybackDevice, getCustomPlaybackDevice, setCustomPlaybackDevice } from "../core/customPlaybackDevice"

const SURFACE = { light: "#F6F6F6", dark: "#131414" } as const
const CARD = {
  style: { light: "#FFFFFF", dark: "#1D1E1E" },
  shape: { type: "rect", cornerRadius: 12 },
} as const

/** 在独立页面配置手机设备号，并从标题右侧打开图片指引。 */
export function DeviceSettingsView({ onOpenGuide }: { onOpenGuide: () => void }) {
  const [device, setDevice] = useState(() => getCustomPlaybackDevice() ?? { did: "", iid: "", uid: "" })
  const [deviceError, setDeviceError] = useState("")

  /** 只编辑用户点击的设备字段；取消弹窗时保持当前值，不继续弹出其他输入框。 */
  const editDevice = async (field: "did" | "iid" | "uid") => {
    const title = field === "did" ? "设备号 did" : field === "iid" ? "安装号 iid" : "用户号 uid"
    const message = field === "did"
      ? "填写指引最后一步显示的 device_id，必填。"
      : field === "uid"
        ? "填写指引最后一步显示的 user_id，可留空。"
        : "指引中没有显示 iid；只有已取得安装号时才填写，否则留空。"
    try {
      const input = await Dialog.prompt({
        title,
        message,
        defaultValue: device[field],
        placeholder: field === "did" ? "device_id" : field === "uid" ? "user_id" : "iid（选填）",
        keyboardType: "numberPad",
        selectAll: true,
        confirmLabel: "确定",
        cancelLabel: "取消",
      })
      if (input == null) return
      const next = { ...device, [field]: input.trim() }
      setCustomPlaybackDevice(next.did, next.iid, next.uid)
      setDevice(next)
      setDeviceError("")
    } catch (error) {
      setDeviceError(error instanceof Error ? error.message : String(error))
    }
  }

  /** 清除已保存的手机设备号并重置输入框。 */
  const removeCustomDevice = () => {
    clearCustomPlaybackDevice()
    setDevice({ did: "", iid: "", uid: "" })
    setDeviceError("")
  }

  return (
    <VStack spacing={0} frame={PAGE_FRAME} background={SURFACE} foregroundStyle="label"
      navigationTitle="自己手机的设备号" navigationBarTitleDisplayMode="inline">
      <ScrollView scrollIndicator="hidden" frame={{ maxWidth: "infinity", maxHeight: "infinity" }}>
        <VStack spacing={12} padding={{ horizontal: 16, top: 16, bottom: 28 }} frame={FILL_LEADING}>
          <VStack spacing={0} frame={FILL_LEADING} background={CARD}>
            <HStack spacing={8} padding={{ horizontal: 20, top: 16, bottom: 10 }} frame={FILL_LEADING}>
              <Text font={14} fontWeight="medium">自己手机的设备号</Text>
              <Spacer />
              <Button title="查看指引" action={onOpenGuide} buttonStyle="plain" foregroundStyle={BRAND_COLOR} />
            </HStack>
            <VStack spacing={0} frame={FILL_LEADING}>
              {(["did", "iid", "uid"] as const).map(field => (
                <Button key={field} action={() => editDevice(field)} disabled={field !== "did" && !device.did}
                  buttonStyle="plain" frame={FILL_LEADING}>
                  <HStack spacing={8} padding={{ horizontal: 20 }} frame={{ maxWidth: "infinity", minHeight: 52 }} contentShape="rect">
                    <Text font={14} foregroundStyle="label">
                      {field === "did" ? "设备号 did（必填）" : field === "iid" ? "安装号 iid（选填）" : "用户号 uid（选填）"}
                    </Text>
                    <Spacer />
                    <Text font={14} foregroundStyle="secondaryLabel" lineLimit={1}>{device[field] || "未填写"}</Text>
                    <Image systemName="chevron.right" font={12} foregroundStyle="tertiaryLabel" />
                  </HStack>
                </Button>
              ))}
            </VStack>
            {device.did ? (
              <Button title="清除设备号" action={removeCustomDevice} buttonStyle="plain"
                foregroundStyle="systemRed" padding={{ horizontal: 20, bottom: 12 }} frame={FILL_LEADING} />
            ) : null}
            {deviceError ? (
              <Text font={12} foregroundStyle="systemRed" padding={{ horizontal: 20, bottom: 10 }} frame={FILL_LEADING}>
                {deviceError}
              </Text>
            ) : null}
            <Text font={12} foregroundStyle="secondaryLabel" padding={{ horizontal: 20, bottom: 12 }} frame={FILL_LEADING}>
              请先设置 did，再按需填写 iid 和 uid。每次点“确定”立即保存。播放时先用 did 和可选 iid 获取地址，失败时仍尝试默认身份；当前单集接口不使用 uid。
            </Text>
          </VStack>
        </VStack>
      </ScrollView>
    </VStack>
  )
}
