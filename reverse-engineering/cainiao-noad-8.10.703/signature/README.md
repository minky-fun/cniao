# 8.10.703 签名调用链与参考实现

## 当前结论

已还原 MTOP 输入构造，并让真实 `lvm_sig` 类型 19 路径在离线环境返回 **50 字节签名候选字符串**。现在解释循环、全部 **73 类已观察操作码**、调用控制、简单/复杂整数 ABI、公共函数/命令桥接以及 17 次 AES 已迁移至 TypeScript。两组输入分别执行 321,675 / 321,855 条 TS VM 指令，逐操作码次数与原生一致；TS 对照中原生 VM 入口以下的处理器与派发循环执行次数为 **0**，候选结果与相同输入/熵下的原生结果一致。

最新端到端评估：非零时间下的六组真实格式 MTOP 合成输入对照通过；统一安全模块缺少 `lvm_minilibc` 的加载错误已解决。探针已越过 `One +play:` 并执行其原生分发，现停在未完整初始化的错误报告分发器。详细边界和复现见文末。

**仍未完成可脱离原生运行时的完整签名器和服务端验证**：实际宿主计算与对象操作、模块装载/初始化/展开、SDS/SDK 状态及平台依赖尚未全部迁移。候选不能宣称为可替代客户端的 `x-sign`，也未完成 `x-mini-wua`、`wua` 或 `x-sgext`。本目录离线探针未接入小组件。下文保留历次边界，最新进展见文末。

样本为本目录上级归档的 8.10.703 去广告 IPA，主程序 SHA-256：`d305a955a56094e30bc693249e455fdae9fd8ba04cc2ec66e573ca02bb0e5b61`。地址均为该 Mach-O 的未滑移虚拟地址。本次分析未访问账号、未发送认证请求。

## 签名输入

`TBSDkSignUtility` 的普通入口位于 `0x10281e250`，安全因子入口位于 `0x10281f11c`。前者的字段读取、数组构造和拼接见 `mtop-sign-annotated.asm`，后者见 `security-factors-annotated.asm`。

基础数组的顺序如下，以 `&` 连接，原生 nil 字典项转为空串：

```text
readUtdid()
headers[x-uid]
headers[x-reqbiz-ext]
appKey
lowercaseHex(MD5(UTF8(dataJson)))
protocol[x-t]
api
version
protocol[x-sid]
protocol[x-ttid]
protocol[x-devid]
protocol[x-location].split(",")[1]
protocol[x-location].split(",")[0]
```

位置字段仅在恰好拆成两段时取值，否则保留两个空槽位；这里使用原始索引，不把它们猜成经度或纬度。业务参数先经过 `toJsonString:`，参考实现要求调用方提供该阶段的原始 JSON 字符串，不尝试重建其字典排序或猜测序列化规则。

接下来加入 `x-extdata` 的规则因入口而异：

| 入口 | extdata 槽位 |
| --- | --- |
| `getMtopSign...` | 只有 `headers[x-exttype]` 为 `isv_open_api` 或 `inner_open_api` 时加入，即使 extdata 为空也保留槽位；证据 `0x10281e780` 至 `0x10281e7f4` |
| `getSecurityFactors...` | 始终加入 `headers[x-extdata]`，空值也占槽位；证据 `0x10281f610` 至 `0x10281f62c` |

之后两者依次追加：`headers[x-features]`、`headers[x-router-id]`、`headers[x-place-id]`、`protocol[x-open-biz]`、`protocol[x-mini-appkey]`、`protocol[x-req-appkey]`、`protocol[x-act]`、`protocol[x-open-biz-data]`。普通入口为 21 个基础及追加字段，命中 open API 类型后为 22 个；安全因子入口固定 22 个。字段值自身可能包含 `&`，这些计数描述数组槽位，不代表可对最终字符串盲目拆分。

## 计算分支与追踪边界

| 分支 | 已确认行为 | 地址 |
| --- | --- | --- |
| `useSecurityGuard=false` | 对拼接输入和 `appSecret` 的 UTF-8 字节执行 `CCHmac`，算法常量 0（SHA-1），20 字节按 `%02x` 输出 40 字符小写 hex | 分支 `0x10281ea08`；`TBSDKSecurity hmacsha1:key:` 为 `0x102813c04`，调用点 `0x102813cb4` |
| MiddleTier | `TBSDKSecurity sign:input:` 传入 `appkey`、UTF-8 `data` 和环境 `env`，调用 `getSign:error:` 并读取返回 `x-sign` | `0x102813564`；`SecurityGuardOpenMiddleTierGeneric getSign:error:` 为 `0x102b71508` |
| 旧 SecurityGuard | 创建参数上下文，传入 input、appKey、requestType 和 authCode，再调用 `signRequest:authCode:` | `TBSDkSignUtility sign:input:` 为 `0x10281ec64` |
| Unified | 将输入、appkey、env、api、useWua 和 extendParas 交给 `getSecurityFactors:error:`，返回安全因子字典 | `TBSDKSecurity factorSign...` 为 `0x1028138fc`；`SecurityGuardOpenUnifiedSecurity getSecurityFactors:error:` 为 `0x102b593cc` |

MiddleTier 的 `getSign:error:` 继续构建上下文并调用 `signRequest:authCode:`（`0x102b71a84` 至 `0x102b71a90`）。开放签名包装器的核心调用位于 `0x102ab5710`，命令值 `10701`，通过地址 `0x1068f6788` 中的函数指针执行；Unified 核心调用位于 `0x102b5a08c`，命令值由两条指令组成 `0x11eba`，通过 `0x1068fbe50` 中的函数指针执行。

以上两个指针所在节均为 `__bss`、`S_ZEROFILL`，静态文件不直接保存其运行值；但这不代表不能从初始化代码追踪目标。继续分析后，已定位下面两个写入位置，修正此前只停留在零填充节的分析边界。`dispatch-boundaries.json` 保存最新状态。

### 新定位的初始化与分发路径

- `SecurityGuardOpenInitialize privateInitialize:withCustomBundlePath:`（入口 `0x102abb5f4`）在 `0x102abb860` 通过 `ADR` 取到 `0x102ae03ac`，在 `0x102abb868` 写入 `0x1068f6788`，见 `dispatcher-install.asm`。这条路径的分发器目标已经可以静态确定，尚未在目标进程验证其执行状态。
- `MiddleTierPlugin initializePlugin:`（`0x102b6d0b0`）在 `0x102b6d14c` 将调用方参数寄存器 `x2` 写入 `0x1068fbe50`；`nativeEntry`（`0x102b6d160`）返回 `0x102b3bb28`。见 `plugin-dispatcher-install.asm`。尚未完成调用方参数来源与该 nativeEntry 的完整计算追踪。
- `0x102ae03ac` 对正命令号进行拆分，然后跳到 `0x102aa973c`；对已确认命令 `10701`，对应的三个分发编号为 `1 / 7 / 1`。见 `core-command-dispatch.asm`。这些是分发编号，不是签名算法或密钥。
- `0x102aa973c` 既可能进入 `0x102abfaec` 路径，也可能从 `0x1068f7ea0` / `0x1068f7ea8` 的运行时注册表查找处理函数：查找过程在 `0x102aa937c`，返回的处理指针在 `0x102aa9898` 间接调用。`handler-lookup.asm` 可见注册项与上下文值之间的 XOR 指针编码；`handler-registration.asm` 对应注册入口。本轮已继续定位 `10701` 的公开处理函数注册，详见下节；完整签名计算仍未还原。

`trace_dispatchers.py` 在核对样本 SHA-256 后扫描相邻 ADRP/STR 指令候选，输出 `dispatcher-stores.json`。该扫描不是控制流或寄存器活跃性分析，候选须由上述定点反汇编复核，不能声称覆盖所有指针写入形式。

### 已复核的处理项注册与请求类型转换

本轮加入 `probe_native.py`，用 Unicorn 隔离执行固定样本的有限路由和解码片段。`native-routing-evidence.json` 可直接从归档 IPA 重建。它使用合成函数表回调收集编号和地址，回调返回 0；不执行签名处理函数，不模拟签名成功。所有地址均在主程序摘要匹配后使用，片段有时间、指令数和结束地址限制。

1. 核心表 `0x1068f5e40` 由 `0x102aa9a30` 分配。表的四项依次是注册 `0x102aa9658`、调用包装 `0x102aa98d4`、分发 `0x102aa973c`、另一包装 `0x102aa9940`。见 `core-table-install.asm`。
2. 注册函数 `0x102ae0930` 实际提交 20 项。调用点 `0x102ae0ab4` 将 `(1,7,1,flag=1)` 绑定至 `0x102ae051c`，对应公开命令 `10701`。见 `open-command-registration.asm`。
3. `0x102ae051c` 不进行签名计算，而是将原始输入和错误指针转发给 `(1,4,1,flag=0)`。模拟执行核对了两个指针原样保留。见 `signature-forward.asm`。这与公开注册项 `(1,4,1,flag=1) → 0x102a87d54` **不同**：flag 0 和 1 使用独立注册根，不能把后者当成已定位的内部签名器。
4. MiddleTier 传入的 requestType 常量在 `0x1048297c8`，值为 7。`transferOpenSignType:`（`0x102ab58c4`）调用真实解码器后，0 至 11 的映射为 `[2,12,2,1,0,17,18,19,20,16,21,22]`，超出范围返回 23。因此 **MTOP 类型 7 转换为内部类型 19**。见 `sign-type-transfer.asm`。此前可见的类型 5/6/7 分支不是这条 MTOP 路径的直接计算证据。
5. 编码表的导入桩 `0x10442ddd0` 可解析到本样本中的 `_CMa03Q0IM8B3Ic`，真实地址 `0x102a653a4`。其逐字节逻辑是 `((source[i] - constant) & 255) XOR key[i % keyLength]`；此处是常量混淆解码，不能当作签名算法。见 `native-decoder.asm`。
6. MiddleTier 的字符串区 `0x1068fd856` 也已通过原生解码片段恢复为字段名 `data`；它并非未恢复的密钥或签名核心。对应初始化指令已包含在 `middle-tier.asm`。
7. Unified 注册前缀在 `0x102b3d750`：调用点 `0x102b3d834` 注册 `(7,34,2,flag=1) → 0x102b3d39c`。该处理函数在 `0x102b3d528` 继续调用 `(7,1,2,flag=0)`。见 `unified-command-registration.asm` 和 `unified-command-handler.asm`。这里只证明注册与转发，尚未完成 `0x1068fbe50` 调用方参数的来源验证或安全因子计算。

### 内部动态处理路径

核心分发器在查找普通注册表前调用 `0x102abfaec`。它通过 `0x1068f8708` 中的另一套动态处理项查找模块和索引；匹配成功时，将上下文、参数、数量 2 和目标索引装入结构，再调用 `(1,36,2)`。见 `dynamic-handler-execute.asm`。对 `(1,4,1)` 构造的查找编号为 `66010401`；这只是查找编号，不能由它推出签名结果。

动态条目的注册入口 `0x102abf804` 接收编号、模块上下文和目标索引。其调用方在 `0x102a67314`，从元数据读取 `isPublic`、`destIndex`、`index`，以及 `metainfo`、`stacksize` 等字段。字段名由真实解码代码复核，见 `metadata-handler-registration.asm` 和探针输出。`(1,36,2)` 的注册候选指向 `0x102a7362c`；该函数在 `0x102a738a8` 按模块表的 `+0x38` 项间接调用并传入索引、参数和输出指针，见 `module-execute.asm`。这说明仍需恢复实际加载的模块及该索引的实现，不能只移植外层字符串拼接。

归档 IPA 内还确认存在 `yw_1222.jpg`（133573 字节，SHA-256 `add1c126c9e52bdc4b16335ecfee0f463b0d97d82b98ce150754dd2a359c23dd`）和 `yw_1222_mwua.jpg`（86152 字节，SHA-256 `24ee8bcb38f40568da8547969d1506259fe4a6a92b27f0eb8af8cb884174e57a`）。尚未证实它们分别提供哪些签名数据，不能仅凭资源名称将其称为已恢复密钥。

本轮继续恢复了这两个内部命令的模块元数据映射，以及 `lvm_sig` 的真实宿主绑定和加载过程，见下节。完整计算与所需安全数据仍未还原，也没有签名输入输出对照。尚未生成 `x-sign` 或 `x-mini-wua`，没有完成用户要求的本地签名接入。主程序已解密并不等于这些计算已经还原。

### 已提取签名模块并复核 VM 加载

`probe_vm.py` 用真实 ARM64 加载器和解释器继续复核，结果保存在 `module-vm-evidence.json`。它接受归档 IPA 或主程序，先核对 SHA-256，再在隔离内存中运行；不启动 iOS 程序、不读取账号资料、不访问网络、不输出字节码常量或安全数据。

1. `0x102a885ac` 解码名称 `lvm_sig`，将描述符 `0x105530118` 交给 `(1,34,13,flag=0)`。描述符回调 `0x102abfdf4` 返回数据地址 `0x106682a00`、长度 **17608**。见 `signature-module-install.asm` 和 `signature-module-source.asm`。
2. 容器前四字节声明代码压缩流长 **17424**，其后依次为代码与 JSON 元数据两个独立 zlib 流。代码解压后 **34236** 字节；尾部元数据压缩流 **180** 字节。`module_container.py` 严格校验两个流的边界、结束标志、输出上限及字节码头，避免普通 `zlib.decompress` 忽略尾随数据造成漏读。
3. 元数据明确绑定 `66010401 → index 3`、`66011903 → index 4`、`66011904 → index 5`，均 `isPublic=0`。前者对应已追到的内部 `(1,4,1,flag=0)`。
4. `0x102a8f424` 的名称解码前缀对应静态宿主表 `0x1055302d8`，**165 项，每项 24 字节**。`(1,36,6)` 处理器 `0x102a73a88` 最终调用 `0x102a5475c` 注册。表中已核对 28 个 `AlgorithmHelper*` 和 10 个 `*LVMBridge`，包括 AES、MD5、HMAC-SHA1、Base64 和桥接函数。见 `host-bindings-install.asm`。这些是真实函数地址，不能把名字直接当作类型 19 的算法流程。
5. 使用真实表注册后，VM 构造器 `0x102a52988` 与模块加载器 `0x102a516ac` 完成加载，后者返回 **0**。真实导出分发表 `0x102a518ec` 通过导出数组将索引 3 转成代码区偏移 **0x5770**；代码区起于字节码 **0x214**，所以该入口在字节码 **0x5984**。见 `vm-export-dispatch.asm`。
6. 同一原生加载过程执行字符串区解码，逐字节规则为 `byte XOR ((initialKey + i*0x53) & 255)`，见 `vm-string-decode.asm`。这是字节码区段的混淆解码，并非签名计算。
7. 对空请求执行导出项 3，VM 返回值为 0，但业务错误被设置为 **1**。这直接说明“VM 返回 0”仅代表解释器完成调用，不能解释为签名成功。以公开合成 `INPUT`、appkey 和内部类型 **19** 执行时，观察到 16 次 `getCommonFunctionPtrLVMBridge`，然后经 `invokeFuncBridgeLVMBridge` 请求 **`(1,6,36,flag=0)`**。探针在这项未初始化的业务调用前抛出异常，绝不为它补一个成功返回值。

相关内嵌模块也已由同一容器解析器复核：

| 模块 | 原始容器地址 / 长度 | 已核对的元数据绑定 | 验证范围 |
| --- | --- | --- | --- |
| `lvm_sig` | `0x106682a00` / 17608 | `66010401 → 3` | 描述符、真实宿主表、VM 加载和合成参数执行边界 |
| `lvm_sds` | `0x1066871e0` / 26314 | `66010636 → 34` | 元数据匹配首个依赖命令；默认探针进入前停止，`--with-sds` 可继续执行真实导出项 |
| `lvm_unifiedsec` | `0x10669a7c8` / 34317 | `66070102 → 1` | 元数据匹配 Unified 的内部 `(7,1,2)`；调用方分发器来源和模块执行尚未验证 |

`--with-sds` 模式会另建真实 SDS 引擎，并按已核对的动态包装 ABI 将 `(1,6,36,0)` 转交导出项 34。本轮纠正了此前合成请求中 **appKey 与 authCode 放反** 的错误。先前“错误 1 后进入 `(1,14,5,0)`”实际来自空 appKey 分支，不能代表正确字段顺序下的签名主路径；对应负例现单独保存在 `module-sds-empty-appkey-evidence.json`。正确顺序的结果已重建为 `module-sds-evidence.json`，详见下节。

宿主加密函数仍会继续转发到 SecurityGuard 核心，例如 `AlgorithmHelperMd5`（`0x102aa3900`）构造请求后调用 `(1,2,1,flag=0)`，见 `algorithm-helper-md5.asm`。因此 165 项表的恢复解决了模块装载依赖，尚未恢复全部业务状态、加密处理和设备安全数据。

隔离依赖有明确限制：内存由有界单调分配器提供，释放延后；锁按单线程实现，TLS 与线程号为合成状态；时间固定为零；系统符号解析只映射固定样本中确实存在的导入桩。所有加密函数使用样本自身地址；未解析的导入或核心命令会中断。该环境不能代表 iPhone 进程，更不能作为服务端验证。

下一步需要继续恢复下述初始化依赖，取得 SDS 实际读取的安全数据和类型 19 的完整计算，再建立签名输入输出对照。**本地签名生成与小组件接入仍未完成**。

### 修正原生请求布局并定位 SDS 初始化缺口

此前 `probe_vm.py` 的合成请求错误地将第二、第三个指针当作 authCode、appKey。本轮按 Objective-C 调用寄存器和最终栈结构重新核对并修正；这也是前一轮错误 1 的直接原因。`signature-request-layout.asm` 与既有 `open-secure-signature-annotated.asm` 保留依据：

| 原生请求偏移 | 实际来源 | 指令证据 |
| --- | --- | --- |
| `+0x00` | 参数 HashMap | `0x102ab566c` |
| `+0x08` | appKey 的 UTF-8 C 字符串 | 参数 x3 在 `0x102ab546c` 保存为 x19，`0x102ab5698` 写入 |
| `+0x10` | authCode 的 UTF-8 C 字符串 | 上层 `signRequest:authCode:` 的 x3 在 `0x102ab44d4` 保存，经过 `objc_retain` 后由 `0x102ab4a58` 放入 x5；`0x102ab5464` 保存，`0x102ab56b0` 写入 |
| `+0x18` | 转换后的内部签名类型 19 | `0x102ab56b4` 写入低 32 位 |
| `+0x1c` | 零值槽 | 同一条指令写入高 32 位；不猜测用途 |

现在有三条独立复核路径，均先清零错误槽，避免将前一个空请求的错误当成新调用结果：

1. 非空合成 appKey、空 authCode，在 SDS 之前停止：命令为 `(1,6,36,0)`，见 `module-vm-evidence.json`。
2. 空 appKey、空 authCode，实际执行 SDS 导出项 34：VM 返回 0、业务错误 1、无输出，随后进入 `(1,14,5,0)`，见 `module-sds-empty-appkey-evidence.json`。这是参数拒绝路径，不是签名成功。
3. 非空合成 appKey、空 authCode，实际执行 SDS：越过上述拒绝分支，读取 SDS 模块相对偏移 **`0xabe8`** 的资源目录缓冲区槽；该槽为零。代码区 **`0x38d4`** 随后读取该对象的 `+0x48` 成员，实际 ARM64 指令 `0x102a2ba18` 访问未映射地址 `0x48`，解释器未返回。见 `module-sds-evidence.json`。此时错误槽的 99 是中间值，不能当成最终业务错误。

探针同时核对当前 VM 指令位置、资源目录槽的实际重定位地址和零值。它只将这一个已核对的空缓冲区读记录为已知停止点，其他内存错误继续抛出；不映射空页、不返回伪造输出。

对应初始化链也已定位：

- 原生 `0x102ab5a28` 装载 SDS 描述符后，在 `0x102ab5c6c` 将 SDK 上下文送给 **`(1,6,40,flag=0)`**，见 `sds-module-initialization.asm`。容器元数据明确将 **`66010640 → 导出项 38`**；真实导出表地址偏移为 **`0x8340`**。
- 导出项 38 的代码区 **`0x847c`** 将资源目录缓冲区保存至上述全局槽；该缓冲区与传入的 SDK 配置对象不是同一对象。`probe_sds.py` 通过真实加载器展开的指令验证槽地址和 store 操作，不输出原始字节码或数据常量。
- SDK 上下文由 `0x102a71164` 分配 **240 字节**。主初始化器在 `0x102aeb30c` 调用构造器，经 `0x102ae9d14` 存入全局 `0x1068f9e78`，之后在 `0x102aea5e0` 传给 SDS 初始化器。见 `sdk-context-constructor.asm`。
- 上下文 `+0x60/+0x68/+0x70/+0x78` 分别保存真实回调 `0x102a71530/0x102a7154c/0x102a71568/0x102a71584`，分别读取对象成员 `+0x10/+0x18/+0x20/+0x28` 并继续解码。见 `sdk-context-callbacks.asm`。尚未确认这些成员的业务名称，不把它们猜成某个设备标识或密钥。
- **纠正此前的对象混淆**：SDK 配置对象的 `+0x48` 确实为标志回调 `0x102a71500`，读取 bit 2，七组合成标志已核对。但 SDS 签名路径从 `0xabe8` 取到的是另一种 **104 字节资源目录缓冲区**，由 `0x102abf544` 创建，其 `+0x48` 为复制回调 **`0x102abf384`**。切片执行核对缓冲区内容等于 SDK 构造器的合成参数 2。此前将这里解释为 SDK bit-2 回调是错误的，现以原生代码及执行结果更正；见 `sds-resource-buffer.asm` 与 `sds-slice-evidence.json`。

`probe_sds.py` 目前可以执行真实 SDK 构造器，并核对以上回调地址。其输入为零标志、一个公开合成字符串和其余零参数，**不是 iPhone 的完整 SDK 配置**。构造时 `(1,1,3,0)` 按真实注册转发至 `0x102aed18c`，该处理器从样本状态读取字节；不人工填充返回值。

随后实际执行 SDS 导出项 38，经 `(1,37,1,flag=1)` 进入真实处理器 `0x102aa11fc`，在 `0x102aa17fc` 调用 Foundation 的 **`NSClassFromString`** 时停止。该探针没有实现 Objective-C 运行时；不返回猜测的类或消息结果。`sds-initialization-evidence.json` 明确记录初始化未返回、上下文槽尚未保存、未生成签名。这一停止点不能解释为“必须换一台设备”或“算法无法继续还原”，后续仍可继续分析相应原生路径及初始化输入来源。

`sds-runtime-gate.asm` 进一步保留了该检查的控制流：`0x102aa13f8` 调用检查器，把低字节保存到全局 `0x1068f7a48`；检查器先按字符串查找类和选择子，再发送 `instancesRespondToSelector:`。若此消息结果为零，`0x102aa1828` 跳过后续实例消息。处理器在 `0x102aa1438` 再按保存的低字节跳过后续区段，最终从 `0x102aa16ec` 返回 0。这里描述两条静态分支。进一步解析主程序类表后，已确认查询的 `asdu2399asd` 类真实存在，目标选择子 `adsf2332sdd` 实现为 `0x102be7b7c`；不能将类查询随意替换成 nil。该类还定义 APM、前后台监听及报告相关方法。完整运行时消息与副作用尚未模拟。


### 独立资源切片及解压进展

`probe_sds_slice.py` 必须显式传入 `--omit-monitoring`：仅省略 `(1,37,1,1)` 监控调用的副作用，使用已核对的正常返回常量 0，**不等价于完成真实 SDK 初始化**。签名、加解密和资源解压均未用伪造输出替代。配置仍为合成目录、零标志与其他零参数；签名请求仍为合成 INPUT/appKey 和空 authCode。

该条件下实际执行导出项 38，得到 VM 状态 0、业务错误 0，并核对资源目录缓冲区。签名导出项 3 随后复制目录并完整读取 IPA 的 `yw_1222.jpg`（133573 字节，摘要由探针验证）。`(1,9,2,0)` 经原生处理器 `0x102aaf54c` 查询环境索引 0，最终进入 `0x102a791f4`。其查询的 `OpenSecurityGuardManager` 也真实定义于主程序；这里只建模对应的 `NSBundle bundleForClass:`、`bundleIdentifier` 及必要字符串转换，包标识直接读取 IPA 的 `Info.plist`：`com.cainiao.cnwireless`。未知类、消息、路径、编码仍中止。见 `sds-bundle-environment.asm`。

`(1,2,1,0)` 的真实处理器 `0x102abc330` 已执行，按参数 `+4` 的 u32 分发加密类型；类型 22 的路径包括原生 MD5。默认切片停在 `_inflateInit_`，证据为 `sds-slice-evidence.json`。

