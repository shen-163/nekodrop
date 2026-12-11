# nekodrop 的 Linux 移植

简体中文 · [English](LINUX.md) · [返回 README](../README.md)

nekodrop 让笔记本自带的无线网卡说苹果的 AWDL 协议，从而原生收发 AirDrop。
这里说的是它的 Linux 移植。**它不是把 Windows 客户端翻译一遍**：Windows 客户端是
C#/WPF 跑在 WinRT、Win32 和一个 UMDF 驱动之上，这些东西在 Linux 上都不存在。
移植保留的是界面以下的全部：

| 部分 | Windows 上 | Linux 上 |
|---|---|---|
| AWDL 链路 | `awdld`（winawdl 给 OWL 套的 Windows I/O 层） | **OWL 自己的守护进程**（`owl -i wlan0 -c 44 -h awdl0`） |
| AirDrop 协议 | winawdl 的 Python 引擎，打补丁 | **同一个引擎、同一套补丁**（外加 Linux 的网卡/蓝牙补丁） |
| 蓝牙唤醒 | WinRT `BluetoothLEAdvertisementPublisher` | **BlueZ**，通过 `bluetoothctl` |
| 网卡权限 | SYSTEM 服务 + UMDF 代理驱动 | **systemd 单元 + polkit**（或直接 `sudo`） |
| 界面 | WPF 托盘程序 | Python 命令行 + AppIndicator 托盘 |
| 传文件时的 Wi-Fi | 单卡并发模式 | **OWL 独占网卡，停止时交还 NetworkManager** |

这样做的好处是：引擎的协议修复两个平台同时受益。

## 现状

| 部分 | 状态 |
|---|---|
| 引擎的取用与打补丁 | ✅ Windows 补丁 + Linux 专用补丁，都有测试 |
| OWL 构建与看护 | ✅ 按锁定 commit 构建；进程死了自动重启 |
| 接收（iPhone → 电脑） | ✅ 引擎侧已用 loopback 端到端验证；真机待测 |
| 发送（电脑 → Mac/iPhone） | ✅ 同一条引擎路径，对端列表来自引擎的 mDNS 浏览 |
| 蓝牙信标 | ✅ BlueZ LE 广播，含 hold / 重脉冲 / 待机重脉冲 |
| 托盘与通知 | ✅ 有 AppIndicator 就显示托盘，通知走 `notify-send` |
| 安装形态 | ✅ 源码目录、`pip`、`.deb`、便携包、AppImage、冻结包 |
| **安卓互传 / MTA** | ❌ **尚未移植**，见下 |
| Quick Share、华为分享、小米互传 | ❌ 未移植（Windows 版是 C#/WinRT 或 PowerShell） |
| 收文件时同时上网 | ❌ OWL 会独占网卡，传输期间 Wi-Fi 断开 |

## 不用安装，先试

```sh
git clone https://github.com/zheznanohana/nekodrop.git
cd nekodrop
linux/scripts/build-linux.sh          # 拉取并编译 winawdl 与 OWL、打补丁
linux/bin/nekodrop doctor             # 这台机器能做什么、不能做什么
sudo linux/bin/nekodrop run           # 开始接收（AirDrop 需要网卡权限）
```

先跑 `doctor`。它把每条前提打印成一行，要么 `ok`，要么 `FAIL` 并附原因，
所以反馈问题时可以直接贴它的输出：

```
AWDL daemon (OWL)
  ok   /home/you/nekodrop/build/owl/owl
  ok   wlp194s0: monitor mode supported
  ok   /dev/net/tun present
  ok   CAP_NET_ADMIN and CAP_NET_RAW
Bluetooth beacon
  ok   BlueZ controller 14:5A:41:53:5C:0A
  ok   LE advertising works
```

### 发送

```sh
nekodrop send 照片.jpg --to iPhone      # --to 匹配设备名的一部分
nekodrop send *.pdf --search 60         # 搜索一分钟
```

引擎通过 mDNS 找 `_airdrop._tcp`，逐个问对端叫什么名字，手机上点了接受之后开始上传。
没找到设备或传输失败时 `send` 返回非零，可以直接写进脚本。

## 各种安装形态，以及代码为什么必须在意

需求是「不安装也能跑，而且提交的 PR 在各种安装方式下都要能用」，所以所有路径
只在 **一个** 模块里决定（`linux/nekodrop/paths.py`），程序别处既不看
`sys.prefix`，也不写死 `/usr`：

