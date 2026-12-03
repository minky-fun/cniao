# 菜鸟 8.10.703 设备初始化探针

此探针只适用于仓库中的 `Cainiao_8.10.703_NoAd.ipa`（主程序 UUID `b1608e9a-427d-37ad-9fc9-2697b46c1888`）。当前为第九版，保留已在设备使用的初始化和签名方法钩子，增加 SDK 元数据的集中只读采样。**它是定位本地签名缺参的采集包，小组件独立签名尚未完成。**

日志包含时间戳、事件名、状态、系统版本的三个整数、`requestType`、返回容器的元素数量及已知字段的长度，不记录 `authCode`、Cookie、token、sid、签名值、请求内容或原始地址。新增比较只报告包装字段是否与公开的 App 包标识、App 短版本号和系统版本一致，不输出字符串或运行时 XOR 字节的值。日志留在该 App 的 `Documents/CNTrace.log`，探针本身不联网。

## 1. 编译

在安装了完整 Xcode 和 iPhoneOS SDK 的 Mac 上运行：

```sh
cd reverse-engineering/cainiao-noad-8.10.703/signature/device-probe
./build.sh
```

输出为 `CNTrace.dylib`。然后生成可供自签的 IPA：

```sh
python3 make_unsigned_ipa.py
python3 verify_ipa.py ../../../../bao/CainiaoTrace.ipa
```

固定输出文件是仓库根目录 `bao/CainiaoTrace.ipa`。它已包含第九版探针、启动加载命令和文件共享配置，需由你的自签工具重新签名整个 IPA 后装机。`make_unsigned_ipa.py` 会核对源主程序摘要；`verify_ipa.py` 检查当前探针标记、唯一加载命令、ZIP 完整性、平台及日志未被打包。

## 2. 注入、自签和安装

把 `bao/CainiaoTrace.ipa` 交给你之前使用的自签工具：

1. 选择**重新签名**整个 IPA，包含内嵌的 `Frameworks/CNTrace.dylib`。不要再次注入探针。
2. 安装到测试 iPhone。保留原版 App 和用户数据的备份；重签应用可能使用不同的应用身份。
3. 如工具导出了已签 IPA，在安装前检查：

```sh
python3 verify_ipa.py /path/to/your-signed-Cainiao.ipa
```

该检查只确认 ZIP、UUID、加载命令、平台和文件共享开关；它不能证明签名证书有效或 App 能在设备启动。

## 3. 运行与回传

每次启动写入 `probe_revision 9` 和会话标记，无需为了区分新旧记录手工删除日志。请彻底关闭旧进程，启动新包，进入包裹列表并手动刷新两次，保持 App 前台、屏幕亮起约 60 秒，再导出日志。45 秒采样结束后会写入 `collection_window_complete 1`；该事件只表示采样窗口结束，不代表签名功能通过验收。导出日志：

1. 用数据线连接 iPhone 和 Mac，在手机上点“信任”，在 Mac 的 Finder 侧边栏选择这台 iPhone。
2. 打开 Finder 的“文件”标签，找到重签后的菜鸟应用。
3. 把 `CNTrace.log` 拖到 Mac 桌面，再把这个文件发给我。文件位于 App 的 `Documents` 目录，Finder 文件共享通常直接显示该目录的内容。

若 Finder 没有显示该应用或日志，让我知道自签工具名称及安装后的应用名称；先不要重装或删除 App，以免清掉日志。**不要**发 Cookie、sid、authCode 或抓包原文。

预期至少出现 `target_uuid_match 1` 和对应的 `*_hooked 1`。`*_enter 1` 代表真实流程到达该方法；`*_return_positive 0/1` 或 `*_return_nonzero 0/1` 可确定初始化停在哪一步。若 App 启动即闪退，请提供系统崩溃日志和注入工具名称、版本，不需要账号资料。

## 当前限制

第九版已在 Mac 通过 arm64/iOS 编译、原始二进制片段核对及 IPA 结构检查；尚未在 iPhone 验证启动、刷新与新增字段匹配。没有主动调用或替换 SDK 的 C 回调槽，也没有增加 C 函数内联补丁。第八版已有的三个签名返回字段长度检查保留，但这些形状不能证明独立签名正确。

## 第九版采样内容与下一步

采样阶段包括 MainPlugin/MiddleTier 返回、私有初始化前后、前两次 Unified 调用前后、主队列就绪，以及启动后 1/15/45 秒。只对固定 UUID 的 SDK `+0xa8/+0xb8/+0xc8/+0xd8` 包装头作有界 Mach 读取，检查 `+0xb0/+0xc0/+0xd0/+0xe0` 是否为原生构造器安装的预期函数。不会为了取得返回值而额外调用这些函数。已知公开字段的比较直接在有界字节上进行，日志只输出匹配结果。字段头、长度、缓冲区或运行时字节无法读取时分别报告，避免将未知误报为匹配失败。

