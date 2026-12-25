"""recomp_vu.py <out.h> <vu1_HASH.bin> <vu0_HASH.bin>...  : VU micro code -> C (static recompile).

Input: VU1 micro memory snapshots written by the runtime with VU_RECORD=<dir>
(runtime/vu.c): vu1_<16 hex hash>.bin plus vu1_<hash>.pcs, the entry points
seen. Output: one header that runtime/vu.c includes.

Only pairs reachable from the entry points are generated: fall-through,
branch targets, BAL/JALR return points (pc + 16, which covers JR returns).
The E bit stops fall-through one pair later. A jump anywhere else lands in
the interpreter (vu_interp_state) with the branch/E state carried over.

Each pair is a VU_PAIR(...) line calling vu.c's own upper()/lower()/
upper_commit() with the instruction words as constants. Those are
always_inline, so clang folds the decode away while the behaviour stays the
interpreter's; VU_CHECK=1 at run time compares the two.
"""
import os, re, sys

PCM = 0x3ff8    # pc mask of the program being generated: VU1 16 KB, VU0 4 KB (0xff8)

def imm11(w):
    x = w & 0x7ff
    return x - 0x800 if x & 0x400 else x

def reachable(code, entries):
    npairs = len(code) // 8
    seen = set()
    work = [e & PCM for e in entries]
    while work:
        pc = work.pop()
        while pc not in seen:
            seen.add(pc)
            lo = int.from_bytes(code[pc:pc + 4], 'little')
            hi = int.from_bytes(code[pc + 4:pc + 8], 'little')
            nxt = (pc + 8) & PCM
            if hi & 0x40000000:          # E bit: the next pair runs, then stop
                seen.add(nxt)
                break
            if not hi & 0x80000000:
                op = lo >> 25
                if op in (0x20, 0x21) or 0x28 <= op <= 0x2f:
                    work.append((pc + 8 + imm11(lo) * 8) & PCM)
                if op in (0x21, 0x25):   # BAL / JALR: returns to pc + 16
                    work.append((pc + 16) & PCM)
                if op in (0x20, 0x21, 0x24, 0x25):   # unconditional: delay slot, then gone
                    work.append(nxt)
                    break
            pc = nxt
    return seen

# ---- MAC/status flag liveness ------------------------------------------------
# An upper op's flag update is only needed if some path reaches a flag read
# before another flag update. The game's program reads the flags with FMAND
# and FSAND mask 0x002 (sign), both of which see only the latest update, so
# sticky status bits are not tracked. Conservative: a jump the analysis cannot
# follow (JR/JALR, a pair that was not generated, the end of a run) counts as
# a read. Writes must be exact (same rules as upper() in runtime/vu.c).
def upper_sets_flags(hi):
    fn = hi & 63
    if fn < 0x3c:
        if 0x10 <= fn <= 0x17 or fn in (0x1d, 0x1f, 0x2b, 0x2f): return False   # MAX/MINI
        return fn <= 0x2e
    op = ((hi >> 4) & 0x7c) | (hi & 3)
    if 0x10 <= op <= 0x17 or op in (0x1d, 0x1f, 0x2f): return False           # ITOF/FTOI, ABS, CLIP, NOP
    return op <= 0x2e and op not in (0x2b,)

INT_OPS = {0x04, 0x05, 0x08, 0x09, 0x24, 0x25, 0x28, 0x29, 0x2c, 0x2d, 0x2e, 0x2f}
def lower_reads_flags(lo, hi):
    if hi & 0x80000000: return False
    op = lo >> 25
    if op in (0x14, 0x16, 0x17, 0x18, 0x1a, 0x1b): return True           # FSEQ FSAND FSOR FMEQ FMAND FMOR
    is_, it = (lo >> 11) & 31, (lo >> 16) & 31
    if op in INT_OPS and (is_ in (16, 17) or it in (16, 17)): return True
    if op == 0x40:
        x = lo & 63
        if 0x30 <= x <= 0x35 and (is_ in (16, 17) or it in (16, 17)): return True
        if x >= 0x3c:
            x2 = ((lo >> 4) & 0x7c) | (lo & 3)
            if x2 in (0x3d, 0x3e, 0x3f) and (is_ in (16, 17) or it in (16, 17)): return True
    return False

