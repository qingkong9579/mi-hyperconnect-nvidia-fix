"""Scan .text for: mov edx, <code> ... call qword ptr [rax + 0xa0] within 48 bytes."""
import sys, struct
import pefile
from capstone import Cs, CS_ARCH_X86, CS_MODE_64

path = sys.argv[1]
codes = [int(c, 0) for c in sys.argv[2:]] or [3]
data = open(path, 'rb').read()
pe = pefile.PE(data=data, fast_load=True)
base = pe.OPTIONAL_HEADER.ImageBase
text = next(s for s in pe.sections if s.Name.startswith(b'.text'))
code = data[text.PointerToRawData:text.PointerToRawData + text.SizeOfRawData]
tva = text.VirtualAddress
pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_EXCEPTION']])
funcs = sorted((e.struct.BeginAddress, e.struct.EndAddress) for e in pe.DIRECTORY_ENTRY_EXCEPTION)
begins = [f[0] for f in funcs]
def func_of(rva):
    import bisect
    k = bisect.bisect_right(begins, rva) - 1
    if 0 <= k and funcs[k][0] <= rva < funcs[k][1]:
        return funcs[k]
for c in codes:
    pat = struct.pack('<I', c)
    needle = b'\x83\xfa' + pat if False else struct.pack('<BI', 0xBA, c)  # mov edx, imm32
    print(f'--- code {c}')
    i = 0
    while True:
        i = code.find(needle, i)
        if i < 0: break
        # look for call qword ptr [reg+0xa0] (ff 9x a0 00 00 00) within next 48 bytes
        j = -1
        for k in range(i, min(i + 48, len(code) - 6)):
            if code[k] == 0xFF and (code[k + 1] & 0xF8) == 0x90 and struct.unpack_from('<I', code, k + 2)[0] == 0xa0:
                j = k; break
        if j >= 0:
            rva = tva + i
            f = func_of(rva)
            print(f'  mov edx,{c} @ {rva:#x} -> call @ {tva+j:#x}  func {f[0]:#x}-{f[1]:#x}' if f else f'  @ {rva:#x} (no func)')
        i += 1