| 运行方式 | 程序在哪 | 引擎在哪 |
|---|---|---|
| 源码目录 | `linux/bin/nekodrop` | `linux/airdrop/` |
| `NEKODROP_HOME=...` | 那个目录 | `<home>/airdrop/` |
| `pip`/`pipx` | `<venv>/bin/nekodrop` | `<venv>/share/nekodrop/airdrop/` |
| `.deb` / `.rpm` | `/usr/bin/nekodrop` | `/usr/share/nekodrop/airdrop/` |
| AppImage | `$APPDIR/usr/bin/nekodrop` | `$APPDIR/usr/share/nekodrop/airdrop/` |
| PyInstaller | 打包目录 | 可执行文件旁边 |

每个目录也都有环境变量覆盖（`NEKODROP_ENGINE_DIR`、`NEKODROP_CONFIG`、
`NEKODROP_STATE` 等），测试和便携包就是这么用的。`nekodrop paths` 会打印
**当前这份程序**实际用的答案。

### 打 `.deb`

```sh
linux/packaging/build-deb.sh            # 生成 build/packages/nekodrop_<版本>_amd64.deb
sudo apt install ./build/packages/nekodrop_*.deb
```

包里带一个 `nekodrop-owl.service` 单元和一条 polkit 规则，允许**本地活动会话的用户**
启停它。这相当于 Windows 的 SYSTEM 服务：托盘程序本身不要权限，只有开 AirDrop
时网卡才被拿走。停止服务会执行 `owl-restore.sh`，把接口切回 managed 并让
NetworkManager 重新连上。

### 打便携包

```sh
linux/packaging/build-appimage.sh       # 真 AppImage 需要 appimagetool
./build/packages/nekodrop-*.AppImage doctor
```

没装 `appimagetool` 时脚本仍会生成一个自解压的 `.run`，所以只有 `/bin/sh`
的机器也能跑这份构建。

## 安卓互传（MTA）还没移植

`app/client/MtaEngine.cs` 是 2389 行 C#，基于 `Windows.Devices.Bluetooth`
（WinRT）：BLE 扫描、GATT **外设**（0x9999 加五个特征）、ECDH 握手，然后
局域网上的 WSS/HTTPS。WinRT 在 Linux 没有对应物，所以这段代码无法编译过来，
必须基于 BlueZ 重写。

移植需要的顺序：

1. **BLE 主机（central）**：扫描 `0x3333`/`0x3334` 的 ServiceData，并 GATT 读
   手机的 `0x9897`。这是发现的一半。
2. **BLE 外设（peripheral）**：导出 `0x9999`/`0x9898` 并广播 `0x8881`，手机才看得见电脑。
   BlueZ 可以通过 `GattManager1.RegisterApplication` + `LEAdvertisingManager1`
   做到，但需要一个 D-Bus 服务实现（没有 `Bleak` 那样的外设封装），
   这个移植需要新增 `python3-dbus`/`jeepney` 依赖。
3. **握手与传输**：ECDH-P256 换密钥，然后连对端的 WSS 控制通道、从 HTTPS 下载。
   这部分是纯 Python（`cryptography`、`aiohttp`），形状和现有的 AirDrop 发送端一样。

写这个移植时在一台开着一加互传的一加 15T 上实测：手机广播的
`0x3333` = `F94B7F2068EC-r--0-11-9`（解析为 `mta11:f94b7f2068ec`、OPPO、phone），
`0x3334` = `Shen163`。两者用 `MtaEngine.Parse3333` 原样就能解析——这是好消息：
协议已经看懂，缺的只是传输层。

还有一个值得记下的细节：广播泄漏之后 BlueZ 会报
`SupportedInstances: 0`、`ActiveInstances: 16`，而且蓝牙断电重开**不会**释放，
只有重启 `bluetoothd` 才行。所以本移植的信标代码用独立线程持续读走
`bluetoothctl` 的输出，并且退出前一定先发 `advertise off`。

## 和 Windows 不一样的地方

- **网卡是拿走，不是共享。** OWL 会把接口切到监听模式，所以传输期间 Wi-Fi 是断的。
  Windows 有单卡并发模式可以同时上网，那是 `iwxradio` 里按芯片写的驱动工作，
  不在这次移植范围内。
- **没有资源管理器右键菜单。** 有一个 `nekodrop-send.desktop`，支持「打开方式」
  的文件管理器可以用它发文件；没有为每个文件管理器单独写扩展。
- **没有 Apple ID / 仅限联系人。** Windows 版可以登录 Apple ID 出现在联系人里，
  Linux 移植目前只有「所有人」。
- **通知是尽力而为。** 有 `notify-send` 就发。

## 测试

```sh
cd linux && python3 -m unittest discover -s tests -v
```

测试覆盖：安装形态矩阵、设置读写、信标的 BlueZ 会话（用脚本化的假进程）、
命令行，以及**两个引擎实例之间走 loopback 的真实收发**——不需要网卡、不需要 root、
不需要蓝牙。最后这项和 Windows CI 跑的是同一个契约测试，所以共享引擎的回归
两边都会暴露。
