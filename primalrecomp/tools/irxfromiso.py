"""Cut Primal's IOP modules out of the disc image. They are plain IRX ELFs inside the raw data area (no file names).

    python -I tools/irxfromiso.py <image.iso> ../disc/irx [start_hex] [end_hex]
"""
import os, re, struct, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from irxextract import module_end, iopmod_name

start, end = [int(x, 16) for x in (sys.argv[3:5] or ('d00000', 'f00000'))]
with open(sys.argv[1], 'rb') as f:
    f.seek(start)
    d = f.read(end - start)
os.makedirs(sys.argv[2], exist_ok=True)
for mt in re.finditer(rb'\x7fELF', d):
    o = mt.start()
    if struct.unpack_from('<H', d, o + 16)[0] != 0xff80:
        continue
    m = d[o:o + module_end(d, o)]
    name, ver = iopmod_name(m)
    fn = re.sub(r'[^A-Z0-9_.-]', '_', (name or 'mod_%x' % (start + o)).upper()) + '.IRX'
    with open(os.path.join(sys.argv[2], fn), 'wb') as g:
        g.write(m)
    print('%08x lsn %d+%d %7d bytes  %-28s v%x.%02x' % (start + o, (start + o) // 2048, (start + o) % 2048, len(m), name, ver >> 8, ver & 255))