def flag_succ(code, live):
    """pair -> (pairs that run next, next unknown: JR/JALR or the run ends)"""
    def w(p, k): return int.from_bytes(code[p + 4 * k:p + 4 * k + 4], 'little')
    succ = {}
    for p in live:
        s = {(p + 8) & PCM}
        prev = (p - 8) & PCM
        unknown = False
        if prev in live:
            plo, phi = w(prev, 0), w(prev, 1)
            if not phi & 0x80000000:
                pop = plo >> 25
                if pop in (0x20, 0x21) or 0x28 <= pop <= 0x2f:
                    s.add((prev + 8 + imm11(plo) * 8) & PCM)
                    if pop in (0x20, 0x21): s.discard((p + 8) & PCM)
                if pop in (0x24, 0x25): unknown = True
            if phi & 0x40000000: unknown = True
        succ[p] = (s, unknown)
    return succ

def flag_liveness_lat(code, live, L=4, LIMIT=96):
    """the flag updates to keep when MAC/status reach the lower ops L pairs late
    (runtime g_flag_lat, vu.c). An update at p is seen by reads L pairs on and
    later, until the next update's own L pairs have passed. It is dropped only
    if no path from p has a read in that window. Kept: paths that leave the
    known code (JR, run end), meet WAITQ/WAITP (their stall moves the flag
    pipeline on) or run longer than LIMIT pairs; everything, if the program
    reads sticky status bits or the whole status (FSEQ, VI16)."""
    def w(p, k): return int.from_bytes(code[p + 4 * k:p + 4 * k + 4], 'little')
    sets = {p for p in live if upper_sets_flags(w(p, 1))}
    for p in live:
        lo, hi = w(p, 0), w(p, 1)
        if hi & 0x80000000 or not lower_reads_flags(lo, hi): continue
        op = lo >> 25
        if op in (0x16, 0x17) and not ((((lo >> 10) & 0x800) | (lo & 0x7ff)) & 0xfc0): continue   # FSAND/FSOR of Z/S/U/O only
        if op in (0x18, 0x1a, 0x1b): continue                                                    # MAC reads
        return sets                                                                              # sticky or whole-status read
    def is_wait(lo, hi):
        if hi & 0x80000000 or (lo >> 25) != 0x40 or (lo & 63) < 0x3c: return False
        return (((lo >> 4) & 0x7c) | (lo & 3)) in (0x3b, 0x7b)
    succ = flag_succ(code, live)
    keep = set()
    for p in sets:
        s0, unk0 = succ[p]
        if unk0: keep.add(p); continue
        stack = [(q, 1, None) for q in s0]
        seen = set()
        hit = False
        while stack and not hit:
            q, d, k = stack.pop()
            if (q, d, k) in seen: continue
            seen.add((q, d, k))
            if q not in live or d > LIMIT: hit = True; break
            lo, hi = w(q, 0), w(q, 1)
            if lower_reads_flags(lo, hi): hit = True; break                # may be in the window: FMAC stalls make L cycles fewer than L pairs
            if is_wait(lo, hi): hit = True; break
            if k is None and upper_sets_flags(hi): k = d
            if k is not None and d + 1 >= k + L: continue                  # p is no longer the visible update
            s, unk = succ[q]
            if unk: hit = True; break
            for n in s: stack.append((n, d + 1, k))
        if hit: keep.add(p)
    return keep

def flag_liveness(code, live):
    """returns the set of pairs whose upper flag update must be kept"""
    def w(p, k): return int.from_bytes(code[p + 4 * k:p + 4 * k + 4], 'little')
    succ = {}
    for p in live:
        lo, hi = w(p, 0), w(p, 1)
        s = {(p + 8) & PCM}
        prev = (p - 8) & PCM
        unknown = False
        if prev in live:
            plo, phi = w(prev, 0), w(prev, 1)
            if not phi & 0x80000000:
                pop = plo >> 25
                if pop in (0x20, 0x21) or 0x28 <= pop <= 0x2f:
                    s.add((prev + 8 + imm11(plo) * 8) & PCM)       # p is the delay slot
                    if pop in (0x20, 0x21): s.discard((p + 8) & PCM)  # B/BAL: no fall-through (a BAL return comes back via JR = unknown)
                if pop in (0x24, 0x25): unknown = True                 # JR/JALR target unknown
            if phi & 0x40000000: unknown = True                        # p runs after an E bit: run ends
        if hi & 0x40000000: pass                                        # next pair still runs
        succ[p] = (s, unknown)
    lin = {p: False for p in live}      # least fixpoint: grow "live at entry" from the reads
    changed = True
    while changed:
        changed = False
        for p in live:
            s, unknown = succ[p]
            out = unknown or any((q not in live) or lin[q] for q in s)
            lo, hi = w(p, 0), w(p, 1)
            v = lower_reads_flags(lo, hi) or (out and not upper_sets_flags(hi))
            if v != lin[p]: lin[p] = v; changed = True
    keep = set()
    for p in live:
        s, unknown = succ[p]
        if unknown or any((q not in live) or lin[q] for q in s): keep.add(p)
    return keep

