"""Map xrefs (RIP-relative lea) to ascii or utf-16 strings, grouped by enclosing function.
Usage: funcs16.py <pe> <str1> [str2 ...]"""
import sys, struct, bisect
import pefile
from capstone import Cs, CS_ARCH_X86, CS_MODE_64

path, needles = sys.argv[1], sys.argv[2:]
data = open(path, 'rb').read()
pe = pefile.PE(data=data, fast_load=True)
base = pe.OPTIONAL_HEADER.ImageBase
secs = [(s.VirtualAddress, s.Misc_VirtualSize, s.PointerToRawData, s.SizeOfRawData) for s in pe.sections]
text = next(s for s in pe.sections if s.Name.startswith(b'.text'))
code = data[text.PointerToRawData:text.PointerToRawData + text.SizeOfRawData]
tva = text.VirtualAddress

def off2rva(off):
    for va, vs, raw, rs in secs:
        if raw <= off < raw + rs:
            return va + (off - raw)

targets = {}
for nd in needles:
    for enc in ('ascii', 'utf-16-le'):
        b = nd.encode(enc)
        start = 0; n = 0
        while n < 6:
            i = data.find(b, start)
            if i < 0: break
            # require terminator to avoid substring hits
            term = b'\0' if enc == 'ascii' else b'\0\0'
            if data[i + len(b):i + len(b) + len(term)] == term:
                targets[base + off2rva(i)] = (nd, enc)
            start = i + 1; n += 1
        if any(v[0] == nd for v in targets.values()):
            pass
        else:
            print('NOT FOUND:', nd, enc)

pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_EXCEPTION']])
funcs = sorted((e.struct.BeginAddress, e.struct.EndAddress) for e in pe.DIRECTORY_ENTRY_EXCEPTION)
begins = [f[0] for f in funcs]
def func_of(rva):
    k = bisect.bisect_right(begins, rva) - 1
    if k >= 0 and funcs[k][0] <= rva < funcs[k][1]:
        return funcs[k]

xrefs = {}
for k in range(len(code) - 7):
    if code[k] in (0x48, 0x4C) and code[k + 1] == 0x8D and (code[k + 2] & 0xC7) == 0x05:
        disp = struct.unpack_from('<i', code, k + 3)[0]
        t = base + tva + k + 7 + disp
        if t in targets:
            xrefs.setdefault(tva + k, targets[t])
byfunc = {}
for rva, s in xrefs.items():
    byfunc.setdefault(func_of(rva), []).append((rva, s))
for f, lst in sorted(byfunc.items(), key=lambda kv: (kv[0] or (0, 0))[0]):
    print(f'\nFUNC {f[0]:#x}-{f[1]:#x} (size {f[1]-f[0]})' if f else '\nFUNC ?')
    for rva, s in lst:
        print(f'   {rva:#x}: [{s[1]}] {s[0]}')
