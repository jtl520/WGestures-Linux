# CrossGestures Linux 安装说明

本文适用于 CrossGestures 当前构建的 `wgestures_2.2.4_all.deb`。

## 1. 支持的桌面会话

| 系统 | 需要使用的会话 | 后端 |
| --- | --- | --- |
| Linux | Wayland | evdev/uinput；GNOME 扩展提供桌面集成 |
| Ubuntu 24.04 | GNOME / Xorg | X11 后台进程 |
| Ubuntu 18.04 | GNOME / Xorg | X11 后台进程 |
| Kali Xfce | X11 | X11 后台进程 |
| 其他 Debian 系桌面 | X11 | 尽力兼容 |

先在目标机器的普通用户桌面终端中检查会话：

```sh
echo "$XDG_CURRENT_DESKTOP / $XDG_SESSION_TYPE"
```

Ubuntu 24.04 的 GNOME 会话可以是 `wayland` 或 `x11`；程序会选择对应后端。
X11 检测显示服务与 XTEST；Wayland 检测鼠标设备与 uinput 的实际访问能力。
GNOME 版本不再作为输入后端的拒绝条件。其他 Wayland 桌面提供基础手势模式。

## 源码能力检测版

旧发行包不含设备后端。当前分支使用 `sudo ./tools/install-device-access.sh` 安装
python3-evdev 并授权设备，再运行 `python3 tools/install-user.py` 安装普通用户版本。
`wgestures --enable` 启动输入服务；GNOME 桌面集成首次安装需要重新登录。
完整支持范围及限制见 README 的“支持范围”。

普通用户安装脚本在每次安装、升级后都会检查 Wayland 键盘读取权限。
旧版只授权鼠标时，安装完成后会提示 Ctrl 入口不可用，并给出可复制的
`sudo sh …/install-device-access.sh` 命令；在当前桌面用户的终端执行即可更新授权。
授权脚本和规则随用户版本保存，删除源码目录后提示中的命令仍可使用。
缺少 `python3-evdev` 时也会单独说明；X11 不需要这项设备授权。

## 2. 安装前是否需要手动安装依赖

正常联网时不需要。依赖已经声明在 `.deb` 中，使用 `apt install` 安装
本地软件包时会自动下载并安装：

- Python 3.6 或更高版本；
- `python3-xlib`；
- `python3-gi` 和 `gir1.2-gtk-3.0`；
- `python3-cairo` 和 `python3-gi-cairo`；
- GSettings/dconf 后端。

不要把 `dpkg -i` 作为首选安装命令，因为 `dpkg` 不会自动下载缺少的依赖。
Ubuntu 24.04 桌面版已有 GNOME Shell，无需另外安装桌面环境。

## 3. 联网安装（推荐）

把安装包复制到目标机器，例如放进 `~/Downloads`，然后运行：

```sh
cd ~/Downloads
sudo apt update
sudo apt install ./wgestures_2.2.4_all.deb
```

本地文件名前面的 `./` 不能省略。安装后先运行诊断：

```sh
wgestures --diagnose
```

诊断不应出现“缺少依赖”。然后根据桌面会话完成下面对应的首次启用步骤。

## 4. GNOME / Wayland 首次启用

> **重要：** 以下 `wgestures` 命令必须在已登录图形桌面的普通用户终端中运行，
> 不要加 `sudo`。以 root 运行会读写 root 的配置，也无法控制当前用户的
> GNOME Shell 扩展。

系统级 GNOME 扩展第一次安装后，GNOME Shell 可能要重新登录才能发现它：

1. 注销当前桌面用户；
2. 在登录界面重新进入 Ubuntu Wayland 会话；
3. 打开终端并运行：

```sh
wgestures --enable
wgestures --resume
wgestures --status
wgestures --diagnose
```

状态应包含 `enabled=true`、`paused=false`，诊断中的后端应为
`evdev`。打开设置：

```sh
wgestures --settings
```

扩展启用状态由 GNOME 保存，以后登录桌面时会自动加载，不需要每次手动运行。

如果 `wgestures --enable` 提示 Shell 尚未发现扩展，请确认已经注销并重新登录，
而不是只关闭终端或锁屏。

