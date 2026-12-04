# CrossGestures — Linux 与 Windows

2.2.5 修复了 Windows 和 Linux 的自启动开关在写入失败后状态不一致的问题。Windows 修复了使用 Win+R 后单击 Ctrl 不弹面板、中键快速拖动后面板未收起的问题。Linux X11 修复了 Ctrl 恰好按住 400 毫秒或时间戳回绕时无法触发面板的问题。

2.2.4 统一了 Windows 和 Linux 设置页的常规选项、手势动作、应用匹配和备份入口。两端均可完整备份和恢复手势、常规设置及快捷面板。

2.2.3 为中键快捷面板内置霜白、石墨、墨蓝、奶油、青瓷、暮紫 6 款皮肤。
在“常规 → 快捷面板 → 面板皮肤”中选择后立即生效，保留“跟随系统”选项；切换不影响快捷项和展开状态。
托盘提供深浅色单色版和暂停标记，两个平台共用同一图形母版。

2.2.0 的默认设置窗口在 Ubuntu/X11、Ubuntu/GNOME Wayland 和 Windows 10/11
共用 `settings-ui/` 中的本地 HTML、CSS、JavaScript。页面沿用 Ubuntu 的常规、
手势、应用配置、导入与恢复结构；常用手势和应用配置在同一界面编辑。
Linux 使用 WebKitGTK，Windows 使用 WebView2，加载同一份设置页面和样式。
Windows 安装包内置离线 WebView2 运行库；缺少依赖或启动失败时提示修复，不再切换到旧设置界面。
当前 Windows 安装包支持 Windows 10/11。
两端提供相同的设置入口和手势动作菜单。已有的 Windows 脚本、触发角和带修饰键的手势继续按原配置执行。
本机完整备份位于“导入与恢复 → 完整备份”。


CrossGestures 是面向 Windows、Ubuntu、Kali 和其他 Debian 系桌面的全局鼠标手势软件。
Linux 按输入能力选择后端：X11 使用 XTEST，Wayland 使用 evdev/uinput。
GNOME Shell 扩展提供轨迹、快捷面板、窗口识别和窗口动作，不承担全局鼠标捕获。
设备后端运行于普通用户，需要一次管理员设备授权。

原 Windows C# 工程现已重新纳入构建和发布：Win32 后端负责 Windows 7 SP1、
Windows 8.1、Windows 10 和 Windows 11，其中 Windows 10/11 是主要目标。
Linux 与 Windows 构建彼此独立，并由各自的 CI 工作流验证。
两端设置界面都可导入、导出 `.cgestures` 跨平台配置；通用手势可直接迁移，
平台专属动作会明确报告并安全跳过。

Windows、GNOME Wayland 和 GTK3/X11 都提供独立的紧凑中键快捷面板。
在“常规”设置中启用“中键面板”后，短按中键会在鼠标附近显示四列快捷项；末尾空行自动收起，整行填满时保留下一行用于添加，每页最多 16 个位置。点击“展开”可显示当前页全部位置；每次打开按“默认状态”选择折叠或展开。
底部左右按钮或滚轮可切换页面，“＋”添加空白页，删除页按钮在确认后删除当前页（至少保留一页）；重新打开或重启后保留上次所在页。

“单击 Ctrl 切换面板”默认开启，独立于中键开关。单独短按并松开左或右 Ctrl 显示面板，再按一次关闭；长按、Ctrl 组合键、Ctrl 加鼠标点击或滚动不触发，菜单、编辑和拖动期间也不切换。Wayland 需要新版设备授权允许只读观察键盘；旧版只授权鼠标时，请重新运行下方的设备授权脚本。键盘事件不被拦截或记录。

三个后端都支持在当前页内拖动格子：拖到空位即移动，拖到已有格子即交换位置；拖出面板或按 Esc 取消。右键“复制／剪切”，翻页后右键“粘贴”即可保留全部配置，粘贴到已有格子时需确认替换。格子获得键盘焦点后也可使用 Ctrl+C／X／V；剪切项会变淡，成功粘贴前仍保留在原位。面板内的复制内容在关闭面板后仍可使用，退出程序后清空。

