# Upscale Studio

A **100% offline** Windows app that upscales **videos** (to 1080p, 1440p or 4K) and **pictures** (2×, 3×, 4× or to a set resolution) with AI on your own GPU.
It uses no accounts, no cloud and no paid APIs.

* **AI engine:** [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) (ncnn + Vulkan). Runs on **NVIDIA, AMD and Intel** GPUs. No CUDA install needed.
* **Video engine:** [FFmpeg](https://ffmpeg.org) for decoding, high-quality encoding and copying your audio untouched.
* **Interface:** Qt (PySide6). Dark UI with a visual library and a built-in player.

---

## Get the .exe

### Option A: build it on your PC (about 5 minutes, one time)
1. Install **Python 3.12** from python.org. During setup, tick **"Add python.exe to PATH"**.
2. Double-click **`build.bat`**.
3. Your app is in **`dist\UpscaleStudio\UpscaleStudio.exe`**. A portable `dist\UpscaleStudio-win64.zip` is also created.

The build downloads FFmpeg and Real-ESRGAN once and verifies their SHA-256 checksums.
After that, the app never uses the internet.
Keep `UpscaleStudio.exe` inside its folder, because it needs the `_internal` and `tools` folders next to it.
You can make a desktop shortcut to it.

### Option B: let GitHub build it (free)
1. Push this folder to a GitHub repo.
2. Go to **Actions → "Build Windows app" → Run workflow**.
3. Download the `UpscaleStudio-win64` artifact.

---

## Using it

### Upscale
1. **Load a video.** Drag it onto the window, or click **Browse…**. The app shows its resolution, fps, duration, size and audio.
2. **Pick a target resolution:** 1080p, 1440p or 4K. The target applies to the short side, so portrait phone videos work too. Aspect ratio is always preserved.
3. **Pick a style:**

   | Style | Model | Best for |
   |---|---|---|
   | **Live-action** | Real-ESRGAN x4plus | Camera footage, film, people, nature (slowest, most detail) |
   | **Animation / 3D** | AnimeVideo v3 (×2/×3/×4) | Anime, cartoons, 3D renders, games (fastest, temporally stable) |
   | **Animation (max detail)** | x4plus-anime | Drawn content where you want maximum sharpness |

4. **Run a quick test preview** (recommended). Choose a start point and a 2–10 s clip length.
   You get a **before/after slider** (scroll to zoom, right-drag to pan) and the clip itself to play.
   If you like the result, click **"Looks good: upscale the full video"**.
5. **Upscale full video.** You get live progress: frame count, fps, elapsed time, time remaining and the latest upscaled frame.
   **Cancel** works at any time.

**Output settings**
* **Format:** H.264 (plays everywhere) or H.265/HEVC (about 40% smaller).
* **Quality:** High, Very high or Visually lossless.
* **Save to:** this folder is also your Library.
* **Advanced:**
  * **GPU picker**, if you have more than one GPU.
  * **Tile size**: lower it if you see "out of memory" on GPUs with 4 GB or less.
  * **TTA**: slightly cleaner results, about 8× slower.

### Pictures
1. **Load pictures.** Drag one or many pictures onto the window, or use **Browse…** (you can select several).
   * Supported formats: JPG, PNG, WebP, BMP and TIFF.
   * The page switches to picture mode by itself.
2. **Pick a size:** **2×, 3× or 4×**, or **1080p / 1440p / 4K**. The resolution options set the short side and keep the aspect ratio.
3. **Pick a style:** **Live-action / Photo** for photos, **Animation / 3D** for art, screenshots and renders.
4. **Pick a format:** **PNG** (lossless), **JPEG** or **WebP** (both at quality 95).
5. Click **Upscale picture(s)**. A before/after view opens when it's done.

How pictures are handled:
* **Phone photos come out upright.** The app applies the EXIF rotation.
* **Photo info is kept:** EXIF data (camera, date…) and the colour profile are copied to the new file.
* **Transparency is kept** in PNG and WebP. JPEG has no transparency, so transparent areas become white.
* **Batches keep going:** a picture that can't be read is skipped and the rest still finish.

### Library
* **Grid of finished videos and pictures:** each card shows a thumbnail, resolution badge, duration (or "Picture"), file size and date.
* **Filter:** show videos, pictures, or both.
* **Search and sort:** by newest, oldest, name, size or resolution.
* **Built-in player:** play/pause, seek, volume and fullscreen (double-click the video; Esc exits).
* **Pictures** show in the side panel. Double-click one to open it full size in your default viewer.
* **Actions:** Open file location, Rename and Delete (Delete moves the file to the Recycle Bin). They're also in the right-click menu.
* **Auto-updates:** the grid updates automatically when files change in the folder.

---

## Quality and safety
* **Your source file is only ever read.** It is never modified, moved or renamed.
* **Original audio is copied bit-for-bit.** All audio tracks are kept.
  * MP4 can't hold some audio formats, such as PCM, DTS or TrueHD. For those, the output becomes **.mkv** so the audio still doesn't need converting.
  * The app only falls back to AAC 320 kbps if neither works.
* **Clean output:**
  * Frames are passed as lossless PNG between stages.
  * The final resize to the exact target uses Lanczos.
  * Encoding uses x264/x265 with CRF quality and correct BT.709 colour tags.
  * The decoder applies the right colour matrix, rotation (phone videos) and deinterlacing automatically.
* **Temporary files are always deleted**, whether the job finishes, fails or is cancelled.
  * Frames are processed in small batches, so temp disk use stays small even for long videos.
  * Leftovers from a crash or power cut are removed the next time the app starts.
  * The temp location is `%LOCALAPPDATA%\UpscaleStudio\work`.
* **Data locations:**
  * Settings, the library index and thumbnails: `%APPDATA%\UpscaleStudio`
  * Finished videos (default): `%USERPROFILE%\Videos\Upscaled`

## Speed expectations
AI upscaling is heavy. Rough speeds on a mid-range GPU (RTX 3060 class):
* **Animation / 3D, 480p → 1080p:** about 10–25 fps.
* **Live-action ×4, 480p → 4K:** about 1–3 fps.
* **1080p sources with the ×4 live-action model:** much slower, because the model always works at ×4 internally.

Use the test preview to see real numbers for your machine. Only one app instance runs at a time.

## Troubleshooting
* **"No Vulkan GPU found":** update your graphics driver (NVIDIA, AMD or Intel).
* **"GPU ran out of memory":** Advanced → Tile size → 128 (or 64).
* **Error details:** click **Show details** under the progress bar. The last error is also saved to `%APPDATA%\UpscaleStudio\last_error.log`.

## Run from source (developers)
```bat
py -3 -m venv .venv && .venv\Scripts\pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File build\fetch_tools.ps1
.venv\Scripts\python main.py
```
Pipeline tests (Linux/macOS with FFmpeg installed; they use a stand-in upscaler, so no GPU is needed): `python tests/test_engine.py` and `python tests/test_images.py`

## Project layout
```
main.py                     entry point
upscale_studio/engine.py    video pipeline: decode -> Real-ESRGAN batches -> encode -> mux original audio
upscale_studio/image_engine.py  picture pipeline: EXIF/alpha-aware load -> Real-ESRGAN -> PNG/JPEG/WebP
upscale_studio/media.py     ffprobe/ffmpeg helpers
upscale_studio/library.py   library index, thumbnails, rename/delete
upscale_studio/gui/         main window, Upscale page, Library page, player, before/after view
build.bat, UpscaleStudio.spec, build/fetch_tools.ps1   Windows build
```

## Licenses
* **App code:** yours to use.
* **Bundled third-party software:**
  * PySide6/Qt: LGPLv3
  * FFmpeg (gyan.dev build): GPLv3
  * Real-ESRGAN ncnn Vulkan and models: BSD-3-Clause

  Their license files are copied into `tools\`. This is fine for personal use. If you redistribute the app, include those licenses.
