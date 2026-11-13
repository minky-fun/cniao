import { Button, HStack, ScrollView, Spacer, Text, TextField, VStack, useState } from "scripting"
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
  const [hasCustomDevice, setHasCustomDevice] = useState(() => getCustomPlaybackDevice() !== null)
  const [deviceError, setDeviceError] = useState("")

  /** 校验并保存页面上显示的三个设备字段。 */
  const saveCustomDevice = () => {
    try {
      setCustomPlaybackDevice(device.did, device.iid, device.uid)
      setHasCustomDevice(true)
      setDeviceError("")
    } catch (error) {
      setDeviceError(error instanceof Error ? error.message : String(error))
    }
  }

  /** 清除已保存的手机设备号并重置输入框。 */
  const removeCustomDevice = () => {
    clearCustomPlaybackDevice()
    setDevice({ did: "", iid: "", uid: "" })
    setHasCustomDevice(false)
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
            <VStack spacing={12} padding={{ horizontal: 20, bottom: 12 }} frame={FILL_LEADING}>
              <TextField title="设备号 did（必填）" value={device.did}
                onChanged={value => setDevice(current => ({ ...current, did: value }))}
                prompt="一串数字" keyboardType="numberPad" textFieldStyle="roundedBorder" frame={FILL_LEADING} />
              <TextField title="安装号 iid（选填）" value={device.iid}
                onChanged={value => setDevice(current => ({ ...current, iid: value }))}
                prompt="一串数字" keyboardType="numberPad" textFieldStyle="roundedBorder" frame={FILL_LEADING} />
              <TextField title="用户号 uid（选填）" value={device.uid}
                onChanged={value => setDevice(current => ({ ...current, uid: value }))}
                prompt="一串数字" keyboardType="numberPad" textFieldStyle="roundedBorder" frame={FILL_LEADING} />
            </VStack>
            <HStack spacing={12} padding={{ horizontal: 20, bottom: 12 }} frame={FILL_LEADING}>
              <Button title="保存" action={saveCustomDevice} disabled={!device.did.trim()} />
              {hasCustomDevice ? <Button title="清除" action={removeCustomDevice} /> : null}
              <Spacer />
              <Text font={12} foregroundStyle="secondaryLabel">{hasCustomDevice ? "已配置" : "未配置"}</Text>
            </HStack>
            {deviceError ? (
              <Text font={12} foregroundStyle="systemRed" padding={{ horizontal: 20, bottom: 10 }} frame={FILL_LEADING}>
                {deviceError}
              </Text>
            ) : null}
            <Text font={12} foregroundStyle="secondaryLabel" padding={{ horizontal: 20, bottom: 12 }} frame={FILL_LEADING}>
              配置后先用手机 did 和可选 iid 获取播放地址，失败时仍尝试默认身份。uid 会随设置保存；当前单集接口只使用 did 和 iid。
            </Text>
          </VStack>
        </VStack>
      </ScrollView>
    </VStack>
  )
}