格子可启动软件、打开文件、文件夹、HTTP/HTTPS 网址，或在终端运行命令。空格点击或右键直接提供这五种
新建动作，已有格子右键可编辑或删除；Windows 和 GTK3/X11 面板支持把文件、
文件夹或 .desktop 启动器拖到空格子创建条目（网址链接拖入会成为网址格子），
GNOME Wayland 面板暂不支持从外部拖入文件。悬停格子会显示编辑对话框里填写的
“功能/用途说明”，未填写时显示动作类型和目标。软件格子勾选“如果程序已运行，
激活已打开的窗口”后，三个平台都会优先激活已打开的窗口而不是重复启动。

“运行命令”使用 Windows PowerShell 或 Linux sh 语法。可以直接填写完整命令，
也可以填写 `python {file}`、`python3 {file}` 或 `java -jar {file}` 后选择文件。
`{file}` 单独作为一个参数，文件路径会自动引用；没有占位符时把文件追加到命令末尾。
可选工作目录，默认使用所选文件的目录（没有文件时为用户主目录）。终端默认在执行后
保留，便于查看输出；可在格子编辑器中关闭“执行后保留终端”。保存配置不会执行命令。

Linux 的“启动软件”还支持没有 `.desktop` 项的程序：在“选择软件”中点
“选择可执行文件…”会自动填写绝对路径和工作目录；也可以手填 `./studio.sh`
并把 Android Studio 的 `bin` 目录填入“工作目录”。启动器不会经过 shell，参数
单独填写在“参数”栏；脚本必须先具有执行权限（`chmod +x 文件名`）。
“以管理员身份运行”在 Windows 使用 UAC，在 Linux 使用 `pkexec` 并弹出系统
认证窗口；认证成功后才会以管理员/root 权限启动。
面板打开时右键和 X1/X2 手势照常可用（三个平台一致），只有面板表面上的
按键让给格子交互；编辑对话框的输入框中手势同样照常可用。网址格子的图标
会自动向目标网站请求 `favicon.ico`（直连、3 秒超时、本地缓存；目标站拒绝
图标客户端时再使用 Google favicon 兼容接口，全部失败才回退通用图标）。面板因截图工具等全屏覆盖层吞掉失焦通知而
无法收回时，失焦数秒后会被看门狗自动收起。
三个后端都会复用未变化的格子控件/Actor；Windows 还会合并短时间内积压的
中键切换请求，在按下时立即响应，并在后台解析程序和快捷方式图标；高 DPI
窗口会在启动阶段于虚拟桌面外预建，首次及连续唤出均不再重复构建整块面板。
再次中键、Esc、点击面板外或执行动作会关闭
面板。启用期间中键不再参与
手势；关闭开关后中键完全交还系统，右键和 X1/X2 手势保持不变。
面板会按鼠标所在显示器的可用区域自动缩放：小屏缩小、大屏适度放大，
并设置上下限防止极端尺寸。Windows 托盘、Linux/X11 托盘和 GNOME 顶栏菜单
都提供“弹出快捷面板”，中键无法被捕获时仍可从后台菜单打开。

## 支持范围

| 系统 | 桌面会话 | 后端 | 支持级别 |
| --- | --- | --- | --- |
| Linux / GNOME | Wayland | evdev/uinput + Shell 桌面集成 | 按能力检测 |
| Linux / 其他桌面 | Wayland | evdev/uinput 基础手势 | 桌面附加功能取决于集成接口 |
| Ubuntu 18.04 | GNOME / Xorg | Python/GTK3 X11 | 兼容目标 |
| Kali 2026.2 | Xfce / X11 | Python/GTK3 X11 | 兼容目标 |
| 其他 Debian 系桌面 | X11 | Python/GTK3 X11 | 尽力兼容 |
| Windows 11 | Win32 | C#/.NET Framework 4.8 | 主要目标 |
| Windows 10 | Win32 | C#/.NET Framework 4.8 | 主要目标 |
| Windows 8.1 | Win32 | C#/.NET Framework 4.8 | 兼容目标 |
| Windows 7 SP1 | Win32 | C#/.NET Framework 4.8 | 兼容目标 |

Wayland 基础模式支持相对坐标鼠标、普通点击回放、快捷键、启动和命令动作。
非 GNOME 桌面暂不提供轨迹、快捷面板、窗口控制及按应用匹配；快捷键按物理键码发送。
触摸板和绝对坐标设备不接管。基础设备模式不拦截键盘，因此暂不提供 Esc 取消手势。
未知桌面或版本不会被名称拦截，但缺少实际能力时会明确报告。

