# 逆向思路与过程记录

本文完整记录本工具定位根因的逆向过程：用了哪些手段、每一步看到什么、**以及哪些结论中途被推翻**。
排查不是一条直线，本文如实保留弯路，便于他人复现或质疑。

---

## 0. 目标与约束

**目标**：搞清「点扩展屏幕后约 80ms 就弹『无法连接到平板，请修改显卡设置』」到底由谁、依据什么判定产生，
并给出可落地的最小修复。

**约束**：

- 弹窗文案在 .NET 主程序里，但 .NET 只是**翻译层**（错误码 → 文案），真正判定在原生模块；
- 会话**无管理员权限**（写 Program Files、装卸驱动均需提权）；
- 只能**只读分析**小米的专有二进制，不得破坏性修改；
- 机器上无现成反汇编器（无 Ghidra / IDA / radare2），需自行搭建工具链。

---

## 1. 从文案定位到翻译层

先在整个安装目录里搜弹窗文案「无法连接到平板」。注意 .NET 资源是 UTF-8 存储、原生模块多为 UTF-16，
所以用 Latin-1（codepage 28591）把字节读成字符串后同时搜两种编码，一次覆盖：

| 命中文件 | 编码 | 说明 |
|---|---|---|
| `XiaomiPCManager.dll` | UTF-8 | 唯一命中，即 .NET 主程序 |

由此确认文案来自 `XiaomiPCManager2.Resources.Strings.resx` 的
`PadCooperation_TitleNeedModifySetting` / `PadCooperation_DesNeedModifySetting`。

**工具链搭建**：机器上配置的 NuGet 镜像 `nuget.cdn.azure.cn` 已失效（DNS 解析不到），
`dotnet tool install -g ilspycmd` 失败，且 `--add-source` 绕不过用户级配置。
改为手动下载 nupkg：发现同族的 `nuget.azure.cn` 其实可解析，
从它的 `v3-flatcontainer` 取到 `ilspycmd` 主包 + `ilspycmd.win-x64` 运行时包（自带全部依赖），
解压后 `tools/any/win-x64/ilspycmd.exe` 直接可用。全程未改动任何 NuGet 配置。

反编译结果：626 个 `.cs` 文件。

## 2. 读通翻译层，确认它不产生错误码

`PadCooperationFailureNotificationPolicy.GetPresentation(int exceptionCode)` 就是一张码→文案表：
`3 → 请修改显卡设置`、`12 → Intel显卡被禁用`、`13 → AMD显卡被禁用`。

调用方 `PadDeviceViewModel.OnPadCooperationStateChanged` 只是把 `change.ExceptionCode` 塞进去。
而 `ExceptionCode` 的来源在 `SmartShareService.cs:2224`：

```csharp
PadCooperationRuntimeState.Failed, ..., parameters.TryGetProperty("exception", out var value4) ? ReadInt32(value4) : 0
```

即原生服务通过 RPC 事件 `coop.exceptionToast` 推上来的 `{"exception": N}`。

**结论**：改 .NET 侧文案毫无意义，判定在原生层。

## 3. 设备与驱动状态核查（此处开始踩坑）

用 `pnputil /enum-drivers`、`/enum-devices` 加注册表 `Enum\ROOT`、`Enum\Xiaomi` 交叉核对，看到：

- 驱动库里有小米的 `virtualdisplaydriver.inf`（`oem215.inf`）、`virtualaudio.inf`、`virtualhid.inf`、`virtualcamera.inf`、`xiaomibusenumerator.inf`；
- `Xiaomi Bus Enumerator` 根设备**已启动**，其下只有 `VirtualHID(&02)` 与 `VirtualCamera(&04)` 两个子设备；
- 另有三个**第三方**虚拟显示器在跑：Oray（向日葵）、Zako、GameViewer（网易UU）；
- 一个残留坏设备 `ROOT\DISPLAY\0000`，硬件 ID `ROOT\iddsampledriver`，问题码 28（未安装驱动）。

**当时的推断**：三者必须同时存在，`VirtualAudio` 缺失即根因。
**验证驱动包本身**：`Get-AuthenticodeSignature` 为 Valid（微软 WHQL），
驱动库里的 inf 与安装包里的 inf **哈希完全相同** → 包是好的，"重装驱动包"无意义。

**第一次修复尝试（失败）**：提权后停管家进程、`pnputil /add-driver VirtualAudio.inf /install`
→ 返回「已成功添加驱动程序包。(系统中已存在)」，再查设备**依然不存在**，`/scan-devices` 也无变化。

**同时纠正两处自己的错误**：

