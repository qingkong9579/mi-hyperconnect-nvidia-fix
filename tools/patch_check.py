"""Verify + apply the NVIDIA-guard bypass in MiSmartShareDLL.dll.
The check sets r15b=1 when a display path contains "NVIDIA"; the je at rva 0x3af9e5
then falls through to an emit block that raises exception 3 (= "请修改显卡设置" popup).
We turn that je into an unconditional jmp to the continue path (rva 0x3afa00), so the
emit block is always skipped and screen extension proceeds even on NVIDIA machines.
"""
import sys, struct
import pefile
from capstone import Cs, CS_ARCH_X86, CS_MODE_64

path = sys.argv[1]
data = open(path, 'rb').read()
pe = pefile.PE(data=data, fast_load=True)
base = pe.OPTIONAL_HEADER.ImageBase
text = next(s for s in pe.sections if s.Name.startswith(b'.text'))
code = data[text.PointerToRawData:text.PointerToRawData + text.SizeOfRawData]
tva = text.VirtualAddress

BLOCK_LO = 0x3af9e7
BLOCK_HI = 0x3afa00
PATCH_RVA = 0x3af9e5
off = PATCH_RVA - tva + text.PointerToRawData

md = Cs(CS_ARCH_X86, CS_MODE_64)
md.detail = True

# (1) any branch whose target lands inside the bypassed block?
inside = []
for ins in md.disasm(code, base + tva):
    if ins.mnemonic in ('jmp', 'je', 'jne', 'jg', 'jge', 'jl', 'jle', 'ja', 'jae', 'jb', 'jbe', 'jrcxz'):
        rva = ins.address - base
        if BLOCK_LO <= rva < BLOCK_HI:
            inside.append((hex(rva), ins.mnemonic, ins.op_str))
print('branches into bypassed block:', inside if inside else 'NONE')

# (2) confirm the patch byte is the je (0x74)
print('patch byte at rva %#x (file %#x): %#04x' % (PATCH_RVA, off, data[off]))
