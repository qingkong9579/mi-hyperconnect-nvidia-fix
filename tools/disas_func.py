"""Disassemble a function by RVA range. Usage: disas_func.py <pe> <start_rva> <end_rva> [maxins]"""
import sys
import pefile
from capstone import Cs, CS_ARCH_X86, CS_MODE_64

path, s, e = sys.argv[1], int(sys.argv[2], 0), int(sys.argv[3], 0)
maxins = int(sys.argv[4], 0) if len(sys.argv) > 4 else 100000
data = open(path, 'rb').read()
pe = pefile.PE(data=data, fast_load=True)
base = pe.OPTIONAL_HEADER.ImageBase
secs = [(s.Name.rstrip(b'\0').decode(errors='replace'), s.VirtualAddress, s.Misc_VirtualSize, s.PointerToRawData, s.SizeOfRawData) for s in pe.sections]

def rva2off(rva):
    for n, va, vsz, raw, rsz in secs:
        if va <= rva < va + max(vsz, rsz):
            return raw + (rva - va)

md = Cs(CS_ARCH_X86, CS_MODE_64)
off = rva2off(s)
n = 0
for ins in md.disasm(data[off:off + (e - s)], base + s):
    line = f'0x{ins.address - base:x}:  {ins.mnemonic:8s} {ins.op_str}'
    # annotate rip-relative data references with the bytes they point at
    if 'rip' in ins.op_str and ins.mnemonic == 'lea':
        try:
            d = int(ins.op_str.split('[rip + ')[1].rstrip(']'), 16) if 'rip + ' in ins.op_str else -int(ins.op_str.split('[rip - ')[1].rstrip(']'), 16)
            tgt = ins.address + ins.size + d
            to = rva2off(tgt - base)
            raw = data[to:to + 64].split(b'\0')[0]
            if raw and all(32 <= c < 127 or c in (9, 10) for c in raw):
                line += f'    ; "{raw.decode()[:60]}"'
            else:
                line += f'    ; [0x{tgt - base:x}]'
        except Exception:
            pass
    print(line)
    n += 1
    if n >= maxins:
        break