1. 我曾建议运行 `FixServiceTool.exe`「修复工具」。读它的导入表后发现它只会按名字修 Windows 服务
   （`OpenServiceW` / `ChangeServiceConfigW` / `StartServiceW`，参数 `--service_name`），
   **不装驱动、碰不到虚拟设备**，与故障无关。
2. 我曾断言虚拟显示器缺失是故障证据。读 `VirtualDisplay.dll` 后发现它导出 `GetIddApiInstance`、
   导入 `SwDeviceCreate` / `SwDeviceClose`（`api-ms-win-devices-swdevice-l1-1-0.dll`），
   即虚拟显示器是**运行时动态创建**的，空闲时不存在**属正常**。

## 4. 找到真正的业务日志

`C:\ProgramData\MI\AIoT\Log\smart_share_log.txt`（当日 857 处命中）才是 MiSmartShare 的业务日志。
按失败时刻取原始时间线：

```
15:46:02.917 ERROR pad_cooperation_v20.cpp 107: HandleDropToPadRequest device id = A61C7E90, project status = 1
15:46:02.961 DEBUG pad_display_guard.cpp 172: context=pad_coop_v20.monitor_count hardware_category=monitor counted_by_original_rule=1
15:46:02.975 INFO  pad_display_guard.cpp 177: original_count=1 effective_count=1 scan_succeeded=1 reason=original_rule_passed elapsed_ms=31
15:46:02.996 (上层收到 coop.exceptionToast exception=3)
```

**关键量化**：从请求到报错只有 **80ms**，其中显示器计数检查就占 31ms。
这意味着它**根本没去连平板、没创建虚拟显示器、没碰编码器**——是在一个同步前置检查上被直接拒绝。
（此前所有关于驱动/设备/编码器的怀疑，到这里全部失效。）

## 5. 二进制静态分析：搭最小工具链

无现成反汇编器，用 `uv run --with capstone --with pefile` 临时拉环境（缓存到 uv 目录，不污染项目），
写四个一次性分析脚本：

| 脚本 | 作用 |
|---|---|
| `funcs16.py` | 全模块扫描 RIP 相对 `lea`，把对指定字符串（ASCII/UTF-16 都搜）的引用**按所在函数分组** |
| `disas_func.py` | 按 RVA 区间反汇编，并把 `lea ...[rip+disp]` 指向的数据解码成字符串附在行尾 |
| `scan_exc.py` | 找「`mov edx, <code>` 之后不远处有 `call [reg+0xa0]`」的发射点 |
| `iat.py` | 把 `call qword ptr [rip+X]` 解析成具体导入 API 名 |

函数边界用 PE 的**异常目录**（`IMAGE_DIRECTORY_ENTRY_EXCEPTION` 的 `BeginAddress/EndAddress`）二分定位，
这是 MSVC x64 一定有的信息，比猜函数起点可靠。

### 5.1 先误入歧途：`RegDriver`

`funcs16.py` 定位到 `PadCooperationV20::RegDriver`（`0x3b64d0`），读出它的结构：

```
hid     = RegisterDriver(2)
audio   = RegisterDriver(1)
display = RegisterDriver(3)
if (hid && audio && display) → 投递事件 15（成功）
else                        → 投递事件 16（失败）
```

`RegisterDriver(type)`（`0x459c70`）内部：取设备 ID → 查设备接口 → `CreateFile` 打开。
`GetDriverName`（`0x45a570`）按 type 返回 UTF-16 设备 ID。

**踩坑**：解码这些 UTF-16 字符串时，第一次把 `r8d` 当成**字节数**用，结果全部截断
（`Xiaomi\V`、`Xiaomi\Vir`）。实际它是**字符数**，改为 `ln * 2` 才正确：

| type | 设备 ID |
|---|---|
| 1 | `{B95B7C50-6A01-11d2-B841-00C04FAD5181}\XiaomiEcIo` |
| 2 | `Xiaomi\VirtualHID` |
| 3 | `Xiaomi\VirtualDisplayDriver` |
| 4 | `Xiaomi\VirtualAudio` |
| 5 | `Xiaomi\VirtualCamera` |

查接口的 GUID 为 `188481b1-af98-4c9f-9c65-4d54b1a29585`（IddCx 间接显示接口类）。

**为什么这条路仍是弯路**：`RegDriver` 在状态机里执行，而 80ms 的时间线显示流程**根本没走到状态机**。
它检查的 audio/hid/display 与本次秒败无关。真正相关的只有 `monitor_count` 和 NVIDIA 检查。

### 5.2 决定性一步：`HandleDropToPadRequest`