# ---- plain pairs --------------------------------------------------------------
# VU_PAIR keeps the branch delay slot and the E-bit stop at run time (bp, bt,
# ea). A pair needs none of that when it is no branch and has no E bit, and the
# pair before it in memory is no branch and has no E bit either: then bp is 0
# and ea is -1 when it runs (a jump resets bp after the delay slot), and it
# falls through to pc + 8. Such pairs use VU_PAIR_PLAIN. Not valid if an E bit
# sits in a branch delay slot (ea 0 would arrive by a jump): then none are plain.
def is_branch(lo, hi):
    if hi & 0x80000000: return False     # I bit: the lower word is an immediate
    op = lo >> 25
    return op in (0x20, 0x21, 0x24, 0x25) or 0x28 <= op <= 0x2f

def plain_pairs(code, live):
    def w2(p): return int.from_bytes(code[p:p + 4], 'little'), int.from_bytes(code[p + 4:p + 8], 'little')
    def special(p):
        lo, hi = w2(p)
        return is_branch(lo, hi) or bool(hi & 0x40000000)
    for p in live:
        lo, hi = w2(p)
        if hi & 0x40000000 and is_branch(*w2((p - 8) & PCM)): return set()
        # a branch in a delay slot: the first branch's target runs with bp set
        if is_branch(lo, hi) and is_branch(*w2((p - 8) & PCM)): return set()
    return {p for p in live if not special(p) and not special((p - 8) & PCM)}

# ---- clamped registers ----------------------------------------------------------
# upper() clamps both source registers (fx4: denormal -> 0, inf/NaN -> +-max) on
# every op. A register lane holding an upper op's result is already clamped,
# and fx is idempotent, so where every lane of fs (ft) is proven clamped at a
# pair, upper() skips the clamp (the CL argument, bit 0 fs, bit 1 ft).
# Forward must-analysis, meet = AND over predecessors, per register a 4-bit
# lane mask. The edges into a pair must all be modelled, or the pair must start
# with nothing clamped (the set U):
# - U holds the recorded run entries, BAL/JALR return points, the pairs after
#   JR delay slots and pairs no edge reaches (more in U only costs precision). A run that starts anywhere else is interpreted (the dispatcher
#   checks {fn}_ok), as is a JR/JALR to a pair outside U: every JR/JALR delay
#   slot is VU_PAIR_JRG (VI registers carry over between runs and are reloaded
#   with ILW, so no JR target is trusted).
# - Every pair keeps its p -> p + 8 edge, also after an E bit or in a B/BAL/JR
#   delay slot: those pairs may also be reached by a jump, and then they fall
#   through. An extra edge only costs precision.
# - A branch in a branch delay slot (the second delay slot is the first
#   branch's target) is not modelled: then no clamp is skipped.
def vf_effect(lo, hi, st):
    """register lane masks after the pair (lower first, then upper: the upper wins)"""
    st = dict(st)
    def setm(r, dest, clamped):
        if r == 0: return
        lanes = 0
        for c in range(4):
            if (dest >> (3 - c)) & 1: lanes |= 1 << c
        st[r] = (st.get(r, 0) | lanes) if clamped else (st.get(r, 0) & ~lanes)
    if not hi & 0x80000000:
        op, dest, it, is_ = lo >> 25, (lo >> 21) & 15, (lo >> 16) & 31, (lo >> 11) & 31
        if op == 0x00: setm(it, dest, False)                                  # LQ
        elif op == 0x40 and (lo & 63) >= 0x3c:
            x = ((lo >> 4) & 0x7c) | (lo & 3)
            if x == 0x30 and it:                                              # MOVE: lanes copy their state
                src = 15 if is_ == 0 else st.get(is_, 0)
                for c in range(4):
                    if (dest >> (3 - c)) & 1:
                        st[it] = (st.get(it, 0) & ~(1 << c)) | (src & (1 << c))
            elif x in (0x31, 0x34, 0x36, 0x3d, 0x40, 0x41, 0x64): setm(it, dest, False)   # MR32 LQI LQD MFIR RNEXT RGET MFP
    dest, ft, fd, fn = (hi >> 21) & 15, (hi >> 16) & 31, (hi >> 6) & 31, hi & 63
    if fn < 0x3c:
        if fn <= 0x2f: setm(fd, 14 if fn == 0x2e else dest, True)
    else:
        op = ((hi >> 4) & 0x7c) | (hi & 3)
        if 0x10 <= op <= 0x13 or op == 0x1d: setm(ft, dest, True)            # ITOF (normal or 0), ABS
        elif 0x14 <= op <= 0x17: setm(ft, dest, False)                        # FTOI: integer bits
    return st

