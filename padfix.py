r"""
padfix —— 小米电脑管家「扩展屏幕/镜像」在 NVIDIA 台式机上的修复工具（纯标准库）

背景
----
MiSmartShareDLL.dll 的 PadCooperationV20::HandleDropToPadRequest 里有个守卫：
只要显示器设备路径含 "NVIDIA" 就抛 exception 3，也就是那个误导弹窗
「无法连接到平板，请修改显卡设置」。纯独显（无核显）的 NVIDIA 台式机必然命中，
于是流程 80ms 内直接失败。这个判断对这类机器是反的。

修复
----
把守卫那条条件跳转改成同目标的无条件跳转，跳过「抛错」代码块；
后面的驱动注册与状态检查全部保留（真失败仍会如实报错）。

定位方式（不写死偏移，升级后地址漂移也能重新找到）
------------------------------------------------
1. 字节搜索 `mov edx, 3`（ba 03 00 00 00）
2. 其后 16 字节内出现 `call qword ptr [reg+0xa0]`（ff 9x a0 00 00 00）
   -> 这一对是唯一的「抛 exception 3」代码块
3. 该块前面最近的一条跳转指令就是守卫
4. 改写其操作码为无条件 jmp，长度与目标保持不变
   短跳 74/75 -> EB；近跳 0F 84/0F 85 -> E9(位移+1) + 90
定位不到时报错并**拒绝修改**，不会乱改文件。

占用处理
--------
MiSmartShareHost.exe 会被服务和主程序自动重启，只杀它没用。
因此写入失败时按顺序：停止相关服务 -> 杀掉会重启它的进程 -> 重试写入 ->
最后把服务恢复原状。实在拿不到写句柄时可用 --reboot 改为「开机时替换」。

用法
----
    padfix            查看状态
    padfix fix        修复（自动 UAC 提权、自动处理占用、自动备份、自动重启管家）
    padfix undo       还原为小米原始行为
    padfix fix --reboot   文件被死锁时，改为下次开机前替换
"""

import os
import sys
import csv
import time
import glob
import shutil
import struct
import ctypes
import argparse
import subprocess

SUBDIR = os.path.join("MiSmartShare", "MiSmartShareDLL.dll")
EXE_NAME = "XiaomiPCManager.exe"
MOV_EDX3 = b"\xba\x03\x00\x00\x00"
SHORT_JCC = set(range(0x70, 0x80))
NEAR_JCC_2ND = set(range(0x80, 0x90))
GENERIC_WRITE, FILE_SHARE_ALL, OPEN_EXISTING = 0x40000000, 0x00000007, 3

# 会重启 MiSmartShareHost 的东西，写盘前必须先按住
SERVICES = ["XiaomiService", "MiService", "MiPlayCastService"]
RESPAWNERS = ["XiaomiPCManager.exe", "MiSmartShareHost.exe", "MiSmartShareHandoff.exe",
              "XiaomiClipboard.exe", "MiPCAudio.exe", "distfile.exe"]

ERRMAP = {5: ("权限", "需要管理员权限（Program Files 受保护）"),
          32: ("占用", "DLL 被运行中的进程占用"),
          33: ("占用", "DLL 文件区域被锁定")}


def find_dll():
    root = r"C:\Program Files\MI\XiaomiPCManager"
    cands = sorted(glob.glob(os.path.join(root, "*", SUBDIR)),
                   key=os.path.getmtime, reverse=True)
    return cands[0] if cands else None


# ---------------------------------------------------------------- locating

def is_call_a0(code, i):
    return (i + 6 <= len(code) and code[i] == 0xFF and (code[i + 1] & 0xF8) == 0x90
            and struct.unpack_from("<I", code, i + 2)[0] == 0xA0)


def find_emit3(code):
    i = 0
    while True:
        i = code.find(MOV_EDX3, i)
        if i < 0:
            return None, None
        j = code.find(b"\xff", i + 5, i + 5 + 16)
        while j >= 0:
            if is_call_a0(code, j):
                return i, j
            j = code.find(b"\xff", j + 1, i + 5 + 16)
        i += 1


def find_guard(code, mov_off):
    for k in range(mov_off - 1, max(0, mov_off - 32) - 1, -1):
        b = code[k]
        if b in SHORT_JCC or b == 0xEB:
            return k, 2
        if b == 0xE9:
            return k, 5
        if b == 0x0F and k + 1 < len(code) and code[k + 1] in NEAR_JCC_2ND:
            return k, 6
    return None, None


def analyze(path):
    raw = open(path, "rb").read()
    mov_off, call_off = find_emit3(raw)
    if mov_off is None:
        return {"found": False, "why": "没找到「抛 exception 3」代码块（版本结构可能已变）"}
    off, size = find_guard(raw, mov_off)
    if off is None:
        return {"found": False, "why": "没找到守卫跳转指令"}
    op = raw[off]
    return {"found": True, "off": off, "size": size, "op": op, "mov": mov_off,
            "patched": op in (0xEB, 0xE9)}