用日志里的字符串 `HandleDropToPadRequest device id = ` 反查，定位到函数 `0x3af550`（1439 字节）。
反汇编后判定链完整浮现：

```
0x3af744  lea rdx, "Intel" (len 5)  → 检查 → 命中则 mov edx,0xc (12) 发射
0x3af7fa  lea rdx, "AMD"   (len 3)  → 检查 → 命中则 mov edx,0xd (13) 发射
0x3af88d  lea "pad_coop_v20.monitor_count" → 显示器计数守卫
          cmp eax,1 / jle → 数量 > 1 则 mov edx,1 发射
0x3af95f  lea r9, "NVIDIA" (len 6)  ← 遍历每个显示器的设备路径
0x3af96d  call 字符串查找
0x3af982  setne r15b               ← 找到 → r15b = 1
0x3af9e2  test r15b, r15b
0x3af9e5  je   0x3afa00            ← 没找到 → 走正常流程
0x3af9ed  mov  edx, 3              ← 找到 → 抛 exception 3（就是你看到的弹窗）
0x3af9f5  call qword ptr [rax + 0xa0]
0x3afa00  （正常流程继续）
```

**根因**：它遍历所有显示器的设备路径，只要**任一路径含 `NVIDIA`** 就抛 exception 3。
这个检查是为「核显内屏 + 独显直连」的笔记本写的（期望内屏挂在核显上）；
纯 NVIDIA 独显台式机所有输出必然挂在 `PCI\VEN_10DE...` 路径上，**永远命中 → 永远秒败**。

同时看到 `Intel`/`AMD` 分支抛的是 12/13（对应文案「Intel显卡被禁用」「AMD显卡被禁用」），
与弹窗文案表完全对上，进一步印证这就是那条判定链。

## 6. 补丁点安全性论证

改动前必须证明三点，否则宁可不动：

1. **改的是跳转、不是逻辑**：`0x3af9e5` 处是短跳转 `je`，字节 `74 19`（**不是**长跳转 `0F 84 15 00 00 00`）。
   所以最小改动是**只改 1 字节** `0x74 → 0xEB`，位移 `19` 不动，跳转目标仍是 `0x3afa00`，长度不变。
2. **没有别的分支跳进被跳过的块**：对 `.text` 全量线性解码，收集所有跳转目标，
   落在 `[0x3af9e7, 0x3afa00)` 的数量 = **0**。
3. **特征唯一、不越界**：全模块「`mov edx,3` + 其后 16 字节内 `call [reg+0xa0]`」的发射块
   只找到 **1 处**（`0x3aeded`），且落在 `.text`（`0x400–0x636a00`）内。

**踩坑**：第 2、3 项的第一次扫描结果自相矛盾——明明十六进制里看得到 `ba 03 00 00 00`，
脚本却报「没有发射点」。原因是 ModRM 掩码写错：`(modrm & 0xC7) != 0x90`
（`0x90 & 0xC7 = 0x80`，永远不等于 `0x90`），导致所有 `call [reg+0xa0]` 都被判为不匹配。
修正为 `(modrm & 0xF8) == 0x90`（`FF /2` + mod=10 disp32）后，三项校验全部通过，
且工具自动推导出的偏移 `0x3aede5` 与手工分析结果**完全一致**——互为验证。

## 7. 落地：为什么不能「一针下去立刻生效」

写入 `Program Files` 下的 DLL 时会遇到 `ERROR_SHARING_VIOLATION (32)`：
`MiSmartShareHost.exe` 被服务和主程序**自动重启**，只杀它没用。
正确顺序是：**停服务 → 杀进程 → 重试写入 → 恢复服务 → 重启主程序**。

另外 Windows 对两种完全不同的故障抛同一个 Python `PermissionError`，
所以工具改为**直接问 Win32 拿错误码**（`CreateFileW` 探测 + `GetLastError`），
并用 `tasklist /M` 列出**具体哪个进程加载了该 DLL**，而不是笼统报"权限不足"：

| winerror | 含义 | 处置 |
|---|---|---|
| 5 | 权限不足（Program Files 受保护） | 提权（自动弹 UAC） |
| 32 | 文件被进程映射占用 | 停服务 + 杀占用进程后重试 |
| 33 | 区域被锁定 | 同上 |

写入采用「先直接尝试，失败才解锁重试」，避免门控与终止异步性抢跑。
兜底：`--reboot` 用 `MoveFileEx(..., DELAY_UNTIL_REBOOT)` 安排下次开机前替换。