def clamp_analysis(code, live, entries):
    def w2(p): return int.from_bytes(code[p:p + 4], 'little'), int.from_bytes(code[p + 4:p + 8], 'little')
    U = {e & PCM for e in entries}
    guard = set()                       # JR/JALR delay slots: the target is checked against U
    for p in live:
        lo, hi = w2(p)
        if not is_branch(lo, hi): continue
        op = lo >> 25
        if op in (0x21, 0x25): U.add((p + 16) & PCM)
        if op in (0x24, 0x25):
            guard.add((p + 8) & PCM)
            U.add((p + 16) & PCM)    # after a JR's delay slot: the game returns there through an ILW'd vi15
    nested = any(is_branch(*w2(p)) and is_branch(*w2((p - 8) & PCM)) for p in live)
    preds = {p: [] for p in live}
    for p in live:
        prev = (p - 8) & PCM
        succ = [(p + 8) & PCM]
        if prev in live:
            plo, phi = w2(prev)
            if is_branch(plo, phi) and (plo >> 25) not in (0x24, 0x25):
                succ.append((prev + 8 + imm11(plo) * 8) & PCM)     # p is the delay slot
        for q in succ:
            if q in live: preds[q].append(p)
    U |= {p for p in live if not preds[p]}
    if nested:
        return {p: 0 for p in live}, U, guard
    ALL = {r: 15 for r in range(1, 32)}
    inn = {p: ({} if p in U else dict(ALL)) for p in live}
    changed = True
    while changed:
        changed = False
        for p in sorted(live):
            if p in U: continue
            m = dict(ALL)
            for q in preds[p]:
                o = vf_effect(*w2(q), inn[q])
                for r in range(1, 32): m[r] &= o.get(r, 0)
            if m != inn[p]: inn[p] = m; changed = True
    cl = {}
    for p in live:
        lo, hi = w2(p)
        fs, ft = (hi >> 11) & 31, (hi >> 16) & 31
        full = lambda r: r == 0 or inn[p].get(r, 0) == 15
        cl[p] = (1 if full(fs) else 0) | (2 if full(ft) else 0)
    return cl, U, guard

# ---- FMAC stalls ----------------------------------------------------------------
# vu_stall() (vu_core.h) waits until the VF fields a pair reads are ready, at most
# 3 cycles after a pair that wrote them. Along known code that wait is a constant:
# forward analysis, per register lane the interval [lo, hi] of cycles left before
# the pair, joined over the predecessors. Where the pair's wait comes out as one
# number it goes into the C code; elsewhere (run entries, JR targets, joins that
# disagree) the run-time test stays (-1). The run-time marks (vu_mark) are then
# only needed where such a test, or code the analysis does not see, can follow
# within 3 pairs. The read and write rules are those of vu_core.h.
def upper_reads(hi):
    fn, d, bc = hi & 63, (hi >> 21) & 15, 8 >> (hi & 3)
    fs, ft = (hi >> 11) & 31, (hi >> 16) & 31
    if fn < 0x3c:
        a, b = d, bc if fn < 0x1c else d if fn >= 0x28 else 0
        if fn == 0x2e: a = b = 14
        return [(fs, a), (ft, b)]
    op = ((hi >> 4) & 0x7c) | (hi & 3)
    if op == 0x2f: return []
    a, b = d, bc if op < 0x10 or 0x18 <= op <= 0x1b else d if 0x28 <= op <= 0x2d else 0
    if op == 0x1f: a, b = 14, 1
    if op == 0x2e: a = b = 14
    return [(fs, a), (ft, b)]

def lower_reads(lo, hi):
    if hi & 0x80000000: return []
    op, d, is_, it = lo >> 25, (lo >> 21) & 15, (lo >> 11) & 31, (lo >> 16) & 31
    fsf, ftf = 8 >> ((lo >> 21) & 3), 8 >> ((lo >> 23) & 3)
    if op == 0x01: return [(is_, d)]
    if op != 0x40 or (lo & 63) < 0x3c: return []
    x = ((lo >> 4) & 0x7c) | (lo & 3)
    if x in (0x30, 0x35, 0x37): return [(is_, d)]
    if x in (0x31, 0x76): return [(is_, 15)]
    if x in (0x38, 0x3a): return [(is_, fsf), (it, ftf)]
    if x == 0x39: return [(it, ftf)]
    if x in (0x3c, 0x42, 0x43, 0x78, 0x79, 0x7a, 0x7c, 0x7d, 0x7e): return [(is_, fsf)]
    if 0x70 <= x <= 0x73: return [(is_, 14)]
    if x == 0x74: return [(is_, 12)]
    if x == 0x75: return [(is_, 10)]
    return []

