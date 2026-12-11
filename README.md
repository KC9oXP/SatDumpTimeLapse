# GOES Time-lapse Maker

Makes one H.265 video per image type from `E:\Z_Satdump\Live Output\GOES\<sat>\<view>\<type>\`,
at the original resolution, in time order (from the timestamp in each file name).

Videos go to `E:\Z_Satdump\Timelapses\<sat>\<view>\<type>\<name>_timelapse.mp4`.

## Works with both SatDump layouts
- **Organized layout** (the KC9oXP SatDump fork): `<Live Output>\GOES\<sat>\<view>\<type>\..._2026-12-03_00-00-21Z.png`
- **Old stock SatDump layout** (1.x): `<Live Output>\<session>\IMAGES\<sat>\<view>\2026-12-03_00-00-21\abi_rgb_<Name>[_map].png`
  and `G19_13_20261203T000021Z.png` (also the `L2` folder). Tick **Old SatDump layout in** and point it at your Live Output folder.

Old file names map to the same type names (`abi_rgb_ABI_False_Color_map.png` -> `ABI False Color (map)`,
`G19_13_...` -> `Channel 13`), so images from both layouts go into one video per type. Duplicates
(same type and time) are used once.

## Use
- Double-click **GOES Time-lapse Maker** on the desktop.
- Select types, click **Build / update selected**, or **Build / update ALL**.
- Updates only encode the new images, then join them onto the video (no re-encode), so they take seconds.
- Tick **Auto-update every N min** and leave the window open to keep all videos current.
- Double-click a row to play its video.

## Speed
- Images are fed to ffmpeg through a pipe and decoded on all CPU cores.
- NVENC uses preset p4 with split-frame encoding, which uses both encoder chips on RTX 40-series cards.
  The app turns split mode off by itself if your GPU doesn't support it.
- **Types at once** (default 3) encodes several image types in parallel.
- Benchmark on a Ryzen 9 7900X3D + RTX 4070 Ti, three 5424x5424 Full Disk types (1087 frames) with the date stamp:
  158 s before, 19 s after (about 57 frames/s).

## Settings
- **FPS**: frames per second of the time-lapse (default 15).
- **Encoder**: `nvenc_hevc` (RTX GPU, fast, default), `x265` (CPU, smaller files, slower), `x264` (plays everywhere).
- **Quality**: lower = better and bigger. 26 is a good default for H.265.
- **Date/time stamp**: burns each image's UTC time (from its file name) into the frame. Pick a corner/edge,
  or **Custom X/Y** for an exact spot in pixels from the top-left. Text size 0 = automatic; color is any
  ffmpeg color name or hex like `#FFCC00`.
Changing encoder, quality, FPS or stamp settings rebuilds a video from scratch the next time it is updated.

## Without the window
`pythonw timelapse_maker.py --update-all` updates every video and writes to `E:\Z_Satdump\Timelapses\timelapse_log.txt`
(can be used from Task Scheduler).

## Playing
Full Disk videos are 5424x5424 H.265. VLC or mpv play them; the Windows Films & TV app needs the HEVC extension.
