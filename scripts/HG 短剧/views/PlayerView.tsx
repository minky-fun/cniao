import {
  AVPlayerView,
  Button,
  HStack,
  PIPStatus,
  ProgressView,
  ScrollView,
  Text,
  VideoPlaybackPlayer,
  VStack,
  ZStack,
  useEffect,
  useCallback,
  useObservable,
  useRef,
  useState,
} from "scripting"
import { fetchDetail } from "../core/api"
import {
  getAutoCacheEnabled,
  getAutoCacheEpisodeCount,
  isOfflineVideoCached,
  preloadOfflineVideo,
  type PrepareProgress,
} from "../core/mediaCache"
import { savePlayHistoryItem } from "../core/history"
import { formatEpisodeLabel } from "../core/format"
import {
  applyOfflineSource,
  loadOfflinePlayerData,
  resolvePlaybackSource,
  type OfflineLoadOptions,
} from "../core/playbackSource"
import type { PlayerData } from "../core/types"
import { retainPipPlayer, retainPipVideoController, setPipPlaybackActive } from "../core/playbackState"
import { CoverImage, ErrorView, FILL_LEADING, LoadingView, PAGE_FRAME, SERIES_SURFACE } from "./Common"
import { EpisodeGrid } from "./EpisodeGrid"
import { FavoriteButton } from "./FavoriteButton"

const PLAYER_HEIGHT = 220

// 横屏新版播放器需要明确的视图高度，避免控件挤在视频自身的宽高比区域内。
const VIDEO_PLAYBACK_HEIGHT = 360

const PLAY_AFTER_MOUNT_MS = 120

const PREPARE_PROGRESS_STEP = 0.05

const [scriptingMajor, scriptingMinor, scriptingPatch] = Device.appVersion.split(".").map(Number)

// 视频播放控制从 Scripting 3.2.3 起提供，后续版本继续使用原生全屏入口。
const USE_VIDEO_PLAYBACK_CONTROLLER = (
  scriptingMajor > 3
  || (scriptingMajor === 3 && (scriptingMinor > 2 || (scriptingMinor === 2 && scriptingPatch >= 3)))
)
  && Device.isiPhone
  && typeof VideoPlaybackController === "function"
  && typeof VideoPlaybackPlayer === "function"

const STAGE_LABEL: Record<PrepareProgress["stage"], string> = {
  fetching: "正在获取播放信息",
  downloading: "正在下载",
  decrypting: "正在本地解密",
  done: "准备完成",
}

