# Primal (USA, SCUS-97142) PC recompilation: notes

Runtime base: Tenchu 14ed212 (v0.1.8) plus the Need for Speed Most Wanted boot fixes.
Their notes are in the local folder `docs/` (not in the repository). Everything there about game addresses is NOT valid for Primal.
Git repository: the folder above this one, `ADHD-TISM/Primal-Recomp`. Never commit `disc/`, `gen/`, `gen_iop/`, `gen_vu/*.bin` or the disc image.

## State

2026-12-24. The game boots and plays: logos, title, menu, new game, opening movie, hospital scene, player control in the Nexus Hub.
Jen runs, the camera turns, Scree follows, the pause menu and its map open and close.

- Real-time run in a window (OpenGL, 2x, 4200 frames, 70 s): 0 frames over 25 ms, 0 sound underruns, 19 present gaps over 20 ms.
- `VU_CHECK=1` up to gameplay: 2,286,310 VU1 runs compared, 0 mismatches.
- No missing code reported on the routes run after the last rebuild. Only the first area was visited.
- Longest story run: hospital scene to frame 10,800 (interpreted VU1, killed by its time limit, no crash).

- First hand play by the user, 2026-12-24 (18,672 frames, no crash): "intro audio needs work". Cause and cure: fix 10.
  Abrupt jumps in 70 s of intro sound, left / right: before 739 / 7, after 6 / 7. The rest are the game's own volume steps in a fade-out.
  Same log: 5 sound underruns, all in slow frames 9351 to 9395 (worst 95 ms). Cause and cure: fix 12.

## Folders

- `../Primal (USA)/SCUS-97142 (1.00).iso`: the disc image. Read only.
- `../disc/`: boot files, IOP modules (`irx/`, cut out by `tools/irxfromiso.py`), empty `memcard/`.
- `gen/`: EE C code (`sh regen.sh`). `extra_ee.txt` holds 61 entries that the recompiler cannot see.
- `gen_iop/iop_fable.c`: FABLEIOPLIBRARY.IRX at 0x40000 (`tools/recomp_iop.py`).
- `gen_vu/`: VU1 and VU0 snapshots, entry points and the C code (`tools/recomp_vu.py`).
- Test output: `D:\AI THIS\Primal\{scratch,shots,tests}`. Do not use `../disc` as the game folder of a test.

## Build and run

To play: `..\Play Primal.bat` (game folder `disc`, image in `Primal (USA)`). `primal.exe` alone, without a game folder, shows a message and stops.

1. `sh build.sh` (toolchain `/c/RecompDev/Toolchain/bin` in PATH). A new `vu_core.h` costs several minutes: the VU1 files are slow to compile.
2. `sh "/d/AI THIS/Primal/scratch/run.sh" <new name> <frames>`: headless, turbo, no pad. It refuses a used name.
3. Trace build: `OPT="-O1 -DEE_WATCH -DEE_TRACE" sh build_trace.sh`, then `EE_WATCH=<addr>:<len> GS_THREAD=0`.

Scripted route (`PAD_SCRIPT`): `1300:x,1306:-,1600:x,1606:-` = title, menu, new game, opening cutscene.
Add `1900:x,1906:-` to skip to the hospital scene.
Add `2200:triangle,2210:-,2260:x,2270:-` to skip that scene: player control from about frame 2600.
Test names: upper and lower case are the same name on this disk.

Sound: `SPU_WAV=<file>` records, `SPU_TRANS_DUMP=<file>` saves every voice transfer, `SPU_STREAM_CHECK=1` reports late refills
(it always complains about one-block rings). `scratch/jumps.py <wav>` counts abrupt jumps per channel.

Debug variables: `POLL_STATS=1`, `VU_CHECK=1`, `VU_INTERP=1`, `VU_STALL=0`, `VU_SKIP_PROG=<hex>`,
`VU_TRACE=<frame>:<pc>[:pairs]`, `VU_RECORD=<dir>` (with `VU_INTERP=1` it also records every JR/JALR target: one run finds all entry points), `EE_DUMP=<file>`.