def build_patched(raw, info):
    off, size, op = info["off"], info["size"], info["op"]
    buf = bytearray(raw)
    if op in (0x74, 0x75) and size == 2:
        buf[off] = 0xEB
    elif op == 0x0F and size == 6:
        disp = struct.unpack_from("<i", raw, off + 2)[0]
        buf[off:off + 5] = b"\xe9" + struct.pack("<i", disp + 1)
        buf[off + 5] = 0x90
    else:
        return None, off, op
    return buf, off, op


# ---------------------------------------------------------------- environment

def admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def write_probe(path):
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = ctypes.c_void_p
    h = k32.CreateFileW(path, GENERIC_WRITE, FILE_SHARE_ALL, None, OPEN_EXISTING, 0, None)
    if h is None or h == ctypes.c_void_p(-1).value:
        c = k32.GetLastError()
        kind, msg = ERRMAP.get(c, ("其他", "Win32 错误 %d" % c))
        return (kind, msg, c)
    k32.CloseHandle(h)
    return None


def holders(dll):
    base = os.path.basename(dll).lower()
    try:
        r = subprocess.run(["tasklist", "/M", "/FO", "CSV", "/NH"],
                           capture_output=True, text=True, timeout=60)
    except Exception:
        return None
    if r.returncode != 0 or not r.stdout.strip():
        return None
    return [(row[0], row[1]) for row in csv.reader(r.stdout.splitlines())
            if len(row) >= 3 and row[2] and base in row[2].lower()]


