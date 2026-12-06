import sys, os, re
d = sys.argv[1]
pat = re.compile(rb'exceptionToast')
for name in sorted(os.listdir(d)):
    p = os.path.join(d, name)
    if not os.path.isfile(p) or not name.lower().endswith(('.dll', '.exe')):
        continue
    data = open(p, 'rb').read()
    for enc in ('ascii', 'utf-16-le'):
        hits = [m.start() for m in pat.finditer(data)]
        if enc == 'utf-16-le':
            hits = [m.start() for m in re.finditer(re.escape('exceptionToast'.encode('utf-16-le')), data)]
        for i in hits:
            ctx = data[max(0, i - 40):i + 34]
            print(f'{name:28s} {enc:9s} @{i:#x}  {ctx!r}')