Windows 8.0 不支持，因为 .NET Framework 4.8 不支持该系统。Windows 7 SP1 和
Windows 8.1 已结束系统安全支持，而且 GitHub Actions 没有对应 Runner；发布前仍
需要在虚拟机完成实机验收。Windows 安装和构建说明见
[Windows 中文说明](README.windows.zh-CN.md)。

## 从源码安装能力检测版

此分支的设备后端尚未包含在旧 Release 安装包中。在仓库目录执行：

```sh
sudo ./tools/install-device-access.sh
python3 tools/install-user.py
~/.local/bin/wgestures --enable
~/.local/bin/wgestures --diagnose
```

安装器仅授权相对坐标鼠标及 uinput，不以 root 运行手势或用户命令。
用户级安装会备份原有文件；扩展首次安装需要注销再登录才能被当前 GNOME 发现。
基础设备手势可以先运行。设置中暂停/禁用会解除鼠标抓取，锁屏/切换用户也会暂停。

GNOME 要求 `shell-version` 列表才能加载扩展。启动时仅为本扩展补充当前 Shell 版本，
随后实际探测 API；不修改系统的扩展版本校验开关，也不承诺未测试版本全部功能可用。

## Windows 10/11 安装

从 [GitHub Releases](https://github.com/jtl520/WGestures-Linux/releases/latest)
下载并运行：

```text
CrossGestures-2.2.5.0-x64-Windows-Setup.exe
```

安装器会请求一次管理员权限并安装到 Program Files，以保证手势覆盖 Codex、管理员
终端等受 Windows UIPI 保护的窗口；登录自启动使用最高权限计划任务，不会每次弹出
UAC。安装器也会检查 .NET Framework 4.8。
Windows 11 可能把托盘图标放入隐藏区域；也可以从开始菜单打开
“CrossGestures 设置”。

## 卸载

### Windows

先从托盘菜单退出 CrossGestures，然后在“设置 → 应用 → 已安装的应用”中搜索
完整名称 `CrossGestures version 2.2.5.0` 并卸载。如果 Windows 应用列表尚未刷新，
可直接运行 Program Files 安装目录中的卸载器：

```powershell
Stop-Process -Name CrossGestures -Force -ErrorAction SilentlyContinue
& "$env:ProgramFiles\CrossGestures\unins000.exe"
```

卸载程序默认保留 `%LOCALAPPDATA%\YingDev.com\WGestures\` 下的手势配置，方便
以后重装。确认不再需要时再手工清理；建议先导出 `.cgestures`。

### Ubuntu / Kali

在当前桌面普通用户的终端中停用手势，再卸载软件包：

```sh
wgestures --disable
sudo apt purge --simulate wgestures
sudo apt purge wgestures
```

用户配置 `~/.config/wgestures/` 默认保留。更详细的进程、自启动、GNOME 扩展和
配置清理步骤见[中文卸载说明](README.uninstall.zh-CN.md)。

## Ubuntu 24.04 安装（推荐）

Ubuntu 24.04 GNOME Wayland 是本项目的主要支持环境。请在普通桌面用户的
终端中执行以下步骤，不要使用 root 用户运行 `wgestures` 命令。

### 1. 确认桌面会话

```sh
gnome-shell --version
echo "$XDG_CURRENT_DESKTOP / $XDG_SESSION_TYPE"
```

会话为 `wayland` 时检测 evdev/uinput 设备访问，`x11` 时检测 X11/XTEST。
GNOME 的版本仅用于扩展加载器元数据，不用于判断输入后端是否支持。

### 2. 下载并安装

从 [GitHub Releases](https://github.com/jtl520/WGestures-Linux/releases/latest)
下载 `wgestures_2.2.5_all.deb`，保存到“下载”目录，然后运行：

```sh
cd ~/Downloads
sudo apt update
sudo apt install ./wgestures_2.2.5_all.deb
```

必须使用 `apt install ./文件名.deb`，文件名前的 `./` 不能省略。APT 会自动安装
软件包声明的 Python、GTK 和 GSettings 依赖，正常联网时无需提前逐个安装依赖。
不建议直接使用 `sudo dpkg -i`，因为 `dpkg` 不会自动解决缺少的依赖。

### 3. 首次注销并启用

系统级 GNOME Shell 扩展首次安装后，当前 Shell 通常还不能立即发现它。完整注销
当前桌面用户（只关闭终端、锁屏或重启应用无效），重新登录 Ubuntu Wayland
会话，然后运行：

```sh
wgestures --enable
wgestures --resume
wgestures --status
wgestures --diagnose
```

正常结果应包含 `enabled=true`、`paused=false`，诊断后端应为
`evdev`，且不应报告缺少依赖。随后打开设置：

```sh
wgestures --settings
```

扩展启用状态由 GNOME 保存，以后登录时会自动加载，无需每次手动执行
`wgestures --enable`。GNOME Wayland 使用顶部面板指示器，不显示传统 X11
系统托盘图标。

### 4. 安装后的默认手势

- 按住右键向上：复制，发送 `Ctrl+C`。
- 按住右键向下：粘贴，发送 `Ctrl+V`。
- 按住右键依次“下 → 右 → 下”：发送 `Enter`。
- 按住右键依次“上 → 右 → 上”：窗口置顶/取消置顶。
- 短按右键仍然只产生一次普通右键单击。

### 5. Ubuntu 24.04 注意事项

- 所有 `wgestures --enable`、`--settings` 和 `--diagnose` 命令都应由当前桌面
  普通用户运行；加 `sudo` 会操作 root 的配置，而不是正在登录的用户。
- Wayland 后端依赖 GNOME Shell 扩展。首次安装后如果提示“尚未发现扩展”，
  请确认已经完整注销并重新登录，而不是反复重新安装 `.deb`。
- 升级和卸载不会删除 `~/.config/wgestures`。升级也不会静默覆盖已有手势；
  新增的默认手势只会在首次生成配置或“恢复默认值”后出现。
- “恢复默认值”会替换现有手势配置。已有自定义配置时请先在“导入与恢复”页
  导出备份，或手动添加新的置顶手势。
- GNOME 扩展负责后台运行和顶部面板入口；关闭设置窗口不会停用鼠标手势。
- `--diagnose` 分别报告设备权限、已捕获鼠标、桌面集成与运行错误。扩展加载成功本身不代表全局输入已捕获。

## Ubuntu 18.04、Kali 与其他 Debian 系安装

从仓库的 **Releases** 页面下载：

```text
wgestures_2.2.5_all.deb
```

联网安装时依赖会由 APT 自动解决：

```sh
cd ~/Downloads
sudo apt update
sudo apt install ./wgestures_2.2.5_all.deb
wgestures --diagnose
```

- Ubuntu 18.04、Kali Xfce 和其他 X11 桌面：运行 `wgestures --enable`
  即可立即启动，后续登录图形桌面会自动后台运行。
- 使用 `wgestures --settings` 打开设置。
- 快捷键直接填写 `Ctrl+C`；同时兼容 `Control+C`、`Ctrl C` 和旧写法 `<Control>c`。
- “智能复制”动作让同一手势在终端发送 `Ctrl+Shift+C`，在其他软件发送 `Ctrl+C`。
- “智能粘贴”动作让同一手势在终端发送 `Ctrl+Shift+V`，在其他软件发送 `Ctrl+V`。
- 单方向手势提供约 ±35° 的轨迹容错，鼠标按钮和精确多段手势仍严格匹配。
- 默认预置四个手势：右键向上复制、向下粘贴、“下→右→下”发送 Enter、
  “上→右→上”切换窗口置顶。
- X11 登录后自动启动并显示托盘菜单；GNOME Wayland 使用顶部面板指示器。
- “常规”页可由用户开关登录自启动和最小化/关闭到托盘。
- 成功提示优先显示手势名称，默认 300 毫秒淡出。

详细步骤见[中文安装说明](README.install.zh-CN.md)，移除程序和清理用户配置见
[中文卸载说明](README.uninstall.zh-CN.md)。完整功能、构建方式和测试门槛见
[Linux 开发说明](README.ubuntu.md)。

## 常用命令

```sh
wgestures --settings
wgestures --enable        # 或 --disable
wgestures --pause         # 或 --resume
wgestures --status
wgestures --diagnose
wgestures --diagnose --json
```

用户配置保存在 `$XDG_CONFIG_HOME/wgestures/gestures-v1.json`。安装、升级或
卸载 `.deb` 均不会删除用户配置。快捷面板另存为
`$XDG_CONFIG_HOME/wgestures/panel-v1.json`；Windows 对应文件位于当前版本的
`%LOCALAPPDATA%\YingDev.com\WGestures\...\panel-v1.json`。文件名保持不变，多页内容使用 schemaVersion 2；旧单页配置自动作为第 1 页读取，首次保存时保留原文件备份。
两端面板配置互相独立，不随 `.cgestures` 导入导出。

## Windows / Linux 配置互传

在任一平台的“导入与恢复”或导出入口选择 `.cgestures`。可直接互传的内容包括
普通方向手势、右键和 X1/X2 触发键、快捷键、复制/粘贴、常用窗口控制、网址、
暂停和空动作。Linux Shell 命令、Desktop ID、Windows CMD/Lua/文本输入、Windows
文件路径及修饰/滚轮手势没有可靠的跨平台等价项，因此不会被悄悄转换；导入或
导出完成后会显示兼容数量和跳过原因。Windows 的 `.cgestures` 只导出“手势”页
当前选中的列表。本机完整备份包含常规设置、手势、应用规则和快捷面板，Windows 使用 `.wgb`，Linux 使用 `.cgbak`。旧版 Windows 备份不含面板布局，恢复时保留当前面板。

## 源码结构

- `settings-ui/`：两端共用的设置页面、样式、脚本与字体。
- `gnome-extension/`：GNOME Shell Wayland 扩展和共享设置入口。
- `linux/`：兼容 Python 3.6 的 X11 后端、WebKitGTK 设置宿主、原生兼容页及测试。
- `packaging/`、`debian/`：命令入口、自动启动、man page 和 Debian 打包。
- `tests/fixtures/`：JavaScript/Python 双后端共用的一致性测试向量。
- `tools/`：Kali、Ubuntu X11 与 GNOME Wayland 验收工具。
- `WGestures.*`、`WindowsInput/`：Windows Win32 后端、设置程序及动作实现。
- `packaging/windows/`：Windows EXE 安装器定义。
- `WGInstall/`：旧 WixSharp/MSI 安装器参考工程，默认不再参与构建。

## 构建

Ubuntu 24.04：

```sh
sudo apt install build-essential debhelper libglib2.0-bin nodejs npm \
  python3 python3-gi python3-cairo python3-gi-cairo python3-xlib \
  gir1.2-gtk-3.0 zip lintian
make -f Makefile.ubuntu check
make -f Makefile.ubuntu test
make -f Makefile.ubuntu deb
```

Windows Release 和 EXE 安装器：

```powershell
./tools/build-windows.ps1
```

## 当前验证状态

- Python 核心与 X11 测试：90/90；GNOME JavaScript 核心测试：35/35。
- Ubuntu 24.04 GNOME/X11：已从 2.1.8 安装升级到 2.2.0，原有手势、面板配置和
  GSettings 设置逐项比对保持一致。安装后的设置窗口可读取原配置。
- Ubuntu 已安装版本通过原生鼠标测试：快捷键、窗口操作、命令、程序启动、暂停、
  Esc 取消、中键面板四类条目、拖放、面板/编辑器内手势及 1000 次移动压力恢复。
- WebKitGTK 共享界面：9 项检查通过；Windows WebView2：10 项配置桥接检查和
  5 项界面检查通过，包括字体加载、编辑保存、小数轨迹宽度持久化和导入去重。
- Windows Server 2022 CI：Release 构建、安装包生成、原生鼠标手势和中键面板
  自动验收通过。
- Windows 10 22H2 VMware：安装包已安装到本地账户，安装后共享界面、原生鼠标
  手势、1000 次移动压力恢复及中键面板验收通过。Windows 备份恢复、导出到
  Ubuntu 后再导回 Windows 的便携配置往返测试通过。
- 本轮尚未在 GNOME Wayland、Windows 7/8.1 和 Ubuntu 18.04 上运行实机验收。
  中键快捷面板保留各平台原生实现；统一的是常用设置和手势编辑界面。

## 许可证与来源

继续采用仓库原有的 [GPL-2.0 许可证](LICENSE)。原项目由 Ying Yuandong 创建：
[yingDev/WGestures](https://github.com/yingDev/WGestures)。Linux 移植继续保留
原作者署名和许可证声明。
