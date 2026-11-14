# 红果 1.2.27 Medusa V5 签名升级分析

分析日期：2026-11-12。分析方法与边界沿用 [播放协议报告](hongguo-download-1.2.21.md)。

## 样本与工具

- 用户下载的桌面端新版本：`/Users/minkyyang/Downloads/红果短剧.app`，`Info.plist` 版本 `1.2.27`。
- arm64 切片：`work/hongguo-1.2.27/hgplayer-arm64`，SHA-256 `db618cc9faa497cd1ed04664a640b0f627feffdbcd432220f8e706d2246043ef`（26,965,074 字节；1.2.21 为 `da3584d9…`，24,714,866 字节）。
- 使用 rea 6.8.0（npm `rea-agents`，Node 22）的 `inspect-go-binary`；未配置 Ghidra/Hopper/IDA/Kuna 引擎，深度反编译仍靠 Go 的 `debug/gosym` + `arm64asm`（沿用 `work/hongguo-download-analysis` 的 `main.go`/`annotate.py` 工具，已复制到新目录）。
- 分析目录 `work/hongguo-1.2.27/`（gitignored，含符号 dump、V5 反汇编、探针脚本）。

## 符号表全量 diff（1.2.21 → 1.2.27）

`^hg-go` 符号 1285 → 1548。协议层变化：

- **新增 crypto V5 套件**（约 21.6 KB 机器码）：`BuildMedusaV5`、`XGorgonV5`、`sealV5`、`compactCipherV5`、`aesV3V5`、`MetasecImage`、`NewField13Image`、`(*Field13Image).Digest/digestAt`、`(*f13vm).*`（`run/step/runTable/opBits/alu/branch/immediate/transfer/unaligned/callback/makeTables`）、`(*f13mem).*`（`read/write/fill/copyMem/str/decodeLiteral`）。
- **旧算法字节级未变**：`BuildMedusaFor`、`TTEncryptV5`、`HeliosFor`、`xgorgonWith`、`rc4Gorgon` 等大小与 1.2.21 完全一致（仅地址平移）。
- `sign.(*Signer).Sign` 3104→2496，拆出 `buildMedusa`/`buildGorgon`；两者先查 signer 字段 184 字节 bit0，置位走 V5（`BuildMedusaV5`/`XGorgonV5`），失败或未置位回退旧路径。
- `XGorgonV5` 反汇编确认与 V3 Gorgon 同算法（md5(query)+md5(body)+RC4），输出格式不变。
- 节点域名列表（12 个 `api[35]-normal-*.fqnovel.com`）无变化。
- 新增 App 层 UI/账号功能（Folders、Dislike、UserFavorites 等）与 IID 管理（`PickCustomIID`/`deriveIIDs`），与播放协议无关。

## 关键静态结构

- `f13vm`：32 位自定义操作码解释器，`step` 读取 4 字节指令、低 6 位为类别，63 项跳转表（位于 `0x1010f5ce0`）只指向 5 个真实处理器 + 错误桩：
  - class 1/16/19/22/24/26/28/31/40/47/49/61/62/63 → opBits
  - class 2/17 → alu；class 3/13/20/29/43/45 → branch；class 4/6/15/33/48/52/53/55/59 → immediate；其余 → 错误桩
  - `unaligned`/`callback`/`runTable`/`makeTables` 为处理器内部子调用。
- `MetasecImage`（`sync.Once` 包裹）解压内嵌 gzip blob：`(ptr,len)` 位于 `0x10193f850` → `0x1017a49a0` 长度 1,553,012 字节 gzip，解压后为 **4,501,136 字节的 AArch64 ELF**（`work/hongguo-1.2.27/metasec-image.bin`，e_machine 0xb7），即 F13 计算程序与数据，由 `f13vm` 执行。

## 服务端拒绝 V3 的实证（2026-11-12）

有界真实探针（纯 HTTPS、内存身份、不输出凭据），`work/hongguo-1.2.27/probe-hg-current.cjs` / `replay-variant.cjs`：

- HG 短剧生产模块：`device_register` 正常（HTTP 200，355-384 字节）；`multi_video_model/v1`（旧路径）全部 HTTP 200 + **0 字节**——3 节点 × 4 游客身份 × 24 请求。
- 1.2.27 桌面端实际请求（LLDB 只读、输出脱敏；本轮末分类器要求显式授权后已停止使用）：
  - 路径 `/novel/player/multi_video_model/player/v1`（旧 `/v1/` 多了 `player` 段）。
  - body 新增 `"dr_scene":"player"`，其余 biz_param/mixed_video_id_map 不变（279 字节 vs 旧 259）。
  - X-Medusa 1048 字符（V5）vs TS V3 实现 1012 字符，头部 20 字节封套相同（`little(3)+MAGIC` XOR seconds）；X-Gorgon（52 hex，`8404` 开头）、X-Helios（48）、X-Argus/X-Ladon（各 8）与 TS V3 完全同格式；UA 已含 Cronet 串，TS 一致。