`verify_metadata_sources.py` 实际执行固定二进制的短片段，核对解密后的 `CFBundleShortVersionString` 键、`infoDictionary/objectForKey:`、UTF-8 参数、`currentDevice/systemVersion`、配置 `+0x48/+0x50` 描述符以及三个 SDK getter 的字段偏移。消息返回在片段验证中使用公开合成对象和指针，不把它当作完整初始化。证据为 `metadata-source-evidence.json`，复现：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/device-probe/verify_metadata_sources.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
python3 -B reverse-engineering/cainiao-noad-8.10.703/signature/device-probe/summarize_log.py /path/to/CNTrace.log
```

日志摘要只使用最新会话及完整闭合的快照；`comparison_samples=0` 表示未取得比较证据，不等于字段不匹配。首要检查 `sdk_b8_matches_source`（App 短版本）及 `sdk_c8_matches_source`（系统版本），其次检查辅助对象与 Unified 调用/输出形状。若读取失败或匹配不符，应先排查包装布局和观察时机，不将模型比较结果当成设备的 SDK 错误。

整体进度暂估 **45%**，这是以最终验收为目标的工程判断，不是按代码量或通过测试数量计算。初始化路径和签名分支已有证据；独立生成完整安全因子、服务端验证及 Scripting 移植尚未完成。后续顺序为：

1. 用本包一次覆盖当前已知元数据缺口，验证真实 App 字段与静态来源的对应关系；本包不承诺覆盖未来尚未发现的依赖。
2. 将有证据的 App/系统版本描述符接入离线连续初始化，继续 LLC 和 Unified 路径，以公开输入验证签名计算与输出；保持未证实处的停止边界。
3. 完成可移植实现后再接入 Scripting，使用新查询验证服务端返回有效包裹结果，并检查自动续期和各尺寸小组件。只有该阶段通过，才发布更新的 `bao/Cainiao.scripting`。

## 首轮设备结果与修正

2026-11-11 的首轮设备日志显示 `target_uuid_match 1`，且 `security_private_enter 1` 与 `security_private_return_positive 1`。这证明目标 App 真实执行了私有初始化方法并得到正返回；不能仅凭此认定签名已可用。首版误把公开 `initialize:withCustomBundlePath:` 当成类方法，实际它与私有方法同在实例方法表中；第二版已修正钩子类型，并在主队列和私有初始化入口重试另外两个插件钩子。

第二轮设备日志显示公开与私有初始化均进入并返回正值，`MainPlugin` 与 `MiddleTierPlugin` 类在私有初始化时已存在，但两个 `initializePlugin:` 实例方法钩子没有找到方法。第三版改查类方法，并在初始化返回后检查固定样本的分发器、SDK 上下文及两个关键字段是否已设置。只报告状态，不输出指针或字段值。

第三版在设备上闪退。系统崩溃报告显示 `traced_main_initialize` 内发生 `objc_storeStrong` → `objc_retain`，无效地址为 `0x20`。这是探针把插件原生入参声明成 Objective-C `id` 后由 ARC 自动保留造成的。第四版将钩子参数声明为原始 `uintptr_t`，关闭 ARC；构建后确认 dylib 不再引用 `objc_retain` 或 `objc_storeStrong`。

第四版设备日志显示 `MainPlugin`、公开与私有 SecurityGuard、`MiddleTierPlugin` 均进入并返回有效状态；开放分发器、Unified 分发器和 SDK 上下文均非空，`ctx+0x98` 与离线切片缺失的 `ctx+0xa8` 也非空。第五版转向四个已定位的签名方法，只记录是否调用以及返回指针是否为空，用来确定包裹查询实际使用的签名分支。此结果仍不足以宣称小组件已有可用本地签名。

第五版设备日志显示刷新包裹期间 `SecurityGuardOpenSecureSignature signRequest:authCode:` 调用 67 次，返回均非空；其他三个已挂钩入口未调用。用户确认包裹列表正常更新。第六版只增加 `requestType` 数字及 `getMiniWua:error:`、`getWua:error:`、`getSecurityFactors:error:` 的调用状态，以区分签名类型和 WUA 路径。仍未获取签名结果或完整可移植算法。

第六版设备日志显示 45 次直接签名的 `requestType` 均为 `3`，166 次 Unified 安全因子调用均返回非空；mini-wua 和 wua 专用方法虽已挂钩，却没有调用。第七版核对两个返回对象的实际类型、字符串长度、字典元素数，以及 `x-sign`、`x-mini-wua`、`x-sgext` 三个已知键是否存在。仅凭非空返回不能断言包含小组件所需的所有签名头。

第七版设备日志显示直接签名 60 次，均为 `requestType=3`，返回长度 40 的字符串；Unified 安全因子调用 161 次，均返回字典，157 次含 4 项、4 次含 5 项，全部包含 `x-sign`、`x-mini-wua`、`x-sgext` 键。第八版仅检查这三个值是否为字符串及其长度，以确定离线候选应对照哪条结果。未记录任何值或凭据。

第八版设备日志中，Unified `x-sign` 148 次均长 102；`x-mini-wua` 的长度分布是 81/177/217，`x-sgext` 是 152/156。直接 SecureSignature 50 次均为 `requestType=3`、40 字符。Mac 的 `devicectl` 目前可从已配对的测试设备直接只读复制 `Documents/CNTrace.log`，后续读取同一探针日志无需用户在 Finder 手工导出。下一步转向固定公开输入对照和离线算法，不再为长度或非空状态重复自签。
