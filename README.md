# GOES Time-lapse Maker

Makes one H.265 time-lapse video per GOES image type from the images SatDump saves, at the original
resolution, in time order (from the timestamp in each file name).

![The main window](docs/screenshot.png)

## Install
Download a package from the [Releases page](https://github.com/KC9oXP/SatDumpTimeLapse/releases).

| Package | For |
|---|---|
| `...-windows-x64-installer.exe` | Windows 10/11. Installs for your user, no admin needed |
| `...-windows-x64-portable.zip` | Windows 10/11. Unzip anywhere and run `SatDumpTimeLapse.exe`; settings stay in that folder |
| `...-linux-all.deb` | Debian and Ubuntu: `sudo apt install ./SatDumpTimeLapse-*-linux-all.deb` |
| `...-x86_64.AppImage` | Other Linux (glibc 2.35 or newer): make it executable and run it |

**ffmpeg** is also needed. The Windows app offers to install it with winget, and the .deb installs it for you.
For the AppImage, install it with your package manager.

The first time it runs, the app asks for SatDump's live output folder (the **Live Processing Directory** in
SatDump's settings).

## Works with both SatDump layouts
- **Organized layout** (the [KC9oXP SatDump fork](https://github.com/KC9oXP/SatDump)):
  `<Live Output>\GOES\<sat>\<view>\<type>\..._2026-12-03_00-00-21Z.png`
- **Old stock SatDump layout** (1.x): `<Live Output>\<session>\IMAGES\<sat>\<view>\2026-12-03_00-00-21\abi_rgb_<Name>[_map].png`
  and `G19_13_20261203T000021Z.png` (also the `L2` folder). Tick **Old SatDump layout in** and point it at your Live Output folder.

Old file names map to the same type names (`abi_rgb_ABI_False_Color_map.png` -> `ABI False Color (map)`,
`G19_13_...` -> `Channel 13`), so images from both layouts go into one video per type. Duplicates
(same type and time) are used once.

## Use
- Select types and click **Build / update selected**, or click **Build / update ALL**.
- Videos go to `<Videos to>\<sat>\<view>\<type>\<name>_timelapse.mp4`.
- Updates only encode the new images, then join them onto the video (no re-encode), so they take seconds.
- Tick **Auto-update every N min** and leave the window open to keep all videos current.
- Double-click a row to play its video.

## Settings
- **FPS**: frames per second of the time-lapse (default 15).
- **Encoder**: `nvenc_hevc` (NVIDIA GPU, fast), `x265` (CPU, smaller files, slower), `x264` (plays everywhere).
  The first run picks `x265` if there is no NVIDIA encoder.
- **Quality**: lower = better and bigger. 26 is a good default for H.265.
- **Types at once**: how many image types are encoded in parallel (default 3).
- **Date/time stamp**: burns each image's UTC time (from its file name) into the frame. Pick a corner/edge,
  or **Custom X/Y** for an exact spot in pixels from the top-left. Text size 0 = automatic; color is any
  ffmpeg color name or hex like `#FFCC00`.

- **Delete photos after they are added to a video** (off by default): pick **Right away** or a number of days.
  See below.

Changing encoder, quality, FPS or stamp settings rebuilds a video from scratch the next time it is updated.

Settings are kept in `%APPDATA%\SatDumpTimeLapse\config.json` on Windows and
`~/.config/satdump-timelapse/config.json` on Linux.

## Deleting photos
Photos are deleted permanently, during an update (a build, an auto-update or `--update-all`).
- Only photos that are known to be in the video are deleted, and only after the finished video has been checked
  to hold every frame. Photos that arrived too late for the video, or that ffmpeg had a problem with, are kept.
- The days count from when the photo was added to the video. For videos made before v1.2.0, they count from the
  first update with v1.2.0.
- The hard-linked copy in SatDump's `GOES\_raw` folder is deleted too, otherwise no disk space would be freed.
  SatDump can't reprocess those images afterwards.
- Photos SatDump saved in the last 2 hours are always kept, because SatDump still uses them to make composites
  (`delete_min_age_hours` in `config.json`).
- A video whose photos are gone can't be rebuilt. If you change encoder, quality, FPS or stamp settings, it keeps
  growing with the settings it was made with. To start a new one, move its folder somewhere else.

## Speed
- Images are fed to ffmpeg through a pipe and decoded on all CPU cores.
- NVENC uses preset p4 with split-frame encoding, which uses both encoder chips on RTX 40-series cards.
  The app turns split mode off by itself if your GPU doesn't support it.
- Benchmark on a Ryzen 9 7900X3D + RTX 4070 Ti, three 5424x5424 Full Disk types (1087 frames) with the date stamp:
  158 s before, 19 s after (about 57 frames/s).

## Without the window
`SatDumpTimeLapse.exe --update-all` (Linux: `satdump-timelapse --update-all`) updates every video and writes
`timelapse_log.txt` in the videos folder. It can be used from Task Scheduler or cron.

## Playing
Full Disk videos are 5424x5424 H.265. VLC or mpv play them; the Windows Films & TV app needs the HEVC extension.

## Run from source
Needs Python 3 and ffmpeg. `install.ps1` installs ffmpeg with winget and makes a desktop shortcut.

## Build the packages
- Windows (PowerShell): `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "packaging\windows\build.ps1"`
- Linux: `bash packaging/linux/build.sh`

GitHub builds and checks all four packages on every push to `main`. Pushing a `v*` tag publishes them.
