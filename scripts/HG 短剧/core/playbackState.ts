let pipPlaybackActive = false
let retainedPlayer: AVPlayer | null = null
let retainedVideoController: VideoPlaybackController | null = null
let retainedVideoControllerOff: (() => void) | null = null

/** 停止新版播放器的画中画监听并异步释放控制器。 */
function releaseRetainedVideoController(): void {
  retainedVideoControllerOff?.()
  retainedVideoControllerOff = null
  const controller = retainedVideoController
  retainedVideoController = null
  if (controller) void controller.dispose().catch(() => {})
}

/** 记录画中画状态，并在停止后释放保留的播放器。 */
export function setPipPlaybackActive(active: boolean): void {
  pipPlaybackActive = active
  if (!active && retainedPlayer) {
    try {
      retainedPlayer.dispose()
    } catch {}
    retainedPlayer = null
  }
  if (!active) releaseRetainedVideoController()
}

/** 供根页面判断关闭时是否应最小化脚本。 */
export function isPipPlaybackActive(): boolean {
  return pipPlaybackActive
}

/** 保留离开播放页时仍在画中画中播放的实例。 */
export function retainPipPlayer(player: AVPlayer): void {
  if (retainedPlayer && retainedPlayer !== player) {
    try {
      retainedPlayer.dispose()
    } catch {}
  }
  retainedPlayer = player
}

/** 页面关闭后保留 3.2.3 的画中画，并在画中画结束时释放控制器。 */
export function retainPipVideoController(controller: VideoPlaybackController): void {
  if (retainedVideoController && retainedVideoController !== controller) releaseRetainedVideoController()
  retainedVideoController = controller
  retainedVideoControllerOff = controller.on("pictureInPicture", state => {
    if (!state.active) setPipPlaybackActive(false)
  })
}

/** 显式释放保留的播放器并清除画中画标记。 */
export function releaseRetainedPlayer(): void {
  if (retainedPlayer) {
    try {
      retainedPlayer.dispose()
    } catch {}
    retainedPlayer = null
  }
  releaseRetainedVideoController()
  pipPlaybackActive = false
}
