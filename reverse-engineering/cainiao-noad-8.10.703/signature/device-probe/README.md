# 菜鸟 8.10.703 设备初始化探针

此探针只适用于仓库中的 `Cainiao_8.10.703_NoAd.ipa`（主程序 UUID `b1608e9a-427d-37ad-9fc9-2697b46c1888`）。它在 App 进程内记录四个 Objective-C 初始化方法的进入和返回状态，用于判断离线模型缺失的真实初始化链是否执行。**它不是本地签名实现，也不能让 Scripting 小组件立即自动签名。**

日志只包含时间戳、事件名和 `0/1`，不记录 `authCode`、Cookie、sid、签名值、参数内容或原始地址。日志留在该 App 的 `Documents/CNTrace.log`，探针本身不联网。

## 1. 编译

在安装了完整 Xcode 和 iPhoneOS SDK 的 Mac 上运行：

```sh
cd reverse-engineering/cainiao-noad-8.10.703/signature/device-probe
./build.sh
```

输出为 `CNTrace.dylib`。本仓库当前机器只有 Command Line Tools，缺少 iPhoneOS SDK，因此这里没有预编译的 iPhone dylib。不要把 macOS SDK 编出的 dylib 装进 IPA。

## 2. 注入、自签和安装

用你已有的 IPA 注入与自签工具，以仓库中的固定 IPA 为输入：

1. 将 `CNTrace.dylib` 放入 `Payload/Cainiao4iPhone.app/Frameworks/`。
2. 给主程序增加指向 `@rpath/CNTrace.dylib` 的 `LC_LOAD_DYLIB`，保证 App 启动时加载探针。你的注入工具必须支持这一步；单纯把文件放入 IPA 不会执行它。
3. 如需从 iPhone 的文件共享界面导出日志，在**签名前**将 App 的 `Info.plist` 中 `UIFileSharingEnabled` 设为 `true`。这会改变重打包后的应用配置。
4. 使用你的证书重新签署嵌套 dylib 和整个 App，再安装到测试 iPhone。保留原版 App 和用户数据的备份；重签应用可能使用不同的应用身份。
5. 在安装前检查包：

```sh
python3 verify_ipa.py /path/to/your-signed-Cainiao.ipa
```

该检查只确认 ZIP、UUID、加载命令、平台和文件共享开关；它不能证明签名证书有效或 App 能在设备启动。

## 3. 运行与回传

启动重签的菜鸟，进入触发包裹查询的页面，等待约 30 秒，然后彻底关闭 App。通过 iPhone 文件共享导出 `Documents/CNTrace.log`。若你的工具能访问 App 沙盒，也可以直接导出该文件。发回日志即可，**不要**发 Cookie、sid、authCode 或抓包原文。

预期至少出现 `target_uuid_match 1` 和对应的 `*_hooked 1`。`*_enter 1` 代表真实流程到达该方法；`*_return_positive 0/1` 或 `*_return_nonzero 0/1` 可确定初始化停在哪一步。若 App 启动即闪退，请提供系统崩溃日志和注入工具名称、版本，不需要账号资料。

## 当前限制

探针尚未经 iPhone 实测。只记录 ObjC 初始化边界，不能确定 VM 内部配置对象的全部字段，也不能生成 `x-sign` 或 `x-mini-wua`。拿到真实运行日志后，再按实际到达路径做第二轮有针对性的探针。
