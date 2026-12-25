"""Function starts the recompiler cannot see: callbacks passed as code constants (lui + addiu/ori) or listed in data.

A candidate must follow the end of a function (jr ra / j / jr + delay slot, then nops). A spare entry is harmless.

    python -I tools/findentries.py ../disc/SCUS_971.42 gen/entries.txt extra_ee.txt     appends what is new to extra_ee.txt
"""
import re, struct, sys

d = open(sys.argv[1], 'rb').read()
shoff, = struct.unpack_from('<I', d, 0x20)
shn, = struct.unpack_from('<H', d, 0x30)
secs = [struct.unpack_from('<10I', d, shoff + 40 * i) for i in range(shn)]
base, off, size = next((s[3], s[4], s[5]) for s in secs if s[2] & 4 and s[3] and s[1] == 1)   # .text
w = struct.unpack_from('<%dI' % (size // 4), d, off)
known = set()
for f in sys.argv[2:4]:
    known |= {int(m, 16) for m in re.findall(r'^([0-9a-fA-F]{8})\b', open(f).read(), re.M)}


def starts(a):
    i = (a - base) // 4
    if a & 3 or not 2 <= i < len(w) or w[i] == 0:
        return False
    end = lambda x: x == 0x03e00008 or x >> 26 == 2 or (x & 0xfc1fffff) == 8 or x >> 16 == 0x1000   # jr ra, j, jr, b
    i -= 1
    for _ in range(64):
        while i > 1 and w[i] == 0:
            i -= 1
        # w[i] is the delay slot, or the jump itself when the slot was a nop
        if end(w[i]) or end(w[i - 1]):
            return True
        if w[i + 1]:   # Primal's compiler leaves "instruction, nop" pairs behind a function: step over them
            return False
        i -= 1
    return False


found = {}
for i, x in enumerate(w):
    if x >> 21 != 0x1e0:   # lui rt
        continue
    rt, hi = x >> 16 & 31, (x & 0xffff) << 16
    for j in range(i + 1, min(i + 24, len(w))):
        y = w[j]
        if (y >> 21 & 31) == rt and y >> 26 in (9, 13):
            lo = y & 0xffff
            a = (hi + (lo - 0x10000 if y >> 26 == 9 and lo & 0x8000 else lo)) & 0xffffffff
            if a not in known and starts(a):
                found.setdefault(a, 'code %08x' % (base + 4 * i))
        if y >> 21 == 0x1e0 and (y >> 16 & 31) == rt:
            break
for s in secs:
    if s[1] == 1 and s[2] & 2 and s[3] and s[3] != base:
        v = struct.unpack_from('<%dI' % (s[5] // 4), d, s[4])
        text = [base <= x < base + size and not x & 3 for x in v]
        table = set()   # jump tables: 4 or more code addresses in a row, close together (C++ vtables have a word between them)
        k = 0
        while k < len(v):
            e = k
            while e < len(v) and text[e] and abs(v[e] - v[k]) < 0x8000:
                e += 1
            if e - k >= 4:
                table.update(range(k, e))
            k = max(e, k + 1)
        for k, a in enumerate(v):
            if k in table:
                continue
            if a not in known and starts(a):
                found.setdefault(a, 'data %08x' % (s[3] + 4 * k))
with open(sys.argv[3], 'a', newline='\n') as f:
    for a in sorted(found):
        f.write('%08x   # %s\n' % (a, found[a]))
print(len(found), 'new entries')
