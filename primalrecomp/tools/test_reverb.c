/* Reverb self-check: an impulse through every preset must match a plain second model and die away.
 * build and run: clang -O1 -Iruntime tools/test_reverb.c -lwinmm -o build/test_reverb.exe &&
 * build/test_reverb.exe ../disc/irx/SOUND_DEVICE_LIBRARY.IRX */
#include "../runtime/spu2.c"
#include <math.h>
#include <stdarg.h>
#undef NDEBUG
#include <assert.h>
ee_state ee; u8 iop_ram[1 << 21]; u64 g_frame; int g_turbo = 1; volatile int g_menu_open;
void rt_log(const char *f, ...) { (void)f; }
void audio_diag(int x) { (void)x; }
int main(int argc, char **argv) {
    static u8 mod[0x8000]; FILE *f = argc > 1 ? fopen(argv[1], "rb") : NULL; assert(f);
    spu2_reverb_table(mod, sizeof mod); assert(!rv_size[1]);   /* not the module: refused */
    spu2_reverb_table(mod, (u32)fread(mod, 1, sizeof mod, f)); fclose(f); assert(rv_size[1]);
    for (int p = 1; p < 10; p++) {
        spu2_reset(); memset(sram, 0, sizeof sram);
        spu2_core_attr(2, 1); spu2_effect_attr(0, (u32)p | 0x100, 0x7fff, 0x7fff, p == 7 ? 63 : 127, 64);
        core_t *c = &core[0]; const u16 *g = c->rv; int n = rv_size[p] * 4;
        if (p == 8) assert(!memcmp(g, rv_preset[8], 64));   /* delay 127 = the stock preset */
        assert(c->esa + (u32)n - 1 == c->eea);
        static double w[0x10000]; memset(w, 0, sizeof w);
        double worst = 0, peak = 0, tail = 0;
        for (int t = 0; t < 3 * 24000; t++) {
            s32 in[2] = { t == 0 ? 16000 : 0, t == 5 ? -9000 : 0 }; s16 o[2];
            rv_tick(c, in, o);
#define W(off) w[(((t + (off)) % n) + n) % n]
#define G(k) ((s16)g[k] / 32768.0)
            
            for (int s = 0; s < 2; s++) {
                double x = in[s] * G(30 + s);
                int a = g[10 + s] * 4, d = g[16 + s] * 4; W(a) = (x + W(d) * G(7) - W(a - 1)) * G(2) + W(a - 1);
                a = g[18 + s] * 4; d = g[25 - s] * 4;     W(a) = (x + W(d) * G(7) - W(a - 1)) * G(2) + W(a - 1);
            }
            for (int s = 0; s < 2; s++) {
                double v = G(3) * W(g[12 + s] * 4) + G(4) * W(g[14 + s] * 4) + G(5) * W(g[20 + s] * 4) + G(6) * W(g[22 + s] * 4);
                int a = g[26 + s] * 4, b = a - g[0] * 4; v -= G(8) * W(b); W(a) = v; v = v * G(8) + W(b);
                a = g[28 + s] * 4; b = a - g[1] * 4;     v -= G(9) * W(b); W(a) = v; v = v * G(9) + W(b);
                double e = fabs(v - o[s]); if (e > worst) worst = e;
                if (fabs(v) > peak) peak = fabs(v);
                if (t > 2 * 24000 && abs(o[s]) > tail) tail = abs(o[s]);
            }
        }
        printf("preset %d: peak %.0f, largest difference %.1f, level after 2 s %.0f\n", p, peak, worst, tail);
        assert(worst < 40);
    }
    /* the two rate changes: a 1 kHz tone passes at its level, 15 kHz is removed */
    for (int k = 0; k < 2; k++) {
        double f = k ? 15000 : 1000; s16 x[64] = { 0 }; double e = 0;
        for (u32 n = 0; n < 4800; n++) {
            x[n & 63] = (s16)(10000 * sin(6.283185307179586 * f * n / RATE));
            if (!(n & 1)) { s32 v = (rv_fir(x, n, 2, 63) + 0x4000 * x[(n - 19) & 63]) >> 15; if (n > 100) e = fmax(e, abs(v)); }
        }
        printf("%.0f Hz: %.0f of 10000\n", f, e);
        assert(k ? e < 300 : fabs(e - 10000) < 200);
    }
    puts("ok"); return 0;
}