def vf_writes(lo, hi):
    out = []
    fn, d = hi & 63, (hi >> 21) & 15
    if fn < 0x3c:
        if fn <= 0x2f: out.append(((hi >> 6) & 31, 14 if fn == 0x2e else d))
    else:
        op = ((hi >> 4) & 0x7c) | (hi & 3)
        if 0x10 <= op <= 0x17 or op == 0x1d: out.append(((hi >> 16) & 31, d))
    if not hi & 0x80000000:
        op, it = lo >> 25, (lo >> 16) & 31
        x = ((lo >> 4) & 0x7c) | (lo & 3)
        if op == 0 or (op == 0x40 and (lo & 63) >= 0x3c and x in (0x30, 0x31, 0x34, 0x36, 0x3d, 0x40, 0x41, 0x64)):
            out.append((it, (lo >> 21) & 15))
    return [(r, m) for r, m in out if r and m]

def stall_succ(code, live):
    """pair -> (pairs that run next, next unknown); None: a branch in a delay slot, not modelled (as in clamp_analysis)"""
    def w2(p): return int.from_bytes(code[p:p + 4], 'little'), int.from_bytes(code[p + 4:p + 8], 'little')
    if any(is_branch(*w2(p)) and is_branch(*w2((p - 8) & PCM)) for p in live): return None
    succ = {}
    for p in live:
        prev = (p - 8) & PCM
        s, unknown = {(p + 8) & PCM}, False
        plo, phi = w2(prev)
        if prev in live:
            if is_branch(plo, phi):
                if (plo >> 25) in (0x24, 0x25): unknown = True
                else: s.add((prev + 8 + imm11(plo) * 8) & PCM)
            if phi & 0x40000000: unknown = True       # the run ends here: the next one may start at any entry
        succ[p] = (s, unknown or any(q not in live for q in s))
    return succ

# ---- pending pipelines ------------------------------------------------------------
# Each cycle moves the MAC/status/clip flags (4 cycles), Q (DIV 7, RSQRT 13) and P (EFU, up to 54) on. An upper
# bound of the cycles left is a forward analysis (join = max); where it is 0 the test is left out of the C code. A
# run starts with all of them empty, but a JR may arrive at any pair of U with some pending: the maximum there. A
# pair takes at least one cycle, stalls only shorten what is left.
def pend_analysis(code, live, U, keepf):
    """pair -> PM: bits 0-2 flags/Q/P may be pending at its end, bits 3-5 before it"""
    def w2(p): return int.from_bytes(code[p:p + 4], 'little'), int.from_bytes(code[p + 4:p + 8], 'little')
    succ = stall_succ(code, live)
    if succ is None: return {p: 63 for p in live}
    def starts(p):
        lo, hi = w2(p)
        f = 4 if (p in keepf and upper_sets_flags(hi)) or ((hi & 63) >= 0x3c and (((hi >> 4) & 0x7c) | (hi & 3)) == 0x1f) else 0
        x = ((lo >> 4) & 0x7c) | (lo & 3) if not hi & 0x80000000 and (lo >> 25) == 0x40 and (lo & 63) >= 0x3c else -1
        return f, 13 if x == 0x3a else 7 if x in (0x38, 0x39) else 0, 54 if 0x70 <= x <= 0x7e and x != 0x7b else 0
    st = {p: starts(p) for p in live}
    top = tuple(max(s[k] for s in st.values()) for k in range(3))     # nothing of a kind in the program: never pending
    inn = {p: top if p in U else (0, 0, 0) for p in live}
    work = list(live)
    while work:
        p = work.pop()
        o = tuple(max(0, max(a, b) - 1) for a, b in zip(inn[p], st[p]))
        for q in succ[p][0]:
            if q not in live: continue
            new = tuple(map(max, inn[q], o))
            if new != inn[q]: inn[q] = new; work.append(q)
    return {p: sum((1 << k if max(inn[p][k], st[p][k]) else 0) | (8 << k if inn[p][k] else 0) for k in range(3)) for p in live}