增加 `--with-zlib` 后，`guest_zlib.py` 使用系统 libz 并有界复制 guest 输入输出、指针和计数。iPhoneOS arm64 的 `z_stream`（112 字节、全部字段偏移）经 `verify_ios_zlib.c` 编译断言核对。拒绝自定义分配器；流状态由宿主库维护，宿主地址不写入 guest；`arc4random` 使用宿主系统熵，仅记录调用次数。两段流均真实到达 `Z_STREAM_END` 并关闭，解压长度分别为 **306065 / 86480 字节**，不保存或展示解码内容。见 `sds-zlib-evidence.json`。

随后停在解释器原生指令 **`0x102a2b7e4`**：`ldr x1, [x1, x2]` 读取空地址 0 的 8 字节，见 `vm-null-read.asm`。当前仅定位了故障指令及所在分配块，尚未证明空操作数的上游业务来源，不能据此断言缺少某个设备字段或密钥。签名解释器没有返回；错误槽此刻为 0 也不是签名成功。下一步需追踪该操作数来源，恢复后续配置、计算与真实签名对照。

纯原生计算区间 `0x102a6c000–0x102a6f000` 可关闭 Python 逐指令跟踪以加速，**所有 guest 指令照常执行**，导入和业务入口继续拦截；`--full-trace` 可保留全部跟踪用于对照。两种切片模式的加速与完整跟踪输出 JSON 均已实际对比一致。严格初始化探针的 IPA 与主程序输入也输出一致。所有执行仍有时间和指令上限。

## 代码与验证

- `sign_input.py`：两个入口的输入拼接与显式传入密钥的普通 HMAC 分支，仅用 Python 标准库，不读账号配置、不输出密钥、不发送请求。
- `test_sign_input.py`：字段顺序、位置顺序、extdata 分支和空槽位、缺失条件，以及 RFC 2202 公开 HMAC-SHA1 向量。合成字段测试不能证明真实 SecurityGuard 签名可用。
- `legacy-sign-draft.ts.txt`：从组件目录移出的历史草稿，原文件声称基于 Java SDK。其 extdata 条件、追加字段顺序和手写 UTF-8/HMAC 处理未按 iOS 实现验证，不能作为已还原签名器使用。
- `module_container.py` / `test_module_container.py`：双流容器的有界解析及损坏输入测试，仅使用标准库。
- `probe_vm.py` / `module-vm-evidence.json` / `module-sds-evidence.json` / `module-sds-empty-appkey-evidence.json`：真实签名模块、宿主表和三种合成参数执行边界；依赖 macOS 的 `otool`、`nm` 和 `unicorn==2.1.4`，不需要 Capstone。
- `probe_sds.py` / `sds-initialization-evidence.json`：真实 SDK 上下文构造和 SDS 初始化前缀，遇到缺失的 Objective-C 导入即中止。
- `probe_sds_slice.py` / `sds-slice-evidence.json` / `sds-zlib-evidence.json`：明确省略监控副作用的资源切片，两种模式分别停在解压导入和后续空操作数读取；只接受归档 IPA。
- `guest_zlib.py` / `test_guest_zlib.py` / `verify_ios_zlib.c` / `verify_ios_stat.c`：有界真实 libz 适配、公开合成流式测试及 iPhoneOS ABI 编译断言。
- `probe_native.py` / `native-routing-evidence.json`：有限原生片段复核及明确标注合成回调的输出；仅额外依赖 `unicorn==2.1.4`。
- `methods.json`：从 Objective-C 元数据提取的相关方法入口。
- `*.asm` / `*-annotated.asm`：定点指令与辅助注释。注释器仅识别已知形式的字符串和 selector，不是完整反编译器；以原始指令为准。注释中的厂商构建路径缩为 `MtopSDK/`。

运行公开向量与字段规则测试：

```sh
python3 -B -m unittest discover -s reverse-engineering/cainiao-noad-8.10.703/signature -p 'test_*.py'
```

隔离复核原生路由（在独立虚拟环境安装 Unicorn 后）：

```sh
python3 -m venv work/cniao-re-env
work/cniao-re-env/bin/python -m pip install unicorn==2.1.4
work/cniao-re-env/bin/python reverse-engineering/cainiao-noad-8.10.703/signature/probe_native.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```

继续复核模块（使用同一个虚拟环境）：

```sh
work/cniao-re-env/bin/python reverse-engineering/cainiao-noad-8.10.703/signature/probe_vm.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```

按正确字段顺序进入真实 SDS 导出项（在缺失上下文读处中止）：

```sh
work/cniao-re-env/bin/python reverse-engineering/cainiao-noad-8.10.703/signature/probe_vm.py --with-sds \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```

复核空 appKey 负例及 SDS 初始化前缀：

```sh
work/cniao-re-env/bin/python reverse-engineering/cainiao-noad-8.10.703/signature/probe_vm.py --with-sds --empty-appkey \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
work/cniao-re-env/bin/python reverse-engineering/cainiao-noad-8.10.703/signature/probe_sds.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```

除需要 IPA 资源的 `probe_sds_slice.py` 外，所有探针都接受已解出的主程序路径；两种输入的 JSON 输出应一致。输出中的 `return_address` 是实际寄存器值，尾调用时可能是合成停止地址，不应当作原始调用点。

显式运行独立切片：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_sds_slice.py --omit-monitoring \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_sds_slice.py --omit-monitoring --with-zlib \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
xcrun --sdk iphoneos clang -target arm64-apple-ios12.0 -c \
  reverse-engineering/cainiao-noad-8.10.703/signature/verify_ios_zlib.c -o work/signature-analysis/verify-ios-zlib.o
```

如需重新补充注释，从归档 IPA 提取主程序为本目录的 `Cainiao4iPhone`，核对摘要后运行 `python3 -B annotate_sign.py`。原始反汇编可用系统 `objdump -d --start-address=... --stop-address=... Cainiao4iPhone` 按证据文件首末地址重新生成，不应对整份转储中的混淆数据盲目解释为可达代码。

## 对组件的影响

组件仍沿用已验证的抓取头与 GET 查询/续期流程，没有用普通 HMAC 分支替换 SecurityGuard，也没有引入签名服务。静态证据表明签名输入包含时间、sid 和 data；因此组件更新时间、轮换 token 或 sid 后重放旧签名不能获得永久有效保证。是否在某条线上接口成功，仍需真实设备和服务端验证。

### 定位空操作数来源并继续状态目录路径

新增 `--with-sdk-directory`（必须同时启用 `--with-zlib`）后，切片越过上述空地址故障，得到真实 SDS 返回：**导出项 34 的 VM 状态 0、业务错误 11、无输出**。这不是签名成功；外层签名 VM 仍停在后续错误报告的 Objective-C 依赖。结果见 `sds-state-directory-evidence.json`，完整跟踪与加速跟踪输出一致。

原故障来自探针将 SDK 构造器的 **x5 置零**，并非已证明真实手机缺少设备字段。原生 `0x102a71568` 回调读取 SDK `+0x20`，为空时返回 0；上游 VM 随后读取这个返回对象的首成员而故障。回调的非空返回是字符串对象，首成员才是 C 字符串指针。目录非空时，切片实际调用同一回调并核对对象内容，未替换其返回值。

`SDK x5` 的业务来源已沿上游指令定位为 `getSgRootPath`：

- Objective-C 初始化器 `0x102abb9e4` 读取该 selector，结果保存到 x26，经 UTF-8 转换写入初始化结构 `+0x28`；公开命令为 10501。
- 注册处理器 `0x102ae93a8` 从结构 `+0x28` 解引用，保存至栈 `+0x158`；`0x102aeb304` 加载到 x5，`0x102aeb30c` 调用 SDK 构造器。
- `getSgRootPath` 实现 `0x102abaa04` 调用 `NSSearchPathForDirectoriesInDomains(9,1,1)`，追加公开组件 `SGDocuments`。枚举 **9 是 Documents，不是 Library**。`verify_root_component` 实际运行常量解码前缀，只核对该组件。`verify_ios_state.m` 用 iPhoneOS arm64 头文件编译断言目录、访问模式、系统调用和 errno 常量。选取指令见 `sdk-state-directory.asm`。

新切片只提供 `/synthetic/Documents/SGDocuments` 这个合成空目录，**不代表真实 iPhone 的完整 SDK 状态**。程序检查其子项时直接执行 `svc #0`，x16=33、模式 0，即 Darwin `access(F_OK)`。`guest_empty_state.py` 对明确位于该目录内的子项返回 ENOENT=2 并设置 carry；未知路径、穿越路径、系统调用和模式均停止。它不读写宿主状态文件，也不打印子项名。

错误跳板解析 `cerror`。其 LP64 ABI 来自 Apple XNU 固定版本源码：

`https://github.com/apple-oss-distributions/xnu/blob/f6217f891ac0bb64f3d375211650a4c1ff8ca1ea/libsyscall/custom/errno.c`

源码 SHA-256：`49d3e1f7f46875b559bfcc2d932ca28923bac8bdceaabc7728b5377034c0c044`。实现写入 errno，128 位返回值为 -1，因此 x0/x1 均设为全一；探针共用已有 `___error` 槽。限制是未取消的单线程，不模拟 pthread cancellation。`calloc` 对乘积做上限检查并实际清零内存。

SDS 返回错误 11 后，外层 VM 调用 `(1,14,5,0)`。按注册点 `0x102a925b4/0x102a925cc` 将它接到真实处理器 `0x102af24c4`，随后停在 `_objc_msgSend` 的 `stringWithFormat:`（返回地址 `0x102a69b0c`）。没有为报告函数补假成功返回。**尚未证明错误 11 的业务含义，也没有证明缺失子项就是其直接原因**；请求仍使用合成 INPUT/appKey 和空 authCode，其他初始化参数也不完整。

复现：

```sh
python3 -B signature/probe_sds_slice.py --omit-monitoring --with-zlib --with-sdk-directory Cainiao_8.10.703_NoAd.ipa
```

16 项离线测试通过，其中新增 Darwin carry/errno、双寄存器返回、拒绝越界路径，以及 calloc 清零和乘积上限测试。组件及安装包未改动；真实签名生成、服务端验证和本地签名接入仍未完成。下一步应追踪 SDS 错误 11 的设置分支及真实配置输入，而不是把后续错误报告的运行完成当作签名完成。


### 样本 appKey 路径已返回签名候选结果

最新模式 `--with-sample-appkey`（同时要求 `--with-zlib --with-sdk-directory --omit-monitoring`）已越过此前错误 11，执行真实外层 `lvm_sig` 导出 3 并返回：VM 状态 0、非空字符串对象、50 字节 ASCII、NUL 结尾、无非法内存访问。完整跟踪与加速跟踪的脱敏证据完全一致。结果见 `sds-sample-appkey-evidence.json`。该路径包含真实 ARM64、VM、SDS 和加密处理器执行，没有以固定输出替代签名计算。

**占位 appKey 是此前拒绝路径的输入问题。** `trace_sds_rejection.py` 使用原先的 `synthetic-appkey`，观察 SDS 遍历 26 条记录、执行 24 次长度比较，其中 2 次长度相同，但内容都不匹配。真实指令随后先写错误 6，再转换为 11，见 `sds-rejection-evidence.json`。写入点都是 `0x102a2b924`，展开指令分配相对偏移分别为 `0x15858` 与 `0x2d228`；这些不是原始压缩字节码偏移。这个结果不证明手机缺 token，也不证明合成空目录里的缺失文件直接导致错误 11。

`sample_appkey.py` 没有猜测 appKey：

- 执行样本 `AppConfiguration.currentAppKeyIndex`（`0x1021aeeb0`），索引为 0。
- 沿公开 `getAppKey:authCode:`、命令 10902、转发 `(1,6,43,0)`，核对真实 SDS 元数据 `66010643 → 导出 41`，再执行该导出。
- 按原生请求布局传入 u32 索引、填充和空 authCode 指针，读取实际返回的公开数字标识。只导出来源、类型和长度，不导出标识值。
- 后续 `(1,6,cmd,0)` 只在真实容器有对应精确绑定时执行其导出，不为未知命令补成功返回。另一个真实处理器 `(1,35,1,0) → 0x102a72740` 的注册点为 `0x102a729f8`。

**返回错误槽 99 不应当作失败码。** 原生签名包装器 `0x102ab56b8..0x102ab56bc` 先把槽置为 99；`0x102ab5714` 仅按输出是否为空分支。输出非空时，`0x102ab571c` 读取对象首成员，再在 `0x102ab5730..0x102ab5740` 按 UTF-8 C 字符串转换，不检查该槽。getAppKey 的包装也按非空结果分支。本探针保留实际 99，未改成假 0。选取指令见 `sample-appkey-output-contract.asm`。返回内容仅符合该包装器契约，不能凭长度、字符集或未清零的错误槽声称服务端签名有效；字符属于 Base64 字母表也不代表已验证其编码格式。

继续执行还实际遇到：

- `_snprintf("%03u")`：按 Apple arm64 栈上可变参数读取 u32，并实现截断、NUL 和未截断返回长度。测试对照宿主真实 libc，覆盖边界值和长度。
- `_srandom` / `_random`：使用 Darwin libc 真算法，以独立 128 字节状态隔离 guest；初始种子 1，u32 截断，调用结束恢复宿主状态。不输出随机值。此模式为单线程，不能并发干预宿主 libc random。
- SDS `(1,6,23,0)` 实际传 NULL 错误指针；回调现记录 `null`（没有错误槽），不读空地址，也不伪造错误 0。
- 真实 zlib 完成三个流，输出长度仅记录为 `[306065,86480,1230]`，不保存解码内容；BSD random 调用为 5 次 srandom、75 次 random。

Darwin 随机状态初值的来源固定为 Apple libc 源码：
`https://raw.githubusercontent.com/apple-oss-distributions/Libc/71bbe350ab79eef58113991d817ccc6165061a64/stdlib/FreeBSD/random.c`
源码 SHA-256：`2cb19b8025e9981b757b130e7e36e85a905f9edd10be91b988804863d348ba20`。128 字节默认状态、TYPE_3 和种子 1 来自其状态表及初始化定义。

`verify_signature_candidate.py` 进行了三个独立初始化的受控运行：首次记录真实系统熵到内存；第二次使用相同 INPUT 与相同熵；第三次只改为另一组明确的合成 INPUT。相同输入结果一致、改变输入结果不同，三次候选长度均为 50。记录及重放各消耗 816 次 arc4random 依赖；熵只保留于进程内，运行后丢弃，不导出值或结果摘要哈希。该熵重放只用于对照实验，正常探针继续使用系统熵。结论见 `signature-input-comparison.json`。

复现最新路径与对照：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_sds_slice.py \
  --omit-monitoring --with-zlib --with-sdk-directory --with-sample-appkey \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/trace_sds_rejection.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_signature_candidate.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```

20 项离线测试通过。原先无 zlib、只有 zlib、加状态目录的三种边界仍复现；新路径的完整跟踪/加速跟踪一致。限制仍包括：时间返回零、合成 INPUT、空 authCode、合成空状态目录、省略监控、副作用与生命周期模型不完整。没有账号或线上请求验证。**目前是 macOS Python + Unicorn 执行样本原生算法，不是可在 Scripting 中运行的 TypeScript 签名器**。下一阶段应提取计算依赖并建立可移植实现，再接入真实请求验证。小组件与安装包仍为 1.1.5，本轮未修改。


### 纯 TypeScript AES 已替代原生计算并保持外层结果一致

新增 `portable_aes.ts`，仅使用 `Uint8Array` 和标准 JavaScript 运算实现 AES-128/192/256 的 ECB/CBC 与 PKCS#7，不导入 Node crypto、CommonCrypto 或 Scripting 原生 AES。实现依据公开 FIPS 197 运算与密钥扩展规则；不嵌入样本密钥、安全资源或候选签名。它是研究模块，不提供账号请求或完整签名接口。

本轮独立复算了真实路径到达的全部 29 次标准操作：

| 原生类型（请求 +4 的 u32） | 已确认操作 | 次数 |
| --- | --- | ---: |
| 16 | AES-128，ECB/CBC，PKCS#7 | 11 |
| 17 | AES-192-CBC，PKCS#7 | 4 |
| 18 | AES-256-CBC，PKCS#7 | 2 |
| 20 | zlib 解压 | 2 |
| 21 | Base64 编码 | 1 |
| 22 | MD5，16 字节原始摘要 | 7 |
| 23 | HMAC-SHA1，20 字节原始摘要 | 2 |

`verify_crypto_operations.py` 保留真实处理器执行，在返回点将原生输出与独立标准实现逐字节比较。AES 使用 CommonCrypto 或指定的纯 TypeScript 模块；其余操作使用 Python 标准库。两个后端的 29 项事件完全一致，且全都匹配。见 `commoncrypto-evidence.json` 与 `portable-crypto-evidence.json`。CommonCrypto 枚举、LP64 长度及函数签名经实际 macOS SDK 编译断言核对，源码为 `verify_macos_commoncrypto.c`。

AES 请求布局由 `0x102abc480..0x102abc498` 与 `0x102aee414..0x102aee4cc` 核对：请求 +0 的 u32 为 1（加密）或 2（解密），+8 的 u32 为 1（ECB）或 2（CBC）；+0x10 是 IV 对象，+0x18 是 key 对象，+0x20 是输入对象。密钥只取类型要求的前 16/24/32 字节；CBC 取显式 IV 的前 16 字节，缺少时失败。以上角色只适用于已验证的 AES 路径，不将其他操作的同偏移字段猜成相同含义。选取指令见 `crypto-operation-contract.asm`。

**实际替换对照也已通过，不只有旁路相等性检查。** `verify_portable_aes_pipeline.py` 在原生加密分派入口拦截这 17 次 AES，用纯 TS 计算，再调用样本自己的 `0x102abf544` 构造完整缓冲对象。该构造器分配 104 字节对象，+0 为数据指针、+8 为逻辑长度、+12 为容量，并设置原生成员回调。替换模式保留真实构造器与原生成功返回契约；不手工猜造对象成员。原生 AES 加解密包装器 `0x102aeddd4` / `0x102aee0dc` 被计数并禁止执行。

同一组真实系统熵在四个独立初始化运行中仅通过内存重放：

1. 原始合成 INPUT，原生 AES。
2. 原始合成 INPUT，17 次 AES 全部替换为纯 TS。
3. 改变合成 INPUT，原生 AES。
4. 改变合成 INPUT，17 次 AES 全部替换为纯 TS。

两组 INPUT 下，替换前后的 50 字节外层候选结果都完全相等，改变 INPUT 仍使结果改变。每次运行消耗 816 次 arc4random，两个替换运行的原生 AES 包装器执行数均为 0。见 `portable-aes-pipeline-evidence.json`。结果、密钥、IV、资源内容和熵值均不导出；Node 子进程只通过父子进程管道进行计算，不能将其原始管道内容接到日志。

纯 TS AES 另通过 FIPS 197（2001）附录 C 的三种密钥长度公开向量、SP 800-38A F.2.1 的 CBC 公开向量，以及 Node crypto 独立对照，共 64 组有效案例；包含空明文、块边界与长缓冲。7 类无效输入检查涵盖 key、IV、密文长度和错误 padding。实现严格检查所有 padding 字节；尚未声称与原生实现的所有畸形输入行为一致。该表查找 JS 参考实现不提供常量时间保证。

复现（需要可用的 TypeScript 编译器、Node 与原有 Python 环境）：

```sh
npx --package typescript tsc --strict --noUnusedLocals --noUnusedParameters \
  --target ES2020 --module commonjs --outDir work/signature-analysis/portable-build \
  reverse-engineering/cainiao-noad-8.10.703/signature/portable_aes.ts
node reverse-engineering/cainiao-noad-8.10.703/signature/test_portable_aes.cjs \
  work/signature-analysis/portable-build/portable_aes.js
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_crypto_operations.py \
  --portable-aes work/signature-analysis/portable-build/portable_aes.js \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_portable_aes_pipeline.py \
  --portable-aes work/signature-analysis/portable-build/portable_aes.js \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
xcrun --sdk macosx clang -Werror -c \
  reverse-engineering/cainiao-noad-8.10.703/signature/verify_macos_commoncrypto.c \
  -o work/signature-analysis/verify-macos-commoncrypto.o
