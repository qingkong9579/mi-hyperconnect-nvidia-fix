"""Resolve IAT slots used by call [rip+X] at given call-site RVAs. Usage: iat.py <pe> <call_site_rva_hex> [...]"""
import sys, struct
import pefile
from capstone import Cs, CS_ARCH_X86, CS_MODE_64

path = sys.argv[1]
sites = [int(v, 0) for v in sys.argv[2:]]
data = open(path, 'rb').read()
pe = pefile.PE(data=data, fast_load=True)
base = pe.OPTIONAL_HEADER.ImageBase
text = next(s for s in pe.sections if s.Name.startswith(b'.text'))
code = data[text.PointerToRawData:text.PointerToRawData + text.SizeOfRawData]
tva = text.VirtualAddress
pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_IMPORT'], pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT']])
iat = {}
for d in getattr(pe, 'DIRECTORY_ENTRY_IMPORT', []):
    for i in d.imports:
        iat[i.address] = (d.dll.decode(), i.name.decode() if i.name else f'ord{i.ordinal}')
for d in getattr(pe, 'DIRECTORY_ENTRY_DELAY_IMPORT', []):
    for i in d.imports:
        iat.setdefault(i.address, (d.dll.decode(), '[delay] ' + (i.name.decode() if i.name else f'ord{i.ordinal}')))
md = Cs(CS_ARCH_X86, CS_MODE_64); md.detail = True
for s in sites:
    k = s - tva
    ins = next(md.disasm(code[k:k + 15], base + s, 1), None)
    desc = '?'
    if ins and 'rip' in ins.op_str:
        tgt = ins.address + ins.size + ins.disp
        desc = iat.get(tgt, f'{tgt - base:#x} (not IAT)')
    print(f'{s:#x}: {ins.mnemonic} {ins.op_str}  ->  {desc}')
