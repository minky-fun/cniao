import { Button, HStack, Image, Script, ScrollView, Spacer, Text, VStack, useState } from "scripting"
import { BRAND_COLOR, FILL_LEADING, PAGE_FRAME } from "./Common"

const STEPS = [
  '打开手机红果 App，点右下角“我的”，再点右上角的菜单。',
  '在菜单里点“设置”。',
  '拉到最下面，点“关于红果”。',
  '快速连续点击版本号。',
  '弹出页面里的 device_id 是 did，user_id 是 uid；点数字可复制。',
]

/** 按桌面端的五张原始截图逐步展示手机设备号查看指引。 */
export function DeviceGuideView({ onClose }: { onClose: () => void }) {
  const [step, setStep] = useState(0)

  return (
    <VStack spacing={0} frame={PAGE_FRAME} background={{ light: "#F6F6F6", dark: "#131414" }}
      navigationTitle="查看手机设备号" navigationBarTitleDisplayMode="inline">
      <HStack spacing={4} padding={{ horizontal: 20, top: 12, bottom: 12 }} frame={FILL_LEADING}>
        {STEPS.map((_, index) => (
          <Button key={index} title={`第 ${index + 1} 步`} action={() => setStep(index)}
            buttonStyle="plain" foregroundStyle={step === index ? BRAND_COLOR : "secondaryLabel"}
            frame={{ maxWidth: "infinity", minHeight: 36 }} />
        ))}
      </HStack>
      <ScrollView scrollIndicator="hidden" frame={{ maxWidth: "infinity", maxHeight: "infinity" }}>
        <VStack spacing={12} padding={{ horizontal: 16, bottom: 16 }} frame={FILL_LEADING}>
          <Text font={14} frame={FILL_LEADING}>{`${step + 1}. ${STEPS[step]}`}</Text>
          <Image
            filePath={`${Script.directory}/assets/phone-device-step-${step + 1}.jpg`}
            resizable
            scaleToFit
            frame={{ maxWidth: "infinity", height: 680 }}
          />
          {step === STEPS.length - 1 ? (
            <Text font={12} foregroundStyle="secondaryLabel" frame={FILL_LEADING}>
              安装号 iid 不在这个页面显示，设置时可以留空。
            </Text>
          ) : null}
        </VStack>
      </ScrollView>
      <HStack spacing={12} padding={{ horizontal: 20, top: 8, bottom: 12 }} frame={FILL_LEADING}>
        {step > 0 ? <Button title="上一步" action={() => setStep(step - 1)} /> : null}
        <Spacer />
        <Text font={12} foregroundStyle="secondaryLabel">{`${step + 1} / ${STEPS.length}`}</Text>
        {step < STEPS.length - 1
          ? <Button title="下一步" action={() => setStep(step + 1)} />
          : <Button title="知道了" action={onClose} />}
      </HStack>
    </VStack>
  )
}
