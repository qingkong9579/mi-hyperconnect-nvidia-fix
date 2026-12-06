# Xiaomi HyperConnect NVIDIA Guard Fix

> 修复「小米电脑管家 / Xiaomi HyperConnect 跨端智联」在 **纯 NVIDIA 独显台式机** 上
> 扩展屏幕 / 镜像到平板时，误报 **「无法连接到平板，请修改显卡设置」** 的问题。

纯 Python 标准库实现，**不依赖 capstone / pefile**，不写死偏移，按字节特征自动定位，
小米管家升级导致地址漂移后仍能重新找到守卫；需要管理员权限时自动弹出 UAC。

---

## 问题背景

`MiSmartShareDLL.dll` 中的 `PadCooperationV20::HandleDropToPadRequest` 含有一段守卫：

> 只要某个显示器的设备路径里包含字符串 `NVIDIA`，就抛出 `exception 3`，
> 即弹窗「无法连接到平板，请修改显卡设置」。

这个判断是为「核显 + 独显」的笔记本混合显卡写的。但在 **只有 NVIDIA 独显、没有核显**
的台式机（例如 i5-12600KF + RTX 4060）上，显示器路径**必然**含 `NVIDIA`，于是守卫
**永远命中**，扩展屏流程在约 80ms 内直接失败——这是一个**逻辑反了的误报**。

## 修复原理

把守卫那条**条件跳转**改成**同目标的无条件跳转**，从而永远跳过「抛 exception 3」代码块。
其后的驱动注册与状态检查**全部保留**，真正的失败仍会如实上报（code 4）。

| 守卫形式 | 原始字节 | 改为 | 说明 |
|---|---|---|---|
| 短跳转 `je` / `jne` | `74 19` / `75 19` | `EB 19` | 同长度、同目标 |
| 近跳转 `0F 84` / `0F 85` | `0F 84 15 00 00 00` | `E9 16 00 00 00 90` | 位移 +1，末字节补 `90` |

**定位方式（不写死偏移）**：字节搜索 `mov edx,3`（`BA 03 00 00 00`），确认其后 16 字节内
出现 `call qword ptr [reg+0xa0]`（`FF 9x A0 00 00 00`）——这一对即唯一的「抛 exception 3」
块；该块前最近的一条跳转指令就是守卫。定位不到时**报错并拒绝修改**，绝不误改。

---

## 安装与使用

把本仓库克隆或下载后，在任意终端执行（脚本会自动定位 `C:\Program Files\MI\XiaomiPCManager\*\MiSmartShare\MiSmartShareDLL.dll`）：

```
padfix          # 查看当前状态
padfix fix      # 修复（自动 UAC 提权 / 自动处理占用 / 自动备份 / 自动重启管家）
padfix undo     # 还原为小米原始行为
```

若提示「文件持续被占用」，加 `--reboot` 改为「下次开机前替换」：

```
padfix fix --reboot
```

### 想真正只敲 `padfix fix`

把下面这行加入 PowerShell 配置文件（`$PROFILE`），即可省略 uv 那串：

```powershell
function padfix($m="check"){ & "$env:USERPROFILE\.local\bin\uv.exe" run --no-project --python 3.12 python "$env:USERPROFILE\Documents\deepseek-harness\default-workspace\padfix.py" $m }
```

之后直接 `padfix` / `padfix fix` / `padfix undo`。

---

## 测试环境

本修复在以下环境实测通过：

| 项目 | 配置 |
|---|---|
| 操作系统 | Windows 11 专业版 10.0.26300（中文系统） |
| CPU | Intel Core **i5-12600KF**（**无核显**，KF 后缀） |
| 显卡 | NVIDIA **RTX 4060**（驱动 581.57），纯独显、无集成显卡 |
| 内存 | 32 GB |
| 机型 | **台式机** |
| 小米电脑管家 | **6.0.2.30**（Xiaomi HyperConnect 跨端智联） |
| 平板 | Xiaomi Pad 6S Pro 12.4（HyperOS） |
| 运行方式 | `uv run --no-project --python 3.12 python padfix.py ...`（纯标准库，无第三方依赖） |

