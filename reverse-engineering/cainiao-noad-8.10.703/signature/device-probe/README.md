# 菜鸟 8.10.703 设备初始化探针

此探针只适用于仓库中的 `Cainiao_8.10.703_NoAd.ipa`（主程序 UUID `b1608e9a-427d-37ad-9fc9-2697b46c1888`）。它在 App 进程内记录四个 Objective-C 初始化方法的进入和返回状态，用于判断离线模型缺失的真实初始化链是否执行。**它不是本地签名实现，也不能让 Scripting 小组件立即自动签名。**

日志包含时间戳、事件名、状态 `0/1`、`requestType`、返回容器的元素数量及已知字段的字符串长度，不记录 `authCode`、Cookie、sid、签名值、参数内容或原始地址。探针只读检查分发器与 SDK 上下文槽是否为空，并记录签名入口的调用与非空返回。第八版检查字典中小组件使用的三个已知字段长度，不输出字段值。日志留在该 App 的 `Documents/CNTrace.log`，探针本身不联网。

## 1. 编译

在安装了完整 Xcode 和 iPhoneOS SDK 的 Mac 上运行：

```sh
cd reverse-engineering/cainiao-noad-8.10.703/signature/device-probe
./build.sh
```

输出为 `CNTrace.dylib`。然后生成可供自签的 IPA：

```sh
python3 make_unsigned_ipa.py
python3 verify_ipa.py Cainiao_CNTrace_unsigned.ipa
```

输出文件是 `Cainiao_CNTrace_unsigned.ipa`。它已包含探针、启动加载命令和文件共享配置，但**原始签名因修改而失效**，必须由你的自签工具重新签名后才能装机。

## 2. 注入、自签和安装

把 `Cainiao_CNTrace_unsigned.ipa` 交给你已有的自签工具：

1. 选择**重新签名**整个 IPA，包含内嵌的 `Frameworks/CNTrace.dylib`。不要再次注入探针。
2. 安装到测试 iPhone。保留原版 App 和用户数据的备份；重签应用可能使用不同的应用身份。
3. 如工具导出了已签 IPA，在安装前检查：

```sh
python3 verify_ipa.py /path/to/your-signed-Cainiao.ipa
```

该检查只确认 ZIP、UUID、加载命令、平台和文件共享开关；它不能证明签名证书有效或 App 能在设备启动。

## 3. 运行与回传

如果这是第二次安装探针，先在 Finder 文件共享中删除旧的 `CNTrace.log`，避免两轮日志混在一起。随后启动重签的菜鸟，进入包裹列表并手动刷新一次，等待约 30 秒，然后彻底关闭 App。导出日志：

1. 用数据线连接 iPhone 和 Mac，在手机上点“信任”，在 Mac 的 Finder 侧边栏选择这台 iPhone。
2. 打开 Finder 的“文件”标签，找到重签后的菜鸟应用。
3. 把 `CNTrace.log` 拖到 Mac 桌面，再把这个文件发给我。文件位于 App 的 `Documents` 目录，Finder 文件共享通常直接显示该目录的内容。

若 Finder 没有显示该应用或日志，让我知道自签工具名称及安装后的应用名称；先不要重装或删除 App，以免清掉日志。**不要**发 Cookie、sid、authCode 或抓包原文。

预期至少出现 `target_uuid_match 1` 和对应的 `*_hooked 1`。`*_enter 1` 代表真实流程到达该方法；`*_return_positive 0/1` 或 `*_return_nonzero 0/1` 可确定初始化停在哪一步。若 App 启动即闪退，请提供系统崩溃日志和注入工具名称、版本，不需要账号资料。

## 当前限制

第八版已在 iPhone 上确认三个返回字段的长度。当前设备侧状态检查已经覆盖初始化、路由、方法选择和输出形状；它不能生成 `x-sign` 或 `x-mini-wua`。

## 首轮设备结果与修正

2026-11-11 的首轮设备日志显示 `target_uuid_match 1`，且 `security_private_enter 1` 与 `security_private_return_positive 1`。这证明目标 App 真实执行了私有初始化方法并得到正返回；不能仅凭此认定签名已可用。首版误把公开 `initialize:withCustomBundlePath:` 当成类方法，实际它与私有方法同在实例方法表中；第二版已修正钩子类型，并在主队列和私有初始化入口重试另外两个插件钩子。

第二轮设备日志显示公开与私有初始化均进入并返回正值，`MainPlugin` 与 `MiddleTierPlugin` 类在私有初始化时已存在，但两个 `initializePlugin:` 实例方法钩子没有找到方法。第三版改查类方法，并在初始化返回后检查固定样本的分发器、SDK 上下文及两个关键字段是否已设置。只报告状态，不输出指针或字段值。

第三版在设备上闪退。系统崩溃报告显示 `traced_main_initialize` 内发生 `objc_storeStrong` → `objc_retain`，无效地址为 `0x20`。这是探针把插件原生入参声明成 Objective-C `id` 后由 ARC 自动保留造成的。第四版将钩子参数声明为原始 `uintptr_t`，关闭 ARC；构建后确认 dylib 不再引用 `objc_retain` 或 `objc_storeStrong`。

第四版设备日志显示 `MainPlugin`、公开与私有 SecurityGuard、`MiddleTierPlugin` 均进入并返回有效状态；开放分发器、Unified 分发器和 SDK 上下文均非空，`ctx+0x98` 与离线切片缺失的 `ctx+0xa8` 也非空。第五版转向四个已定位的签名方法，只记录是否调用以及返回指针是否为空，用来确定包裹查询实际使用的签名分支。此结果仍不足以宣称小组件已有可用本地签名。

第五版设备日志显示刷新包裹期间 `SecurityGuardOpenSecureSignature signRequest:authCode:` 调用 67 次，返回均非空；其他三个已挂钩入口未调用。用户确认包裹列表正常更新。第六版只增加 `requestType` 数字及 `getMiniWua:error:`、`getWua:error:`、`getSecurityFactors:error:` 的调用状态，以区分签名类型和 WUA 路径。仍未获取签名结果或完整可移植算法。

第六版设备日志显示 45 次直接签名的 `requestType` 均为 `3`，166 次 Unified 安全因子调用均返回非空；mini-wua 和 wua 专用方法虽已挂钩，却没有调用。第七版核对两个返回对象的实际类型、字符串长度、字典元素数，以及 `x-sign`、`x-mini-wua`、`x-sgext` 三个已知键是否存在。仅凭非空返回不能断言包含小组件所需的所有签名头。

第七版设备日志显示直接签名 60 次，均为 `requestType=3`，返回长度 40 的字符串；Unified 安全因子调用 161 次，均返回字典，157 次含 4 项、4 次含 5 项，全部包含 `x-sign`、`x-mini-wua`、`x-sgext` 键。第八版仅检查这三个值是否为字符串及其长度，以确定离线候选应对照哪条结果。未记录任何值或凭据。

第八版设备日志中，Unified `x-sign` 148 次均长 102；`x-mini-wua` 的长度分布是 81/177/217，`x-sgext` 是 152/156。直接 SecureSignature 50 次均为 `requestType=3`、40 字符。Mac 的 `devicectl` 目前可从已配对的测试设备直接只读复制 `Documents/CNTrace.log`，后续读取同一探针日志无需用户在 Finder 手工导出。下一步转向固定公开输入对照和离线算法，不再为长度或非空状态重复自签。