def stall_analysis(code, live, U):
    """pair -> (wait before it, -1 = test at run time; 1 if its results must be marked)"""
    def w2(p): return int.from_bytes(code[p:p + 4], 'little'), int.from_bytes(code[p + 4:p + 8], 'little')
    succ = stall_succ(code, live)
    if succ is None: return {p: (-1, 1) for p in live}
    def wait_of(p, st):
        lo, hi = w2(p); a = b = 0
        for r, m in upper_reads(hi) + lower_reads(lo, hi):
            if r:
                for c in range(4):
                    if m & (8 >> c):
                        x, y = st.get((r, c), (0, 0)); a = max(a, x); b = max(b, y)
        return a, b
    UNK = {(r, c): (0, 3) for r in range(1, 32) for c in range(4)}
    preds_n = {p: 0 for p in live}
    for p in live:
        for q in succ[p][0]:
            if q in live: preds_n[q] += 1
    inn = {p: dict(UNK) for p in live if p in U or not preds_n[p]}
    work = list(inn)
    while work:
        p = work.pop()
        st = inn[p]; lo, hi = w2(p)
        a, b = wait_of(p, st)
        waitq = not hi & 0x80000000 and (lo >> 25) == 0x40 and (lo & 63) >= 0x3c and (((lo >> 4) & 0x7c) | (lo & 3)) in (0x3b, 0x7b)
        o = {}
        for k, (x, y) in st.items():
            x = 0 if waitq else max(0, x - b - 1); y = max(0, y - a - 1)    # WAITQ/WAITP: any number of cycles more
            if y: o[k] = (x, y)
        for r, m in vf_writes(lo, hi):
            for c in range(4):
                if m & (8 >> c): o[(r, c)] = (3, 3)
        for q in succ[p][0]:
            if q not in live: continue
            old = inn.get(q)
            if old is None: new = dict(o)
            else:
                new = {}
                for k in old.keys() | o.keys():
                    (x, y), (x2, y2) = old.get(k, (0, 0)), o.get(k, (0, 0))
                    new[k] = (min(x, x2), max(y, y2))
            if new != old: inn[q] = new; work.append(q)
    wait = {}
    for p in live:
        a, b = wait_of(p, inn.get(p, UNK))
        wait[p] = a if a == b else -1
    res = {}
    for p in live:
        need, front = 0, {p}
        for _ in range(3):
            if any(succ[q][1] for q in front): need = 1; break
            front = {n for q in front for n in succ[q][0]}
            if any(wait[q] < 0 for q in front): need = 1; break
        res[p] = (wait[p], need)
    return res

LOCAL_VI = os.environ.get("VU_LOCAL_VI", "0") != "0"   # VU_LOCAL_VI=1: integer registers in a local array (measured 7% slower: register pressure)
LOOP_CUTS = os.environ.get("VU_LOOP_CUTS", "1") != "0"   # chunk cuts outside loops (VU_LOOP_CUTS=0: every CHUNK pairs)
CHUNK = int(os.environ.get("VU_CHUNK", "64"))   # pairs per function (VU_CHUNK=n to try others)
out = sys.argv[1]
snaps = sys.argv[2:]
# Each program goes to its own file next to OUT (vu1_rec_<hash>.c, which the
# build compiles separately, in parallel); OUT itself gets the prototypes and
# the table vu.c includes. vu_rs and the macros are in runtime/vu_core.h.
header = ['/* generated by tools/recomp_vu.py - do not edit */', '']
table = []
outdir = os.path.dirname(os.path.abspath(out))
for old in os.listdir(outdir):
    if re.fullmatch(r'vu1_rec_[0-9a-f]{16}\.c', old) or re.fullmatch(r'vu0_rec_[0-9a-f]{16}\.c', old): os.remove(os.path.join(outdir, old))