**踩坑**：`start_manager` 拼可执行文件路径时多退了一层目录
（`dirname(dirname(dirname(dll)))`），指向了不含版本号的目录，导致修完不弹 UAC 也不启动管家；
另外 `run()` 里判断"是否该重启"的条件写成 `basename(...) == "XiaomiPCManager"`，
而版本目录名是 `6.0.2.30`，永远不成立。两处均已修正为「退两层到版本目录 + 判断 exe 是否存在」。

**踩坑**：文档字符串里的 Windows 路径含 `\M`，Python 报 `SyntaxWarning: invalid escape sequence`，
改为原始字符串 `r"""`；状态文案里的 emoji 在 GBK 控制台抛 `UnicodeEncodeError`，
改为 `[已修复]` / `[未修复]` 并 `sys.stdout.reconfigure(encoding="utf-8", errors="replace")`。

## 8. 发布环节的意外

`git commit -S` 签名成功（gpg-agent 可用，GitHub 侧 `verified=true`）。
但 `git push` 连续被重置：`Recv failure: Connection was reset` /
`schannel: failed to receive handshake` / `Failed to connect to github.com:443`。
同时 `curl https://github.com` 返回 200、`gh api` 也通——说明**不是网络整体不通，
而是 git 的 schannel TLS 握手在该端点被掐**。
最终用 `http.version=HTTP/1.1` + `http.postBuffer` 降级重试，第 1 次即推送成功。

排查手法：`env | grep -i proxy` 确认无代理、探测常见本地代理端口（7890/10808/…）均无监听、
`curl -o /dev/null -w %{http_code}` 分别测 `api.github.com` 与 `github.com`、
`ssh -p 443 -T git@ssh.github.com` 测 SSH over 443（返回 Permission denied，因该 key 未加到仓库账号）。

---

## 9. 被推翻的结论清单（诚实记录）

| # | 中途结论 | 推翻依据 |
|---|---|---|
| 1 | 「CPU 是 KF 无核显，所以这功能在这台机器上无解」 | 编码器支持 NVENC；真正拦截点是 NVIDIA 路径检查，与有无核显无关 |
| 2 | 「`Xiaomi\VirtualAudio` 设备缺失是根因」 | 提权重装该驱动返回「系统中已存在」、设备仍不出现；且 80ms 时间线证明流程没走到这里 |
| 3 | 「空闲时虚拟显示器设备不存在 = 驱动没装上」 | `VirtualDisplay.dll` 用 `SwDeviceCreate` 运行时创建，空闲不存在属正常 |
| 4 | 「`ROOT\DISPLAY\0000` 坏设备占实例号导致失败」 | 它是旧版 `iddsampledriver` 残留，与小米创建流程无关 |
| 5 | 「`FixServiceTool.exe` 是修复工具，可用来重装」 | 其导入表只有服务操作 API，参数是 `--service_name`，不装驱动 |
| 6 | 「禁用向日葵/Zako/网易UU 三个第三方虚拟屏可解决」 | 禁用后行为完全不变，仍卡在同一行 |
| 7 | 「`Virtual HID` 处于『已断开』是异常信号」 | **用户纠正**：那是他自己关闭「与平板共享键鼠」的正常结果 |
| 8 | 「硬件编码器根本起不来、修不好」 | **用户实测**：补丁 + 几轮重试后扩展与镜像均可用；是慢，不是不可用 |

---

## 10. 复现要点

若要在别的机器上重做这套分析，最小步骤：

1. 在目标 DLL 所在目录里按 UTF-8/UTF-16 双编码搜弹窗文案，定位到翻译层；
2. 从翻译层拿到错误码常量（此处为 `3`），并顺藤摸到 RPC 事件名（`coop.exceptionToast`），确认原生才是源头；
3. 找到原生业务日志（此处 `C:\ProgramData\MI\AIoT\Log\smart_share_log.txt`），
   按失败时刻取**原始**时间线，用耗时量化出「同步检查」还是「远程交互」；
4. 用异常目录取函数边界，按字符串引用反查发射该错误码的函数（此处 `HandleDropToPadRequest`）；
5. 反汇编该函数，读判定链（注意 UTF-16 长度单位是**字符数**）；
6. 定位守卫跳转，确认其编码形式（短跳还是长跳）与最小改动方式；
7. 三项安全论证：无外部分支跳入被跳过块、特征唯一、落在代码段内；
8. 落地时按 winerror 区分权限与占用，写入顺序为「停服务 → 杀进程 → 重试 → 恢复服务」。

关键陷阱：**耗时量化**。80ms 这个量级本身就排除了所有需要网络往返的环节，
把注意力从"驱动/设备/编码器"拉回到"同步前置检查"，是本次排查的转折点。