- 重放实验：新路径 + dr_scene + V3 签名 → 仍 0 字节。**结论：服务端只接受 V5 Medusa，必须移植。**

## 公开参考实现核查

- 克隆 `aston314/hongguo-tv`（用户授权，`work/hongguo-tv-ref`）：其协议文档明确"公开搜索未取得可直接复用并校验的 medusa 实现"，TV 端仅用 Gorgon/Argus/Ladon（minimal 模式），无 V5。
- 网络检索：公开的抖音/红果 Medusa 逆向均为 unidbg 模拟 Android `libmetasec_ml.so` 的方案，无可移植算法实现。
- 结论与授权：需本地静态手翻 f13vm；用户已重新授权 LLDB 差分验证（沿用 1.2.21 方法论，只读调用原生函数逐字节对照 TS）。

## 当前接入状态

- 生产项目为 `scripts/HG 短剧/`；`scripts/红果/` 是旧参考项目。HG 1.0.6 原先使用单集 `/novel/player/video_model/v1/`，该已验证路径仍作为失败后的备用路径。
- 1.0.7 源码已接入 `core/f13vm.js`、`core/medusaV5.ts`、`core/multiPlayback.ts`，先用 V5 请求 `/novel/player/multi_video_model/player/v1`，再尝试原单集接口。用户填写的 did/iid 优先用于 V5，请求失败后尝试匿名身份；uid 未用于桌面端播放请求。
- `tools/package-hongguo.py` 已识别 `.js` 依赖和 `metasec-image.bin.gz` 资源，但按用户要求尚未生成安装包。Scripting iPhone 真机运行仍待验证。

## 1.0.7 开发进展（2026-11-14）