```

已按 Scripting 技能读取当前官方 `llms.txt`、完整 `Crypto` / `Data` 页面及本地 `dts/global.d.ts` 声明。`Crypto.md5`、`Crypto.hmacSHA1` 和 Data 字节/Base64 转换有明确接口；文档中的原生 AES 是 **GCM**，不能拿来代替本路径的 CBC/ECB。此次纯 TS AES 不调用这些 API。`Data.decompressed(CompressionAlgorithm.zlib)` 的存在不等于已验证它接受样本的具体流格式，尚未在 iPhone 上执行。

**仍未完成完整 TypeScript 签名器。** 原生 VM、SDS 资源选择与配置处理、非 AES 处理器及既有合成运行环境仍然存在，候选结果也未获服务端验证。下一步需要继续拆解 VM/SDS 计算和结果封装；不能把通用 AES 实现或这次替换对照当成已接入小组件。本轮不修改组件、安装包、线上请求或版本。


## VM 标量迁移：六种操作码

`profile_vm_dispatch.py` 在样本解释器的 `str x27,[x28,#8]` 下一指令派发点，记录到 73 种操作码。该统计只覆盖这一种派发形式，不包含初始派发，不能解读为整个解释器只有 72 种指令；证据见 `vm-dispatch-profile.json`。不输出扩展指令操作数、槽位或资源内容。

第一批 `portable_vm_scalar.ts` 实现以下确切语义，均用 `bigint` 保存 uint64，避免 Number 精度损失：

| 操作码 | 原生入口 | 运算 |
|---|---|---|
| 34 | `0x102a2b1e8` | 槽位 + 扩展指令立即数，64 位回绕 |
| 38 | `0x102a2b3b8` | 两槽位按位 OR，64 位 |
| 39 | `0x102a2b3e4` | 两槽位按位 OR，64 位；按汇编保留与 38 相同的行为 |
| 40 | `0x102a2b410` | 两槽位 XOR 后只保留低 32 位 |
| 42 | `0x102a2b580` | 槽位 AND 立即数后只保留低 32 位 |
| 43 | `0x102a2b5ac` | 槽位 AND 立即数，64 位 |

汇编见 `vm-scalar-contract.asm`。`verify_portable_vm_scalar.py` 用 7 个公开边界数值的全组合，分别核对目标槽位独立、覆盖左输入、覆盖右输入，共 **882 次实际 ARM64 处理器执行**。另外 6 个固定边界案例、10 个无效输入案例通过；未实现的操作码必须失败。

真实离线流程中，原始合成 INPUT 替换 **109,279** 次，改变后的 INPUT 替换 **109,280** 次。两组输入都与各自原生运行的 50 字节候选完全相等，改变输入仍改变结果，熵消耗均为 816 次。标量实现真实由 TS 子进程通过内存管道计算，不以 Python 复刻运算冒充 TS。已核对的 x0/x1/x2 副作用保留，计算完成后跳到原生下一指令派发；原生 VM 派发、其他操作码、SDS 和加密仍在执行。证据见 `portable-vm-scalar-evidence.json`。

复现：

```sh
npx --package typescript tsc --strict --noUnusedLocals --noUnusedParameters \
  --target ES2020 --module commonjs --outDir work/signature-analysis/portable-build \
  reverse-engineering/cainiao-noad-8.10.703/signature/portable_vm_scalar.ts
node reverse-engineering/cainiao-noad-8.10.703/signature/test_portable_vm_scalar.cjs \
  work/signature-analysis/portable-build/portable_vm_scalar.js
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_portable_vm_scalar.py \
  --portable-scalar work/signature-analysis/portable-build/portable_vm_scalar.js \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```

联合替换也已通过：增加 `--portable-aes work/signature-analysis/portable-build/portable_aes.js` 后，每次同时替换 17 次 AES 和上述 VM 标量运算；两组候选仍与原生完全一致，原生 AES 包装器执行数为 0。证据见 `portable-vm-aes-combined-evidence.json`。以上过程不读取账号、不请求服务端、不修改小组件，仍不能证明签名服务端有效或 token 能持续自动续期。


## VM 内存与条件分支迁移

新增 `portable_vm_memory.ts` 与 `portable_vm_branch.ts`，在之前六种标量和 AES 实现上联合验证。只支持从实际入口核对的操作码；未知指令明确失败，不猜测相邻指令编号含义。公开的 `VmMemory` 接口要求宿主校验可访问范围和写权限；目前离线适配器仍通过 Unicorn 的已映射 guest 内存提供字节，这不是独立运行的完整 VM。

内存子集覆盖 16 种操作码：60、62、63、67、68、70、71、73、75、76、78、79、81、82、83、84。包含无符号 1/4/8 字节读、有符号 1/4 字节读，以及 1/2/4/8 字节写，保留寄存器/立即数两类寻址。地址按 uint64 回绕，数据为小端；STR W1 写入低 32 位但保留完整 x1，字节/半字写则按实际汇编掩码 x1。宿主适配器只读取实际使用的槽位，检查目标范围和读写权限。源码与 `vm-memory-contract.asm` 相互对应。

`verify_portable_vm_memory.py` 以 **952 组实际 ARM64 执行**核对数据、相邻字节及 x0/x1/x2/x3 暂存状态，覆盖非对齐、负偏移和读结果覆盖输入槽位。纯 TS 另外验证 18 个内存案例和 16 个无效输入/非法内存案例，包括高于 Number 精确整数范围的地址、只读、越界、回绕、错误读长度和未知指令。

分支子集覆盖 22 种实际出现的操作码，见 `branchOperations` 和 `vm-branch-contract.asm`。保留 32/64 位 CMP 的 N/Z/C/V 标志和有符号溢出语义。这里条件满足时会跳过下一条位移记录，即下一地址为当前扩展指令 +32；条件不满足时才读取当前 +24 的位移，下一地址为当前 +16+位移×16，均按 uint64 回绕。不能套用普通的单记录分支规则。纯 TS 核心只在实际需要时调用位移读取回调；离线 Python 适配器为管道请求预读两条扩展记录，尚未代替模块边界验证器。

`verify_portable_vm_branch.py` 通过 **8,910 组实际 ARM64 执行**比较目标地址、NZCV 与 x0/x1/x2/x3；包括 32 位截断、有符号边界、溢出、正负位移和落回当前指令。另有 8 个固定分支案例和 14 个无效输入案例，验证跳过位移时不读取回调。

两阶段都做了两组合成 INPUT、相同熵的四次独立初始化：

| 联合替换阶段 | 原始/改变 INPUT 的 TS 指令次数 | TS AES | 外层候选对照 |
|---|---|---|---|
| 内存 + 标量 | 137,946 / 137,948 次内存，109,279 / 109,280 次标量 | 每次 17 次 | 两组都与原生相等 |
| 分支 + 内存 + 标量 | 每次 38,030 次分支，内存与标量次数同上 | 每次 17 次 | 两组都与原生相等 |

候选都是 50 字节；改变 INPUT 仍改变候选；各运行使用相同的 816 次熵调用，替换运行的原生 AES 包装器执行数为 0。数据、地址状态、资源、熵和候选值只通过进程内存/父子管道比较，不写入证据。证据分别在 `portable-vm-memory-evidence.json`、`portable-vm-branch-evidence.json`，检查摘要见 `portable-vm-memory-branch-validation.json`。

已观察的操作码数重新按证据统计为 **73**，更正此前文字中的 72。当前实现其中 **44** 种，仍有 **29** 种已观察指令依赖原生处理器，清单见 `remaining-vm-opcodes.json`；这不代表签名器完成比例，未观察的输入分支仍可能有更多指令。原生派发、调用栈、模块展开、SDS 资源选择及部分宿主计算仍存在。未接入小组件，未进行 iPhone 或服务端签名验证。

复现本轮联合验证：

```sh
npx --package typescript tsc --strict --noUnusedLocals --noUnusedParameters \
  --target ES2020 --module commonjs --outDir work/signature-analysis/portable-build \
  reverse-engineering/cainiao-noad-8.10.703/signature/portable_aes.ts \
  reverse-engineering/cainiao-noad-8.10.703/signature/portable_vm_scalar.ts \
  reverse-engineering/cainiao-noad-8.10.703/signature/portable_vm_memory.ts \
  reverse-engineering/cainiao-noad-8.10.703/signature/portable_vm_branch.ts
node reverse-engineering/cainiao-noad-8.10.703/signature/test_portable_vm_memory.cjs \
  work/signature-analysis/portable-build/portable_vm_memory.js
node reverse-engineering/cainiao-noad-8.10.703/signature/test_portable_vm_branch.cjs \
  work/signature-analysis/portable-build/portable_vm_branch.js
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_portable_vm_branch.py \
  --portable-branch work/signature-analysis/portable-build/portable_vm_branch.js \
  --portable-memory work/signature-analysis/portable-build/portable_vm_memory.js \
  --portable-scalar work/signature-analysis/portable-build/portable_vm_scalar.js \
  --portable-aes work/signature-analysis/portable-build/portable_aes.js \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```


## 寄存器、栈帧迁移与剩余调用画像（2026-10-15）

新增 `portable_vm_register.ts` 的 24 种操作码，以及 `portable_vm_frame.ts` 的入栈 31、返回 0。累计迁移 70/73 种已观察操作码；此范围不代表所有模块、所有输入的指令覆盖率。

- 寄存器运算通过 8,499 组原生 ARM64 对照，检查槽位、上下文写入、临时寄存器、NZCV 和下一指令；条件操作 121/131/161 确认为条件赋值，不能视为原生调用。
- 栈帧通过 135 组原生对照，包含 frame 与槽位区重叠场景；按原生 LDP/STP 顺序访存，不能用整块快照替代。
- 联合替换执行 319,164 / 319,344 条 TypeScript VM 指令以及各 17 次 AES。两组输入分别与原生候选一致，逐操作码计数也一致；输入变化会改变候选。候选内容和熵数据未导出。
- Node 检查包括 12 组寄存器正常、18 组异常、1 组栈帧往返和 14 组异常；严格 TypeScript 检查与 20 项 Python 回归通过。证据见 `portable-vm-register-frame-validation.json` 及两份 pipeline evidence。

当前仍由原生处理：操作码 3（2,191 次描述符调用）、4（244 次间接调用）和 18（76 次退出），合计 2,511 次。描述符调用的 36 个位置全部走 kind 1。`profile_vm_calls.py` 进一步观察调用助手本身的全部入口：2,434 次、42 个目标，包含 `getCommonFunctionPtrLVMBridge`、`invokeFuncBridgeLVMBridge`、随机数、内存、文件、压缩及加密函数。这一统计包含操作码 3 之外的调用，不能与 2,191 直接等同。

在 `0x102a4dcf8` 助手中，已核实描述符 +8 为目标地址，+17 决定是否以 engine/context 形式直接调用。+17 为零时，+36 选择参数/结果处理：观察到 selector 1 调用后不保存结果、2 将 x0 存至 context+0x78；静态 selector 3 保存 s0、4/5 保存 d0 至 context+0x138；selector 0 进入更复杂的参数封送路径，尚未迁移。实际 selector 分布和公开目标计数见 `vm-call-profile.json`；定点汇编见 `vm-host-call-contract.asm`。不推断尚未核实的完整描述符格式。

完整签名器仍依赖原生分发、模块展开、SDS 和宿主桥接。没有服务端验签、没有 iPhone 执行验证，也未接入小组件；小组件及 1.1.5 安装包未改动。下一步需还原桥接目标、selector 0 参数封送和退出协议，再构建独立解释器并验证安全因子。


## 宿主 ABI 与两类 LVM 桥接迁移（2026-10-15，后续）

新增 `portable_vm_host.ts`，不依赖 Scripting API：

- `vmHostPlan` 核对 engine/context/descriptor 的空值及原生 root/target 条件；支持描述符标志 +17 的双参数调用，以及 selector 1..5 的六参数调用。整数返回按八字节、s0 按四字节、d0 按八字节原始位模式写入，保留 NaN 和符号位。未知 selector 返回原生错误 22；selector 0 明确返回 `marshal` 边界，不猜测参数。
- `vmSetCallDescriptor` 对应 `0x102a53b74`，只有 root+24 为零且 context+0x78 非空时才更新 context+16。
- `vmCommonFunction` 对应 `getCommonFunctionPtrLVMBridge`（`0x102a8ea08`），实际为 `0x105531300 + uint32(index)*8` 查表；表数据来自现有运行时初始化，不导出表内容，不推测索引枚举。
- `vmDispatchBridge` 对应 `invokeFuncBridgeLVMBridge`（`0x102a8e9a0` → `0x102a9271c`）。请求指针为空或前三个编号的低 32 位任一符号位为一时，返回零并在非空错误槽写入 1；有效时保留三个完整八字节编号，第四参数只取四字节，并与 payload/error 一同尾调用 `[[0x1068f5e40]+16]`。后续分发目标仍由原生执行，不伪造签名或业务结果。

`verify_portable_vm_host.py` 使用有界 continuation 连接真实宿主函数，不在指令钩子里递归启动模拟器。在两组输入中，各替换 2,426 次简单 ABI、335 次描述符设置、949 次公共函数查询和 93 次命令桥接。此前 70 种操作码与 17 次 AES 同时继续用 TypeScript 执行。外层候选结果与逐操作码执行次数分别与原生一致；这些桥接数量互有包含，不能相加后当作独立 VM 指令数。

独立原生对照共 1,053 组：ABI 165、待调用描述符 72、公共函数查询 128、命令桥接 688。覆盖原始浮点返回位、错误码写入、高 32 位保留/丢弃规则和空指针。Node 13 组边界行为与 25 组异常输入、严格 TypeScript 以及现有 20 项 Python 回归通过。独立 ABI 验证比较调用参数、返回值和受影响内存，不宣称所有 caller-saved 寄存器逐位一致。首次简单助手联合尝试触及既有 20 秒执行时限；后续及最终桥接联合对照完成，未放宽执行上限。

剩余 8 次 selector 0 的调用已明确：`snprintf` 7 次，以及 `0x102a54b64` 1 次。后者静态可见把七个参数重排后转至 `0x102a2f3e4`，但其通用封送路径尚未移植。详见更新后的 `vm-call-profile.json`、`portable-vm-host-bridge-evidence.json` 和 `portable-vm-host-bridge-validation.json`。

仍未完成整个独立解释器：操作码 3/4/18 的入口、复杂 ABI、实际宿主计算、内存分配、随机数、模块展开及初始化/SDS 仍有原生依赖。没有服务端或 iPhone 验证，未接入小组件。本轮未改查询、自动续期或安装包。下一步优先还原 selector 0 的参数类型解析与栈参数布置，再去除调用入口对原生运行时的依赖。


## 复杂整数 ABI 封送迁移（2026-10-15，后续）

`portable_vm_abi.ts` 已替换上轮保留的 8 次 selector 0 路径：7 次 `snprintf`（固定前三参、其余参数放栈）和 1 次七参数转发。实际宿主函数仍原生执行；这里替换的是类型描述解析、VM 参数源定位、ABI 参数布置和返回扩展，不是伪造这些函数的结果。

- 两张原生静态表确定了数字/ASCII 类型别名；新增 `vm-integer-abi-type-map.json` 保存公开类型编号、宽度、对齐和表地址，不含运行时参数。支持已核实的 1/2/4/8 字节有符号/无符号整数和指针。
- 原生类型语法先读取单个返回类型，随后要求 `|` 或编号 23 分隔；参数段的原生终止符已核对。不支持的结构体、浮点和类型格式明确报错，不猜测参数。
- VM 参数前六项来自 context+0x78 的八字节槽；其余项从 context+0xa8 指向的扩展区域按原生偏移读取。第七项实际读取扩展区域+0xb0，不能直接读 context 中的第七槽。
- 整数/指针使用最多八个通用寄存器；栈参数按原生宽度/对齐布置，可变参数部分按八字节对齐。窄整数寄存器参数和返回值执行已核实的符号/零扩展；复杂整数返回最终写入 context+0x78 的八字节槽。
- `void` 复杂返回的原生实现会把未初始化的临时栈槽写回 VM 槽，因此当前明确拒绝，不伪造零值或未写入行为。原生可变参数准备函数的窄类型限制也保留为明确的支持边界。

独立 ARM64 对照 **1,323 组通过**，比较实际回调收到的通用寄存器、每项有效栈字节以及整个 VM context 的最终内容。覆盖 22 个类型别名、普通/可变参数、多个公开整数位模式、窄返回和扩展参数源。Node 8 组行为、22 组异常及严格 TypeScript 检查通过；20 项 Python 回归通过。

联合执行同时保留此前 70 种 TS 操作码、17 次 TS AES，以及简单 ABI/两类桥接替换。两组输入的 8 次复杂封送均改由 TS 执行，原生复杂封送入口的保留次数为零；候选结果与逐操作码次数分别与原生一致，输入变化仍会改变候选。证据见 `portable-vm-integer-abi-evidence.json`、`portable-vm-integer-abi-validation.json` 和更新的 `vm-call-profile.json`。

首次按 20 秒时限执行的联合替换未完成。验证探针改用显式 40 秒时限以容纳进程间逐字段核对；原生对照仍为 20 秒，双方均保留原有每次 1,000 万条原生指令上限。该改动通过 `ModuleProbe.execution_timeout_us` 类属性声明，默认仍为 20 秒，不影响其他探针默认行为。

当前没有把“8 次原生复杂封送清零”当作完整签名器完成：调用/退出操作码入口、真正宿主目标、内存与随机数、模块初始化/展开及 SDS 仍有原生依赖。尚无服务端验签、iPhone 验证或小组件接入，现有查询/续期和安装包未改。下一步继续移除操作码 3/4/18 对原生调用入口与运行时状态的依赖。


## 独立 TypeScript VM 循环与调用控制（2026-10-15，后续）

新增 `portable_vm_call.ts` 和 `portable_vm_runtime.ts`。剩余操作码 3/4/18 已实现，当前观察到的操作码从 70 类增至全部 73 类。`vmRun` 自行读取 16 字节记录、更新 context 的当前指令、选择处理器、维护槽位/比较值/栈帧并退出；它不读取原生 handler 跳转表，也不依赖原生解释器的入口保存、派发和退出还原。遇到未支持操作码或超出指令上限立即失败。

调用控制还迁移了以下实际原生逻辑：

- `0x102a4d454/0x102a4d750`：根模块及两组子模块范围查找，保留符号/代码模式的位判断、32 位长度运算、子模块顺序与带符号计数。
- `0x102a4dc60`：符号地址到 VM 记录的转换；仅对尚未展开的模块显式提出展开请求，不伪造展开字节。
- `0x102a4da04/0x102a4ea64`：四种描述符分派、暂存类型覆盖、间接 VM/宿主目标选择，以及 23/50 等错误状态与错误目标写回。特定导出宿主在 context+0x2c 写入的原生值是 1，已经由独立原生对照核实。
- 调用前先写返回槽，再读间接参数；宿主返回 0 时重新读取返回槽而非使用旧副本。宿主可改写返回位置，源参数也可能与返回槽重叠，均保持原生顺序。

宿主调用通过可重入 generator continuation 提出，真实目标仍由原生验证适配器执行。`vm_call_worker.cjs` 的 4 KiB 页缓存只存在于进程内；每次宿主让出和完成前写回精确修改字节并清空缓存，返回后重新读取，避免宿主写入或嵌套 VM 调用被旧缓存遮盖。父进程验证每次写入位于可写映射内。每段最多缓存 4,096 页、最多 128 层待恢复续点；每次 VM 调用有 100 万条 TS 指令上限。

验证结果：

- 432 组独立原生调用控制对照（模块范围 168、模块搜索 168、符号解析 22、调用 handler 24、描述符/间接 helper 50），核对实际目标、消费的描述字段与最终内存。50 组 helper 覆盖宿主错误、暂存覆盖、展开续点及间接回退。
- 5 组完整原生解释器程序对照，核对槽位、分支、返回整数和 context 指令位置。Node 10 组完整程序/宿主行为与 9 组异常、严格 TypeScript 及 20 项 Python 回归通过。
- 两组真实离线路径分别完成 76 次 TS VM 调用、执行 321,675 / 321,855 条 VM 指令，各覆盖 73 类操作码。TS 运行禁止执行原生解释器入口以下的指令；原生处理器入口次数为 0，候选与逐操作码次数均与原生一致。
- 每组 2,434 次宿主让出仍保留真实目标。此前已移植的 2,426 次简单 ABI、8 次复杂 ABI、17 次 AES、335 次待调用描述符设置、949 次公共函数查询及 93 次命令桥接继续同时生效。这些计数存在调用层级，不可相加当作剩余原生次数。

证据见 `portable-vm-runtime-evidence.json`、`portable-vm-call-vector-evidence.json`、`portable-vm-runtime-validation.json`；关键原生指令见 `vm-call-runtime-contract.asm`。原生对照仍为 20 秒、TS 验证适配器为 40 秒；每次外层 ARM64 运行上限仍为 1,000 万条指令。原始候选、熵、SDS 内容与运行内存不写入报告或证据。

### 复现独立解释循环对照

先用 TypeScript 5.9.3 编译 `portable_vm_runtime.ts`、`portable_vm_abi.ts`、`portable_vm_host.ts` 和 `portable_aes.ts`（共同依赖一并生成），目标 ES2020、CommonJS，并开启 strict、noUnusedLocals、noUnusedParameters。然后运行：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_portable_vm_runtime.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa \
  --portable-runtime work/signature-analysis/portable-build/portable_vm_runtime.js \
  --portable-call work/signature-analysis/portable-build/portable_vm_call.js \
  --portable-abi work/signature-analysis/portable-build/portable_vm_abi.js \
  --portable-host work/signature-analysis/portable-build/portable_vm_host.js \
  --portable-aes work/signature-analysis/portable-build/portable_aes.js
```

当前目标边界已经从“VM 操作码未移植”转到“实际宿主计算与模块运行时未全部移植”。未进行认证接口请求、服务端验签或 iPhone 桌面测试；小组件的查询、自动续期及 1.1.5 安装包未改动。


## 缓冲区与字符串对象迁移（2026-10-15，后续）

`portable_buffer.ts` 新增 14 个缓冲区函数和 6 个字符串对象函数。已移植构造、按字节/数据追加、扩容、取值/设值/查找、克隆、C 字符串转换、按来源构造、清空和释放。保留原生 104 字节缓冲对象、56 字节字符串对象的字段和方法表；两类对象的容量规则分别实现，没有把字符串当作普通缓冲区处理。字符串方法表的最后一项是清空而非释放，已由原生指令核实。

关键行为按原生保留：缓冲区 append 返回复制目的地址；appendByte 在未扩容时返回对象、成功扩容时返回零；错误返回是零扩展的 `0xffffffff`。索引使用有符号 32 位比较，find 的目标比较使用完整 W 寄存器而非截断为字节。字符串追加会先检查来源的 C 字符串长度，因此含零字节的不足长度来源被拒绝，追加零字节也不会增加长度。字符串扩容按原生 128 字节规则计算。

独立 ARM64 对照 **440 组通过**，逐项比较返回位、全部已分配区域、分配顺序和释放顺序。覆盖空指针、负数/越界索引、零长度、边界扩容、窄值截断，以及头部/数据分配和 realloc 失败。缓冲区 realloc 失败保留旧对象；字符串原生实现没有检查 realloc 失败，写入空数据指针后在 bzero 中失败，TS 同样明确失败并保留该状态，不假装返回成功。Node 10 组行为、11 组异常、严格 TypeScript 和 20 项 Python 回归通过。

`verify_portable_buffer.py` 联合独立 TS VM、整数 ABI、宿主桥和 TS AES，在两组输入上再次与完整原生执行对照。每组 **1,196 次对象入口调用**均交给 TS：缓冲区 1,181 次，字符串 15 次。包括 AES 使用的缓冲构造器。被替换原生函数体设有禁止执行检查，入口转交后原生函数体执行次数为零。两组仍各完成 76 次 TS VM 调用，分别执行 321,675 / 321,855 条 VM 指令；候选及逐操作码次数均与原生一致，改变输入仍改变候选。此处统计的是实际被拦截入口，TS 内部调用构造/追加/扩容不重复计入。

对象内存与堆依赖通过 `VmMemory` / `BufferHeap` 显式提供，`buffer_worker.cjs` 只承担有界私有管道。验证仍沿用已有堆适配器：realloc 移动并复制有效旧字节，free 返回零且不复用块；这并非操作系统分配器的实现。未知对象方法、printf 追加、编码追加，以及超出明确边界的长度均拒绝，不猜测行为。数据、候选、密钥、随机熵与安全资源只留在进程及内存管道中。

证据：`portable-buffer-evidence.json`、`portable-buffer-validation.json`、`buffer-runtime-contract.asm`。完整本地签名器仍未完成：其他宿主算法、对象解码、模块初始化/展开和 SDS/设备状态仍有依赖。未联网验签，未做 iPhone 桌面验证；小组件查询、自动续期与 1.1.5 安装包未变。

### 复现对象联合对照

在上一节的严格编译命令中加入 `portable_buffer.ts`，然后运行：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_portable_buffer.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa \
  --portable-buffer work/signature-analysis/portable-build/portable_buffer.js \
  --portable-runtime work/signature-analysis/portable-build/portable_vm_runtime.js \
  --portable-call work/signature-analysis/portable-build/portable_vm_call.js \
  --portable-abi work/signature-analysis/portable-build/portable_vm_abi.js \
  --portable-host work/signature-analysis/portable-build/portable_vm_host.js \
  --portable-aes work/signature-analysis/portable-build/portable_aes.js
```

使用 `--vectors-only` 可只运行 440 组独立原生对象对照。Node 行为与异常检查为 `node signature/test_portable_buffer.cjs <compiled portable_buffer.js>`。


## 标准摘要、Base64 与 SGCrc32 迁移（2026-10-15，后续）

新增 `portable_digest.ts`，纯 TypeScript 实现 MD5、SHA-1、HMAC-SHA1、Base64 编码和原始 CRC-32。计算模块不导入 Node crypto、WebCrypto、CommonCrypto 或其他原生算法。`portable_crypto_host.ts` 则实现固定样本的 5 个原生入口契约，保留参数检查、输出写入、临时缓冲区及返回位模式。原生对象包装器和外层 SDK 分派暂时保留，没有把核心算法替换等同于整个宿主层移植。

已核对的特殊行为包括：MD5 的零长度参数改用 C 字符串长度，原生 void 函数留下的 x0 仍按最终 memcpy 目的地址返回；SHA-1 原生入口拒绝空数据或不足 20 字节的输出容量；原生 Base64 拒绝空输入，裸编码函数不补终止符。HMAC 描述符保留长密钥先做 SHA-1、已有 scratch 的容量选择、新分配的最小长度、原生 scratch 中间/最终字节与释放顺序。Base64 输入/输出重叠、输出覆盖字母表，以及 HMAC scratch 覆盖自身描述符明确拒绝，不猜测未支持的别名行为。

宿主表还确认 `SGCrc32` 绑定为 `0x102adefb8`。它使用反射多项式 `0xedb88320`、初值零且无末尾异或，不能直接使用 zlib 默认 CRC 约定。原生表有 256 个八字节槽，所有表项均与该多项式的 32 位结果一致。已初始化的 CRC/Base64 表仍从 guest 内存读取，独立对照包含改写的公开表数据，避免忽略原生可变状态。首次联合 CRC 替换未完成；改为每次调用一次读取 2 KiB 表并在 TS 中查表，移除逐字节跨进程读取，并新增 65,537 字节原生向量覆盖该路径。

验证结果：

- **254 组原生标准算法/ABI 对照通过**：MD5 25、SHA-1 31、Base64 38、CRC 31、HMAC 129；比较返回位、全部堆字节、scratch、分配/释放顺序和全局查表状态。覆盖分块/填充边界、长密钥、空指针、容量不足、分配失败、scratch 与来源/密钥/输出别名，以及已有自定义表。
- Node 独立标准算法对照 **338 组通过**（MD5/SHA-1 56、HMAC 224、Base64 28、CRC 30），另有 11 组异常；原生接口行为 5 组、异常 12 组通过。CRC 公开模式的期望值独立由 Python zlib 按正确初值/末尾异或换算。
- 原有 440 组对象对照、5 组完整 VM 程序、1,053 组宿主 ABI/桥接对照重新通过；对象和桥接 Node 检查通过，严格 TypeScript 与 **21 项 Python 回归**通过。共享宿主错误报告也修复了对旧 `opcode_trace` 字段的依赖，避免独立 TS VM 的真正失败被额外 AttributeError 掩盖，新增回归同时确认原始异常内容不进入报告。
- 两组输入的完整离线对照分别完成 76 次 TS VM 调用、321,675 / 321,855 条 VM 指令。每组新增 **11 次 TS 核心算法调用**：7 次 MD5、2 次 HMAC、1 次 Base64、1 次 CRC；此前 17 次 AES、1,196 次对象入口及全部 73 种 VM 操作码继续同时替换。被替换原生算法体/核心设有禁止执行检查，进入次数为零；候选与逐操作码次数仍分别与原生一致，改变输入仍改变候选。SHA-1 在 HMAC 的 TS 实现内部执行，不额外计为一次原生入口拦截。

证据：`portable-digest-evidence.json`、`portable-digest-validation.json`、`standard-crypto-runtime-contract.asm`。原始候选、输入、密钥、随机熵、安全资源和运行内存均不导出。完整本地签名器仍未完成：zlib、其他宿主/对象解码、模块初始化/展开和 SDS/设备状态仍有依赖。未联网验签或 iPhone 桌面验证；小组件查询、自动续期及 1.1.5 安装包未改。下一步继续移植压缩/解码与模块初始化依赖。

### 复现标准算法联合对照

严格编译时加入 `portable_crypto_host.ts`（自动编译 `portable_digest.ts` 依赖），然后运行：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_portable_digest.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa \
  --portable-standard work/signature-analysis/portable-build/portable_crypto_host.js \
  --portable-buffer work/signature-analysis/portable-build/portable_buffer.js \
  --portable-runtime work/signature-analysis/portable-build/portable_vm_runtime.js \
  --portable-call work/signature-analysis/portable-build/portable_vm_call.js \
  --portable-abi work/signature-analysis/portable-build/portable_vm_abi.js \
  --portable-host work/signature-analysis/portable-build/portable_vm_host.js \
  --portable-aes work/signature-analysis/portable-build/portable_aes.js
```

附加 `--vectors-only` 只运行 254 组标准算法原生向量；独立算法与接口检查分别用 `test_portable_digest.cjs <compiled portable_digest.js>`、`test_portable_crypto_host.cjs <compiled portable_crypto_host.js>`。


## 流式 zlib 解压迁移（2026-10-16）

新增 `portable_inflate.ts`，用纯 TypeScript 实现签名路径实际使用的 RFC 1950/1951 解压，不依赖 Node zlib、系统 libz 或 Web 原生解压接口。支持 stored、固定 Huffman、动态 Huffman、重复码、长度/距离扩展位和重叠回溯，保留 32 KiB 历史窗口，逐步计算 Adler-32。输入不足和输出窗口用完可以续接，不以一次性解压替代流式状态。

`portable_zlib_host.ts` 实现已核实的 Darwin LP64 112 字节 `z_stream` 适配器，入口分别为 `0x104431184`（inflateInit_）、`0x104431160`（inflate）、`0x10443116c`（inflateEnd）。保留输入输出指针、剩余容量、累计计数、data_type、adler、状态 token 和公开错误消息分配。原生包装器按 16 KiB 输入/输出窗口调用这些入口，仍由原生执行。TS 内部状态通过显式内存/堆接口访问 guest；实际流数据只存在于进程和有界管道。

验证结果：

- Node 独立公开输入 **987 组流式解压**通过，包含不同压缩等级、三种块类型、1 字节输入/输出窗口、258 字节匹配边界、跨 16/32 KiB 边界和 306,065 字节输出。另有 4 组损坏流、6 组边界/不支持条件测试；宿主 ABI 行为 2 组、拒绝条件 16 组通过。
- 与系统 libz **178 组、43,284 次逐调用对照**通过：168 组合法流、5 组损坏流、5 组截断流。比较每次返回、全部 112 字节流结构、输入/输出字节、状态及消息分配。对照发现并修正了重复码需等待扩展位、TYPE/TYPEDO 在输入耗尽时 data_type 不同这两个状态细节。
- 两组完整签名路径均完成 **3 次流初始化、31 次 inflate、3 次结束**；压缩/解压长度依次为 47,308→306,065、85,368→86,480、656→1,230 字节。每次返回与累计输入/输出事件序列分别与原生一致。TS 轮次禁止建立旧 GuestZlib 运行时适配器；系统/Python zlib 仅用于原生基线、公开向量和独立复算 oracle。
- 独立 TS VM、对象、AES、摘要与解压同时替换后，仍各完成 76 次 TS VM 调用，执行 321,675 / 321,855 条指令，覆盖全部 73 种已观察操作码。候选及逐操作码次数仍与原生一致，改变输入仍改变候选。原有 440 组对象、254 组标准算法、5 组完整 VM 程序随联合对照重新通过；严格 TypeScript、21 项 Python 回归通过。

支持范围是当前路径的标准 zlib 包装流、Z_NO_FLUSH、零自定义分配器、精确版本元数据和单活动流。预置字典、gzip/raw deflate、其他 flush 模式、自定义分配器及超出 16 MiB 请求/累计输出上限均不作为已支持功能。没有实现压缩端。畸形流的对照覆盖上述测试，不宣称替代 libz 的所有错误边界。

证据：`portable-inflate-evidence.json`、`portable-inflate-validation.json`、`zlib-runtime-contract.asm`。未导出原始候选、密钥、随机熵、安全资源或内存。完整本地签名器尚未完成：原生算法/对象包装器、模块加载/初始化/展开、SDS 与 SDK/设备状态仍需移植。未联网验签、未做 iPhone 桌面验证；小组件和 1.1.5 安装包未改。

### 复现流式解压联合对照

严格编译时加入 `portable_zlib_host.ts`（自动编译 `portable_inflate.ts` 和摘要依赖），保留此前 VM、ABI、host、AES 模块。然后运行：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_portable_inflate.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa \
  --portable-inflate work/signature-analysis/portable-build/portable_zlib_host.js \
  --portable-standard work/signature-analysis/portable-build/portable_crypto_host.js \
  --portable-buffer work/signature-analysis/portable-build/portable_buffer.js \
  --portable-runtime work/signature-analysis/portable-build/portable_vm_runtime.js \
  --portable-call work/signature-analysis/portable-build/portable_vm_call.js \
  --portable-abi work/signature-analysis/portable-build/portable_vm_abi.js \
  --portable-host work/signature-analysis/portable-build/portable_vm_host.js \
  --portable-aes work/signature-analysis/portable-build/portable_aes.js
```

附加 `--vectors-only` 可只运行 178 组 ABI 对照。Node 检查使用 `test_portable_inflate.cjs <compiled portable_inflate.js>`、`test_portable_zlib_host.cjs <compiled portable_zlib_host.js>`。协议和状态机行为参考 RFC 1950/1951 及 [zlib 1.2.11 inflate.c](https://github.com/madler/zlib/blob/v1.2.11/inflate.c)，实际 ABI 另由原生调用与公开向量确认。

## 模块准备函数迁移（2026-10-16）

新增 `portable_vm_module.ts`，移植六个已核实入口：默认配置、配置名称、引擎构造、缓存分配、缓存释放及模块字符串解码。引擎保留 144 字节对象、232 字节上下文和 16 个方法指针的原生布局；默认配置中四字节填充以及 engine+8 的未写字节保持不变。缓存失败时仍尝试两次分配并按原顺序释放，释放时保留原生空数组指针与非零计数的特殊行为。字符串描述符步长为 44 字节，按顺序执行逐字节异或及密钥递增，支持数据字符串之间重叠。

构造器明确依赖已经完成的进程级初始化：全局标志未设置时直接拒绝，未将该标志伪造为初始化实现。时间由调用方通过 `EngineClock` 注入；`module_validation_host.ts` 仅在研究验证中沿用原离线探针的零时间模型，独立行为测试另验证非零秒数、微秒和截断写入。模块方法地址及默认配置元数据仍指向样本 guest 内存，此模块尚不能独立运行签名流程。

验证结果：

- **230 组原生 ABI 对照通过**：配置名称 1、默认配置 2、缓存分配 14、缓存释放 22、引擎构造 6、字符串解码 185。比较返回位、全部已分配内存、分配尝试和顺序、释放顺序及全局时钟字段；覆盖自定义/默认配置、两处分配失败、空表、空串、多个描述符及重叠数据。
- 两组完整路径均将 2 次引擎构造、2 次缓存分配、2 次字符串解码交给 TS。六个入口后的原生函数体设有禁止执行检查，进入次数为零；缓存释放和独立配置入口只在公开 ABI 向量中覆盖，未声称完整路径实际调用过它们。
- 联合此前 TS VM、对象、AES、摘要及流式解压后，两组仍各完成 76 次 VM 调用，执行 321,675 / 321,855 条指令，覆盖 73 种已观察操作码。候选及逐操作码次数与原生一致，改变输入仍改变候选。440 组对象、254 组摘要 ABI、178 组 zlib ABI（43,284 次调用）及 5 组完整 VM 程序在联合对照中重新通过。另有 2 组模块行为、8 组拒绝条件、严格 TypeScript 和 21 项 Python 回归通过。

字符串输出覆盖描述符表或计数字段时明确拒绝，因为原生会重新读取这些字段；描述符/缓存记录数上限为 65,536，单字符串上限为 16 MiB。不将这些受限行为表述为所有原生边界均已支持。

证据：`portable-module-evidence.json`、`portable-module-validation.json`、`module-preparation-contract.asm`。没有导出候选原文、密钥、随机熵、解码字符串、安全资源或内存。完整本地签名器仍未完成：模块加载、打包指令展开、进程级初始化、其他原生算法/对象包装器、SDS 与 SDK/设备状态仍需移植。未联网验签或 iPhone 桌面验证；小组件查询、自动续期及 1.1.5 安装包未改。

### 复现模块准备联合对照

严格编译时加入 `module_validation_host.ts`，保留此前 VM、ABI、host、AES 模块。运行：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_portable_module.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa \
  --portable-module work/signature-analysis/portable-build/module_validation_host.js \
  --portable-inflate work/signature-analysis/portable-build/portable_zlib_host.js \
  --portable-standard work/signature-analysis/portable-build/portable_crypto_host.js \
  --portable-buffer work/signature-analysis/portable-build/portable_buffer.js \
  --portable-runtime work/signature-analysis/portable-build/portable_vm_runtime.js \
  --portable-call work/signature-analysis/portable-build/portable_vm_call.js \
  --portable-abi work/signature-analysis/portable-build/portable_vm_abi.js \
  --portable-host work/signature-analysis/portable-build/portable_vm_host.js \
  --portable-aes work/signature-analysis/portable-build/portable_aes.js
```

附加 `--vectors-only` 只运行 230 组模块 ABI 对照。Node 检查使用 `test_portable_vm_module.cjs <compiled portable_vm_module.js>`。

## 打包指令展开的 TS 迁移（2026-10-16）

新增 `portable_packed_expand.ts`，替换固定样本的 `0x102a5a97c` 指令展开入口。原函数使用混淆跳转、整数位域提取及相邻指令合并；本次没有猜测人工操作码映射，而是将已核实的 **2,188 个指令位置**生成纯 TS 整数运算和控制流，保留 32/64 位截断、有符号扩展、比较条件及读写宽度。31 处固定控制常量只包含跳转偏移和混淆控制数值，已随函数代码移入 TS；执行展开函数时不再从原生函数体或原生控制表读取这些值。

这是固定样本的受限指令转译，不是通用 ARM 模拟器，也不是已精简的人工语义实现。`generate_packed_expand.py` 从 `packed-expand-contract.asm` 和 `packed-expand-control.json` 重建 TS 前，会校验 IPA 主程序摘要、每条指令及控制数值；`--check` 核对生成结果与仓库源码一致。遇到未收录路径、未核实控制表访问或超出边界的输入时直接拒绝，不回退原生展开。

验证结果：

- **2,418 组独立原生对照通过**：空/单字流 2、主操作码与子字段 1,024、位边界 128、相邻主操作码组合 1,024、多指令混合流 240。比较返回位、完整模块元数据、全部展开输出及未写填充字节、来源不变性和堆操作。原生栈及输出填充在测试中变化，TS 使用私有 scratch。
- 首次扩大合成对照和首次接回实际离线路径时，分别发现未收录分支；实现均拒绝执行。补入核实的代码位置和对应控制常量后，全部对照通过，没有以伪成功或原生回退掩盖缺失路径。
- 两组完整离线签名路径各将 **2 次模块展开交给 TS**。原生基线的展开缓冲区只在同一验证进程内短暂保留，逐字节核对 TS 的完整展开结果；两次模块均一致，原生展开函数体进入次数为零。未导出这些缓冲区或其摘要。
- 联合此前 TS VM、对象、AES、摘要、解压和模块准备替换后，两组仍各完成 76 次 VM 调用，执行 321,675 / 321,855 条指令，覆盖 73 种已观察操作码。候选及逐操作码次数与原生一致，改变输入仍改变候选。230 组模块准备、440 组对象、254 组标准算法、178 组 zlib ABI（43,284 次调用）及 5 组完整 VM 程序在本次联合对照中重新通过。另有 7 组 Node 行为、17 组拒绝条件、严格 TypeScript、生成源码一致性和 21 项 Python 回归通过。

内存契约是 336 字节模块元数据、`count * 4` 字节输入、`count * 16` 字节输出及私有 528 字节 scratch；输入计数上限为 65,536。原生合并处理可能读取计数边界后的一个字，TS 只接受调用方实际映射的 4 字节，不补零。模块、输入、输出重叠或与私有 scratch 地址冲突均拒绝。计算阶段失败时不提交缓冲的输出，不声称保留原生故障发生前的部分写入行为。为兼容返回共享视图的内存适配器，元数据、来源与输出均先复制到私有缓冲区；新增共享视图用例先复现失败前改写输出的问题，修复后通过。写回阶段的底层内存故障不属于事务回滚保证。

继续核对 `0x102a514ec` 后确认：进程级初始化还涉及锁、TLS/析构回调、全局分配、可选回调及三项初始化辅助函数。现有构造器仍要求已初始化状态，不能把设置标志位视为这些步骤的实现。模块加载、其余原生算法/对象包装器、SDS 与 SDK/设备状态仍有依赖，**完整本地签名器尚未完成**。未联网验签或 iPhone 桌面验证；小组件查询、自动续期及 1.1.5 安装包未改。

证据：`portable-expand-evidence.json`、`portable-expand-validation.json`。没有导出候选原文、密钥、随机熵、解码字符串、安全资源或运行内存。

### 复现展开函数联合对照

先校验生成源码：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/generate_packed_expand.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa --check
```

严格编译时加入 `expand_validation_host.ts`，保留此前 VM、ABI、host、AES 模块。运行：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_portable_expand.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa \
  --portable-expand work/signature-analysis/portable-build/expand_validation_host.js \
  --portable-module work/signature-analysis/portable-build/module_validation_host.js \
  --portable-inflate work/signature-analysis/portable-build/portable_zlib_host.js \
  --portable-standard work/signature-analysis/portable-build/portable_crypto_host.js \
  --portable-buffer work/signature-analysis/portable-build/portable_buffer.js \
  --portable-runtime work/signature-analysis/portable-build/portable_vm_runtime.js \
  --portable-call work/signature-analysis/portable-build/portable_vm_call.js \
  --portable-abi work/signature-analysis/portable-build/portable_vm_abi.js \
  --portable-host work/signature-analysis/portable-build/portable_vm_host.js \
  --portable-aes work/signature-analysis/portable-build/portable_aes.js
```

附加 `--vectors-only` 只运行 2,418 组公开展开函数向量。Node 检查使用 `test_portable_packed_expand.cjs <compiled portable_packed_expand.js>`。

## 模块区段解析与注册表数据迁移（2026-10-16）

新增 `portable_module_sections.ts`，移植加载器中的区段解析入口 `0x102a5ed74`。33 个有效区段编号与目标字段、4/8 字节写入宽度均由公开合成输入的原生实际写入确认；编号 23、32、33 以及范围外编号返回 1。描述符步长为 8 字节，指针字段加上来源基址，计数字段保留原始 uint32。解析顺序、重复编号覆盖、非法编号前已完成的部分写入及输入/输出重叠均保留。末尾按目标元数据 `+0x30/+0x38` 指定的记录表累加第二个 uint32，按 32 位回绕写入 `+0x5c`，不替换成其他求和或猜测字段。

新增 `portable_module_registry.ts`，移植初始化及模块登记实际使用的五个入口：索引/记录表创建与释放（`0x102a54168` / `0x102a54228`），模块列表追加、读取、移除（`0x102a56414` / `0x102a56494` / `0x102a564f4`）。表分配保留 48,936 字节记录块与 8,156 字节索引块，先尝试两次分配再处理失败；释放记录按 24 字节步长进行。列表保留八字节元素、容量/计数原生布局、扩容、四分之一容量时的缩容、移位与尾部清零。移除未找到时返回 `0x00000000ffffffff`，没有误作 64 位全一。

`RegistryLock` 明确要求调用方提供读锁、写锁与解锁边界。`registry_validation_host.ts` 只沿用现有原生离线探针的单线程/空锁模型；Node 检查另外注入可观察的锁实现，确认地址、模式和配对释放。这不等于实现 pthread 或证明真实多线程行为。追加在 realloc 失败后仍增加计数、写入旧数组，这是原生实际行为；TS 不补造容量，实际存储能否访问由显式内存适配器检查。

验证结果：

- **321 组区段解析原生对照通过**：所有编号与边界值、重复编号、多描述符、区段表越界、非法编号导致的部分写入、聚合溢出及别名。比较返回位和全部已分配内存，包括未写填充字节。
- **797 组注册表原生对照通过**：表创建 18、表释放 23、追加 84、读取 336、移除 336；比较全部堆字节、分配尝试、分配/释放顺序、realloc 复制、增长/缩小失败、低 32 位索引及返回位。总计新增 **1,118 组原生对照**。
- 两组完整离线路径各由 TS 完成 **2 次区段解析、1 次表创建、3 次列表追加、1 次读取**；这些入口后的原生函数体设有禁止执行检查，进入次数为零。表释放和列表移除仅在独立 ABI 对照中覆盖，未声称完整路径调用过它们。
- 联合此前所有替换后，仍各完成 76 次 TS VM 调用、321,675 / 321,855 条指令，覆盖 73 种已观察操作码；候选及逐操作码次数与原生一致，改变输入仍改变候选，两个模块的展开字节仍与原生一致。原有 230 组模块准备、2,418 组展开、440 组对象、254 组标准算法、178 组 zlib ABI（43,284 次调用）及 5 组完整 VM 程序在联合对照中重新通过。Node 区段行为/拒绝条件 7/3 组、注册表行为/拒绝条件 6/6 组、严格 TypeScript 和 21 项 Python 回归通过。

区段描述符、聚合记录、表记录及列表计数/容量上限均为 65,536，列表扩容结果也受此限制；超限直接拒绝。未映射、截断或不满足明确依赖的内存不被填零。原生区段解析发生未知编号时的部分写入仍保留，与上一节展开器的私有缓冲策略不同。

证据：`portable-module-loading-evidence.json`、`portable-module-loading-validation.json`、`module-sections-contract.asm`、`module-registry-contract.asm`。所有运行数据、候选、密钥、随机熵及解码资源仍只在私有进程和有界管道内。本次进一步移除了加载/初始化中的数据操作依赖，**尚未完成整个模块加载器或完整本地签名器**：模块校验、分配、复用和依赖绑定的控制流程、进程级初始化/TLS/宿主注册、其他原生对象包装器，以及 SDS/SDK/设备状态仍需移植。未联网验签或 iPhone 桌面验证；现有小组件查询、自动续期及 1.1.5 安装包未改。

### 复现区段与注册表联合对照

严格编译时加入 `registry_validation_host.ts`，保留此前 VM、ABI、host、AES 模块，然后运行：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_portable_registry.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa \
  --portable-registry work/signature-analysis/portable-build/registry_validation_host.js \
  --portable-sections work/signature-analysis/portable-build/sections_validation_host.js \
  --portable-expand work/signature-analysis/portable-build/expand_validation_host.js \
  --portable-module work/signature-analysis/portable-build/module_validation_host.js \
  --portable-inflate work/signature-analysis/portable-build/portable_zlib_host.js \
  --portable-standard work/signature-analysis/portable-build/portable_crypto_host.js \
  --portable-buffer work/signature-analysis/portable-build/portable_buffer.js \
  --portable-runtime work/signature-analysis/portable-build/portable_vm_runtime.js \
  --portable-call work/signature-analysis/portable-build/portable_vm_call.js \
  --portable-abi work/signature-analysis/portable-build/portable_vm_abi.js \
  --portable-host work/signature-analysis/portable-build/portable_vm_host.js \
  --portable-aes work/signature-analysis/portable-build/portable_aes.js
```

附加 `--vectors-only` 只运行 797 组注册表向量。区段向量使用 `verify_portable_sections.py` 和上述除 `--portable-registry` 外的参数，再附加 `--vectors-only`。Node 检查分别为 `test_portable_module_sections.cjs <compiled portable_module_sections.js>` 和 `test_portable_module_registry.cjs <compiled portable_module_registry.js>`。

## 模块校验、容器选择与加载计划迁移（2026-10-16）

新增 `portable_module_header.ts`，移植 `0x102a631e4` 的模块校验控制，不执行其后端。`planModuleLoad` 返回明确的错误状态，或包含目标、上下文、来源、长度和输出参数的 `ModuleLoadPlan`。只有版本 `0x10001` / `0x10002` 分别选择 `0x102a5e240` / `0x102a626f0`；两个后端的分配、复用和绑定主体仍由原生执行。旧格式还保留入口原有的 `+0x48 == 7` 识别分支。不是给整个加载器套上成功返回，也没有把返回计划等同于完成加载。

打包容器保留 `+8` 标识 `0xba137616`、标志位筛选及最多 63 个八字节选择记录。记录高 6 位决定类型；选择首个类型零的记录，以其偏移定位子模块，低 29 位作为子模块长度。无匹配项或容器标志不符合时，继续原生的普通模块识别分支。普通输入的长度判定只使用低 32 位，实际后端参数保留原始 64 位长度；打包子模块则使用选择记录中的长度。没有额外添加原生未要求的字段或猜测入口。

模块校验和与此前的 `SGCrc32` 不同：这里使用 MSB-first 多项式 `0x04c11db7`、初值 `0xffffffff`、无末尾异或，对 `source+20` 至声明总长度计算。原生只读表 `0x10481f388` 的全部 256 项均与该规则一致；TS 生成自己的表，并按最多 4 KiB 块续算，不读取原生表。独立期望由反转输入字节位及最终结果位的 Python/Node zlib 计算得到。未误用此前初值零、反射多项式的原始 CRC 实现。

初始参数合法后，保留原生先清上下文 `+0x60` 的一字节和 `+0x58` 的八字节，再做内容校验的顺序；错误时不伪造事务回滚。版本选择成功后，仅写四字节 `context+0x18`，保留邻接填充。保留 1、2、7、`0x25`、`0x26`、`0x27`、`0x3e` 的错误区别。CRC 标志打开但声明长度不足 20 时，原生减法会回绕；TS 明确拒绝该不支持的范围，不猜测错误码。校验和总长度上限为 16 MiB；未映射或截断的实际来源不被补零。

验证结果：

- **137 组原生校验/分派对照通过**：空参数、低/高长度位、版本与旧格式标识、魔数、声明长度、CRC、容器标志、首项/末项/无匹配选择、子模块长度/版本/魔数/CRC，以及上下文与来源重叠。比较全部已分配内存、状态码、版本标志和后端参数。公开向量在后端入口停止并捕获寄存器，不假称运行了后端。
- Node 独立 CRC 及分块续算 **81 组**通过；加载计划行为 **11 组**、不支持条件 **10 组**通过，覆盖邻接填充、错误前的清理写入、容器子模块和完整 64 位长度。新增 **6 项计划协议回归**，拒绝普通整数请求接收计划、伪装成标量成功、未知后端、改变调用方参数、额外/缺失字段以及无效寄存器编码。Python 回归共 **27 项**通过，严格 TypeScript 通过。
- 两组完整离线路径各有 **2 次原生校验入口改由 TS 执行**，实际选择的均为旧格式后端 `0x102a5e240`。原生校验函数体设有禁止执行检查，进入次数为零；新格式后端仅确认了校验与调用计划，未声称完整路径覆盖其执行。
- 联合此前替换后，两组仍各完成 76 次 TS VM 调用，执行 321,675 / 321,855 条指令，覆盖 73 种已观察操作码；候选及逐操作码次数与原生一致，改变输入仍改变候选，两模块展开字节仍与原生一致。原有 797 组注册表、321 组区段、230 组模块准备、2,418 组展开、440 组对象、254 组标准算法、178 组 zlib ABI（43,284 次调用）及 5 组完整 VM 程序在联合对照中重新通过。

研究用 `buffer_worker.cjs` / `BufferWorker` 增加显式 `planLoad` 消息；普通整数返回协议保持独立。只有确定的入口和两个后端可用，参数必须是 uint64，调用方上下文与输出参数必须保持原值。计划不能报告尚未执行的后端已经成功。真实模块、候选、密钥、随机熵、安全资源及运行内存不导出。

证据：`portable-module-header-evidence.json`、`portable-module-header-validation.json`、`module-header-contract.asm`。**完整本地签名器仍未完成**：两个加载后端主体、依赖解析/绑定、进程级初始化/TLS/宿主注册、其他原生对象包装器，以及 SDS/SDK/设备状态仍有依赖。未联网验签或 iPhone 桌面验证；小组件查询、自动续期及 1.1.5 安装包未改。

### 复现模块校验联合对照

严格编译时加入 `header_validation_host.ts`，保留此前 VM、ABI、host、AES 模块，然后运行：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_portable_header.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa \
  --portable-header work/signature-analysis/portable-build/header_validation_host.js \
  --portable-registry work/signature-analysis/portable-build/registry_validation_host.js \
  --portable-sections work/signature-analysis/portable-build/sections_validation_host.js \
  --portable-expand work/signature-analysis/portable-build/expand_validation_host.js \
  --portable-module work/signature-analysis/portable-build/module_validation_host.js \
  --portable-inflate work/signature-analysis/portable-build/portable_zlib_host.js \
  --portable-standard work/signature-analysis/portable-build/portable_crypto_host.js \
  --portable-buffer work/signature-analysis/portable-build/portable_buffer.js \
  --portable-runtime work/signature-analysis/portable-build/portable_vm_runtime.js \
  --portable-call work/signature-analysis/portable-build/portable_vm_call.js \
  --portable-abi work/signature-analysis/portable-build/portable_vm_abi.js \
  --portable-host work/signature-analysis/portable-build/portable_vm_host.js \
  --portable-aes work/signature-analysis/portable-build/portable_aes.js
```

附加 `--vectors-only` 只运行 137 组公开原生校验向量。Node 检查为 `test_portable_module_header.cjs <compiled portable_module_header.js>`；Python 回归仍使用 `python -B -m unittest discover -s reverse-engineering/cainiao-noad-8.10.703/signature -p 'test_*.py'`。


## 真实格式输入与统一安全因子依赖评估（2026-10-16）

本轮改为检查最小端到端路径。`probe_signing_boundary.py` 沿用真实原生加载器、SDS 和类型 19 导出入口，把合成 INPUT 换成已还原的 **21 个 MTOP 槽位**，显式使用非零时间（秒 1800000000、微秒 123456），仍只处理公开测试文字。六组冷启动运行均返回 50 字节候选，全部消耗相同的 816 次系统熵：

| 对照 | 与基线候选的关系 |
| --- | --- |
| 相同输入、相同时钟、相同熵 | 相等 |
| 仅系统时钟增加一秒，INPUT 不变 | 相等 |
| 仅 x-sid 改变 | 不等 |
| 仅 INPUT 内的 x-t 改变 | 不等 |
| 仅 data JSON 改变、重新计算其 MD5 | 不等 |

这些是**原生离线候选对照**，未把本轮所有新输入再与 TS 联合对照，也没有证明服务端接受候选。仅改变系统时钟时相等，结论限于这两组时钟及相同熵；不能推广为时钟始终无关。`guest_clock.py` 的 Darwin time/timeval 布局另由 iPhoneOS 18.4 SDK、arm64 编译断言和公开内存测试核对；timeval 尾部四字节 padding 保留。

`probe_unified_boundary.py` 进一步执行真实 `lvm_unifiedsec` 原生加载。缺库时返回 **42**，上下文诊断为 `(42,2)`，名称为 `lvm_minilibc`。已从同一 IPA 定位库容器 **0x106672500 / 65119 字节**，代码解压后 **139708 字节**，其业务 metainfo 确实为 `[]`。容器解析器增加显式 `allow_empty_bindings=True` 库模式，原有默认拒绝空绑定的行为保留。先加载该库后，库和统一安全模块的原生加载都返回 **0**。

加载模型还明确要求四个 `UVM_LD_LIBRARY_*` 变量为空，不读取宿主环境。`fchmod` 和 `socketpair` 只提供隔离链接槽；执行这些槽会中断。本轮两个槽均未执行，没有把它们当成已实现的系统调用。

Unified 原始 ABI 探针使用已核对包装器偏移的 **216 字节请求、6 个输出槽、22 槽 INPUT**，useWua 为 0，可选内容显式为空；**未验证完整 Objective-C 包装器与该合成结构的等价性**。首次执行请求 `(2,23,1,0)`。独立执行注册片段核对了注册点 **0x102ba9980 → 处理器 0x102ba9304**；本轮再运行同一注册函数到 `0x102ba9bc4`，核对其 15 个 `(2,23,*,0)` 处理器及它对 `0x1068fdff0` 的分发指针安装。注册回调表仍是隔离合成对象，不能等同于完整 SDK 初始化。

主程序类表中的 `One` 类地址为 **0x10643ecf8**，元类 `+play:` 实现为 **0x102b8632c**。该方法通过静态指针 `0x1066a3300 → 0x102b878e4` 分发。原探针为继续有界对照，将 `0x1062b3550` 写成合成字符串类接收对象，并处理 `stringWithUTF8String:`、`NSClassFromString("One")`、`NSSelectorFromString("play:")` 等固定消息；此覆盖**不等于真实 dyld 绑定**，详见下文修正。因此进入 `One +play:` 并调用 `(2,23,18,0) → 0x102ba96b0` 只在该反事实接收对象模型内成立。该处理器读取 `0x1069c15b8` 的单字节标志；模型中为 **0**。静态写入点位于同一初始化函数的 `0x102ba9de8`，在当前探针停止注册的地址之后。不能通过把标志硬置 1 来宣称初始化完成。

上述零标志令 `One +play:` 返回失败，随后真实错误路径在 `0x102b9bb6c` 从尚为 0 的 `0x1068fe200` 读取 `+8`，触发对地址 `0x8` 的未映射读取。六个输出槽仍为空，错误槽 0 只是中间状态，**不是安全因子生成成功**。监控副作用仍按既有切片明确省略，锁/TLS、空状态目录与有限对象模型仍是研究环境；单次执行上限 40 秒、5000 万条指令。下一步需复原标志写入之前的实际初始化调用及第二分发器，不能仅补一个返回值。

证据：`signing-boundary-evidence.json`、`unified-boundary-evidence.json`、`unified-boundary-no-route-evidence.json`、`signing-boundary-validation.json`、`unified-dependency-contract.asm`、`one-runtime-dispatch.asm`。未导出输入、appKey、候选、随机熵或解码安全资源；未发送网络请求。

**完整本地签名器仍未完成。** 普通签名离线一致性与 `One +play:` 的真实调用已取得进展，但还需恢复完整 SDK 初始化、核对 Unified 包装器参数、完成原生剩余依赖移植，最后验证安全因子和服务端验签。小组件查询、自动续期与 **1.1.5 安装包保持不变**，没有把研究探针接入生产请求。

### Unified 路由表的写入来源

继续核对同一摘要的主程序，确认 `0x102ba7ab8` 通过 `ADR` 返回 `0x102b9803c` 的函数地址，可解释为何没有直接 `BL` 调用点。该函数将调用方 `x0` 保存到 `x19`。当该指针非零且 `0x1068fe200` 尚为空时，`0x102b98164` 把它写入全局槽，随即调用 `0x102b97dd8`；后者从该槽取回表，并通过表首项注册 `(2,19,2,1)` 等处理项。`0x102ba98f8` 和当前错误路径 `0x102b9bb68` 均读取同一槽。定点指令见 `unified-router-source.asm`。

当前探针从 `0x102ba9958` 开始执行局部注册，绕过了上述表安装及前置注册，因此 `0x1068fe200` 为零有明确的缺失调用链来源。这个静态证据**没有**证明调用方 `x0` 的构造方式、完整初始化已成功，也没有解除 `0x102ba9de8` 之前的 SDS 和其他回调依赖。下一步应追踪返回该函数地址后的间接调用方和表的两个回调协议，执行前置初始化并核对返回状态，再重跑 Unified 探针；不能仅给全局槽写入合成指针或把错误路径走通视为签名成功。本轮未运行完整初始化、未联网验签、未修改小组件或安装包。

### 路由表前置初始化的离线边界

`probe_unified_router_init.py` 在同一 IPA 的隔离进程内先准备已有的原生签名/SDS 样本路径，再以合成回调表作为 `x0` 执行 `0x102b9803c`。这次确实经 `0x102b98164` 安装 `0x1068fe200`，沿 `0x102b97dd8` 观察到 **12 项**原生处理器注册：`(2,19,*)` 七项、`(2,4,1,1)` 一项、`(2,29,*)` 四项。每项处理器地址由原生 `ADR` 传入；探针只截取这些注册回调并返回其合成状态 0，没有执行处理器或把注册视为业务成功。地址与编号见 `unified-router-init-evidence.json`。

下一次回调是 `(2,1,1,0)`，返回地址 `0x102b9207c`、处理器 `0x102b90660`。对应 `0x102b92060` 至 `0x102b92078` 明确是另一段注册代码；当前探针没有建模这段注册，因此停下，**不能把它称为未注册的业务命令或签名失败码**。全程门控标志 `0x1069c15b8` 仍为零，没有到达安全因子输出。下一步需沿 `0x102b91e74` 核对后续注册和表回调协议，然后再检查初始化完成条件。没有服务端验签，也没有接入小组件。

### 第二段注册与核心模块依赖

把 `0x102b9207c` 至 `0x102b9219c` 的回调限定为原生代码明确传入处理器地址的注册后，离线执行累计观察到 **22 项**注册：前 12 项加上 `(2,1,1/8/9/10/13/17/18/19/20/25,0)` 十项。探针使用括号限定 `address == callback`，避免仅凭返回地址把普通指令误当成注册。完整编号和处理器地址记录于重新生成的 `unified-router-init-evidence.json`。

下一停止点为 `0x102b9233c` 提交的 `(1,34,13,0)`。描述符来自只读地址 `0x105535618`，运行时解码出的模块名为 `lvm_llc_core`，回调地址 `0x102bac1d8`；现有隔离探针尚未提供这个模块注册服务。这里的停止属于**模块加载依赖**，不代表 22 项注册失败，也没有得到安全因子。后续需核对 `lvm_llc_core` 描述符回调、资源来源和注册结果，再继续初始化至门控标志与 Unified 输出；不能为 `(1,34,13,0)` 直接返回合成成功。未修改小组件请求或安装包，未联网验签。

继续执行描述符的原生回调 `0x102bac1d8`，其返回的来源为 `0x1066cb560`、长度 **77,635** 字节。按现有双 zlib 容器解析器校验，模块标识确为 `lvm_llc_core`，解压代码长 **143,128** 字节，业务元数据有 22 项绑定 `66020601` 至 `66020622`。前置 `lvm_minilibc` 仍能由原生加载器返回 0。

加载 `lvm_llc_core` 时依次解析 `mach_task_self`、`proc_regionfilename`、`CFSetGetCount` 和 `CFBooleanGetValue`。研究探针仅在确认本机符号存在后为它们提供**执行即中止**的链接槽，不调用宿主函数，也不模拟任务端口、进程路径或 CoreFoundation 对象。四槽在加载阶段均未执行；独立调用现有原生 VM 加载器加载 `lvm_llc_core` 返回 **0**。这证明该样本的模块加载路径在有界隔离环境中走通，**不等于原始 `(1,34,13,0)` 注册回调已实现**，更不等于 Unified 安全因子或完整签名器已成功。主程序导入表有名称不同的 `_mach_task_self_` 数据符号，不能把它直接当成函数。下一步仍需恢复模块注册协议、继续初始化，并在执行期核对这些系统函数的真实调用行为。证据见 `unified-router-init-evidence.json`。

复现（macOS、已配置的研究 Python 环境）：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_signing_boundary.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_unified_boundary.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```

第二条附加 `--without-native-route` 可复现尚未提供 `(2,23,1,0)` 的负例。时间 ABI 编译检查为 `xcrun --sdk iphoneos clang -target arm64-apple-ios16.0 -fsyntax-only signature/verify_ios_time.c`，从归档根目录执行。未完成任何 iPhone 或服务端验证。

## 真实 lvm_llc_core 注册处理函数与 cJSON 钩子（2026-11-09）

新增 `probe_llc_registration.py`：在既有路由安装前缀之后，接上 `(1,34,13,0)` 的**真实原生处理函数** `0x102ab4068`，执行至模块登记过程中的下一个依赖边界。该处理函数尚未返回，模块注册完成与否仍未证实。

### 已还原的处理函数与登记器链

`0x102ab4068`（干净函数，非混淆区）读取描述符结构 `[x0]=name、[x0+8]=callback、[x0+0x10]=flag、[x0+0x18]=extra`，先 `blr [x0+8]` 调用描述符回调 `0x102bac1d8(0)` 取得来源对象，再尾调 `0x102a66ca8(name, 来源对象, flag, extra, 调用方参数)`。`0x102a66ca8` 的静态路径包含元数据字段解码（`isPublic`、`destIndex`、`index`、`metainfo`、`stacksize`）、**cJSON** 解析以及经 `0x102a67314` 到动态注册入口 `0x102abf804` 的调用；容器声明了 22 个绑定，当前探针尚未证明这些绑定已逐项登记。

`0x102ab43a0–0x102ab43ac` 明确将 `(1,34,13,flag=0)` 绑定至 `0x102ab4068`。`probe_core_registry.py` 用原生核心表安装器 `0x102aa9a30` 和注册函数 `0x102aa9658` 核对两套 flag 注册根：未登记时查询返回缺项码，手动登记该已定位处理函数后可从 flag 0 根查回同一地址；这只验证注册表机制，不表示应用初始化已执行该登记步骤。证据见 `core-registry-evidence.json`。

### cJSON 分配器钩子的来源与建模

登记器解析元数据前必须已有 cJSON 钩子。`[0x106686fc8]`（分配槽）与 `[0x106686fd0]`（释放槽）的已定位写入点在 `cJSON_InitHooks`（宿主绑定表第 73 项，入口 `0x102ac6f94`，名字经真实解码器读出为 `cJSON_InitHooks`，其后 74–118 项为整套 cJSON API）。其 NULL 分支把静态默认槽 `0x1053bc078` / `0x1053bb838` 复制进运行槽。解析真实 Mach-O bind 流（`parse_bind_targets.py`）证实两个默认槽由 dyld 分别绑定到 **`_malloc`** 与 **`_free`**。

探针建模：把默认槽写入 `import_addresses['_malloc']`/`['_free']`（探针既有 dyld 模型；otool 同时列出桩与 la 槽，两者均被导入拦截），随后**原生执行真实安装器** `cJSON_InitHooks(NULL)` 并核对运行槽与默认槽一致。应用内部调用 `cJSON_InitHooks` 的实际调用点仍未定位。

### 码→名桥接类

登记器经 `0x102a98e30` 的名字注册流程调用三组 ObjC 桥接（`_objc_getClass` + `_sel_registerName` + `_class_getClassMethod` + 尾调 `_objc_msgSend`），选择子均为 `ksdjk23dskm:`，实现为「入参码匹配则返回惰性解码的 153 字节不透明值，否则 NULL」：

| 类名（真实解码） | 类地址 | 实现 | objc_getClass 返回地址 |
| --- | --- | --- | --- |
| `_dklasdm23jsdafImpl1` | `0x10643e488` | `0x102aefeb8` | `0x102a98b3c` |
| `_dklasdm23jsdafImpl2` | `0x10643f158` | `0x102b9a718` | `0x102a98c8c` |
| `_dklasdm23jsdafImpl7` | `0x10643e618` | `0x102b4340c` | `0x102a98dd0` |

探针在 `__init__` 核对三个类的元类方法表（各仅一条 `ksdjk23dskm:`），只在上述已核对调用点拦截并跳转真实实现；其余 ObjC 查询仍由父类边界拒绝。桥接返回的 153 字节不透明值不导出。

### 路径对象与 stdlib 补充

`(1,1,8,0)` 的注册点在 `0x102aec188`，处理函数 `0x102aed450` 从对象表 `0x1068f9e78` 取预置对象。此前探针把它误判成纯日志副作用并返回 NULL，导致 `0x102aaf91c` 的路径对象查询失败，进而人为造成 `_stat(NULL)`。现已移除该合成返回，改为进入真实处理函数；对象表的写入点位于 `0x102ae9d10`，但该初始化链尚未在受限探针中完成。`ModuleProbe` 补充已观察到的通用导入：`_strncmp`、`___tolower`/`___toupper`、`_strtok_r`、`_atoi`、`_strcat` 与 `%05d` 格式。`strtok_r` 的保存指针已按下一未读字节修正。

### 当前边界

上轮探针依次完成 22 项前置注册并进入 `(1,34,13,0)` 处理函数；当时在真实 `(1,1,8,0)` 处理函数的 `0x102aed4bc` 处读取空对象表偏移 `0x70` 时停止，尚未返回 LLC 处理函数。原始路由初始化期间新增的已完成 VM 导出调用数为 **0**；证据中的 `completed_module_calls=73` 全部来自前置 SDS 准备。门控标志 `0x1069c15b8` 仍为 0，未生成安全因子，未联网验签，未修改小组件。

新增回归 `test_llc_registration.py`，并用 `test_vm_libc.py` 核对 `strtok_r` 保存指针和 `atoi` 解析行为。该测试只验证隔离模型的局部 ABI；真实 LLC 登记仍需按完整 IPA 探针复现。

复现：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_llc_registration.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```

证据：`llc-registration-evidence.json`。辅助只读工具：`disasm_range.py`、`parse_bind_targets.py`。

## LLC 登记继续核对（2026-11-10）

复核 DeepSeek 的后续探针时发现，旧版手工加载 `lvm_llc_core` 后没有检查 `load_status`，就将容器绑定 `66020622` 接入合成分发器。该模块当时未成功加载，因此旧证据中的 VM 状态 7 **不能解释为业务拒绝**，也不能证明原始注册已完成。旧版 `stat` 对刚写入的文件仍一律返回 `ENOENT`，`rename` 只返回成功却没有移动文件内容，也改变了原生控制流。

当前探针先按固定来源独立加载 `lvm_minilibc`，再加载 `lvm_llc_core`，并核对两者 `load_status` 均为 0。此后仍需让原始 LLC 处理函数返回并核对注册表；手工路由仅供后续隔离实验，不能作为原始注册证据。

路径模型现在记录合成目录、文件写入、关闭、改名和权限；只在反汇编核对的 `stat` 调用点返回已创建文件或目录的元数据。Darwin arm64 `struct stat` 的尺寸 144、`st_mode` 偏移 4、`st_size` 偏移 96，已用本机头文件核对。目录遍历使用隔离内存中的 `dirent`，仅枚举上述合成状态。`0x102ab22e4` 的格式是 `%s/%d@%d`；此前确认的 `%s/%s` 与 `%s%s` 属于其他调用点，不能互相替代。`___sprintf_chk` 现在检查包括 NUL 在内的目标缓冲区长度。

后续已按指令确认 `0x102a681b4` 的 `_stat` 与 `0x102a681c4` 的 `_mkdir` 从同一对象字段读取路径，差别是末尾斜杠；该差异仅在这两个已核对调用点处理。只读 `fopen` 的两个模式经原生解码器核对为 `r`、`rb`，合成目录中的已写文件可以重新读取。完整 IPA 复现现停在 `0x102a64688`：全局槽 `0x1068f1bc0` 为空，原生代码试图读取其 `+8` 字段。静态交叉引用现已定位唯一写入点 `0x102a6426c`：入口 `0x102a64254` 调用真实构造器 `0x102acd9f0(0x20, 0)` 后写入该槽。该初始化器先调用 `(1,1,4,0)`；其原生注册点 `0x102aec024` 和处理函数 `0x102aed11c` 已核对，处理函数返回全局 SDK 上下文 `0x1068f9e78`。在隔离切片中接入真实处理函数后，上下文 `+0xb0` 方法返回空指针，随后 `0x102a64400` 读取空指针而停止。还需还原 SDK 上下文的完整初始化；主探针仍保留空槽停止点，不手工填充对象。当前空状态模型记录 8 次 `stat` 不存在、4 次命中和 6 次 `mkdir`；原始 LLC 处理函数尚未返回，路由初始化期间新增已完成 VM 调用为 0。门控标志仍为 0，没有安全因子或可用于小脚本的签名。证据见 `llc-registration-evidence.json`。小组件与安装包未修改。

## SDK 上下文 +0xb0 空指针的溯源（2026-11-10 续，复核）

2026-12-02 补充复核已将此处 `ctx+0xa8` 的来源定位为 `mainBundle.bundleIdentifier`，并用缺失/提供包标识的主线程对照验证。完整过程见文末“10501 主线程与 SDK 包标识来源”。下述表读取和前置链保留为当时的调查记录。

对照 IPA 指令确认了以下数据流；尚未还原完整初始化顺序：

1. `0x102a64400` 读取 `x19` 指向的对象；在独立实验中 `x19` 为零。前面的 `0x102a643d4..0x102a643d8` 通过 SDK 上下文 `+0xb0` 方法取得它。
2. 构造器把 `0x102a715f4` 写入 `ctx+0xb0`。该方法先读 `ctx+0xa8`，为空即返回零，否则尾调用 `0x102af1608(字段, 1)`。`+0xc0`、`+0xd0` 方法分别读取 `+0xb8`、`+0xc8`。
3. `ctx+0xa8` 在 `0x102a71290..0x102a7129c` 由构造器的**第一个栈上传参**生成，即按 arm64 x0–x7 算总第 9 个参数。调用点 `0x102aeb2e8..0x102aeb30c` 将调用方 `[sp+0xd8]` 放到新调用栈 `[sp]`；此前“第 8 个栈参数”的说法有误。
4. `0x102ae9c34..0x102ae9c5c` 在索引不小于 `0x7a` 的分支，通过 `[sp+0x68]` 指向的表读取条目并写 `[sp+0xd8]`。`0x102ae9bc8..0x102ae9bd8` 使用 `x17` 作基址读取该表；这证明了读取方式，尚未证明 `x17` 的构造来源及切片实际经过的状态序列。
5. `0x102ad36bc` 是可见函数序言起点，`0x102ad36d4` 已在序言中。线性扫描找到 `0x102ae9438: mov x17, x0` 与 `0x102ae99f8: mov x17, x11` 等候选赋值；混淆跳转使线性顺序不足以证明它们是否到达上述表读取点。也尚不能断言该函数没有直接调用者或函数指针不在数据表。

下一步应在已验证的 SDS 切片中只记录目标指令的到达顺序、`x17` 来源和表项是否为空，再回溯实际执行的分支。主探针及 `llc-registration-evidence.json` 仍保持可复现的空槽停止点，没有补造 `ctx+0xa8` 对象。

## SDK 配置链复核（2026-11-10 晚）

`exp_trace_sdk_init.py` 在隔离 IPA 切片中手工接入 `(1,32,12,0)` 与 `(1,30,1,0)` 两个已静态定位的原生处理函数。脱敏重跑记录到的实际站点只有：合成 SDK 构造器、`0x102ab4068` LLC 处理函数、`0x102a66ca8` 登记器、`0x102a6463c` 崩溃函数；后者的实际返回地址为 `0x102a66c40`。程序仍在 `0x102a64688` 读取空槽偏移 `+8` 停止。证据见 `sdk-init-trace-evidence.json`。

**本次执行没有到达**配置设置器 `0x102acd7f8`、UT 初始化 `0x102a693f0`、状态机 `0x102ad36bc`、门控函数 `0x102ab40d8` 或初始化器 `0x102a64254`。所以“VM 分发 `(1,26,12,1)` → 配置设置器 → 状态机 → 初始化器”仍是按静态调用关系整理的候选前置链，不是本次动态执行顺序，也未证明这些步骤能生成非空 `ctx+0xa8`。静态字节搜索在五个模块中没有找到 `0x66011a0c` 的连续小端字节；这不能证明 VM 一定在运行时构造该命令，也不能证明其他编码或调用方式不存在。

下一步需要定位能实际触发配置设置器的 VM 导出和入参，再在同一条执行流中核对门控、状态机及构造器第 9 参。主探针与原证据保持空槽停止点；不补造配置对象或签名。

## 配置设置器上游范围收窄（2026-11-10 续）

`0x102acd7f8` 的可见执行段在 `0x102acd854..0x102acd868` 写全局 `0x106687018`，随后调用 `0x102a693f0`；这是静态指令事实。现有 `sds-sample-appkey-evidence.json` 的 73 次已完成 VM 导出全部属于 `lvm_sds`，其 `observed_commands` 未出现 `(1,26,12,1)`。这只排除当前合成 SDS 切片已执行的导出路径，不能排除其他模块、其他导出或应用启动时机。寻找状态机 `x17` 对象应另追实际执行路径；不能把该全局 32 位值直接当作 `x17` 对象，也不能把 32 位字面量搜索阴性当成 VM 运行时构造命令的证明。

对 `__TEXT,__text` 的 17,864,114 个四字节位置按 AArch64 `BL` 相对位移解码，没有发现目标为 `0x102acd7f8` 的直接调用；这排除了该段内的直接 `BL`，仍允许间接函数指针、尾跳和 VM 宿主桥调用。

静态追踪继续确认：`0x102a92410` 内的 `0x102a924bc` 直接调用 `0x102acd8e4`；后者在 `0x102acd98c..0x102acd9a4` 将 `(1,26,12,1)` 注册到 `0x102acd7f8`。这定位了注册入口，但仍未定位带入参的实际调用。当前 SDS 切片既未执行该命令，也未观察到设置器写入 `0x106687018`，因此不能由现有候选值推导可在小脚本中使用的 `x-sign`。

`0x102a92410` 在主程序代码段中仅找到一个直接 `BL` 调用点 `0x102aea3a4`；它位于大型混淆初始化区段。可见直接调用链为 `0x102aea3a4 → 0x102a92410 → 0x102acd8e4`。这仍只解释路由安装，不能证明配置设置器已执行。后续应以该调用点为动态追踪锚点，核对它相对于 `0x102aeb30c` 上下文构造的实际执行顺序。

对 `lvm_sig` 六导出的空参数隔离负例：索引 0、1、2 均返回 VM 状态 0 且没有宿主命令；索引 4、5 分别在 `0x102a2b7e4`、`0x102a2b7b8` 因空指针停止。此实验没有提供合法业务参数，不能推断这些导出的正常语义或签名能力。它没有触发 `(1,26,12,1)`；配置设置器的正常调用仍需从应用初始化路径定位。

复核设置器指令：入口 `0x102acd808` 把 `x0` 保存到 `x8`，`0x102acd854` 从 `[x8]` 读取 **32 位**值，`0x102acd85c` 将该值写入 `0x106687018`，之后才调用 UT 初始化。此前将此入参称为“配置对象”证据不足；它与状态机 `x17` 指向的对象是否同源仍未验证。

## UT 零标量负例续跑（2026-11-10）

`exp_trace_sdk_init.py --ut-init` 在前置 SDS 切片后，以明确的零标量直接调用 `0x102a693f0`。这是隔离负例，**没有证明应用实际经过配置设置器，也没有提供真实设备配置**。探针仅按已核对的原生注册接入所需路由，并对零时间输入在固定调用点建模 Darwin `localtime` 与 `%Y%m%d%H%M%S` 的 `strftime`；非零时间或其他调用点仍停止。当前机器负载下，该探针单段执行上限调整为 60 秒，指令数上限不变。

实际执行先经 `(1,32,12,0)` 状态机及 `(1,31,3,0)`、`(1,8,2,0)`、`(1,32,9,0)`、`(1,31,15,0)`；状态机返回 UT 初始化后调用 `(7,14,1,0)`。原生注册点 `0x102b6f868` 将它绑定至 `0x102b6f384`，处理函数又进入一次状态机。随后调用 `(1,8,4,0)`，注册点 `0x102a74470` 将其绑定至 `0x102a74328`。这条处理函数经 `0x102a71ee0` 创建同步对象，当前在 `0x102a71f44` 调用 Darwin `_pthread_cond_init` 时停止。完整脱敏站点和边界见 `sdk-ut-zero-evidence.json`。

此负例的 SDK 全局仍指向前置切片合成对象，`ctx+0xa8` 为空，LLC 辅助全局 `0x1068f1bc0` 也为空。状态机重入及 UT 路由并未自动补齐这两个槽。下一步需核对同步对象的宿主行为、继续运行原生处理函数，再回到真实配置设置器调用时机与构造器第 9 参数来源；不能据此生成或宣称可用 `x-sign`。菜鸟小组件和安装包未修改。

### 线程初始化边界

固定调用点 `0x102a71f44` 的 `_pthread_cond_init` 使用空属性，目标对象初始 40 字节均为零。隔离探针只对这一处返回成功，以检查下一条原生路径；不声称实现通用 pthread。继续执行后在 `0x102a71f94` 的 `_pthread_create` 停止，线程入口由 `0x102a71f84` 设为 `0x102a72008`。这里确实需要处理后台工作，不能仅把线程创建伪造成成功。更新后的脱敏证据仍为 `sdk-ut-zero-evidence.json`；`ctx+0xa8` 和 LLC 辅助全局继续为空。

对小组件的实际差距也已核对：`scripts/cniao/cainiao.ts` 当前从 BoxJS 获取并要求 `x-sign`、`x-mini-wua`、Cookie 等抓取字段。现有离线 50 字节候选只经过合成输入的一致性对照，未证明等于服务端接受的 `x-sign`，且未生成 `x-mini-wua`。因此不能仅把候选接入请求就称为自动本地签名；应先完成完整初始化、实际签名对照，再分别验证包裹查询和续期请求。

### 暂停工作线程与任务回调负例

`exp_trace_sdk_init.py --ut-init --paused-workers --direct-task` 只在核对 `pthread_create` 的入口 `0x102a72008`、空属性及主线程固定调用点后，登记一个**未运行**的工作线程。主线程继续到 `(1,8,5,0)`；原生注册点 `0x102a744cc` 指向 `0x102a745a4`，其调用 `0x102a7232c` 把回调 `0x102b6f508` 入队，随后停在 `0x102a72458` 的 `_pthread_cond_signal`。探针另外直接调用已观察到的回调及其原始任务参数，回调正常返回；这不是线程调度、锁和队列处理的等价实现。两条边界分别记录在 `sdk-ut-paused-worker-evidence.json` 的 `boundary` 和 `direct_task_boundary`。

该负例结束时只有一个暂停工作线程，`ctx+0xa8` 与 LLC 辅助全局仍为空。回调返回并不能证明真实设备配置已初始化，也没有产生安全因子。下一步需核对真实配置设置器的调用及参数来源，并明确工作线程在真实初始化中何时接收有效任务；不能在未执行任务的情况下接入小组件。

### 配置命令的实际调用范围

在同一零标量、暂停线程、直接任务负例中新增只读站点 `0x102aea3a4`（安装配置命令的静态调用点）和 `0x102acd7f8`（配置设置器入口）。重跑后的 `sdk-ut-paused-worker-evidence.json` 与上次逐字节一致：两站点**均未到达**。这只说明当前合成路径不包含配置命令的安装或调用，不排除真实应用启动的其他路径。

另用 `find_vm_command.py <IPA> --tuple 1 26 12 1` 对五个已知 VM 容器的解压字节码搜索连续 4×64 位、4×32 位及 4×8 位小端序列，均未命中。这不排除编号由多条 VM 指令分别构造，也不排除其他模块。当前本机没有 `frida`、`scripting-cli` 或可用的 `devicectl` 设备清单；因此尚无真实应用运行时的配置入参证据。BoxJS 默认地址本机读取也未成功，未取得或输出任何抓取头。后续应优先取得真实调用链的脱敏运行时证据，再据此补足离线模型；单凭合成零标量负例不能推导可用签名。

### SDK 回调移植边界

对照真实签名候选路径的宿主调用记录，`0x102a71584` 被调用 6 次，其他 SDK 上下文回调也有调用。`ctx+0x28` 非空时，该回调尾调 `0x102af1608(field, 1)`；后者在非空长度分支调用 `0x102ae815c`，通过 `(1,1,3,0)` 取得运行时字节，然后对复制出的每个字节异或。定点指令及机器字已加入 `sdk-context-callbacks.asm`，并与固定 IPA 原始字节逐项核对。

已有 `portable_buffer.ts` 能处理缓冲区与字符串对象，但不能单靠它替换这条 SDK 回调：还需复现受保护字段的拷贝、运行时字节的来源与相关状态。旧 `cniao/sign.ts` 的 HMAC-SHA1 草稿需要外部 `APP_SECRET`，对应非 SecurityGuard 分支，且字段槽位与本样本已核对的输入不符；不能作为当前 `x-sign` 实现接入。此轮没有产出可用签名或修改小组件。

### 解码字节的生成与候选限制

已定位 `(1,1,3,0)` 读取的 `0x1068f9ea5` 唯一直接 `strb` 写入点 `0x102ae98a4`。在该片段中，初始化代码更新 `0x1068f7c28` 的内部状态，调用 `_arc4random`，再计算 `((state + random) & 0x7f) + 0x3c` 写入字节。周围还存在多处更新同一内部状态的指令，不能把某次状态或随机字节写死。定点指令及机器字已加入 `sdk-context-callbacks.asm`，与固定样本逐项核对。

为确认现有离线候选是否经过这一步，`exp_trace_sdk_init.py` 仅记录写入点和 `(1,1,3,0)` 读取点是否到达。`sdk-runtime-byte-evidence.json` 的同一完整前置签名切片里，读取点到达 **3 次**，写入点 **0 次**，结束时该字节仍为零；随后零标量 UT 负例仍停在 `_pthread_cond_signal`。所以现有 50 字节候选使用的是合成初始状态，不能凭其与 TS 解释器一致，就认定它等于真实应用的 `x-sign`。下一步必须重现真实初始化写入及相关 SDK 字段，再以相同请求做验证。

`0x1068f9ea4` 的直接写入点 `0x102aec61c` 位于 `(1,8,1,0)` 调用之后；另一个 `#0xea4` 写入点 `0x102adb680` 的 ADRP 基址是 **`0x1068f8000`**，不是同一字节，不能仅按偏移合并。生成字节的片段读取 32 位状态 `0x1068f7c28`，偶数时按 `5*state+7`、奇数时按 `3*state+0x13` 更新（32 位回绕，结果全一时加一），再计算 `((newState + arc4random()) & 0x7f) + 0x3c`。`verify_sdk_runtime_byte.py` 在固定 IPA 的真实 ARM64 片段上用 20 组公开状态/随机输入核对该公式，均一致；证据为 `sdk-runtime-byte-vectors.json`，不输出任何结果字节。该公式可以移植，但**实际调用顺序与 SDK 字段尚未还原**，20 组局部向量不构成可用签名。

`portable_sdk_seed.ts` 已实现这一局部 32 位更新和字节计算。严格 TypeScript 编译后，`verify_sdk_runtime_byte.py --portable-seed <编译后的 JS>` 用同一 20 组向量比较 TS 与真实原生片段，全部一致。它只接受明确的 uint32 状态和随机输入，不生成随机数，也不推测初始化状态；当前未接入小组件。上述证据中的 `portable_typescript_match` 记录此对照。

### SDK 缓冲区复制与异或

固定样本中的 `0x102ae815c` 对有效缓冲区调用对象 `+0x48` 的克隆方法，然后对副本逐字节异或缓存于 `0x1068f9dc9` 的字节；原缓冲区不变。`portable_sdk_decode.ts` 只接收调用方明确提供的缓存字节，调用已经逐项验证的 `portable_buffer.ts` 克隆方法，不自行假设 `(1,1,3,0)` 已完成真实初始化。空对象、空数据、零长度或长度超过容量的返回分支也已对照。

严格编译后运行：

```sh
node /Users/minkyyang/Projects/Minky/MinkyCode/node_modules/.ignored_typescript/lib/tsc.js --strict --target ES2022 --module commonjs --outDir work/signature-analysis/portable-build reverse-engineering/cainiao-noad-8.10.703/signature/portable_sdk_decode.ts
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_portable_sdk_decode.py reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa work/signature-analysis/portable-build/portable_buffer.js work/signature-analysis/portable-build/portable_sdk_decode.js
```

`verify_portable_sdk_decode.py` 在固定 IPA 的真实 ARM64 函数与 TS 函数间比较 20 组公开合成缓冲区的返回指针、堆分配和全部堆字节，结果一致。缓存字节由测试显式置入；**真实运行时何时生成该字节、如何初始化相关 SDK 对象及最终 x-sign 尚未复现**。因此此模块仍不能接入小组件作为可用签名器。

## 运行时字节 [0x1068f9ea5] 的写入与 (1,1,3,0) 读取链

新增 `probe_runtime_byte.py`（复现：`work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_runtime_byte.py reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa`，证据 `runtime-byte-evidence.json`）。

### 静态代码与实测轨迹

1. **写入代码**：静态片段 `0x102ae98a4` 将 `((更新后的 32 位状态 + _arc4random()) & 0x7f) + 0x3c` 写入 `[0x1068f9ea5]`；`verify_sdk_runtime_byte.py` 已用 20 组公开向量执行并核对该局部计算。本探针未进入包含该代码的状态机 `0x102ad36bc`，因此未实测完整初始化顺序、循环次数或真实字节。
2. **处理函数**：`(1,1,3,0)` → `0x102aed18c`（注册点 `0x102aec074`），实现即返回 `[0x1068f9ea5]`。
3. **读取方**：包装工厂 `0x102af0e98(x, flag=1)` 在 `0x102af0ef0` 调用 `0x102ae815c`，后者通过 `(1,1,3,0)` 取字节并异或缓冲副本。探针观测到该命令分发 **3 次**，分发当时全局字节均为 **0**；写入点和状态机入口均未到达。这只能说明当前合成流程使用未初始化字节，不能推出真实 App 的执行先后。

### 仍缺失

- 写入路径的**动态到达**：状态机在本受限流程中从未进入（`machine_entered=0`）。现有静态候选链涉及 `(1,32,12,0)` 分发（UT 初始化 `0x102a6952c`）及更早的 `(1,26,12,1)` VM 分发与配置对象构造；尚未证明这条链在真实初始化中按此顺序到达写入点。
- 真实字节值（写入代码依赖 `_arc4random`；前置切片对另一处 `_random` 使用确定性模型，二者不能混同）。
- 探针显式预置了 `0x1068f9e78` 的合成 SDK 上下文、默认分配/释放钩子和 `0x1068f5e18` 的服务对象，并手动配置额外路由；未手动写运行时字节或其状态。小组件与安装包未修改，未记录凭据。

## (1,26,12,1) 的 VM 分发与状态机进入边界（2026-11-11）

复现：`work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_runtime_byte.py reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa`；证据 `runtime-byte-evidence.json`。

### 已证实

1. **VM 命令调用机制**：宿主绑定表第 35 项 `invokeFuncBridgeLVMBridge` → `0x102a8e9a0`（混淆序言）→ 尾跳 `0x102a9271c`。桥接 ABI 的 `x0` 是请求结构指针，前三个编号位于其中的三个 8 字节槽，第四个编号位于 `+0x18` 的 4 字节槽；原始 `x0–x3` 寄存器不能直接视作命令编号。修订后的探针按此结构计数：94 次桥接调用、14 种命令，调用方均为 `0x102a4de9c`。
2. **当前合成流程未发出 `(1,26,12,1)`**：桥接请求结构与分发回调均记录到 0 次；`(1,32,12,0)` 回调也为 0 次。探针未进入状态机 `0x102ad36bc` 或写入点 `0x102ae98a4`。配置设置器 `0x102acd7f8` 未单独设执行计数，因此不把其未执行列为本探针已证实结论。这仅是当前合成流程的负例，不能推广到真实 App 初始化。
3. **实验边界**：独立加载 `lvm_unifiedsec` 后，使用切片合成 SDK 上下文尝试调用业务导出 66070102，在 `0x102a2bab8` 读取地址 `0xd4` 时故障，说明该次读的基址为零。现有证据不能区分是缺少上下文子对象、传参 ABI 不匹配，还是此前初始化步骤缺失；也不能认定该导出会发出目标命令。
4. **主流程边界不变**：`0x102a64688` 读空槽（登记器前驱路径），状态机路由未生效。

### 预置全局值 / 模拟系统调用 / 实际执行地址（逐项）

预置：`0x1068f9e78`=切片合成 SDK 上下文；`0x1053bc078/0x1053bb838`=malloc/free 的 dyld la 槽；cJSON 钩子经真实安装器 `cJSON_InitHooks(NULL)`；`0x1068f5e18`=服务对象（真实构造器 `0x102acd9f0(0x400, 0x102a73260)`）。模块独立加载（load_status 0）：lvm_minilibc、lvm_llc_core、lvm_unifiedsec。路由：`(1,34,13,0)→0x102ab4068`、`(1,1,8,0)→0x102aed450`、`(1,36,1,0)→0x102a73328`、`(2,6,22,0)→llc_core 导出`、`(1,32,12,0)→0x102ad36bc`、`(1,30,1,0)→0x102ab717c`。模拟调用：malloc/free/字符串族/snprintf 格式集/sprintf_chk/pthread 锁与 TLS/GCD 信号量/空状态文件族（stat/mkdir/fopen/fwrite/fflush/fclose/chmod/rename）/_random 确定性模型（切片）/_arc4random（切片 zlib 分支）。本探针直接记录的关键地址：`0x102ae8200/0x102ae8228`（各一次站点记录；分发回调另记录 3 次）、`0x102a9271c`（94 次）、`0x102a2bab8`（unified 导出故障）、`0x102a64688`（主边界）。

### 仍缺失（最早输入）

发出 `(1,26,12,1)` 的 VM 导出或前置路径尚未定位。`unifiedsec` 导出 1 的 `+0xd4` 空基址故障是当前实验的具体停止点，下一步须先核对该导出的真实调用方和参数来源；不能凭模块名称推断它会在 Unified 初始化期间发出目标命令。探针的合成注册回调只记录不执行。未生成可用 x-sign；小组件与安装包未修改。

### Unified 导出项的宿主包装参数

`probe_unified_wrapper_abi.py` 在摘要锁定的 IPA 上执行两段原生指令：从 `0x102b3d39c` 到导入调用 `0x102b3d4ac`，确认包装器把入口 `x0/x1` 分别保存至 `x21/x19`；再从导入调用之后的 `0x102b3d4b0` 执行至分发指令 `0x102b3d528`。后段使用两个不同的公开合成指针，确认发送的命令是 `(7,1,2,0)`，`x4` 指向由入口对象前两个 8 字节字段构成的双指针 payload，`x5` 保留原错误指针。结果见 `unified-wrapper-abi-evidence.json`，复现命令：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_unified_wrapper_abi.py reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```

这修正了上文直接调用 `lvm_unifiedsec` 导出项 1 时沿用 SDS 的 `(sdk_context, error)` 形状：该调用是明确的负例，**不是** `0x102b3d39c` 所传 payload 的复现。接下来须追包装器入口对象两个字段的真实构造与调用方，再检验它们如何进入模块导出项。上述两段指令测试没有跨过中间导入，也没有完成 Unified 初始化或签名。

同一探针另执行外层 `getSecurityFactors` 的 `0x102b5a02c..0x102b5a08c` 片段。在按真实函数序言设置的栈帧下，外层命令 `0x11eba` 将 `sp+0x1e8` 作为输入，其前两个指针分别是 `sp+0xd0` 与 `sp+0x1b0`，输出地址为 `sp+0x1e0`。这确认外层也构造了双指针对象，但**没有证明**全局 `0x1068fbe50` 的分发最终将同一个对象传到内层 `(7,34,2,1)`；两个片段分别停止在调用前，也未读取这些栈块的业务内容。下一步要跨过全局分发器并记录内层入口 `x0`，才能建立对象身份与字段来源链。

公共十进制分发器 `0x102ae03ac` 已知被另一全局槽 `0x1068f6788` 安装。探针将外层片段得到的 `0x11eba`、输入指针和输出指针显式交给此真实原生函数，执行至核心分发器 `0x102aa973c` 前，结果为 `(7,34,2,1)`，payload 与输出指针保持原样。这解释了外层命令与已注册的 `(7,34,2,1)` **数值关系**，但 `0x1068fbe50` 是由 `MiddleTierPlugin initializePlugin:` 接收的 `x2` 写入；尚未观测其调用方实际传入 `0x102ae03ac`，故不能把这次独立调用当成真实 Unified 分发链。验证结果在同一 `unified-wrapper-abi-evidence.json`。

继续沿插件管理器调用点核对：只读 selector 槽 `0x106241d98` 指向 `initializePlugin:`。在 `0x102bf0fac..0x102bf0ffc` 的直接分支，管理对象 `+0x28` 的函数指针被放入 `performSelector:withObject:` 的对象参数；调用目标方法后，`MiddleTierPlugin initializePlugin:` 在 `0x102b6d14c` 把传入的 `x2` 写入 `0x1068fbe50`。探针给管理对象 `+0x28` 显式放入公开测试地址 `0x102ae03ac`，分别执行这两段原生指令，确认参数传递与写入一致。**这没有实测真实管理对象的 `+0x28` 值、插件处理顺序或该直接分支是否用于 MiddleTierPlugin**；`performSelector:` 本身没有被模拟为成功调用。若真实值确为公共分发器，则外层 `0x11eba` 会进入 `(7,34,2,1)`；该前提仍待验证。

ObjC 元数据进一步把管理方法 `0x102bf0ae4` 确认为 `OpenInterfaceLibrary loadPlugin:loadDependency:erroInfo:`。同类的 `init` 在 `0x102bef4a0` 清零 `+0x28`；`loadPlugin` 在 `0x102bf1048` 的条件分支将插件调用返回指针写回 `+0x28`。`probe_unified_wrapper_abi.py` 以公开合成指针执行这两个短片段并核对内存变化。该类另有 `router`/`setRouter:` 方法访问同一偏移。因而真实值的来源需要核对插件加载顺序、每次调用返回值与可能的 setter 调用；本探针没有完成这些对象与 Objective-C 消息的动态追踪。

继续检查 `MainPlugin initializePlugin:`：其一次性初始化块用 `SecurityGuardOpenInitialize new` 创建对象，随后调用 `initialize:withCustomBundlePath:`。固定 IPA 的原生片段 `0x102a85158..0x102a85174` 确认，该消息的 `x2` 来自块对象 `+0x28`，`x3` 来自 `+0x20`；这两个槽在探针里均为公开合成指针。消息返回值经 `cmp x0,#0; cset gt` 写入条件槽 `0x1068f6370`。探针将消息返回值分别设为 1 和 0，执行 `0x102a85178..0x102a85188`，核对条件槽分别为 1 和 0；这**不是**真实 Objective-C 初始化执行结果。

块对象的第一个业务参数还能往前追一层：`MainPlugin initializePlugin:` 的传入 `x2` 指向的对象在 `0x102a84f4c` 被读取 `+0x8`，保存到 `x20`，再由 `0x102a84fa8` 捕获到块对象 `+0x28`；因此它就是上述 `initialize:withCustomBundlePath:` 的 `x2` 参数。探针对这两条原生片段使用公开合成指针核对了取值和捕获。`x3` 对应的另一捕获值来自 `0x102a84f50..0x102a84f7c` 的条件 Objective-C 路径及后续 retain；该路径尚未执行到真实对象。`MainPlugin` 输入对象本身由谁构造，仍待追踪。

管理器 `loadPlugin:loadDependency:erroInfo:` 在 `0x102bf0fb0` 依据此前 `isEqualToString:` 的返回值分支。返回非零时，它在栈上构造三个指针并作为 `performSelector:withObject:` 的对象参数：依次来自管理器 `+0x28`、`+0x18`、`+0x20`；后两项经过 Objective-C retain。探针分别在两次 retain 调用前停止，以公开合成返回值继续，核对 `0x102bf0fac..0x102bf0ffc` 的最终记录布局。若这条分支实际用于 `MainPlugin`，其初始化第一个业务参数便来自管理器 `+0x18`。目前**未观测**真实插件的分支选择、管理器各字段的实际值或 retain 的真实返回，因此不能把这条条件来源当成已完成的初始化链。

管理器的 Objective-C 方法表与 getter 原生片段进一步确定三个字段的名称：`+0x28` 是 `router`，`+0x18` 是 `authCode`，`+0x20` 是 `customBundlePath`。`probe_unified_wrapper_abi.py` 对 `authCode` 的 `0x102bf3140..0x102bf3150` 和 `customBundlePath` 的 `0x102bf3248..0x102bf325c` 使用不同公开合成指针验证，均读到对应偏移。因而在上述**条件分支成立时**，`MainPlugin` 的 `initialize:withCustomBundlePath:` 第一个参数是管理器的 `authCode`。这仍未证明实际加载 `MainPlugin` 时该分支成立，也未取得真实 authCode 的值。

该分支比较的常量也已核对：固定 IPA 的解码片段将 `0x1068ff66b` 写为 `name`、`0x1068ff671` 写为 `Main`，对应的常量字符串对象分别作为 `objectForKeyedSubscript:` 的键和 `isEqualToString:` 的比较值。管理器先对插件执行 `getMetaInfo`，再取其 `name` 与 `Main` 比较；比较结果非零时才传上述三指针记录。这证明了**分支判定的代码和常量**，尚未执行真实插件的 `getMetaInfo`，所以仍不把实际分支结果写成已观测事实。

对 `MainPlugin getMetaInfo` 的类方法表及原生代码再核对：从 `0x102a84558` 执行到首个 Objective-C 调用前，解码得到 `Main` 和 `name`；独立执行 `0x102a84d64..0x102a84d84`，确认准备好的字典首项键指针指向 `name`、值指针指向 `Main`。`0x102a84e00..0x102a84e10` 把这两组数组和条目数 4 传给 `dictionaryWithObjects:forKeys:count:`。这把 `MainPlugin` 自身的元信息构造代码与管理器 `name == Main` 的分支接上了；探针没有跨越中间 Objective-C 调用或实际构造字典，仍不能把真实运行时比较结果写成已观测成功。

再向 SDK 初始化内部追一层：`SecurityGuardOpenInitialize initialize:withCustomBundlePath:` 的类方法表指向 `0x102aba764`。该方法取得 `sharedInstance` 后，在 `0x102aba7f8..0x102aba80c` 把入口 `authCode` 和自定义路径原样传给 `privateInitialize:withCustomBundlePath:`（实现 `0x102abb5f4`）。私有方法入口 `0x102abb614..0x102abb620` 将路径保存到 `x20`，将 `authCode` 保存到栈槽；稍后 `0x102abbbbc..0x102abbbd4` 在参数非空时保留它，为零时选择包内值。探针只核对指针选择，**未读取或输出包内值**，也没有运行中间 Objective-C 初始化、状态机或签名。由此确认 `authCode` 的传参链，但仍需定位真实值及私有初始化如何产生完整 SDK 上下文。

已将该参数链继续追到公开初始化命令 **10501 (`0x2905`)**：私有方法在 `0x102abbd9c` 将选定的 `authCode` 指针放入栈上结构，在一次长度调用返回之后以 `返回长度+1` 写入相邻 32 位长度字段。`0x102abbe58..0x102abbe9c` 将该结构地址放入参数表 `sp+0xa0`，`0x102abbedc..0x102abbef0` 读取已安装的公共分发器，以 `x0=0x2905`、`x1=sp+0x68`、`x2=0` 调用。探针用公开合成指针及合成长度返回值分别核对这些原生短片段，停止在函数指针调用前；**未执行实际长度函数或 10501 处理器**。这证明 `authCode` 被装入初始化命令输入，不证明命令成功、更不证明状态机已运行。

同一探针另将该命令独立交给真实公共分发器 `0x102ae03ac`，核对拆分为 `(1,5,1,1)`；真实注册代码 `0x102ae0930` 将这个命令登记到 `0x102ae93a8`。因此当前已验证的传递链是 `MainPlugin` 输入 `authCode` → 私有初始化参数结构 → `10501` → `(1,5,1,1)` 处理器。此次分发器的回调只记录参数并返回零，未由分发调用连续执行处理器；下述处理器片段是独立运行的。不能把路由登记视为初始化成功。

现已用两段真实处理器指令继续核对 `authCode` 的落点。配置参数表以 `sp+0x68` 为基址，`authCode` 结构地址位于其 `+0x38`；`0x102ae9b48..0x102ae9b64` 读取该结构的第一个指针，放到处理器栈 `sp+0xe8`。`0x102aeb308..0x102aeb30c` 在调用 SDK 构造器 `0x102a71164` 前将该槽加载到 **`x7`**。探针使用同一个公开合成指针验证两段，停在构造器调用前；其他构造参数、完整状态机路径和真实 `authCode` 值仍未还原。此结果把 `10501` 的输入具体连到了 SDK 构造器，但不表示构造成功或签名可用。

构造器内 `0x102a71184` 将 `x7` 保存为 `x22`；`0x102a71280..0x102a7128c` 把它传给 `0x102af0e98(..., flag=1)`，并将包装返回值写到 SDK 上下文 **`+0x98`**。另一个上下文槽 **`+0xa8`** 来自构造器的**第一个栈参数**：处理器 `0x102aeb2e8..0x102aeb2f0` 将自己的 `sp+0xd8` 放到调用栈首项，构造器读取后以同一包装工厂写入 `+0xa8`。探针用不同公开合成指针核对两条来源，包装工厂及构造器整体未在这个探针中执行。故此前 `+0xa8` 为空的故障不能归因于缺少 `authCode`；仍需追处理器 `sp+0xd8` 的真实填充条件和上游配置对象。

该填充条件已用合成表进一步核对：状态索引至少为 `0x7a` 时，处理器 `0x102ae9bb4..0x102ae9be0` 由 `x17 + (索引 ^ 0x90) + 0x40` 取表指针，表为空则走清零分支；`0x102ae9c34..0x102ae9c60` 再取表中 `(索引 ^ 0x84) << 4` 处的指针，写入 `sp+0xd8`。探针仅用公开合成对象、表和索引 `0x7a` 核对两段原生读取；**真实 `x17` 配置对象、状态机索引及表项均未观测**。这将 `+0xa8` 的缺失收窄到配置表与状态机路径，而非 `authCode` 包装路径。

### 10501 处理器的连续执行边界

新增 `probe_10501_direct.py`，在独立加载的固定主程序中以公开合成输入直接调用 `0x102ae93a8`。该实验将一次 `_arc4random` 导入固定返回零，且**不执行** Objective-C 私有初始化。处理器实际到达 `0x102ae9438`（`x17` 从入口 `x0` 赋值）和运行时字节写入点 `0x102ae98a4`，然后在 `0x102aebf18` 的首个注册回调**之前**停止；配置表读取与 SDK 构造器均未到达。另用固定 IPA 的原生短片段 `0x102aebef4..0x102aebf18` 核对，此处是注册 `(1,1,1,0) → 0x102aecee0`，不是发出该命令。脱敏证据为 `10501-direct-evidence.json`，复现命令：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_10501_direct.py reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```

曾试用通用 `ModuleProbe` 将此注册回调误当成业务分发，得到虚假的“缺失 `(1,1,1,0)`”；再强行路由到目标处理器产生的空上下文故障同样是错误模型的结果，**不作为初始化证据**。探针保留第一个实例在调用前诚实停止，以便与下述有界注册模型对照；不能用手工填表替代真实初始化。

现增加第二个独立执行实例：只对 **36 个已经逐次观察且返回地址列入固定白名单**的注册回调，核对 `x4` 为固定主程序代码地址、命令未重复，然后将命令和处理函数存入探针自己的路由表，按已验证的注册回调返回值 0 继续。该实例在首次 `_pthread_attr_init` 系统导入 `0x104431b8c` **调用前**停止；36 条注册的首项是 `(1,1,1,0)`，末项是 `(1,11,23,0)`。定点寄存器检查确认调用返回地址为 `0x102adc6b0`，属性对象指针为当前 `sp+0x18`；没有把 `x1` 的残留值当作该单参数函数的入参。到达站点仍只有入口 `x17` 赋值和运行时字节写入，尚未读配置表或调用 SDK 构造器。此路由表是隔离探针模型，**不是**真实 App 的注册状态；线程属性与后续工作线程均未模拟。下一处需核对属性初始化后的原生路径与工作线程执行顺序，再继续寻找 `x17` 的真实配置表。

第三个独立实例严格核对上述属性地址及返回点，只让 `_pthread_attr_init` 与紧接着的 `_pthread_attr_setdetachstate` 各返回一次合成成功。后者接收同一属性地址和数值 2；iPhone SDK 头文件将 2 定义为 `PTHREAD_CREATE_DETACHED`。原生执行随后到达 `_pthread_create` 导入 `0x104431c40`，调用返回点 `0x102adc6d4`；线程句柄位于 `sp+0x10`，属性仍为 `sp+0x18`，线程入口为 `0x102adc70c`，线程参数为空。探针在创建线程前停止，既未构造真实 pthread 属性对象，也未运行工作线程。配置表读取和 SDK 构造器仍未到达；下一步需沿该线程入口核对任务与主线程的先后关系。更新后的脱敏证据仍见 `10501-direct-evidence.json`。

随后只在同一隔离实例中**直接调用**线程入口 `0x102adc70c`，对固定的 `sleep(5)` 返回一次合成成功，并在第一个 Objective-C 消息调用前停下。线程先进入 `0x102ad96e0`，于 `0x102ad9654` 调用 `stringWithFormat:`，返回点 `0x102ad9658`。该类引用槽 `0x1062b3550` 在未完成 dyld/Objective-C 绑定的离线主程序中为空；不能据此推断真实 iPhone 上的接收对象。未执行消息、未模拟字符串结果，也未证明该工作函数会填充配置表。证据已写入同一文件的 `isolated_worker_entry`。

### 类引用绑定的修正（2026-11-21 再次复核）

此前依据 `xcrun dyld_info -fixups` 的格式化输出，将 `0x1062b3550` 记作 `NSTextCheckingResult`。2026-11-21 重放原始 bind 流确认该结论错误。该槽在文件偏移 `0x67836cb` 的绑定仍属于 `_OBJC_CLASS_$_NSString`，下一次 `SET_SYMBOL` 才切换到 `_OBJC_CLASS_$_NSTextCheckingResult`，后者绑定的是 `0x1062c18a0`。`dyld_info -opcodes` 同样列出这个符号切换顺序。绑定流包含以无符号 64 位整数表示的反向地址增量，解析时必须按 64 位回绕计算，不能使用无限精度整数直接累加。

`parse_bind_targets.py` 已重放普通、弱及惰性三条流，确认上述两个槽各只有一条绑定记录，且原有 cJSON `_malloc`、`_free` 槽保持一致。Unified 探针现在先从原始流核对 NSString 绑定，随后安装有界对象模型。类引用地址的依据已查明，Objective-C 对象和消息行为仍由探针建模；设备在具体调用点的运行路径尚未观测。

`probe_unified_boundary.py --without-synthetic-class-override` 保留离线主程序该槽未绑定状态，在相同合成请求下仍发出 `(2,23,1,0)`，随后于 `0x102b9abe8` 的 `stringWithUTF8String:` 消息**调用前**停止；此时尚未进入 `One +play:`，六个输出槽均为空。`unified-class-reference-contrast.json` 保留这条历史边界。该实验关闭了类对象模型，不能用于判定正确 dyld 绑定下消息的返回值或设备路径。

同一探针确认 `0x102abb85c..0x102abb86c` 把公共分发器 `0x102ae03ac` 安装到 `0x1068f6788`。再以公开合成的条件槽 0/1 分别执行 `MainPlugin` 返回片段 `0x102a84fc8..0x102a85038`，其返回值分别为空指针和 `0x102ae03ac`。由此可知 `MainPlugin` 是管理器 `+0x28` 的**条件来源之一**，但真实条件值、插件加载顺序、其他插件返回值及真实管理器字段仍未观测。上述步骤更新于 `unified-wrapper-abi-evidence.json`，不能据此认定外层 Unified 路由或本地签名已可用。

## 真实 iPhone 初始化与签名路径证据（2026-11-11）

用户自签固定 IPA 并注入 `device-probe/CNTrace.m` 后，在普通 iPhone 上运行和手动刷新包裹列表，确认包裹正常更新。探针只记录事件、整数和非空状态，不记录请求、签名或凭据。设备日志证明 `MainPlugin`、`SecurityGuardOpenInitialize` 的公开/私有方法、`MiddleTierPlugin` 均进入并返回有效状态；开放分发器 `0x1068f6788`、Unified 分发器 `0x1068fbe50`、SDK 上下文 `0x1068f9e78` 均非空，`ctx+0x98` 和此前离线切片缺失的 `ctx+0xa8` 也非空。**离线切片的空字段是模型缺口，不是真实 App 的初始化结果。**

最新一轮设备日志中，`SecurityGuardOpenSecureSignature signRequest:authCode:` 执行 60 次，全部为 `requestType=3`，返回 40 字符的字符串；`SecurityGuardOpenUnifiedSecurity getSecurityFactors:error:` 执行 161 次，全部返回字典（157 次 4 项、4 次 5 项），且均含 `x-sign`、`x-mini-wua`、`x-sgext` 三个键。`SecurityGuardOpenMiddleTierGeneric getMiniWua:error:` 和 `getWua:error:` 已挂钩但没有执行。此前离线的 50 字节候选来自另一条合成输入路径，不能与上述 40 字符结果直接等同；Unified 返回值的字段内容和长度仍待对照。设备侧已证明真实初始化与返回结构，**尚未得到可在 Scripting 中独立运行的算法或签名输入输出向量**。

随后一次设备日志进一步核对 Unified 返回字段的**长度**：148 次返回均含 `x-sign`（均为 102 字符）、`x-mini-wua`（81 字符 1 次、177 字符 18 次、217 字符 129 次）和 `x-sgext`（152 字符 9 次、156 字符 139 次）。同一轮直接签名 50 次，均为 `requestType=3`、40 字符返回。长度只说明输出形状，不能反推出值或算法；尤其不能把先前的 50 字节离线候选直接称作 102 字符的 Unified `x-sign`。设备初始化、路由、方法选择、返回容器与字段形状的只读验证至此已覆盖，下一步应集中构造无凭据的固定输入对照和移植 Unified 实际算法，不再反复增加同类状态探针。

### Unified 返回键与原生槽位

`verify_unified_output_keys.py` 对固定主程序摘要执行只读复核。上层 `TBSDKSecurity factorSign:input:extendParas:isUseWua:api:` 的 `initWithObjectsAndKeys:` 构造出六个已确认的输入键：`appkey ← x2`、`data ← x3`、`env ← envMapToSecurityGuardEnv`、`api ← x6`、`extendParas ← x4`、`useWua ← x5`（转为 `NSNumber`），随后将字典传给 `getSecurityFactors:error:`。脚本逐一核对六个静态 CFString 与其栈上组装指令；这只给出字段来源，尚未等价复现应用的完整请求序列化。

输出侧的 `0x102b2a388` 解码器使用 `(source-constant) XOR key`，`0x102b2a5c0` 使用 `(source XOR constant)-key`。从 `getSecurityFactors:error:` 的六个惰性解码初始化点还原出 `wua`、`x-us`、`x-mini-wua`、`x-umt`、`x-sgext`、`x-sign`，均为字段名，不含字段值。`0x102b5a08c` 的原生调用返回后，字典写回的四个固定字段依次为 `x-mini-wua ← [sp+0x38]`、`x-umt ← [sp+0x30]`、`x-sgext ← [sp+0x20]`、`x-sign ← [sp+0x18]`；`wua` 和 `x-us` 走条件写入分支。脚本同时核对 CFString 长度、运行时字符串目标及四处写回指令。复现：

```sh
python3 -B reverse-engineering/cainiao-noad-8.10.703/signature/verify_unified_output_keys.py reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```

这定位了核心调用的输出槽与三个小组件字段的对应关系，但**尚未复现核心调用如何填充这些槽**。固定请求向量仍需在不记录凭据的前提下设计；当前真实设备返回长度可作为将来对照的形状检查，不能替代同输入同熵的数值比对。

继续复核同一 `getSecurityFactors:error:` 的惰性字符串解码：除上层 `factorSign` 传来的六个字段外，包装器还按键读取 `signKey`、`miniWua`、`bizId`、`flag`、`authCode`、`requestId`。这六个键是否存在及其值取决于具体调用方；**不能因为包装器会读取就填入猜测值**。`verify_unified_output_keys.py` 现对 12 个请求键的固定 CFString 目标、三种原生解码公式和实际字符串逐项核对。新增的解码公式为 `((source XOR key)+constant)&255`，对应 `0x102b2c484`。

这些键名也暴露了旧离线原始 ABI 探针的一处错位：`probe_unified_boundary.py` 将合成 `api` 字符串放在请求结构 `+0x58`，但包装器在 `0x102b59ea0..0x102b59ec8` 从 `api` 对象向 `sp+0x110` 写指针与长度，即请求起点 `sp+0xd0` 的 `+0x40`；`+0x58` 在 `0x102b59ecc..0x102b59ef4` 来自组装后的 `extendParas`。现仅交换这两个合成槽，仍明确标记 `extendParas` 的真实组装未模拟。重跑有路由和无路由两组原生探针后，前者仍停在 `0x102b9bb6c` 的空对象读取，后者仍缺 `(2,23,1,0)`；修正布局没有解除初始化缺口。证据文件已同步更新。

进一步在有路由探针里记录不含指针或字符串的两个原生边界：`(2,23,1,0)` 处理器 `0x102ba9304` 收到的输入前两个数值字段均为 0；`0x102ba93c0` 随后调用 `0x102b9ba44`，入口上下文指针为空、第二参数为 0。该函数先分配本地记录，再于 `0x102b9bb68..0x102b9bb84` 从 `0x1068fe200` 读取次级路由表并准备调用 **`(1,8,2,0)`**；表为空导致 `0x102b9bb6c` 在地址 `0x8` 故障。`one-runtime-dispatch.asm` 现列出这段命令组装指令。此故障是当前合成初始化缺少次级路由表的确定现象，不能仅由崩溃地址断定原生处理器原本会返回什么，也不能把手工填表当成签名成功。下一步应核对 `(2,23,1,0)` 的真实输入结构及次级路由初始化调用时序，再尝试把完整初始化接入离线执行；仍未生成 Unified 安全因子。

把处理器入口再细分后，三个被读取的数值字段 `+0`、`+8`、`+0x10` 在当前合成请求里**全为 0**。原生指令 `0x102ba934c` 因 `+8` 为 0 直接跳到 `0x102ba93b8`，绕过 `0x102b9aabc` 所在分支，然后用 `+0x10` 的 0 和 `+0` 的 0 调用上述次级路由函数。因此当前崩溃前已经走了零字段分支；仅安装路由表不能证明会进入实际签名计算。`probe_vm.py` 的已验证分发映射把 VM 回调的 `x4` 原样送到原生处理器 `x0`；这三个零字段属于 **VM 产生的处理器输入**，不能直接归因于外层请求的同名偏移。接下来要追 VM 对 `x4` 的构造与 `+8` 的含义，同时核对前置初始化的门控状态，不能从字段偏移猜一个非零值。脱敏数值已更新到 `unified-boundary-evidence.json`。

再用探针自身的分配记录核对该 `x4`：它不等于外层 216 字节合成请求，也不在合成调用栈；地址落在原生 VM 于 `0x102a53410` 调用分配器取得的内存区，分配返回点为 `0x102a53414`。这先定位了**存储来源**；分配调用点并非字段赋值点。

已增加仅覆盖该 0x40000 字节 VM 内存区末尾 0x1000 字节的写入钩子，不记录写入值。此次处理器输入位于内存区偏移 **259832**；`+0`、`+8`、`+0x10` 各观察到一次写入，最后写入指令都为 `0x102a2bb64`（`str x1,[x3,x2]`），即 VM 的 8 字节存储操作，而不是一次性清零整个结构。对应的 VM 指令指针位于另一块由 `0x102a5e330` 分配的 299848 字节内存区，偏移依次为 **239048、239032、239016**；分配前后快照确认这块内存是在加载 `lvm_unifiedsec` 时创建的。这将三个零值定位到 Unified 模块内的三个连续 VM 存储操作；源虚拟寄存器为何为零仍需追踪。证据 `unified-boundary-evidence.json` 只导出原生指令地址、相对偏移和写入次数，不含写入值、原始字节码或凭据。

继续对这三个存储操作的虚拟源寄存器槽做定点写入追踪：它们位于由 `0x102a5346c` 分配、初始化时清空的 0x248 字节 VM 寄存器帧，槽偏移分别为 **256、88、192**。处理器字段 `+0` 的源槽最后由 `0x102a2b1fc` 写入（VM 指令区偏移 239176；原生指令执行加法）；`+8` 与 `+0x10` 的源槽最后由 `0x102a2ba1c` 写入（偏移 238968、238952；原生指令从地址加载 8 字节）。因此三个零值并非仅来自未写入的寄存器帧；当前需要继续追这两类 VM 操作的输入地址和源值。记录的写入次数是本次合成流程的动态计数，不代表真实 App 的全部路径。

两次 `0x102a2ba1c` 读取的有效地址现已定位到 Unified 模块加载内存区的相邻 8 字节位置，偏移 **62712** 和 **62720**，不在合成 SDK 上下文内。加载器于 `0x102a5e354` 复制 68792 字节模块代码后，这两个位置均非零；随后 `0x102a5dab8` 的 `strb` 循环对这 16 个字节各写一次，循环中的值由旧字节与描述符字节异或得到。加载完成时两处均为零，本次 Unified 执行阶段没有再写入。固定 IPA 原始模块代码相同偏移也非零。**因此这两个零值是模块加载阶段变换后的结果，不能直接解释为漏做初始化或未填 SDK 字段。** 当前合成 ABI 是否等价于真实 `getSecurityFactors:error:` 包装器仍是关键未证实前提；应优先核对包装器构造的完整输入和实际分发链，而不是手动给这两个位置填非零值。

### Unified 原始请求槽位复核

`verify_unified_output_keys.py` 现逐项校验固定主程序中 `sp+0xd0` 起的 216 字节请求结构的 20 条写入指令。已确认的偏移为：`appkey` 指针/长度 `+0/+8`、`data` `+0x18/+0x20`、`useWua` 数值 `+0x30`、`env` 数值 `+0x38`、`api` `+0x40/+0x48`、组装后的扩展字符串 `+0x58/+0x60`、`authCode` `+0x70/+0x78`、`signKey` `+0x88/+0x90`、`miniWua` `+0xa0/+0xa8`、`requestId` `+0xb8/+0xc0`、`bizId` 数值 `+0xd0`、`flag` 数值 `+0xd4`。包装器先按这些键从输入字典读取；其中 `env` 会被转换为受限整数，`+0x58` 取包装器组装方法的返回值，不能直接等同于原始 `extendParas` 对象。

这发现了离线探针的两处无依据填充：旧脚本在 `+0x58` 和 `+0x70` 放了空串指针；后者实际是 `authCode` 槽。`authCode` 现保持缺省零指针，`+0x58` 则按下述已核对的公开样本路径填入 `pageId=`。`env` 默认值仍是未证实的合成零值；下文的 1、2 仅用于敏感性对照，完整 Objective-C 包装器等价性未证实。重跑有路由与无路由两组后，前者仍止于 `0x102b9bb6c`，后者仍缺 `(2,23,1,0)`；没有生成安全因子。上述 20 条静态指令校验只确认槽位布局。

### 扩展参数的组装方式

`SecurityGuardOpenUnifiedSecurity` 的实例方法表把 `assembleExtendParam:` 指向 `0x102b5a694`，`urlEncodeString:` 指向 `0x102b5a83c`。包装器在 `0x102b59d70` 把 `extendParas` 对象交给前者，并把返回字符串的 UTF-8 指针与长度放入请求 `+0x58/+0x60`。`assembleExtendParam:` 对输入字典调用 `allKeys`，再调用 `enumerateObjectsUsingBlock:`；这一段没有看到排序调用。块内跳过空键，只对字符串且不等于 `NSNull` 的值追加 `键=值`，键和值分别经过 `urlEncodeString:`。非首个枚举索引的 `&` 在值类型检查之前追加，不能把代码简化成“先过滤再用 `&` 连接”。静态解码的格式常量是 `%@=%@`、`%@`、`&`。

`urlEncodeString:` 将输入转成 UTF-8 C 字符串，再调用 `0x102b67988`。该函数的逐字节分支保留 ASCII 字母、数字及 `.-*_`，将空格写为 `+`，其他字节写为 `%` 加两位**大写**十六进制；常量表为 `0123456789ABCDEF`。这与直接使用 JavaScript 的 `encodeURIComponent` 不等价。以上是固定 IPA 的原生指令和常量证据，尚未跨 Objective-C 容器执行真实 `extendParas` 样本；尤其是 `allKeys` 的实际顺序不能从这段代码推成字典插入顺序。

`verify_unified_output_keys.py` 现对上述格式常量、允许字符表、相关 Objective-C selector 和两个实例方法地址做固定摘要校验。它只校验原生样本的静态事实；完整 `extendParas` 组装尚未以真实字典输入做动态对照。

这条 MTOP 安全因子调用在 `0x10281f738..0x10281f798` 从 HTTP 头取 `x-page-url`，缺失时选用长度为零的原生 CFString；随后用 `pageId` 作为唯一键创建一项字典，并在 `0x10281f818` 作为 `factorSign` 的 `x4` 传入。`verify_unified_output_keys.py` 新增固定 CFString 与一项字典指令校验。离线公开样本的头只有 `x-uid`，没有 `x-page-url`，因此该样本组装出的字符串按上述编码规则为 **`pageId=`**。探针只为此明确样本填入该值；若请求头含 `x-page-url`，必须按其实际 UTF-8 内容编码，不能复用 `pageId=`。填入后边界未变化，说明这个已修正字段不是当前停点的充分原因。

`TBSDKSecurity envMapToSecurityGuardEnv` 的实例方法地址为 `0x102814b44`。它读取共享配置对象的 `environment`：值 1 映射 1，值 2 或 3 映射 2，其余映射 0；三个结果来自 `0x10481d694/698/690` 的 32 位常量。当前离线探针把 `env` 留在合成零值，但尚未证明真实 App 的共享配置对象在签名时返回哪个环境值，不能把合成零值称为设备实测。

为避免逐次猜测数值，`probe_unified_boundary.py` 增加仅限公开合成输入的 `--use-wua 0|1`、`--env 0|1|2` 试验参数，并一次跑完六种组合。`unified-factor-sensitivity.json` 只保存命令、整数和停点：六组均进入 `(2,23,1,0)`，处理器前三个数值字段均为零，门控仍为零，最终均停在 `0x102b9bb6c`，无输出槽。这个负例只说明**单独改变这两个数值不能解除当前合成流程的停点**；它没有测出真实手机使用的值，也不排除完整初始化与其他请求字段同时变化时进入别的路径。后续不再把 `useWua` 或 `env` 当作当前停点的单一修复项。

### 原生次级路由前缀与 Unified 同进程对照

`probe_unified_boundary.py --with-secondary-router-prefix` 在已有 SDS 准备之后，先以公开合成回调表执行原生入口 `0x102b9803c`。原生代码安装 `0x1068fe200`，记录 22 项前置注册，然后按原有诚实边界停在尚未接入的 LLC 命令 `(1,34,13,0)`。随后在**同一隔离进程**执行既有 Unified 合成请求，原来的 `0x102b9bb6c` 空表故障消失；执行到第二个表回调前停止。证据见 `unified-secondary-router-evidence.json`，未生成任何输出槽，门控仍为零。

这一处回调的实测参数按寄存器为 `x0=1`、`x1=8`、`x2=2`、`x3=sp+0x10`、`x4=0`。`x3` 是局部载荷指针，不能把其数值当成第四个命令编号；此前仅写作 `(1,8,2,0)` 的简记会掩盖该调用约定。探针只验证载荷位于隔离栈，不保存内容，也没有模拟次级分发或执行 `(1,8,2,0)` 的真实处理器。下一个缺口是该回调的完整分发语义及其前置 LLC/SDK 初始化；安装路由表本身不能证明签名链可用。

### 次级回调的真实核心表协议

`probe_core_registry.py` 已核对真实核心表的第二回调为 `0x102aa98d4`。反汇编确认它将入口 `x3` 载荷移到 `x4`、`x4` 错误指针移到 `x5`，设置查表 flag 为 0，再尾跳共享分发器 `0x102aa973c`。查表命中后，分发器把载荷放到处理器 `x0`、错误指针放到 `x1` 并调用处理器。`one-runtime-dispatch.asm` 增列了这些站点。

`probe_secondary_dispatch.py` 用公开全零载荷隔离执行真实核心表，先做缺项对照，再以两个合成零参数进入原生初始化函数 `0x102a88d88`。本次真实执行先经过 `(1,8,1,0)`、`(1,8,2,0)` 两个注册点，再到同步对象构造调用 `0x102a88e94`；在首次 `_pthread_cond_init` **调用前**停止。真实注册表查找确认 `(1,8,2,0) → 0x102a88f9c`，无需手工登记。缺项时处理器未进入、错误槽为 108029904；原生注册后处理器进入一次，收到的载荷与错误槽指针均和回调入参相同，错误槽为零。

构造器已分配 0x90 字节对象及两个内部指针，准备以对象 `+0x40` 初始化条件变量；合成零入参在已执行分支中要求 **3 个工作线程**，后续可见 `_pthread_create` 调用点为 `0x102a71f94`。由于停在条件变量调用前，全局同步对象 `0x1068f66b8` 尚未写入；本实验的次级处理器因此返回零，未进行后续业务计算。证据见 `secondary-dispatch-evidence.json`。当前验证了**原生登记顺序与分发 ABI**，没有证明真实 App 的初始化已完成，也没有把处理器接入 Unified 主探针或生成安全因子。下一步需要有界恢复条件变量和工作线程的实际行为，不能仅将其初始化调用伪造成成功。

### 真实核心表执行次级路由前缀

`probe_real_router_prefix.py` 以真实安装器 `0x102aa9a30` 建立核心表，再将该表交给次级路由入口 `0x102b9803c`，不提供合成注册回调。原生执行将表写入 `0x1068fe200` 后继续前置初始化；随后从核心表**逐项查回 22 个** `(2,19,*)`、`(2,4,1,1)`、`(2,29,*)`、`(2,1,*)` 的原生处理器地址，均与此前合成回调只读记录一致。这证明这些登记在该隔离执行中真实落到了核心表，而不只是被探针记录。

同一表查找确认 `(1,34,13,0)` LLC 模块处理器仍缺项，缺项码为 134139904。当前连续执行的下一边界是 `0x102baaba0` 对公开类名 `UTAnalytics` 调用 `_NSClassFromString`；探针停在导入前，没有猜测该类在真实 App 运行时是否存在，也没有模拟其后续行为。门控标志仍为零，未生成安全因子。证据见 `real-router-prefix-evidence.json`。这一实验独立于 Unified 同进程合成请求；完整初始化及可移植签名算法仍未完成。

同一探针增加 `--with-llc` 的隔离对照：先从已核对的原生登记片段 `0x102ab41c8` 执行到 `0x102ab43b0`，让真实核心表自行登记 `(1,34,13,0) → 0x102ab4068`；再按已验证的 dyld malloc/free 槽调用原生 `cJSON_InitHooks(NULL)`。之后执行次级路由入口，动态到达 `0x102ab4068` LLC 处理器和 `0x102a66ca8` 模块登记器；下一停止点为其在 `0x102a98b3c` 查询公开桥接类 `_dklasdm23jsdafImpl1` 的 `_objc_getClass`。证据见 `real-router-with-llc-evidence.json`。

这个对照证明 LLC 缺项可以由固定原生登记片段补齐，且真实表能将该命令分发到处理器；它**没有**证明真实 App 在该时机已执行登记片段。cJSON 钩子的安装顺序也是隔离实验显式安排，未定位应用内调用点。桥接类之后的 LLC 模块登记、SDK 上下文和 Unified 输出仍未走完；门控标志继续为零，没有可用签名。

### 真实核心表与现有 LLC 前置切片合并

`probe_llc_registration.py --real-core-table` 把先前独立验证的真实核心表安装及 `(1,34,13,0)` 原生登记片段，接到已有的 SDS、cJSON、桥接类和 LLC 模块隔离模型中。真实核心表把 LLC 命令分发到 `0x102ab4068`，随后实际进入模块登记器 `0x102a66ca8`。与旧合成回调路径相比，这条隔离路径的任务文件路径构造器收到两个零数值，返回空指针；这**不能**外推为真实 iPhone 的任务路径为空，设备上的包裹刷新此前已正常完成。

本机 Darwin 对 `stat(NULL, buffer)` 与 `mkdir(NULL, 0755)` 均实测返回 `-1/EFAULT`。探针按此确定性语义继续了两次空路径 `stat` 和一次空路径 `mkdir`，不伪造文件或目录。下一次 `_fopen` 仍收到空路径；由于没有可靠且已验证的该平台行为，探针在导入调用前明确停止，不返回猜测的文件句柄或错误码。`llc-real-core-evidence.json` 记录了这条负例：LLC 处理器进入但未返回，门控仍为零，没有安全因子。旧合成路由证据仍停在另一处 `0x102a64688`，两种隔离入参不能混称同一真实初始化结果。

### 任务路径两条路由的原生对照

对真实核心表负例做定点追踪后，确认 `0x102a98e30` 以 `lvm_llc_core` 为查询输入，三次通过 `0x102aa43cc` 发出 `(1,2,1,0)`，但该隔离表未登记处理器，三次返回均为空。随后对模块名的映射查找未命中，`0x102a99200/208` 把两个输出明确写成零。此前误监测了后续映射填充的 `0x102a99080`，该站点在缺项负例中**没有到达**；不能据此声称来源查询没有发出。

`probe_llc_registration.py --real-core-table --with-crypto-route` 先执行固定原生登记片段 `0x102abc724..0x102abc73c`，将 `(1,2,1,0) → 0x102abc330` 写入真实核心表并查回。此时三次来源查询均返回非空，映射查找命中，两个数值为 16、53；但最终路径仍为空。原生路径构造器 `0x102ab1f5c` 还调用 `(1,1,8,0)` 获取路径对象，而当前真实核心表仍缺该项。

再用 `--with-path-route` 执行固定原生片段 `0x102aec170..0x102aec188`，将 `(1,1,8,0) → 0x102aed450` 写入真实表并查回。完整 SDS 前置切片随后验证：路径对象与最终任务路径均非空，空路径 `stat/mkdir` 均未发生；任务文件状态模型记录 8 次不存在、4 次命中。LLC 处理函数继续到与旧合成路由相同的 `0x102a64688`，在尚未创建的辅助对象 `0x1068f1bc0` 处停止。证据见 `llc-real-core-route-evidence.json`。这里两项路由的登记时机是隔离实验显式安排，尚未证明真实 App 的完整初始化顺序；门控仍为零，未生成安全因子，也没有可移植的本地签名器。

## Unified 类引用分支复核与暂停点（2026-11-19）

离线对照实验中，探针取消合成类覆盖后观察到 `x19` 非空，执行到 `stringWithUTF8String:` 调用前停止。此时 `vm_status` 为空，六个输出槽为空，错误槽为 0。实验没有观测到该消息的执行结果。原始对照见同目录的 `unified-class-reference-contrast.json`。

在这次离线运行中，`x19` 指向调用方的栈记录。记录中观察到的数值不足以确定整条记录的类型或用途。用户已在 iPhone 上确认 App 手动刷新后包裹列表更新。现有真机记录无法确认刷新时是否经过这个分支，也无法据此判定其对签名的作用。

静态指令中，处理器在 `0x102ba93d4` 调用 `0x102b90500`，另一处 `0x102ba93c0` 调用 `0x102b9ba44` 并进入次级路由。`0x102ba9bc4` 与 `0x102ba9bc0` 处的主动停止点位于门控标志写入 `0x102ba9de8` 之前，因此此前“门控仍为零”的结论只描述停止时刻，**不能**解释为完整处理器必然失败。

运行环境：当前沙箱内 Unicorn 2.1.4 的 `mem_map` 直接触发 `Illegal instruction`（最小复现同样失败），沙箱外同一命令正常。后续复现探针需在沙箱外运行：
`work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_unified_boundary.py ...`

小组件独立生成签名仍未通过端到端验证。验收需要小组件为一次新查询生成所需签名，并取得服务端返回的有效包裹查询结果。

## NSString 原始绑定核对与 Unified 复跑（2026-11-21）

本轮排除了先前记录的类名冲突。公开合成 Mach-O 回归覆盖了 64 位反向增量、符号切换、四种绑定操作、弱及惰性流和无效输入。固定样本的四个实际绑定可通过以下命令复核。

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/parse_bind_targets.py
```

按已核对的 NSString 引用复跑隔离模型，实际进入 `One +play:`、`0x102b878e4`、`0x102b879a0` 各一次，并查询 `(2,23,18,0)`。Unified 请求随后在次级 `(1,8,2)` 回调前停止，六个输出槽为空。

新增 `--with-full-initializer-prefix` 从完整入口 `0x102ba97b0` 核对更早的依赖。缺项对照先停在 `(1,30,1,0)`，返回点为 `0x102ba9920`，尚未进入 One 登记阶段。另执行原始登记片段 `0x102ab6f24..0x102ab6f50`，确认该路由的处理器为 `0x102ab717c`；完整入口传入的原生常量记录为 `0x36、0、0x102ba97a4`，对应配置回调登记。隔离对照显式接入已核对的处理器后，重新从完整入口执行，得到全部 15 项 One 登记并安装分发表，随后于 `(1,34,13,0)` 的 LLC 模块登记处停止，返回点为 `0x102ba9cd4`。就绪标志的写入点 `0x102ba9de8` 尚未到达。这次 One 登记来自完整入口的连续执行，真实 App 的路由安装时机及完整初始化仍待衔接。

登记模型现在只拦截表的第一个回调槽，第三个槽继续执行业务分发，回归测试覆盖这一区别。完整入口对照完成后复用其登记结果，避免再次执行中间登记片段。脱敏证据见 `dyld-bind-targets-evidence.json` 与 `unified-binding-corrected-evidence.json`，复现命令如下。

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_unified_boundary.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa \
  --with-secondary-router-prefix --with-full-initializer-prefix
```

本轮 59 项 Python 离线回归通过。当前待衔接的是 LLC 模块登记、SDK 辅助对象及次级任务队列。小组件本地签名、服务端验签及 iPhone 小组件验证仍未完成。

## 10501 主线程与 SDK 包标识来源（2026-12-02）

`probe_10501_main.py` 继续执行原先在 `_pthread_create` 前停止的 10501 主线程。它复用已有原生模块加载、LLC 文件/ObjC 适配及真实核心注册表。后台线程 `0x102adc70c` 和固定的延迟 GCD block 保留为待执行任务，线程属性及队列由明确的隔离模型提供。该调度顺序只用于主线程对照，设备上的实际线程时序尚未观测。

原生执行中观测到 66 次路由登记入口调用，经过 `0x102ae9bb4` 的输入读取、`0x102aeb30c` 的 SDK 构造器调用，并在 `0x102ae9d14` 自行写入 SDK 全局 `0x1068f9e78`。本实验没有把切片构造器的返回值手工填入该槽。真实核心表对两次尚未登记的 `(1,21,2)` 返回原生查找错误 `121029905`，对其后的 `(1,11,13)` 等调用查找成功。这些缺项结果由原生代码处理，完整 SDK 初始化仍未完成。

### ctx+0xa8 的具体输入

包装器在 `0x102abba3c..0x102abba6c` 读取 `mainBundle.bundleIdentifier`，随后把它转换成 UTF-8 C 字符串，在 `0x102abbdf8..0x102abbe14` 写入指针和包含 NUL 的长度。`0x102abbe58..0x102abbe98` 将该描述符地址放入 10501 配置记录 `+0x40`。新探针通过原生片段逐项核对这些指令的数据流和选择子，Objective-C 消息本身仍由有界模型表示。

在这次完整主线程执行中，原先称作“配置表”的读取实际使用状态数值 `0x90`，故有效配置偏移为 `(0x90 XOR 0x90)+0x40 = 0x40`。下一步状态数值为 `0x84`，有效描述符偏移为 `(0x84 XOR 0x84)*16 = 0`。因此当前路径读取的是包标识描述符中的 C 字符串指针。将它解释成尚未找到的多项配置表，会使后续调查偏离这个已到达的数据流。

探针用相同公开合成配置做两次对照。配置首值按包装器设为 3，authCode 使用公开测试文字，其余描述符缺省。提供组仅增加 IPA `Info.plist` 中 `CFBundleIdentifier` 的描述符。

| 观察项 | 缺失包标识描述符 | 提供 IPA 包标识描述符 |
| --- | --- | --- |
| 原生 SDK 构造与全局写入 | 到达 | 到达 |
| 构造器首个栈参数 | 空 | 等于包标识 C 字符串 |
| SDK `ctx+0xa8` | 空 | 非空 |
| `ctx+0xb0` 回调返回包标识 | 未调用空字段回调 | 与 IPA 包标识一致 |
| LLC 辅助对象 `0x1068f1bc0` | 空 | 空 |

该对照确认了 SDK 包标识字段的来源及空值原因，当前仍未完成辅助对象初始化。两组继续到 SDK 对 `TBCrashReporterMonitor` 的查询，该类由固定主程序元数据确认存在。其后的 `stringWithUTF8String:` 消息在返回点 `0x102a71a5c` 前停止，待处理的公开字符串为 `sharedMonitor`。后续可从该类方法及 SDK 初始化返回路径继续，衔接 LLC 辅助对象与 Unified 初始化。

证据为 `10501-main-evidence.json`。新增测试核对线程创建/属性销毁的生命周期、固定 GCD 延迟和 block 的入队、未知参数拒绝，以及类查询的元数据匹配。全部 64 项 Python 离线回归通过。线程和 GCD 任务均未执行，没有生成安全因子、联网验签或新增 iPhone 验证。复现命令如下。

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_10501_main.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
```

## 监控初始化与原生队列调度对照（2026-12-03）

本轮从 `0x102a71a5c` 的监控字符串边界继续。`probe_10501_monitor.py` 核对固定主程序的 Objective-C 方法表、实例大小和原始 dyld 绑定后，实际执行 `TBCrashReporterMonitor.sharedMonitor`、单例 block、实例 `init`、属性 getter 及 `registerCrashLogMonitor:`。SDK 的 `SGSecurityGuardCrashCallback` 由原生登记方法加入新建数组；初次空数组枚举没有执行用户 block。数组若已有元素，模型会停止，不把非空数组当成空数组。真实 App 的其他模块是否更早登记过监控回调，仍未观测。

`ECAppStateObj` 的单例及观察者登记也执行原生方法和 once block；Foundation 部分只在 guest 内存登记 `ECNotifyAppFGStatus`、`ECNotifyAppBGStatus`，没有发送通知或注册宿主观察者。三次 once 都在实际 block 返回后才发布完成状态。栈 byref 清理仅接受当前未复制、未带 NEEDS_FREE 的非对象布局，依据 [Apple libclosure 的释放实现](https://github.com/apple-oss-distributions/libclosure/blob/main/runtime.cpp) 和 [布局标志定义](https://github.com/apple-oss-distributions/libclosure/blob/main/Block_private.h) 建模，遇到其他布局即停止。

### 显式输入与初始化顺序限制

包装器 `getSgRootPath` 的 UTF-8 描述符经原生数据流片段进入 10501 配置 `+0x28`。实验使用已有空状态模型的 `/synthetic/Documents/SGDocuments`，并执行 SDK 根目录回调核对它返回同一输入；这不是设备目录。另一可选输入使用样本的 absent-authCode 原生分支 `0x102abbbbc..0x102abbbd4` 选出的内置指针，内容不输出或另存。

配置完整组还显式提前执行 `cJSON_InitHooks(NULL)`，核对原生安装器将真实 malloc/free 导入地址写入运行时分配槽。其在真实 App 中的安装时机尚未衔接，不能以该实验推断设备初始化顺序。未增加这些输入的监控前缀对照，在 `0x102a98f6c` 通过空分配槽跳到 PC 0 后停止；增加 cJSON、合成根目录和样本缺省输入后，则到达原生队列通知 `pthread_cond_signal`，返回点 `0x102a7245c`。此时原生队列创建了三个待执行工作线程，尚无任务回调执行。

### 实际执行队列而非直接调用任务

`probe_10501_queue_worker.py` 在原生提交函数释放队列锁之后切换到工作线程 `0x102a72008`，由该线程自己检查截止时间、出队并执行 `BLR x8`。主线程和工作线程使用独立 guest 栈、寄存器快照、TLS、VM 回调帧及 errno 槽，共享堆和原生队列。每个队列只选择第一个工作线程，其他工作线程、先前的 `0x102adc70c` 线程和延迟 GCD block 继续保留为待执行状态。互斥锁仍沿用单线程平台模型；本实验没有模拟设备并发。

默认在条件变量定时等待时暂停工作线程，归还主线程，只有下一次真实入队通知才恢复该等待。`--expire-delays` 是另一种明确的调度对照：主线程暂停期间，将合成时钟推进到原生队首任务的绝对截止时间，再返回 Darwin `ETIMEDOUT=60`。数值由本机 Xcode SDK 的 `sys/errno.h` 核对，timeval/timespec 使用 Darwin arm64 布局。两种方式都没有把任务通知当作任务完成。

提前到期组在合成时间 15 秒时进入 `0x102a72cd0`，检查缺失的合成状态文件，按实际 `w+` 模式创建空文件并关闭，随后回到工作线程的原生返回点。它到达空队列等待并恢复主线程。下一次提交使同一工作线程恢复，在合成时间 30 秒时进入 `0x102a72a34`；当前停在该回调的 `stat`，返回点 `0x102a72b04`。第一回调已返回，第二回调只进入，尚未完成。未对这些文件回调与签名生成的关系作结论。

主线程优先组不提前执行延迟任务，已经过两次定时等待交还执行权，继续到主线程状态文件检查与访问检查。这里的 `stat` 依据合成根目录内的安全路径和已声明目录/文件状态处理缺失路径；现存路径交给原有严格元数据模型。`access` 只接受已核对调用点和模式。缺失文件返回 ENOENT，权限未确认的现存文件不伪造可读写结果；写模式 fopen 只有父目录存在才创建空文件。复跑时发现缺失 stat 的新分支漏传了既有目录模型的路径状态，已修正并用连续 stat→mkdir 回归覆盖。主线程的 `0x102a676b8/0x102a676d4/0x102a676e0/0x102a676e8` 写入调用点复用有界 guest 文件存储，并在新调用点核对父目录存在性。

主线程优先组最终观测到 **82 次路由登记入口调用**、3 次工作线程切换和3 次定时等待归还执行权。即时回调 `0x102a6fa20` 由工作线程实际执行并返回；合成墙钟仍为零。原生分发发出 `(1,30,1,0)`，进入 LLC 门控 `0x102ab40d8`、辅助对象初始化器 `0x102a64254`，并到达 `0x102a6426c`，由原生指令自行写入 `0x1068f1bc0`。**这次辅助对象槽非空，但初始化器没有完成返回。** 本实验未手工写入 SDK 或辅助对象槽。

当前精确停止点是 `0x102a64414: ldr x0,[x20]` 读取 NULL。此前 `ctx+0xb0` 回调的结果通过了 `0x102a64400` 的首次解引用；`0x102a643e0..0x102a643ec` 调用 `ctx+0xc0` 并将其返回值保存在 x20，因此新的缺口是 **`+0xc0` 回调返回 NULL**。它对应哪个包装器输入尚待核对，不能继续沿用旧 `+0xb0` 空值根因，也不能因对象槽非空而声称 LLC 或 Unified 初始化完成。

初次复跑曾在 1000 万指令/20 秒的执行额度内停在模块头 CRC 循环。新增只读记录及下溢前停止检查后，将本组额度显式设为每次 run 3000 万指令/60 秒。最终实际读到两项头部长度和输入上界分别为 `34236/34236`、`139708/139708`，均不少于 20，没有触发长度减法下溢，并继续到上述空指针边界。没有跳过 CRC 或改变校验结果。

下一步应从 SDK 构造器与包装器原生数据流追 `+0xc0` 的返回字段及来源描述符，补齐有证据支持的输入后重新执行该连续路径；随后才衔接 Unified 签名输出。优先复用当前离线对照，不要求用户重新自签或重复导出相同日志。

证据文件 `10501-monitor-evidence.json` 保存前缀与显式配置两组，`10501-queue-worker-evidence.json` 保存主线程优先与提前到期两组。复现各组：

```sh
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_10501_monitor.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_10501_monitor.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa \
  --with-cjson-hooks --with-state-root --with-embedded-auth
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_10501_queue_worker.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa
work/cniao-re-env/bin/python -B reverse-engineering/cainiao-noad-8.10.703/signature/probe_10501_queue_worker.py \
  reverse-engineering/cainiao-noad-8.10.703/Cainiao_8.10.703_NoAd.ipa --expire-delays
```

原有 `probe_10501_main.py` 默认两组完整 JSON 与已提交的 `10501-main-evidence.json` 完全一致。本轮 Python 回归验证监控原生分发、once 完成时机、数组状态、byref 布局、通知登记、等待时钟、线程状态恢复、stat 到 mkdir 的连续状态传递及原生写入调用点；全部 91 项通过。小组件、查询/续期和安装包未修改；没有生成可用 `x-sign`/`x-mini-wua`，没有发起网络请求，也没有新增 iPhone 或服务端验证。

## 第九版真机集中采集包与阶段计划（2026-12-03）

已生成供用户重新签名的 `bao/CainiaoTrace.ipa`，原始 App 显示名称保留。操作、采样字段及日志摘要命令见 [device-probe/README.md](device-probe/README.md)。新包覆盖初始化前后、前两次 Unified 调用前后、主队列及 1/15/45 秒的 SDK 元数据快照。记录系统版本三个整数、字段状态/长度、公开来源匹配结果，保留原有签名输出形状检查；不记录凭据、签名值、请求内容或原始地址。不主动调用或替换 SDK C 回调。

本轮进一步核对了私有包装器中的公开输入来源：解密后的键是 `CFBundleShortVersionString`，其 UTF-8 描述符进入配置 `+0x48`；`UIDevice.currentDevice.systemVersion` 的 UTF-8 描述符进入 `+0x50`。SDK getter `+0xc0` 读取包装字段 `+0xb8`，`+0xd0` 读取 `+0xc8`。`device-probe/verify_metadata_sources.py` 通过原生短片段验证选择子、键、UTF-8 参数、描述符装配及 getter 字段，结果保存在 `metadata-source-evidence.json`。尚未把这两个输入接入离线连续初始化，也没有把静态片段验证表述为真机字段匹配。新包将采集相应比较证据。

以“小组件独立签名并取得有效包裹查询结果”为终点，整体暂估 **45%**。这是工程判断，不能从测试数量推算，更不等于已有 45% 可直接运行的签名实现。计划是先用本包核对当前已知缺参，再补齐离线输入并完成 Unified 安全因子生成与公开输入校验，最后移植 Scripting 并做服务端及 iPhone 小组件验收。现有小组件查询、自动续期和 `bao/Cainiao.scripting` 未修改。

本轮 iOS arm64 编译使用 `-Wall -Wextra -Werror`、关闭 ARC，并检查 dylib 未引入曾触发插件指针保留崩溃的 retain/storeStrong 辅助符号；98 项 Python 离线回归通过。IPA 核对 ZIP 完整性、固定 UUID、唯一加载命令、探针第九版标记、iOS 平台及文件共享，并确认内嵌 dylib 与本机编译结果相同。上述检查不包含自签证书有效性、iPhone 启动或新采样结果，需用户安装后确认。
