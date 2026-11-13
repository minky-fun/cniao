import { Button, HStack, Image, Script, ScrollView, Text, VStack, useState } from "scripting"
import { FILL_LEADING, PAGE_FRAME, THEME_COLOR } from "./Common"

const GUIDE_SURFACE = { light: "#F6F6F6", dark: "#131414" } as const
const TAB_SURFACE = { light: "#FFFFFF", dark: "#1D1E1E" } as const

const STEPS = [
  '打开手机红果 App，点右下角“我的”，再点右上角的菜单。',
  '在菜单里点“设置”。',
  '拉到最下面，点“关于红果”。',
  '快速连续点击版本号。',
  '弹出页面里的 device_id 是 did，user_id 是 uid；点数字可复制。',
]

/** 跟随外层主题配色，用顶部五个标签切换手机设备号截图。 */
export function DeviceGuideView() {
  const [step, setStep] = useState(0)

  return (
    <VStack spacing={0} frame={PAGE_FRAME}
      background={<VStack frame={PAGE_FRAME} background={GUIDE_SURFACE} ignoresSafeArea={{ regions: "container" }} />}
      foregroundStyle="label"
      navigationTitle="查看手机设备号" navigationBarTitleDisplayMode="inline"
      toolbarBackground={{ style: GUIDE_SURFACE, bars: ["navigationBar"] }}
      toolbarBackgroundVisibility={{ visibility: "visible", bars: ["navigationBar"] }}
    >
      <HStack spacing={6} padding={{ horizontal: 16, top: 12, bottom: 12 }} frame={FILL_LEADING}>
        {STEPS.map((_, index) => (
          <Button key={index} action={() => setStep(index)} buttonStyle="plain" frame={{ maxWidth: "infinity" }}>
            <Text font={13} fontWeight={step === index ? "semibold" : "regular"}
              foregroundStyle={step === index ? "white" : "label"}
              frame={{ maxWidth: "infinity", minHeight: 38 }}
              background={{ style: step === index ? THEME_COLOR : TAB_SURFACE,
                shape: { type: "rect", cornerRadius: 10 } }}>
              {`第 ${index + 1} 步`}
            </Text>
          </Button>
        ))}
      </HStack>
      <ScrollView scrollIndicator="hidden" frame={{ maxWidth: "infinity", maxHeight: "infinity" }}>
        <VStack spacing={12} padding={{ horizontal: 16, bottom: 16 }} frame={FILL_LEADING}>
          <Text font={14} foregroundStyle="label" frame={FILL_LEADING}>{`${step + 1}. ${STEPS[step]}`}</Text>
          <Image
            filePath={`${Script.directory}/assets/phone-device-step-${step + 1}.jpg`}
            resizable
            scaleToFit
            frame={{ maxWidth: "infinity", height: 680 }}
          />
          {step === STEPS.length - 1 ? (
            <Text font={12} foregroundStyle="secondaryLabel" frame={FILL_LEADING}>
              安装号 iid 不在这个页面显示；设置 did 后会尝试自动验证并填入。
            </Text>
          ) : null}
        </VStack>
      </ScrollView>
    </VStack>
  )
}