GNOME Wayland 使用顶部面板指示器，不显示传统 X11 托盘图标。扩展启用状态由
GNOME 保存，以后登录时自动加载；关闭设置窗口不会停止手势。升级会保留现有
用户配置，也不会自动加入新版本的默认手势。需要恢复全部默认手势时，建议先在
“导入与恢复”页导出当前配置。

## 5. Ubuntu 18.04 / Kali Xfce / 其他 X11 桌面首次启用

在普通桌面用户的终端中运行：

```sh
wgestures --enable
wgestures --status
wgestures --diagnose
```

`--enable` 会立即启动当前用户的 X11 后台进程。诊断结果应满足：

- 后端为 `x11`；
- `X11/XTEST` 显示已连接/可用；
- 按钮抓取状态为活动状态；
- 没有缺少 `gi`、`pythonXlib` 或 `cairo`。

安装包同时提供 `/etc/xdg/autostart/wgestures-autostart.desktop`。以后每次
该用户登录图形桌面时，CrossGestures 会在后台自动运行；它不是 root 服务，也不会
在无人登录时抓取输入。X11 后端会显示托盘图标，优先使用 AppIndicator，
不可用时回退到 GTK 托盘；菜单可启用、暂停、打开设置或退出后台。关闭或最小化
设置窗口不会停止手势后台。打开设置：

```sh
wgestures --settings
```

“常规”页提供“登录时自动启动”和“最小化/关闭到托盘”两个开关。
自启动开关通过 `~/.config/autostart/wgestures-autostart.desktop` 对当前用户生效，
不需要 root，关闭后从下次登录开始不再自动运行。最小化到托盘开启时，设置窗口
最小化或点关闭按钮都会隐藏，可从托盘菜单重新打开；关闭该选项后窗口正常退出。

## 6. 基本使用与状态命令

默认触发键是鼠标右键。短按右键仍产生一次普通右键单击；按住右键并移动形成
有效手势后，原右键菜单不会弹出。

新安装或恢复默认值后只预置四个手势：按住右键向上滑动发送 `Ctrl+C`，
按住右键向下滑动发送 `Ctrl+V`，依次向下、向右、向下滑动会发送 Enter，
依次向上、向右、向上滑动会切换当前窗口的置顶状态。Windows 与 Linux
使用相同的默认手势集合；其他动作能力仍可在设置中按需添加。

快捷键按常见格式填写，例如复制填写 `Ctrl+C`，终端复制填写
`Ctrl+Shift+C`。`Control+C`、`Ctrl C`、`control c` 以及旧配置中的
`<Control>c` 也兼容；设置界面会统一显示为 `Ctrl+C`。

如果希望同一个鼠标手势在所有软件中复制，请把“动作类型”选为
“智能复制（自动适配终端）”。它会在 GNOME Terminal、Xfce Terminal、
Ptyxis、Konsole 等终端发送 `Ctrl+Shift+C`，在浏览器、编辑器、办公软件等
普通窗口发送 `Ctrl+C`。不要用连续发送两组按键代替，否则终端中的
`Ctrl+C` 可能中断正在运行的命令。

粘贴同理，把另一个手势的“动作类型”选为“智能粘贴（自动适配终端）”：
终端中自动发送 `Ctrl+Shift+V`，其他软件中发送 `Ctrl+V`。

单方向手势不要求画成绝对直线。程序会先按原有四向/八向规则精确匹配；
未精确匹配时，再根据起点到终点的整体方向，对单方向手势提供约 ±35° 的
容错。触发鼠标按钮仍必须一致，斜向手势和多段手势仍优先精确匹配。

“上 → 右 → 上”这类多段手势允许自然的圆弧拐角：程序会在精确匹配失败后，
忽略夹在相邻直线方向之间的短暂过渡斜向，再尝试匹配；无需刻意画出生硬直角。

动作执行成功后会在鼠标轨迹末端优先显示“手势名称”；手势名称为空时才回退到
动作名称，默认在 300 毫秒内迅速淡出。可在“常规 → 轨迹”中关闭
“显示命令名称”或调整淡出时间。

