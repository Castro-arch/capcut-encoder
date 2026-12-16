<p align="center">
  <img src="web/icone.png" width="96" alt="Capcut Encoder icon">
</p>

<h1 align="center">Capcut Encoder</h1>

<p align="center">
  A background render queue for CapCut projects, in the spirit of Adobe Media Encoder.<br>
  Queue timelines, keep editing, and let the GPU export them one after another.
</p>

---

## Why

CapCut exports one video at a time and locks the editor while it does. Capcut Encoder
reads CapCut's project files directly and renders them with its own engine
(FFmpeg + NVIDIA NVENC), so you can queue many timelines, across many projects,
and keep working while they render.

- **Never touches CapCut.** It does not drive CapCut's UI or use its exporter.
  Projects are opened read-only, and a snapshot is taken when a job is queued.
- **Renders anything.** Features the engine does not reproduce yet become warnings
  with timestamps, not refusals. You always get a video.
- **Lightweight.** About 35 MB of RAM for the service. FFmpeg runs at below-normal
  priority and can be paused at any time, so the PC stays free.
- **Resumable.** Work is split into pieces. A crash, a pause or closing the app
  never loses finished pieces.

## Features

- Queue with drag-to-reorder, pause, resume, cancel, retry and rename
- Several timelines per project, added in one click
- Live preview frame, speed (× real time) and estimated finish time
- Detects when a queued project was changed in CapCut and offers the new version
- Missing media report (offline drives, moved files) before rendering
- Masks with feather, rotation and invert; CapCut's blur effect; keyframe animation of
  position, scale, rotation and opacity (linear interpolation)
- Export presets: built-in H.264, H.265, social 1080p 30 and light 720p review, plus your own
  (codec, quality, resolution, frame rate, audio bitrate), with hardware encoding and decoding
- Watched projects, the CapCut take on watch folders: when a watched timeline changes and then
  stays untouched for a few minutes, it is queued (or the queued job is refreshed) automatically
- Start with Windows, minimized to the tray
- Tray icon with notifications, optional shutdown when the queue finishes
- Local web UI served on `127.0.0.1`, protected by a per-session token

## Requirements

- Windows 10 or 11
- Python 3.12+
- [FFmpeg](https://ffmpeg.org/) on `PATH`, built with NVENC
- An NVIDIA GPU (NVENC); CPU fallback is not implemented yet
- CapCut desktop, for the projects to render
- Microsoft Edge (ships with Windows) for the app window

## Getting started

```powershell
git clone https://github.com/Castro-arch/capcut-encoder.git
cd capcut-encoder
pythonw "CapCut Encoder.pyw"
```

The app lists your CapCut projects from
`%LOCALAPPDATA%\CapCut\User Data\Projects\com.lveditor.draft`.

Options for `app/principal.py` (also accepted by the launcher):

| Option | Description |
| --- | --- |
| `--minimizado` | Start in the tray without opening the window |
| `--sem-bandeja` | Run without the tray icon |
| `--pasta-dados DIR` | Where the queue database and caches live (default `dados/`) |
| `--pasta-capcut DIR` | Read projects from another CapCut projects folder |
| `--porta N` | Local port (default `47821`, falls back to the next free one) |

### Command line

```powershell
python cli.py listar
python cli.py verificar "<project>" "<timeline>"
python cli.py renderizar "<project>" "<timeline>" out.mp4 [--ate SECONDS] [--hevc]
```

## Architecture

```
motor/                 Render engine
  leitor.py            Reads CapCut drafts (project.json, draft_content.json)
  modelo.py            Normalized timeline model
  verificador.py       What is supported, what becomes a warning, missing media
  planejador.py        Splits the timeline into pieces and picks a route per piece
                       (GPU passthrough, composited, black)
  executor.py          Runs FFmpeg per piece, resumes, pauses, joins with concat
app/                   Desktop app
  servidor.py          Local HTTP API + Server-Sent Events
  fila.py              SQLite job queue
  trabalhador.py       Background worker, one job at a time
  presets.py           Built-in and custom export presets
  vigia.py             Watched projects (auto-queue after edits settle)
  inicializacao.py     Start with Windows (HKCU Run entry)
  biblioteca.py        Project listing, details, covers, reports
  bandeja.py           Windows tray icon
  principal.py         Entry point, single instance, app window
web/                   UI (vanilla HTML, CSS and JS, no build step)
ferramentas/           Developer tools (icon build, comparison with CapCut exports)
testes/                Test suite with synthetic CapCut projects
```

## Development

```powershell
pip install -r requirements-dev.txt
python -m unittest testes.test_motor testes.test_app
```

Tests build their own synthetic media and CapCut-format projects
(`testes/fabrica.py`) with known answers, so they do not need real projects.

Commits follow [Conventional Commits](https://www.conventionalcommits.org/).

## Roadmap

- [x] Engine: cuts, speed, reverse, crop, position and scale, layers, audio
- [x] Desktop app with queue, tray and resumable renders
- [x] Presets editor, watched projects, start with Windows
- [x] Masks (line, mirror, circle, rectangle), blur effect, animated keyframes
  (position, scale, rotation, opacity)
- [ ] Text, transitions, entrance and exit animations, other video effects

## Disclaimer

Capcut Encoder is an independent project. It is not affiliated with, endorsed by or
sponsored by CapCut or ByteDance. CapCut is a trademark of its respective owner.

## License

[MIT](LICENSE)