- F13 虚拟机移植草稿保存在忽略目录 `work/hongguo-1.2.27/f13vm-verified.js`，未接入脚本或安装包。使用桌面端 v1.2.27 的本机脱敏向量 `native-f13.json` 核对，20 字节输出逐字节一致。虚拟机约 30,714 步到达 `0xecc40` 出口。
- 按单个虚拟机实例采集的 2500 次桌面端 `step` 调用中，去除重入造成的重复快照后，前 2477 个状态的程序计数器和全部 32 个寄存器与草稿一致。修复了转移类分派、符号表映射、非对齐读写、回调参数和 `sumMd5` 尾部校验等误译。
- 用户解锁 Mac 后，以一次性 LLDB 断点观测桌面端真实 `sealV5` 调用；只记录参数长度、散列和 protobuf 字段结构，不落盘标识或签名。入口 protobuf 为 742 字节，另外有 16 字节、8 字节、32 字节及 1024 字节切片参数；`sealV5` 的第 15 个参数为 32 位时间戳。
- 根 protobuf 字段依次为 1、2、3、4、5、6、7、8、9、10、12、13、14、15、16、17、20、21、23、24；相较现有 V3 序列化，字段 19 不再存在。字段 23 的环境消息长度为 402 字节，含 1、2、3、5、6、7、8、12、13、14、15、16、17、18、19、20、22、23；现有 V3 代码缺少 8、15–20、22、23。设备消息字段形状与既有 1–38 字段一致，长度 272 字节。字段 24 仍为 125 字节。
- 仍需还原这些新增字段的确定来源，核对 `sealV5`/`compactCipherV5` 字节结果、整条 X-Medusa 与实际播放请求。单个 F13 向量通过不能代替整条 V5 签名验证；当前未接入生产源码，也未打包。
- `sealV5` 的入口及调用点反汇编已确认：参数 0 是完整 protobuf；先用参数 9–11 和栈上的 32 位数调用既有 `keyHash`，再对 protobuf 调用既有 `xmxor`。封装时写入随机数、校验位和时间戳，再交给新 `compactCipherV5`。后者调用新 `aesV3V5` 与既有 `(*aesV3).block`；不能直接把 V3 的 `transform` 当作已验证 V5 实现。
- 桌面端 `sealV5` 出口为 786 字节，编码为 Base64 后对应 1048 字符，与请求头实测长度一致。连续两次播放的环境字段 15、16、17、18、22、23 保持不变；字段 19、20 变化。仅凭两次观测无法认定变化公式，尚未写入源码。
- 后续第三次观测与 `BuildMedusaV5` 反汇编对照确认：环境字段 19 的 ZigZag 解码值就是请求秒级时间戳；字段 20 是 `285 * 时间戳 + 1`。环境字段 8 的 14 字节值 `xiaomi_8662_64` 可在桌面端二进制内找到，属于静态字符串。其他新增整数字段经过 ZigZag 解码分别为：15=1610、16=2、17=3310、18=3889278878、22=23=1561828021；这些值连续三次播放保持不变，还需静态确认常量来源。
- 核对其余环境字段：1 为 `1400 + rand.Intn(21)`；7 为 `10000 + rand.Intn(20000)`，均直接见 `BuildMedusaV5`；2=494471198、3=494471192、5=14。字段 2、3、15、17、18、22/23 的数值可在桌面二进制的连续常量表中找到。
- 根字段静态值相较 V3 变化：2=5、6=`646637794`、7=`7.4.3.32`、8=`v04.10.03-ml-android`、9=67764992、16=`A7FYrewKZsafeb7tSezALbte7`、21=369；字段 24 的 125 字节 JSON 也换了数值。环境字段 6=`v04.10.03.04-bugfix`、14=`7.4.3.32`。这些字符串均与二进制常量匹配。
- 根字段 15 的嵌套计数消息为 16 字节，字段 1=1074、2=10、3=1388734、5=4083511345。设备消息的 34 号字段由 `Redmi` 改为 `Xiaomi`，增加 1 字节。忽略目录中的 `v5-proto-shape.cjs` 使用合成设备号复现出设备 272、环境 402、根 742 字节，与桌面端结构长度完全一致；尚未验证真实字段值逐字节相同。
- `compactCipherV5` 已用桌面端实际输入进行内存对照：新签名密钥由二进制静态十六进制串解码；两半分别 MD5 后作为 AES 密钥和初始向量。1024 字节替换表来自 `metasec-image.bin` 偏移 1,047,801。四个分支的初始字、列顺序和 16 项位置顺序均与 V3 不同；输入抽样位和加密位写回规则也更换。
- 忽略目录 `v5-aes-compare.cjs` 通过内存替换旧实现中的上述常量与位映射，和桌面端紧凑加密输出 **762 字节逐字节一致**。密钥展开 48 字节、选出的 32 字节、区块加密 32 字节也分别一致。进一步在 416 次桌面端调用中验证，时间分支 0/1/2/3 分别为 103/95/117/101 次，四项对照均 416/416 通过，零异常。调试过程只在进程内存传递原始输入，不落盘请求内容或签名。测试仍仅针对封装末段的同一原始输入，不等同完整 X-Medusa 已对齐；`sealV5` 前半段待验证。
- 忽略目录 `v5-seal-compare.cjs` 与 `trace_seal_compare.py` 又在桌面端真实请求中逐字节核对完整封装：`keyHash`/`xmxor`、8 字节前缀、随机数、校验位和扩散得到的 **761 字节** `compactCipherV5` 输入完全一致；包括 24 字节头部在内的 **786 字节** `sealV5` 输出完全一致。上述一次对照与 416 次紧凑加密对照仍未验证 `BuildMedusaV5` 的整个 protobuf 字节值和 HG 脚本实际请求。

## 最终对照与请求探针

- `v5-proto-compare.cjs` 使用桌面端真实播放请求的随机输入，复现完整根消息 **742 字节**，包括环境消息和设备消息，逐字节一致。真实查询 383 字节、正文 279 字节的 SM3 与 F13 20 字节结果也逐字节一致；封装输入 761 字节、输出 786 字节一致。原生进程内存中的设备标识和签名仅用于即时对照，报告只保存长度、布尔结果和差异位置。
- 桌面端的公共查询参数与旧版基本相同：`version_code` 等仍为 `71332`，`version_name` 为 `7.4.3.32`。正文保持 `mixed_video_id_map:{"1004":[videoId]}`，`device_level` 为 4，新增 `dr_scene:"player"`；请求路径包含 `/player/v1`。
- F13 的桌面分支 `2/5/8/11/14` 可用，签名器通过改变 `_rticket` 寻找这些分支。生产模块的紧凑变换对四种时间分支的合成输入与已对照实现逐字节一致。
- 通过内存中的临时游客身份，1.0.7 生产模块向真实服务发送 V5 请求，得到 HTTP 200、约 24 KB 有效 JSON，并从播放模型解析出 **5 路**可用媒体流。探针只输出路径、状态、字节数和媒体流数量，未记录设备号、Cookie、签名或媒体地址。
- 未执行安装包生成与 iPhone 端交互验证。
