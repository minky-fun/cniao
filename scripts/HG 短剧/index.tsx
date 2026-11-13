import { Navigation, Script } from "scripting"
import { App } from "./views/App"

async function run() {

  if (Script.supportsMinimization()) {
    Script.enableMinimize()
  }

  Script.onResume(details => {
    console.log("[红果] 脚本恢复运行:", details.resumeFromMinimized)
  })

  await Navigation.present({
    element: <App />,
    modalPresentationStyle: "fullScreen",
  })

  Script.exit()
}

run().catch(error => {
  console.error("红果启动失败:", error)
  Script.exit()
})