```sh
wgestures --pause       # 临时暂停
wgestures --resume      # 恢复
wgestures --disable     # 禁用
wgestures --enable      # 启用
wgestures --status      # 查看状态
wgestures --diagnose    # 环境和依赖诊断
wgestures --diagnose --json
```

配置保存在：

```text
~/.config/wgestures/gestures-v1.json
```

安装、升级和卸载软件包都不会以 root 身份修改或删除这份用户配置。

## 7. 手动安装依赖或离线准备

如果目标机器的软件源可用，但希望先装依赖，可运行：

```sh
sudo apt update
sudo apt install python3 python3-xlib python3-gi python3-cairo python3-gi-cairo \
  gir1.2-gtk-3.0 dconf-gsettings-backend
# 可选但推荐：为桌面安装原生 AppIndicator 托盘支持（二选一）
sudo apt install gir1.2-appindicator3-0.1 || \
  sudo apt install gir1.2-ayatanaappindicator3-0.1
sudo apt install ./wgestures_2.2.4_all.deb
```

完全离线时，除了 CrossGestures 的 `.deb`，还必须准备目标发行版和版本对应的上述
依赖包及其传递依赖。不要混用 Ubuntu 18.04、Ubuntu 24.04 与 Kali 软件源中
下载的依赖包。最稳妥的方式是在同版本、同架构且联网的机器中先下载依赖，再把
所有 `.deb` 一起复制到离线机器安装。

## 8. 升级与卸载

升级时直接安装新包；用户配置会保留：

```sh
sudo apt install ./wgestures_新版本_all.deb
```

卸载前先由当前桌面普通用户停用手势，再模拟并移除系统软件包：

```sh
wgestures --disable
sudo apt purge --simulate wgestures
sudo apt purge wgestures
```

卸载后 `~/.config/wgestures` 仍会保留。如果确定不再需要，应由当前普通用户确认
实际路径后自行清理；APT 不会替用户删除主目录数据。X11 后台退出、用户级自启动、
dconf 状态、旧手动安装扩展及卸载后验证步骤见
[中文卸载说明](README.uninstall.zh-CN.md)。

## 9. 常见问题

### 诊断显示“不支持 Wayland 会话”

当前源码分支使用设备后端。运行 `wgestures --diagnose` 检查 `python3-evdev`、
相对坐标鼠标和 `/dev/uinput`；首次执行 `sudo ./tools/install-device-access.sh` 授权。
旧 Release 仍有版本限制，请按 README 的源码安装步骤更新。

### X11 下右键完全没有反应

先运行：

```sh
wgestures --diagnose
wgestures --disable
wgestures --enable
```

检查诊断中的 XTEST 和按钮抓取状态。另一个全局手势、按键映射或鼠标工具也可能
占用了右键抓取，应先退出冲突程序再试。

### 设置窗口打不开或提示缺少模块

联网修复依赖：

```sh
sudo apt --fix-broken install
sudo apt install --reinstall python3-xlib python3-gi python3-cairo \
  python3-gi-cairo gir1.2-gtk-3.0
```

然后重新运行 `wgestures --diagnose`。

### Kali/Xfce 的成功提示无法显示中文，或名称输入框不能输入中文

X11 成功提示使用 Pango 进行 UTF-8 排版，并需要系统中存在中文字体。安装包会依赖
文泉驿或 Noto CJK 字体；手动修复可运行：

```sh
sudo apt install gir1.2-pango-1.0 fonts-wqy-zenhei
```

名称输入框是标准 GTK3 输入框，CrossGestures 不限制中文字符。APT 默认会根据安装包的
推荐依赖安装 IBus、拼音引擎和 `im-config`；使用 `--no-install-recommends` 安装，或系统
已有其他输入法时，可以手动安装并在 Kali 会话中启用输入法，二选一即可：

```sh
# IBus
sudo apt install ibus ibus-gtk3 ibus-libpinyin
ibus-setup

# 或 Fcitx5
sudo apt install fcitx5 fcitx5-frontend-gtk3 fcitx5-chinese-addons
fcitx5-configtool
```

完成输入法配置后注销并重新登录，再启动 `wgestures --settings`。

### 校验安装包

在 Linux 上计算 SHA-256，并与发布方在包外提供的校验值比较：

```sh
sha256sum wgestures_2.2.4_all.deb
```