for path in snaps:
    m = re.search(r'vu([01])_([0-9a-f]{16})\.bin$', os.path.basename(path))
    if not m:
        sys.exit(f'bad snapshot name {path}')
    unit, h = int(m.group(1)), m.group(2)
    PCM = 0x3ff8 if unit else 0xff8
    code = open(path, 'rb').read()
    assert len(code) == PCM + 8, path
    pcs_path = path[:-4] + '.pcs'
    entries = [int(x, 16) for x in open(pcs_path).read().split()] if os.path.exists(pcs_path) else [0]
    entries.append(0)
    live = reachable(code, entries)
    keepf = flag_liveness(code, live) | flag_liveness_lat(code, live)   # right for FLAG_LAT 0 and 4
    if not unit: keepf = live        # the EE can read VU0's flags (CFC2), also the sticky bits
    plain = plain_pairs(code, live)
    cl, U, guard = clamp_analysis(code, live, entries)
    stall = stall_analysis(code, live, U)
    pend = pend_analysis(code, live, U, keepf) if unit else {p: 63 for p in live}   # VU0: the EE's own DIVs and pauses are not modelled
    nflag = sum(1 for q in live if upper_sets_flags(int.from_bytes(code[q + 4:q + 8], 'little')))
    npairs = len(code) // 8
    fn = f'vu{unit}_rec_{h}'
    table.append((unit, h, fn))
    lines = ['/* generated by tools/recomp_vu.py - do not edit */', '#define VU_REC_CONST_LAT 1   /* FLAG_LAT/CLIP_LAT 4 as constants (vu_core.h) */', f'#define VU_REC_N {unit}', '#include "vu_core.h"', '']
    lines.append(f'/* {len(live)} of {npairs} pairs reachable from entries {" ".join("%04x" % e for e in sorted(set(entries)))} */')
    # The program is split into chunks of about CHUNK pairs, one function each: a single
    # function of every pair took the compiler ~100 s (its loop passes grow faster than
    # the function). A jump out of a chunk returns to the dispatcher below with the
    # pipeline state (next, ea, bp, bt, guard) in a vu_rs.
    order = sorted(live)
    # Cuts between chunks cost a return to the dispatcher and a copy of the VF
    # registers in and out (the top cost in VU_BENCH profiles when a hot loop
    # crossed a cut). So a chunk ends, once it holds CHUNK/2 pairs, at the first
    # address no backward branch loops over; at 2*CHUNK it ends anyway.
    inloop = set()
    for p in live:
        lo = int.from_bytes(code[p:p + 4], 'little'); hi = int.from_bytes(code[p + 4:p + 8], 'little')
        if hi & 0x80000000: continue
        op = lo >> 25
        if op in (0x20, 0x21) or 0x28 <= op <= 0x2f:
            t = (p + 8 + imm11(lo) * 8) & PCM
            if t <= p: inloop.update(range(t + 8, p + 16, 8))   # a cut at a in (t, p + 8] splits the loop
    if LOOP_CUTS:
        chunks, cur = [], []
        for p in order:
            if cur and (len(cur) >= 2 * CHUNK or (len(cur) >= CHUNK // 2 and p not in inloop)):
                chunks.append(cur); cur = []
            cur.append(p)
        if cur: chunks.append(cur)
    else:
        chunks = [order[i:i + CHUNK] for i in range(0, len(order), CHUNK)]
    owner = {}
    lines.append(f'static const u8 {fn}_ok[{npairs}] = {{   /* where a run or a JR may enter (clamp_analysis U) */')
    for i in range(0, npairs, 32):
        lines.append('    ' + ','.join('1' if (i + k) * 8 in U else '0' for k in range(32)) + ',')
    lines.append('};')
    for c, ps in enumerate(chunks):
        for p in ps: owner[p] = c
    for c, ps in enumerate(chunks):
        mine = set(ps)
        lines.append(f'static int {fn}_{c}(vu_t *v_, vu_rs *s) {{   /* {ps[0]:04x}-{ps[-1]:04x} */')
        lines.append('    VU_REC_ENTER; (void)v_;   /* local pipeline state; register files fold to the VU1 globals (vu.c) */')
        # VF registers any field of the chunk's pairs may name (a superset: copying an
        # unused one in and out costs a little and changes nothing)
        regs = set()
        for p in ps:
            for wd in (int.from_bytes(code[p:p + 4], 'little'), int.from_bytes(code[p + 4:p + 8], 'little')):
                regs |= {(wd >> 6) & 31, (wd >> 11) & 31, (wd >> 16) & 31}
        # vf0 too: MTIR, RINIT, DIV and friends read its raw bits
        regs = sorted(regs)
        if unit:
            lines.append('    VU_REC_LOCAL_VF(lvf_);')
            lines.append('    ' + ' '.join(f'lvf_[{r}] = vu1_vf[{r}];' for r in regs))
            save = ' '.join(f'vu1_vf[{r}] = lvf_[{r}];' for r in regs) + ' '
        else:
            lines.append('    VU_REC_EE_REGS;'); save = ''
        if LOCAL_VI and unit:
            lines.append('    VU_REC_LOCAL_VI(lvi_);')
            save += 'memcpy(vu1_vi, lvi_, sizeof lvi_); '
        lines.append('    static void *const L[%d] = {' % npairs)
        for i in range(0, npairs, 8):
            lines.append('        ' + ', '.join(f'&&p{(i + k) * 8:04x}' if (i + k) * 8 in mine else ('&&ex' if (i + k) * 8 in live else '&&fb')
                                               for k in range(8)) + ',')
        lines.append('    };')
        lines.append('    int ea = s->ea, bp = s->bp; u32 bt = s->bt, next = s->next; u64 guard = s->guard;')
        lines.append('    goto *L[(next & VU_REC_PCM) >> 3];')
        for k, p in enumerate(ps):
            lo = int.from_bytes(code[p:p + 4], 'little')
            hi = int.from_bytes(code[p + 4:p + 8], 'little')
            mac = 'VU_PAIR_PLAIN' if p in plain else 'VU_PAIR_JRG' if p in guard else 'VU_PAIR'
            extra = f', {fn}_ok' if p in guard else ''
            lines.append(f'p{p:04x}: {mac}(0x{p:04x}u, 0x{lo:08x}u, 0x{hi:08x}u, {1 if p in keepf else 0}, {cl[p]}, {stall[p][0]}, {stall[p][1]}, {pend[p]}{extra});')
            nxt = (p + 8) & PCM
            following = ps[k + 1] if k + 1 < len(ps) else None
            if following != nxt:
                lines.append(f'    next = 0x{nxt:04x}u; goto *L[0x{nxt >> 3:x}];')
        lines.append('ex:')
        lines.append('    ' + save + 'VU_REC_LEAVE; s->ea = ea; s->bp = bp; s->bt = bt; s->next = next; s->guard = guard; return 1;')
        lines.append('fb:')
        lines.append('    ' + save + 'VU_REC_LEAVE; vu_rec_fallback(&VU[VU_REC_N], next, ea, bp, bt); return 0;')
        lines.append('out:')
        lines.append('    ' + save + 'VU_REC_LEAVE; return 0;')
        lines.append('}')
    lines.append(f'static int (*const {fn}_chunk[{npairs}])(vu_t *, vu_rs *) = {{')
    for i in range(0, npairs, 8):
        lines.append('    ' + ', '.join(f'{fn}_{owner[(i + k) * 8]}' if (i + k) * 8 in owner else '0' for k in range(8)) + ',')
    lines.append('};')
    lines.append(f'void {fn}(vu_t *v, u32 pc) {{')
    lines.append(f'    if (!{fn}_ok[(pc & VU_REC_PCM) >> 3]) {{ vu_rec_new_entry(v, pc); return; }}   /* not a recorded entry */')
    lines.append('    vu_rs s = { -1, 0, 0, pc, 0 };')
    lines.append('    for (;;) {')
    lines.append(f'        int (*f)(vu_t *, vu_rs *) = {fn}_chunk[(s.next & VU_REC_PCM) >> 3];')
    lines.append('        if (!f) { vu_rec_fallback(v, s.next, s.ea, s.bp, s.bt); return; }')
    lines.append('        if (!f(v, &s)) return;')
    lines.append('    }')
    lines.append('}')
    lines.append('')
    open(os.path.join(outdir, f'{fn}.c'), 'w').write('\n'.join(lines) + '\n')
    header.append(f'void {fn}(vu_t *v, u32 pc);')
    print(f'{h}: {len(plain)} plain pairs; stalls tested at run time at {sum(1 for q in live if stall[q][0] < 0)}, marked at {sum(stall[q][1] for q in live)} of {len(live)}')
    print(f'{h}: at the end of a pair flags tested at {sum(pend[q] & 1 for q in live)}, Q at {sum(pend[q] >> 1 & 1 for q in live)}, P at {sum(pend[q] >> 2 & 1 for q in live)} of {len(live)}')
    print(f'{h}: clamp skipped for fs at {sum(1 for q in live if cl[q] & 1)}, ft at {sum(1 for q in live if cl[q] & 2)} of {len(live)} pairs; {len(guard)} JR guards')
    print(f'{h}: {len(live)} of {npairs} pairs reachable; flag updates kept {sum(1 for q in live if q in keepf and upper_sets_flags(int.from_bytes(code[q + 4:q + 8], "little")))} of {nflag}')
for u in (1, 0):
    header.append(f'static const struct {{ u64 hash; void (*fn)(vu_t *, u32); }} vu{u}_rec_table[] = {{')
    for unit, h, fn in table:
        if unit == u: header.append(f'    {{ 0x{h}ull, {fn} }},')
    header.append('    { 0, 0 }')
    header.append('};')
open(out, 'w').write('\n'.join(header) + '\n')
print(f'{len(table)} program(s) -> {os.path.basename(out)}')
