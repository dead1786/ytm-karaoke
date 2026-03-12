# YTM Karaoke 🎤

Desktop KTV lyrics overlay for YouTube Music on Windows.

![Python](https://img.shields.io/badge/python-3.10+-blue)
![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-brightgreen)
![License](https://img.shields.io/badge/license-MIT-yellow)

## Features

- **Auto-detect** currently playing song from YouTube Music via Windows Media Session API (GSMTC)
- **Auto-fetch synced lyrics** from multiple sources (LRCLIB + NetEase Cloud Music)
- **KTV-style color sweep** — smooth gradient fills each character as the song progresses
- **Classic KTV layout** — two lines alternating top-left / bottom-right
- **Always-on-top transparent overlay** — click-through, doesn't block your mouse
- **Simplified → Traditional Chinese** conversion (via OpenCC)
- **Customizable** — font, font size, colors (presets + custom picker), lyrics offset, position

## Screenshot

```
  正在唱的歌詞在這裡               ← top-left (singing, color sweep)
                    下一句等待中    → bottom-right (waiting)
```

## Install

```bash
pip install PyQt5 winrt-runtime winrt-Windows.Media.Control winrt-Windows.Foundation requests opencc-python-reimplemented
```

## Usage

**Double-click** `LaunchKTV.bat` or run:

```bash
pythonw ytm-karaoke.pyw
```

Play any song on YouTube Music in Chrome — lyrics appear automatically.

### System Tray Controls (right-click the blue **K** icon)

| Option | Description |
|--------|-------------|
| Demo | Test KTV effect without music |
| Unlock/Lock | Toggle drag to reposition |
| Font Size | 18–64 slider |
| Font | Microsoft JhengHei, DFKai-SB, etc. |
| Lyrics Offset | ±5000ms fine-tune sync |
| Colors | 5 presets + custom color picker |
| Quit | Exit |

## How It Works

1. **Media Monitor** — Polls Windows GSMTC every 500ms for song title, artist, and playback position. Uses `timeline.last_updated_time` for precise interpolation between updates.
2. **Lyrics Engine** — Searches LRCLIB (primary) then NetEase Cloud Music (fallback) for time-synced LRC lyrics. Results are cached locally.
3. **KTV Overlay** — PyQt5 transparent window with QPainterPath rendering. Color sweep uses clip-rect for smooth mid-character transitions. Weighted distribution gives CJK characters more time than spaces/punctuation.

## Requirements

- Windows 10/11
- Python 3.10+
- Google Chrome with YouTube Music
- Dependencies: PyQt5, winrt-runtime, winrt-Windows.Media.Control, winrt-Windows.Foundation, requests, opencc-python-reimplemented

## License

MIT