def _quiet(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except Exception:
        return None


def stop_and_release(dll, log):
    """Stop the services/parents that respawn the holder, then kill the holder itself."""
    stopped = []
    for s in SERVICES:
        r = _quiet(["net", "stop", s])
        if r is not None and r.returncode == 0:
            stopped.append(s)
            log("   已停止服务 %s" % s)
    for name in RESPAWNERS:
        r = _quiet(["taskkill", "/IM", name, "/F"])
        if r is not None and r.returncode == 0:
            log("   已结束进程 %s" % name)
    hs = holders(dll) or []
    for name, pid in hs:
        _quiet(["taskkill", "/PID", pid, "/F"])
        log("   已结束占用进程 %s(%s)" % (name, pid))
    return stopped


def start_services(stopped, log):
    for s in reversed(stopped):
        if _quiet(["net", "start", s]) is not None:
            log("   已恢复服务 %s" % s)


def start_manager(dll):
    # dll = ...\6.0.2.30\MiSmartShare\MiSmartShareDLL.dll  ->  exe = ...\6.0.2.30\XiaomiPCManager.exe
    exe = os.path.join(os.path.dirname(os.path.dirname(dll)), EXE_NAME)
    if os.path.exists(exe):
        try:
            subprocess.Popen([exe])
            return "已重新启动小米电脑管家"
        except Exception as e:
            return "启动管家失败: %s" % e
    return "未找到 %s，请手动启动小米电脑管家" % exe


def schedule_reboot_replace(dll, data, log):
    """Last resort: let Windows swap the file during next boot, before services start."""
    tmp = os.path.join(os.environ.get("TEMP", "."), "padfix_pending.dll")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    MOVEFILE_REPLACE_EXISTING, MOVEFILE_DELAY_UNTIL_REBOOT = 0x1, 0x4
    ok = ctypes.windll.kernel32.MoveFileExW(tmp, dll,
                                            MOVEFILE_REPLACE_EXISTING | MOVEFILE_DELAY_UNTIL_REBOOT)
    if ok:
        log("已安排「下次开机时替换」：重启电脑后自动生效（无需再做任何操作）。")
        return True
    log("安排开机替换失败（winerror=%d）。" % ctypes.windll.kernel32.GetLastError())
    return False


def atomic_write(path, data, log, reboot=False):
    # fast path: nobody holds it
    try:
        with open(path, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return True
    except PermissionError:
        pass

    log("文件被占用，正在停止相关服务与进程 ...")
    stopped = stop_and_release(path, log)
    ok = False
    try:
        for _ in range(15):
            time.sleep(0.4)
            try:
                with open(path, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                ok = True
                break
            except PermissionError:
                continue
        if not ok and reboot:
            ok = schedule_reboot_replace(path, data, log)
        elif not ok:
            log("仍无法写入：该 DLL 被顽固占用。可加 --reboot 改为「下次开机时替换」。")
    finally:
        start_services(stopped, log)
    return ok


# ---------------------------------------------------------------- actions

def do_patch(path, log, reboot=False):
    info = analyze(path)
    if not info["found"]:
        log("无法定位守卫：%s\n未做任何修改。" % info["why"])
        return False
    if info["patched"]:
        log("已经是修复状态，无需重复操作。")
        return True
    raw = open(path, "rb").read()
    buf, off, op = build_patched(raw, info)
    if buf is None:
        log("守卫指令格式意外（op=%#x size=%d），未做任何修改。" % (op, info["size"]))
        return False
    bak = path + ".dshbak"
    if not os.path.exists(bak):
        shutil.copy2(path, bak)
        log("已备份原始文件：%s" % bak)
    if not atomic_write(path, bytes(buf), log, reboot):
        log("修复未完成，文件保持原样。")
        return False
    log("修复完成：守卫 %#x -> jmp（偏移 %#x）%s"
        % (op, off, "" if analyze(path)["patched"] else "（将在重启后生效）"))
    return True


def do_undo(path, log, reboot=False):
    info = analyze(path)
    if info["found"] and not info["patched"]:
        log("本来就是小米原始状态，无需还原。")
        return True
    bak = path + ".dshbak"
    if not os.path.exists(bak):
        log("找不到备份 %s，无法还原。" % bak)
        return False
    if not atomic_write(path, open(bak, "rb").read(), log, reboot):
        log("还原未完成，文件保持原样。")
        return False
    log("已还原为小米原始行为（弹窗会回来）。")
    return True


def run(mode, dll, log, reboot=False):
    if not os.path.exists(dll):
        log("找不到文件：%s" % dll)
        return 2
    info = analyze(dll)
    if mode == "check":
        if not info["found"]:
            log("状态：无法定位守卫（%s）" % info["why"])
        elif info["patched"]:
            log("状态：[已修复] 扩展屏幕/镜像可正常使用")
        else:
            log("状态：[未修复] NVIDIA 台式机点「扩展屏幕」会弹「请修改显卡设置」")
            log("      执行 padfix fix 即可修复")
        log("文件：%s" % dll)
        p = write_probe(dll)
        log("可写：%s" % ("是" if p is None else "否（%s）" % p[1]))
        hs = holders(dll)
        if hs:
            log("占用者：%s" % ", ".join("%s(%s)" % h for h in hs))
        log("备份：%s" % ("有（padfix undo 可还原）" if os.path.exists(dll + ".dshbak") else "无"))
        return 0

    ok = do_patch(dll, log, reboot) if mode == "fix" else do_undo(dll, log, reboot)
    if ok and not reboot:
        exe = os.path.join(os.path.dirname(os.path.dirname(dll)), EXE_NAME)
        if os.path.exists(exe):
            log(start_manager(dll))
    return 0 if ok else 3


def elevate(mode, dll, reboot):
    logp = os.path.join(os.environ.get("TEMP", "."), "padfix.log")
    done = logp + ".done"
    for f in (logp, done):
        try:
            os.remove(f)
        except OSError:
            pass
    script = os.path.abspath(__file__)
    extra = ' --reboot' if reboot else ''
    params = '"%s" %s --dll "%s"%s --child --log "%s"' % (script, mode, dll, extra, logp)
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 0)
    if r <= 32:
        print("提权被取消或失败。")
        return 3
    print("正在以管理员权限执行，请在 UAC 对话框点「是」，然后稍等 ...")
    t0 = time.time()
    while not os.path.exists(done):
        if time.time() - t0 > 240:
            print("等待超时。")
            return 4
        time.sleep(0.3)
    code = int(open(done).read().strip() or 0)
    if os.path.exists(logp):
        print(open(logp, encoding="utf-8").read())
    return code


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("mode", nargs="?", default="check", choices=["check", "fix", "undo"])
    ap.add_argument("--dll")
    ap.add_argument("--reboot", action="store_true", help="写不进去时改为下次开机替换")
    ap.add_argument("--child", action="store_true")
    ap.add_argument("--log")
    a = ap.parse_args()

    dll = a.dll or find_dll()
    if not dll:
        print("没找到小米电脑管家（默认路径 C:\\Program Files\\MI\\XiaomiPCManager）。")
        print("用 --dll 指定 MiSmartShareDLL.dll 的完整路径。")
        sys.exit(2)

    if a.child:
        buf = []
        code = run(a.mode, dll, buf.append, a.reboot)
        with open(a.log, "w", encoding="utf-8") as f:
            f.write("\n".join(buf))
        open(a.log + ".done", "w").write(str(code))
        sys.exit(code)

    if a.mode in ("fix", "undo") and not admin():
        info = analyze(dll)
        already = (info["found"] and
                   (info["patched"] if a.mode == "fix" else not info["patched"]))
        if already:
            print("已经是目标状态，无需操作。")
            sys.exit(0)
        sys.exit(elevate(a.mode, dll, a.reboot))
    sys.exit(run(a.mode, dll, print, a.reboot))


if __name__ == "__main__":
    main()
