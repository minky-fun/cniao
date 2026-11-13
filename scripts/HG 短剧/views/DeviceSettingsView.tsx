import { Button, HStack, Image, Link, ScrollView, Spacer, Text, VStack, useState } from "scripting"
import { BRAND_COLOR, FILL_LEADING, PAGE_FRAME } from "./Common"
import { clearCustomPlaybackDevice, getCustomPlaybackDevice, setCustomPlaybackDevice } from "../core/customPlaybackDevice"
import { findCustomPlaybackIID } from "../core/customPlaybackIID"

const SURFACE = { light: "#F6F6F6", dark: "#131414" } as const
const CARD = {
  style: { light: "#FFFFFF", dark: "#1D1E1E" },
  shape: { type: "rect", cornerRadius: 12 },
} as const
const LOON_IMPORT_URL = "loon://import?plugin=https%3A%2F%2Fraw.githubusercontent.com%2Fminky-fun%2Floon-scripts%2Fmain%2Fhongguo_iid_capture.lpx"

/** 在独立页面配置手机设备号，提供图片指引与抓取 iid 的插件入口。 */
export function DeviceSettingsView({ onOpenGuide }: { onOpenGuide: () => void }) {
  const [device, setDevice] = useState(() => getCustomPlaybackDevice() ?? { did: "", iid: "", uid: "" })
  const [deviceError, setDeviceError] = useState("")
  const [checkingIID, setCheckingIID] = useState(false)

  /** 只编辑用户点击的设备字段；取消弹窗时保持当前值，不继续弹出其他输入框。 */
  const editDevice = async (field: "did" | "iid" | "uid") => {
    if (checkingIID) return
    const title = field === "did" ? "设备号 did" : field === "iid" ? "安装号 iid" : "用户号 uid"
    const message = field === "did"
      ? "填写指引最后一步显示的 device_id，必填。"
      : field === "uid"
        ? "填写指引最后一步显示的 user_id，可留空。"
        : "通常在设置 did 后自动验证并填入；未能自动识别时可手动填写。"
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
      if (field === "did" && next.did !== device.did) next.iid = ""
      setCustomPlaybackDevice(next.did, next.iid, next.uid)
      setDevice(next)
      setDeviceError("")
      if (field === "did" && !next.iid) {
        setCheckingIID(true)
        try {
          const iid = await findCustomPlaybackIID(next.did)
          if (iid) {
            setCustomPlaybackDevice(next.did, iid, next.uid)
            setDevice({ ...next, iid })
          } else {
            setDeviceError("已保存 did，但未能自动验证 iid；需要时可点安装号手动填写。")
          }
        } catch {
          setDeviceError("已保存 did，自动验证 iid 暂时失败；需要时可点安装号手动填写。")
        } finally {
          setCheckingIID(false)
        }
      }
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
      navigationTitle="自己手机的设备号" navigationBarTitleDisplayMode="inline"
      toolbar={device.did ? {
        topBarTrailing: <Button title="清除" systemImage="trash" action={removeCustomDevice}
          disabled={checkingIID} buttonStyle="glass" buttonBorderShape="capsule" tint="systemRed" />,
      } : undefined}>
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
                <Button key={field} action={() => editDevice(field)} disabled={checkingIID || (field !== "did" && !device.did)}
                  buttonStyle="plain" frame={FILL_LEADING}>
                  <HStack spacing={8} padding={{ horizontal: 20 }} frame={{ maxWidth: "infinity", minHeight: 52 }} contentShape="rect">
                    <Text font={14} foregroundStyle="label">
                      {field === "did" ? "设备号 did（必填）" : field === "iid" ? "安装号 iid（选填）" : "用户号 uid（选填）"}
                    </Text>
                    <Spacer />
                    <Text font={14} foregroundStyle="secondaryLabel" lineLimit={1}>
                      {field === "iid" && checkingIID ? "正在验证…"
                        : device[field] ? `尾号 ${device[field].slice(-6)}` : "未填写"}
                    </Text>
                    <Image systemName="chevron.right" font={12} foregroundStyle="tertiaryLabel" />
                  </HStack>
                </Button>
              ))}
            </VStack>
            {deviceError ? (
              <Text font={12} foregroundStyle="systemRed" padding={{ horizontal: 20, bottom: 10 }} frame={FILL_LEADING}>
                {deviceError}
              </Text>
            ) : null}
            <Text font={12} foregroundStyle="secondaryLabel" padding={{ horizontal: 20, bottom: 12 }} frame={FILL_LEADING}>
              列表只显示尾号，点对应项可查看完整号码。设置 did 后会尝试验证并自动填入 iid；也可手动填写 iid 和 uid。每次点“确定”立即保存。播放时先用 did 和 iid 获取地址，失败时仍尝试默认身份；当前单集接口不使用 uid。
            </Text>
          </VStack>
          <VStack spacing={0} frame={FILL_LEADING} background={CARD}>
            <Text font={14} fontWeight="medium" padding={{ horizontal: 20, top: 16, bottom: 8 }} frame={FILL_LEADING}>
              抓包工具
            </Text>
            <Link url={LOON_IMPORT_URL}>
              <HStack spacing={8} padding={{ horizontal: 20 }} frame={{ maxWidth: "infinity", minHeight: 52 }} contentShape="rect">
                <VStack spacing={3} frame={FILL_LEADING}>
                  <Text font={14} foregroundStyle="label" frame={FILL_LEADING}>Loon 插件</Text>
                  <Text font={12} foregroundStyle="secondaryLabel" frame={FILL_LEADING}>从红果 App 请求抓取 iid</Text>
                </VStack>
                <Spacer />
                <Text font={14} foregroundStyle={BRAND_COLOR}>导入</Text>
                <Image systemName="arrow.up.right" font={12} foregroundStyle={BRAND_COLOR} />
              </HStack>
            </Link>
            <Text font={12} foregroundStyle="secondaryLabel" padding={{ horizontal: 20, top: 8, bottom: 12 }} frame={FILL_LEADING}>
              导入后在 Loon 启用插件、HTTPS 解密并信任证书，再打开手机红果 App。抓到 iid 时，点 Loon 通知复制，回到上方“安装号 iid”填入。插件只在 Loon 本机保存号码，不会自动写入这里。
            </Text>
          </VStack>
          <Text font={12} foregroundStyle="secondaryLabel" padding={{ horizontal: 4 }} frame={FILL_LEADING}>
            使用 Quantumult X 或其他抓包工具时，也可以在红果 App 的请求地址中查找 iid=，复制等号后的数字，点上方“安装号 iid”填入。目前仅 Loon 提供一键导入。
          </Text>
        </VStack>
      </ScrollView>
    </VStack>
  )
}