/** 展示剧集播放页及收藏操作，按用户配置预加载并保存真实观看进度。 */
export function PlayerView({
  seriesId,
  initialVid,
  onOpenCache,
  onOpenHistory,
  onClose,
}: {
  seriesId: string
  initialVid?: string
  onOpenCache?: () => void
  onOpenHistory?: () => void
  onClose?: () => void
}) {
  const [data, setData] = useState<PlayerData | null>(null)
  const [currentVid, setCurrentVid] = useState(initialVid ?? "")
  const [isLoading, setIsLoading] = useState(true)
  const [errorMessage, setErrorMessage] = useState("")

  const [player] = useState(() => new AVPlayer())
  const [videoController] = useState<VideoPlaybackController | null>(() =>
    USE_VIDEO_PLAYBACK_CONTROLLER ? new VideoPlaybackController() : null)
  const pipStatus = useObservable<PIPStatus>(null)

  const loadedSourceRef = useRef("")

  const requestSeqRef = useRef(0)

  const prepareShownRef = useRef({ label: "", percent: 0 })

  const [switchLabel, setSwitchLabel] = useState("")

  const [source, setSource] = useState("")

  const [prepareLabel, setPrepareLabel] = useState("")
  const [preparePercent, setPreparePercent] = useState(0)

  const [surfaceKey, setSurfaceKey] = useState(0)

  const [isAudioReady, setIsAudioReady] = useState(false)

  const [isPlayerLoaded, setIsPlayerLoaded] = useState(false)
  const [videoSize, setVideoSize] = useState<{ width: number; height: number } | null>(null)
  const [isFullscreen, setIsFullscreen] = useState(false)
  const useAVPlayerView = !videoController || (videoSize !== null && videoSize.width <= videoSize.height)
  const useAVPlayerViewRef = useRef(useAVPlayerView)
  useAVPlayerViewRef.current = useAVPlayerView

  const pipValue = pipStatus.value

  const isPipActive = pipValue === "willStart" || pipValue === "didStart"
  const isPipActiveRef = useRef(false)
  if (useAVPlayerView) isPipActiveRef.current = isPipActive

  useEffect(() => {
    if (pipValue === "willStart" || pipValue === "didStart") {
      setPipPlaybackActive(true)
    } else if (pipValue === "willStop" || pipValue === "didStop") {
      setPipPlaybackActive(false)
    }
  }, [pipValue])

  /** 清除下载或解密进度提示。 */
  const clearPrepareProgress = useCallback(() => {
    const shown = prepareShownRef.current
    if (!shown.label && shown.percent === 0) return
    prepareShownRef.current = { label: "", percent: 0 }
    setPrepareLabel("")
    setPreparePercent(0)
  }, [])

  /** 按步长更新准备进度，减少页面刷新。 */
  const updatePrepareProgress = useCallback(
    ({ stage, progress }: PrepareProgress) => {
      if (stage === "done") {
        clearPrepareProgress()
        return
      }

      const label = STAGE_LABEL[stage]

      const percent = Math.round(progress / PREPARE_PROGRESS_STEP) * PREPARE_PROGRESS_STEP
      const shown = prepareShownRef.current
      if (shown.label === label && shown.percent === percent) return
      prepareShownRef.current = { label, percent }
      setPrepareLabel(label)
      setPreparePercent(percent)
    },
    [clearPrepareProgress]
  )

  /** 主动选集时恢复观看；异步切集完成后继续播放。 */
  const switchEpisode = useCallback((vid: string) => {
    if (!data || vid === currentVid) return

    const seq = requestSeqRef.current + 1
    requestSeqRef.current = seq

    if (useAVPlayerView) player.pause()
    else videoController?.pause()
    clearPrepareProgress()
    setErrorMessage("")
    setSwitchLabel("正在切换")

    /** 判断切集结果是否已被后续请求替代。 */
    const isStale = () => requestSeqRef.current !== seq

    resolvePlaybackSource(seriesId, data.seriesDetail, vid, {
      onProgress: updatePrepareProgress,
      protectedVideoIds: [currentVid, vid],
    })
      .then(({ url, meta }) => {

        if (isStale()) return

        if (!videoController && !player.setSource(url)) {
          throw new Error(`无法装载第 ${data.seriesDetail.vid_list.indexOf(vid) + 1} 集`)
        }
        if (!videoController) loadedSourceRef.current = url

        setData(prev => (prev ? applyOfflineSource(prev, vid, url, meta) : prev))

        if (videoController) {
          setVideoSize(null)
          setIsPlayerLoaded(false)
        }
        setCurrentVid(vid)
        setSource(url)
        if (!videoController) player.play()
      })
      .catch(error => {
        if (isStale()) return

        clearPrepareProgress()
        setErrorMessage(error instanceof Error ? error.message : String(error))

        const fallback = loadedSourceRef.current
        if (videoController && !useAVPlayerView) {
          if (fallback) void videoController.play().catch(() => {})
        } else if (fallback && player.setSource(fallback)) player.play()
      })
      .finally(() => {
        if (!isStale()) setSwitchLabel("")
      })
    },
    [data, currentVid, seriesId, player, videoController, useAVPlayerView, clearPrepareProgress, updatePrepareProgress]
  )

  /** 加载现有解密缓存及真实剧集信息。 */
  const applyOfflineLoad = async (vid: string, options: OfflineLoadOptions = {}) => {
    const { data: offlineData, meta } = await loadOfflinePlayerData(seriesId, vid, {
      ...options,
      onProgress: updatePrepareProgress,
    })
    if (videoController) setVideoSize(null)
    setIsPlayerLoaded(false)
    setData(offlineData)
    setCurrentVid(vid)
    setSource(offlineData.playerInfo.main_url)
  }

  /** 请求指定剧集并更新加载状态。 */
  const load = (vid: string) => {
    setIsLoading(true)
    setErrorMessage("")

    requestSeqRef.current += 1
    setSwitchLabel("")

    const seq = requestSeqRef.current
    /** 判断首次加载结果是否已被后续请求替代。 */
    const isStale = () => requestSeqRef.current !== seq

    /** 在视频准备完成之前先展示剧集详情。 */
    const showDetailEarly = (detail: PlayerData) => {
      if (isStale()) return
      setData(detail)
      setCurrentVid(vid)
    }

    applyOfflineLoad(vid, { onDetail: showDetailEarly })
      .catch(error => {
        clearPrepareProgress()

        setErrorMessage(error instanceof Error ? error.message : String(error))
      })
      .finally(() => setIsLoading(false))
  }

  useEffect(() => {
    if (initialVid) {
      load(initialVid)
      return
    }

    fetchDetail(seriesId)
      .then(result => {
        const firstVid = result.detail.vid_list[0]
        if (!firstVid) {
          setErrorMessage("该剧集暂无可播放内容")
          setIsLoading(false)
          return
        }
        load(firstVid)
      })
      .catch(error => {
        setErrorMessage(error instanceof Error ? error.message : String(error))
        setIsLoading(false)
      })
  }, [seriesId, initialVid])

  useEffect(() => {
    let cancelled = false
    SharedAudioSession.setCategory("playback", [])
      .then(() => SharedAudioSession.setActive(true))
      .then(() => {
        if (!cancelled) setIsAudioReady(true)
      })
      .catch(() => {

        if (!cancelled) setIsAudioReady(true)
      })

    return () => {
      cancelled = true
      SharedAudioSession.setActive(false).catch(() => {})
    }
  }, [])

  useEffect(() => {
    if (!useAVPlayerView) return
    if (!source || !isAudioReady) return
    if (loadedSourceRef.current === source) return

    if (player.setSource(source)) {
      loadedSourceRef.current = source
      setIsPlayerLoaded(true)
    }
  }, [player, useAVPlayerView, source, isAudioReady])

  useEffect(() => {
    if (!videoController || !source || !isAudioReady || !videoSize || useAVPlayerView) return
    let cancelled = false
    if (!loadedSourceRef.current) setIsPlayerLoaded(false)
    videoController.open(source, { backend: "system" })
      .then(() => {
        if (cancelled) return
        loadedSourceRef.current = source
        setIsPlayerLoaded(true)
        return videoController.play()
      })
      .catch(error => {
        if (!cancelled) setErrorMessage(error instanceof Error ? error.message : String(error))
      })
    return () => { cancelled = true }
  }, [videoController, source, isAudioReady, videoSize?.width, videoSize?.height, useAVPlayerView])

  // 按视频轨道的自然尺寸和文件旋转信息计算实际显示宽高。
  useEffect(() => {
    if (!videoController || !source) return
    let cancelled = false
    const asset = new AVAsset(source)

    Promise.all([asset.loadTracks("video"), asset.loadPreferredTransform()])
      .then(async ([tracks, transform]) => {
        const track = tracks[0]
        if (!track) throw new Error("视频没有画面轨道")
        const size = await track.loadNaturalSize()
        const width = Math.abs(transform.a) * size.width + Math.abs(transform.c) * size.height
        const height = Math.abs(transform.b) * size.width + Math.abs(transform.d) * size.height
        if (!(width > 0 && height > 0)) throw new Error("视频尺寸无效")
        if (!cancelled) setVideoSize({ width, height })
      })
      .catch(error => {
        if (!cancelled) setErrorMessage(error instanceof Error ? error.message : String(error))
      })
      .finally(() => asset.dispose())

    return () => { cancelled = true }
  }, [videoController, source])

  useEffect(() => {
    if (!useAVPlayerView) return
    if (!isPlayerLoaded) return

    player.onReadyToPlay = () => {
      player.play()
    }
    const timer = setTimeout(() => {
      player.play()
    }, PLAY_AFTER_MOUNT_MS)

    return () => {
      clearTimeout(timer)
      player.onReadyToPlay = undefined
    }
  }, [player, useAVPlayerView, isPlayerLoaded, surfaceKey])

  useEffect(() => {
    const detail = data?.seriesDetail
    if (!detail || !currentVid) return
    const epIndex = detail.vid_list.indexOf(currentVid)
    if (epIndex < 0) return

    savePlayHistoryItem({
      seriesId: detail.series_id || seriesId,
      title: detail.series_name,
      cover: detail.series_cover,
      totalEpisodes: detail.vid_list.length,
      lastEpisodeIndex: epIndex,
      lastVid: currentVid,
    })
  }, [data?.seriesDetail, currentVid, seriesId])

  // 每次切集重新补齐后续缓存，失败集在当前播放期间最多尝试三轮。
  useEffect(() => {
    const detail = data?.seriesDetail
    if (!detail || !currentVid || !isPlayerLoaded) return

    const currentIndex = detail.vid_list.indexOf(currentVid)
    if (currentIndex < 0) return

    let cancelled = false
    let timer: ReturnType<typeof setTimeout>
    const attempts = new Map<string, number>()

    /** 跳过已有缓存，补下载缺失剧集；单集失败不阻断队列，稍后有限重试。 */
    const replenish = async () => {
      if (cancelled || !getAutoCacheEnabled()) return
      let needsRetry = false

      // 按用户设置补齐后续集数，容量限制由缓存模块统一处理。
      for (let offset = 1; offset <= getAutoCacheEpisodeCount(); offset++) {
        if (cancelled || !getAutoCacheEnabled()) break
        const targetIndex = currentIndex + offset
        if (targetIndex >= detail.vid_list.length) break

        const targetVid = detail.vid_list[targetIndex]
        if (isOfflineVideoCached(targetVid)) continue
        const attempt = attempts.get(targetVid) ?? 0
        if (attempt >= 3) continue
        attempts.set(targetVid, attempt + 1)

        const label = formatEpisodeLabel(detail.series_name, targetIndex)
        const success = await preloadOfflineVideo(targetVid, {
          label,
          cover: detail.series_cover,
          seriesId,
          seriesTitle: detail.series_name,
          protectedVideoIds: [currentVid],
        })

        if (cancelled) return
        if (!success && attempt + 1 < 3) needsRetry = true
      }
      if (needsRetry && !cancelled && getAutoCacheEnabled()) {
        timer = setTimeout(replenish, 15000)
      }
    }

    timer = setTimeout(replenish, 1500)

    /** 切集或退出后停止旧窗口的补下载及重试，不再追加旧任务。 */
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [data?.seriesDetail, currentVid, isPlayerLoaded])

  useEffect(() => {
    if (pipValue === "didStop") setSurfaceKey(key => key + 1)
  }, [pipValue])

  useEffect(() => {
    if (!videoController) return
    /** 将新版播放器的画中画状态同步到现有脚本生命周期。 */
    const off = videoController.on("pictureInPicture", state => {
      isPipActiveRef.current = state.active
      setPipPlaybackActive(state.active)
    })
    return off
  }, [videoController])

  useEffect(() => {
    if (!videoController) return
    if (videoSize && videoSize.width < videoSize.height) {
      // 竖视频在进入原生全屏前就限定竖屏，避免全屏呈现先选择横屏。
      Device.supportedInterfaceOrientations = ["portrait"]
    } else if (isFullscreen && videoSize && videoSize.width > videoSize.height) {
      Device.supportedInterfaceOrientations = ["landscape"]
    } else {
      Device.supportedInterfaceOrientations = Device.userConfiguredInterfaceOrientations
    }
    return () => {
      Device.supportedInterfaceOrientations = Device.userConfiguredInterfaceOrientations
    }
  }, [videoController, isFullscreen, videoSize?.width, videoSize?.height])

  useEffect(() => {
    return () => {
      if (isPipActiveRef.current) {
        if (useAVPlayerViewRef.current) retainPipPlayer(player)
        else if (videoController) retainPipVideoController(videoController)
      } else {
        setPipPlaybackActive(false)
      }
      if (videoController && (!isPipActiveRef.current || useAVPlayerViewRef.current)) {
        void videoController.dispose().catch(() => {})
      }
      if (!isPipActiveRef.current || !useAVPlayerViewRef.current) player.dispose()
    }
  }, [player, videoController])

  const switchEpisodeRef = useRef(switchEpisode)
  switchEpisodeRef.current = switchEpisode

  const currentVidRef = useRef(currentVid)
  currentVidRef.current = currentVid
  const dataRef = useRef(data)
  dataRef.current = data

  useEffect(() => {
    /** 当前剧集播完后，沿用已有的连续播放顺序。 */
    const advance = () => {
      const currentData = dataRef.current
      const current = currentVidRef.current
      if (!currentData || !current) return

      const vidList = currentData.seriesDetail.vid_list
      const currentIndex = vidList.indexOf(current)
      if (currentIndex >= 0 && currentIndex < vidList.length - 1) {
        const nextVid = vidList[currentIndex + 1]
        switchEpisodeRef.current(nextVid)
      }
    }

    if (videoController && !useAVPlayerView) return videoController.on("ended", advance)
    player.onEnded = advance

    return () => {
      player.onEnded = undefined
    }
  }, [player, videoController, useAVPlayerView])

  const isPlayerBusy = isLoading || prepareLabel !== "" || switchLabel !== ""
    || (!!videoController && !!source && !isPlayerLoaded && !errorMessage)

  return (
    <VStack
      alignment="leading"
      spacing={0}
      frame={PAGE_FRAME}
      background={SERIES_SURFACE}
      navigationTitle="HG 短剧"
      navigationBarTitleDisplayMode="inline"
      safeAreaInset={data ? {
        bottom: {
          alignment: "center",
          spacing: 0,
          content: <FavoriteButton key={data.seriesDetail.series_id} record={{
            seriesId: data.seriesDetail.series_id,
            title: data.seriesDetail.series_name,
            cover: data.seriesDetail.series_cover,
            totalEpisodes: data.seriesDetail.vid_list.length,
          }} />,
        },
      } : undefined}
      toolbar={{
        topBarTrailing: [
          ...(onOpenHistory
            ? [
                <Button
                  title=""
                  systemImage="clock.arrow.circlepath"
                  action={onOpenHistory}
                />,
              ]
            : []),
          ...(onOpenCache ? [<Button title="缓存" action={onOpenCache} />] : []),
          ...(onClose ? [<Button title="关闭" action={onClose} />] : []),
        ],
      }}
    >

      <ZStack
        frame={{
          maxWidth: "infinity",
          minHeight: videoSize && !useAVPlayerView ? VIDEO_PLAYBACK_HEIGHT : PLAYER_HEIGHT,
          maxHeight: videoSize && !useAVPlayerView ? VIDEO_PLAYBACK_HEIGHT : PLAYER_HEIGHT,
        }}
        background="black"
      >
        {isPlayerLoaded && videoController && !useAVPlayerView ? (
          <VideoPlaybackPlayer
            controller={videoController}
            title={data?.seriesDetail.series_name}
            language="zh"
            videoGravity="resizeAspect"
            autoHideDelay={isFullscreen ? 1 : 3}
            showFullscreenButton={true}
            onFullscreenChange={setIsFullscreen}
            onError={error => setErrorMessage(error instanceof Error ? error.message : String(error))}
            frame={{
              maxWidth: "infinity",
              minHeight: VIDEO_PLAYBACK_HEIGHT,
              maxHeight: VIDEO_PLAYBACK_HEIGHT,
            }}
          />
        ) : isPlayerLoaded ? (
          <AVPlayerView
            key={surfaceKey}
            player={player}
            renderingMode="controller"
            showsPlaybackControls={true}
            pipStatus={pipStatus}
            allowsPictureInPicturePlayback={true}
            canStartPictureInPictureAutomaticallyFromInline={false}
            videoGravity="resizeAspect"
            frame={{ maxWidth: "infinity", maxHeight: "infinity" }}
          />
        ) : null}

        {isPlayerBusy ? (
          <VStack
            spacing={12}
            alignment="center"
            frame={{ maxWidth: "infinity", maxHeight: "infinity" }}
            background="black"
          >
            {prepareLabel ? (
              <ProgressView
                value={preparePercent}
                total={1.0}
                progressViewStyle="circular"
                tint="white"
                controlSize="regular"
              />
            ) : (
              <ProgressView
                progressViewStyle="circular"
                tint="white"
                controlSize="regular"
              />
            )}
            <Text font="footnote" foregroundStyle="white">
              {prepareLabel || switchLabel || "加载中…"}
            </Text>
          </VStack>
        ) : null}
      </ZStack>

      <ScrollView>
        {data ? (
          <EpisodeInfoPanel
            data={data}
            currentVid={currentVid}
            errorMessage={errorMessage}
            onSwitch={switchEpisode}
          />
        ) : errorMessage ? (
          <ErrorView message={errorMessage} onRetry={() => load(currentVid)} />
        ) : (
          <LoadingView />
        )}
      </ScrollView>
    </VStack>
  )
}

/** 按封面简介、分段选集的顺序展示视频下方信息。 */
function EpisodeInfoPanel({
  data,
  currentVid,
  errorMessage,
  onSwitch,
}: {
  data: PlayerData
  currentVid: string
  errorMessage: string
  onSwitch: (vid: string) => void
}) {
  const detail = data.seriesDetail

  return (
    <VStack alignment="leading" spacing={40} padding={{ horizontal: 16, top: 16, bottom: 24 }} frame={FILL_LEADING}>
      <VStack alignment="leading" spacing={12} frame={FILL_LEADING}>
        <HStack alignment="top" spacing={12} frame={FILL_LEADING}>
          <CoverImage url={detail.series_cover} width={56} height={76} cornerRadius={6} />
          <VStack alignment="leading" spacing={4} frame={FILL_LEADING}>
            <Text font={16} fontWeight="semibold" lineLimit={2} frame={FILL_LEADING}>
              {detail.series_name}
            </Text>
            <Text font={14} foregroundStyle="secondaryLabel" lineLimit={2} frame={FILL_LEADING}>
              {detail.series_intro}
            </Text>
          </VStack>
        </HStack>
        {errorMessage ? (
          <Text font="caption" foregroundStyle="systemOrange">
            {errorMessage}
          </Text>
        ) : null}
      </VStack>

      <VStack alignment="leading" spacing={18} frame={FILL_LEADING}>
        <Text font={16} fontWeight="semibold">选集</Text>
        <EpisodeGrid vids={detail.vid_list} currentVid={currentVid} onSelect={onSwitch} />
      </VStack>
    </VStack>
  )
}
