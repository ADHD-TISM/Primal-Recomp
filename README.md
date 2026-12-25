# Primal Recomp

> **Early test version.** The game boots, plays its movies and scenes, and gives
> you control in the first area. Everything after that area is **not checked**.
> Saving is not checked either. If the game reaches code that was not translated,
> it stops with a message.

A native Windows build of **Primal** (PlayStation 2, USA, SCUS-97142). The game's
own program is translated to C and compiled for the PC. It is not an emulator: the
game code runs natively, and a small runtime stands in for the PS2 hardware.
Graphics run on your GPU through OpenGL or Vulkan.

**No game data is included.** You need your own copy of the game. The build reads
the code from your disc and generates the C sources on your PC.

## How to play

1. Get [RecompLauncher](https://recomplauncher.com) and add this game from the
   [latest release](https://github.com/ADHD-TISM/Primal-Recomp/releases)
   (Settings > Bring Your Games > Pick a Folder, with the release zip unpacked).
2. Pick your own disc image: **Primal, USA (SCUS-97142), version 1.00**, as an
   `.iso`, or a `.chd` that RecompLauncher turns into an `.iso` beside it.
3. Run the setup step with the download box ticked. It downloads the C compiler
   and this project's source (about 190 MB) and builds the game.
4. Press Play. Settings are on the game's page and in the in-game menu (Esc, or
   Select+Start on a gamepad).

## What works

- Logos, title screen, main menu, new game, the opening movie and the hospital
  scene, with sound, music and the PS2's echo effects.
- Player control in the first area, the pause menu and its map.
- Full speed on a fast PC.
- Keyboard and gamepads (SDL 3, which the setup step downloads), with vibration,
  a dead zone setting and button remapping.
- Internal resolution up to 8x, picture filters (FSR 1 among them), windowed or
  full screen, V-Sync.

## Known problems

- The two round portraits in the pause menu are black.
- Not checked: any area after the first, fighting, saving and loading.
- The picture is always 4:3. There is no widescreen yet.
- New areas can run slowly: some of their graphics programs are not compiled yet.
- Vulkan has had only a short test. OpenGL is the default.
- If the camera turns the wrong way for you, swap "Right stick left" and "Right
  stick right" under "Remap controller" in the Esc menu.

If you get further, please open an issue and say how it went. Attach `primal.log`
("Open log folder" in the Esc menu). Your user folder is written as
`%USERPROFILE%` in it. If the game crashes, it also leaves `primal_crash.txt`,
`primal_crash.dmp` and `primal_crash.ini` next to the log. The dump holds folder
names and pieces of the game's memory. The files stay on your PC until you attach
them.

## Building (developers)

Tools: Git Bash, Python 3, and clang (llvm-mingw).

The simplest way is the launcher's own script. It does every step from the disc
image and keeps everything in the folder you name:

    python -I launcher/ps2launcher.py --root <folder> --disc=<image.iso> prepare --accept-downloads
    python -I launcher/ps2launcher.py --root <folder> --disc=<image.iso> run

It builds the newest released version of this project. To build your own changes,
copy your `primalrecomp` folder into `<folder>` first.

`primalrecomp/NOTES.md` has the current state, the fixes made so far and the open
items.

## Credits

The runtime started as a copy of the
[Tenchu: Fatal Shadows Recomp](https://github.com/ADHD-TISM/Tenchu-Fatal-Shadows-Recomp)
runtime. Third-party code is listed in `primalrecomp/THIRD_PARTY_LICENSES.txt`.

Primal is a trademark of its owners. This project is not affiliated with or
endorsed by Sony.

## License

MIT, for the code in this repository only. See `LICENSE`.