## Fixes made for Primal, in boot order

1. IOP (`iop.c`): module arguments, larger heap, alarms, ReferSemaStatus, Note2Pitch/Pitch2Note, CD clock.
2. `hw.c` + `vif.c` (`vif_dma_stalled`): a VIF code with the i bit inside a DMA tag stops the channel.
3. `tools/findentries.py`: "instruction, nop" pairs behind a function are no function starts.
4. `main.c`: vf0 = (0,0,0,1) at start.
5. `vu0.c` / `vu.c`: a VU0 program that loops on itself and waits for the EE is paused and resumed.
6. `vif.c`: STCYCL CL 0 stays 0 (pure fill, no input). `wleft` keeps the write count over DMA pieces.
7. `hw.c`, fromSPR (channel 8): destination chain mode. Without it the characters were black shards.
8. `vu.c` / `vu_core.h`: FMAC stalls. A VF result is ready after 4 cycles. ACC never stalls. Loads and moves count too.
   Scenery program 0fd0 divides at 05b8 and uses Q at 05e8. Only the stalls make Q ready in time.
   The model is in `vu_stall()` and `vu_mark()`. The interpreter and the compiled programs share it.
9. `hw.c` `pollable()`: reads of the scratchpad DMA registers (0x1000d000 to 0x1000d7ff) are no wait loop.
   The game reads D9_TADR while it builds its lists. The old rule skipped to the next event 7857 times.
   A picture then took 6 to 7 vblanks. T1 (16 bit, BUSCLK/256) wrapped, and the scene ran in slow motion.

10. `spu2.c` / `iop.c`, one-block rings: Primal's movies play PCM through a 1024-byte ring on channel 1
   (half 0 = 256 left samples, half 1 = 256 right). The mixer read the left half while the driver refilled it: crackle on the left.
   Now each half is copied to a queue just before its interrupt handler runs (`spu2_block_take`), 4 blocks (21 ms) ahead of the mixer.
   Rings larger than 1024 bytes keep the old path. "frames of a one-block ring were silent" in the exit report = the interrupts came too late.

11. `spu2.c` reverb, one unit per core (`reverb`, `rv_tick`, `spu2_effect_attr`). Registers and work-area sizes are those of the
   game's own LIBSD. The table is read from the player's disc when the game loads `SOUND_DEVICE_LIBRARY.IRX` (`spu2_reverb_table`). Runs at 24 kHz in sound RAM below EEA. Voices enter by VMIXE, movie PCM always.
   Core 0 = mode 4 (studio C), core 1 = mode 1 (room). Check: `tools/test_reverb.c` (all 9 presets against a second model).
   Both units together cost 67 ms per 10 s of sound (0.1 ms a frame). Not modelled: MMIX changes, AVOL (core 0 into core 1).

12. Sound breaks in slow frames ("there is some crackle still", hospital scene, frames 5400 to 6200). Two cures:
   a) `recomp_vu.py` `stall_analysis`: the FMAC stalls of fix 8 are now constants in the C code. Only about 6% of the pairs still test at run time.
   b) VU0 programs are compiled like VU1's (`gen_vu/vu0_*`, `vu0_run_compiled` in `vu.c`). They were interpreted: 48% of the EE thread at frame 2500 (skinning).
   There is one VU0 program (a2687a0f16aa5cbd). An unknown program or entry point is interpreted and logged. `VU_RECORD` writes both kinds.
   Checks: VU1 5,189,062 and VU0 23,657,061 runs compared, 0 mismatches; 102 pictures and 2 sound recordings byte-identical to the old build.
   Same scene in real time: old build 8 underruns, new build 0. With 4 other busy programs it still breaks up (40 underruns).
   Tried without a gain, not kept: 16 MB graphics queues, CPU sets (one thread per core).
   `FAST_TO=<frame>` runs without waiting up to that frame, then in real time with sound. Do not judge real-time runs while other work loads the PC.