**验证结果**：
- 修复前：点「扩展屏幕」约 80ms 内弹「请修改显卡设置」，失败。
- 修复后：`padfix` 显示 `[已修复]`；点「扩展屏幕」可正常连接，镜像亦可用。
- 在原始备份副本上跑通 `fix → undo` 全流程；自动推导的守卫偏移与手工分析结果完全一致。

---

## 已知问题：修复后偶尔仍会「连接失败」

修复后，扩展屏**偶尔**仍会出现一次连接失败（弹窗或连不上，重试通常即可）。原因与修复无关，
属于这套 MiPlay 采集栈本身的特性：

1. **编码器初始化很慢**：Media Foundation 采集/编码图（`ExtendSource::init`，近 10KB）
   有自己的**指数退避重试**（日志可见 `Waiting 8s / 16s / 32s before reconnect`）。
   守卫被跳过后，流程第一次走到这里时图可能尚未完成初始化，平板等约 24 秒收不到画面就
   主动断开（`52011 channel peer sdk release`）。再点一次通常就成功。
2. **虚拟显示器为运行时动态创建**：`Xiaomi\VirtualDisplayDriver` 由 `SwDeviceCreate`
   在连接时创建，空闲时不存在属正常；偶发的创建时序问题也会导致一次失败。
3. **第三方虚拟显示驱动干扰**：机器上若装有向日葵 / ToDesk / 网易UU 等虚拟显示器驱动，
   可能与 MiPlay 抓屏争抢，造成偶发失败。

**应对**：失败时直接**再点一次扩展屏幕**即可；频繁失败可尝试禁用其他虚拟显示驱动，
或用 `padfix fix --reboot` 走开机替换路径。

---

## 逆向思路

本工具不是猜出来的。完整的定位过程——从弹窗文案一路查到 `HandleDropToPadRequest` 里那条
「显示器路径含 `NVIDIA` 就抛 exception 3」的判定链，包括**中途被推翻的 8 个结论**、
分析过程中踩的坑（UTF-16 长度单位、ModRM 掩码、文件偏移索引），以及补丁点的三项安全性论证——
见 **[REVERSE_ENGINEERING.md](REVERSE_ENGINEERING.md)**。

复现用的分析脚本在 [`tools/`](tools/)，均为 argv 驱动、无硬编码路径，可独立运行：

| 脚本 | 作用 |
|---|---|
| `funcs16.py` | 按字符串引用反查所在函数（ASCII/UTF-16 双编码，按函数分组） |
| `disas_func.py` | 按 RVA 区间反汇编，行尾附带 `lea [rip+…]` 指向的解码字符串 |
| `scan_exc.py` | 找「`mov edx,<code>` 后不远处 `call [reg+0xa0]`」的错误码发射点 |
| `patch_check.py` | 补丁点三项安全论证：无外部分支跳入被跳过块 / 特征唯一 / 落在代码段内 |
| `iat.py` | 把 `call qword ptr [rip+X]` 解析成具体导入 API 名 |
| `find_bytes.py` | 跨模块定位事件名字符串的原始字节形态 |

运行方式（无需安装，缓存到 uv 目录、不污染项目）：

```
uv run --no-project --python 3.12 --with capstone --with pefile python tools/<script>.py <args>
```

## 文件与备份

- 修复工具：`padfix.py`
- 逆向文档：`REVERSE_ENGINEERING.md`
- 分析脚本：`tools/`（6 个，见上表）
- 首次 `padfix fix` 会自动备份原始 DLL 到 `MiSmartShareDLL.dll.dshbak`；`padfix undo` 用它还原。
- 仓库内**不包含**任何小米专有二进制文件，仅含本工具脚本、分析脚本与文档。

## 许可

[MIT](LICENSE)。本工具用于修复本机上的兼容性误报，使用者需自行承担修改系统程序的风险；
修改前会自动备份，可随时 `undo` 还原。

## 免责

本项目为独立的技术修复工具，与小米公司无隶属或官方关系。Xiaomi、HyperConnect 等为
其各自所有者商标。请遵守小米电脑管家的最终用户许可协议。