13. ACCEPTED by the user 2026-12-25 ("Smooth now", hospital scene). "it still stutters" (2026-12-24 evening: 23 underruns, frames up to 60.7 ms, hospital scene). The VU stage was the limit: 13.5 s busy of 14.2 s
   while other recomp tests (mh2.exe, wrc) ran on the PC. Two cures:
   a) `gsthread.c`: SetEvent was 24% of the VU stage. The EE waiting for frames (W_FRAME) is now woken by a present only, not by each command,
      and `ring_wake` takes the sleeping flag, so a sleep costs one SetEvent.
   b) `recomp_vu.py` `pend_analysis`: the PM argument says which pipelines (flags, Q, P) can hold something; the other tests are left out.
      `vu_stall`/`vu_mark` work on 4 lanes at once.
   Checks: VU1 2,597,868 and VU0 21,034,006 runs, 0 mismatches; 49 pictures and the sound recording identical to the old build.
   Real time with 2 mh2.exe tests running: old 21 underruns, new 0 (VU stage 13.8 s -> 8.2 s CPU). Frames 6150 to 7900 on a quiet PC: 0.
   `STATS_FROM=<frame>` prints the busy time of each stage; `scratch/inl.py <exe> <prof>` splits a profile by inline function and VU pair.

Fixes 2, 4, 5, 6, 7, 8, 9, 10, 12 and 13 correct shared runtime code. Tenchu, WRC and the other PS2 projects still have the old code.

## Facts about the game

- Time step: fn 0028cb48 reads T1_COUNT. dt = count / 576000. It wraps at 0.114 s.
- VU1 programs: 0fd0 static scenery (clipper 2610 to 2d08), 2d10 characters, 0f90 0700 1ed0 20b8 1a20 19e0 minor.
- GS origin: x = value / 16 - 1728, y = value / 16 - 1824.

## Off on purpose

- Widescreen (`ws_sync`): always 4:3. Primal's projection address is not known. A wide picture would only be stretched.
- Mouse look (`PRIMAL_CAMERA_KNOWN 0` in `pad.c`): Tenchu's camera addresses would write into unknown Primal memory.
- `HOOKS` and `CONST_PATCH` in `tools/recomp_ee.py` are empty. God mode and the lens-flare hook are never called.
- Vulkan draws the same picture as OpenGL on the scripted route to player control (9 pictures, v0.1.0). Not hand tested.
- `skip_intro` looks for Tenchu's movie file and does nothing.

## Open items

1. Not tested: memory card save and load, combat, any area after the first.
2. USB module import 4 is not implemented. File service sid 80000001 fn 255 answers zeros.
3. SPU2: the interrupt handler is ignored, noise and pitch modulation are missing. The reverb is not compared with a real PS2. In a 5-minute hand play, 301 of 1,266,694 ADPCM blocks had an invalid header. Cause unknown.
4. Done for v0.1.0: `vu_recipe.json` is Primal's (`tools/mkvurecipe.py`, all pieces are in the ELF). Run it again when a VU program is added.
   The launcher reads the IOP modules from the raw disc area (`raw_area` in `launcher/game.json`).
5. Pause menu: the two round portraits (Jen, Scree) are black. Cause unknown. It may be a missing render-to-texture picture.
6. Render targets: the game loads textures into the memory of its spare frame buffers (1180, 2300) and small targets (3a40, 3a80).
   `gs_gl.c` then reads the target back from the GPU and drops it: 12,315 read-backs in 70 s. Fast enough on an RX 7900 XTX, a risk on slow GPUs.
7. The green light in the hospital spirit scene and the purple view after a button press look intended. Not compared with a real PS2.
8. New areas may load new VU1 programs. They run interpreted and slow until recorded and compiled.
9. Widescreen, intro skip, god mode and mouse look are out of the Esc menu since v0.1.0. They need Primal's addresses.
