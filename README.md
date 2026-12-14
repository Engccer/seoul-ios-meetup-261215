# Designing for VoiceOver First: Building Gildongmu as a Non-Developer

Slides for Hunyong Kim's talk at the Seoul iOS Meetup (Dev Korea), December 15, 2026.

- Slides: https://engccer.github.io/seoul-ios-meetup-261215/
- Gildongmu source code: https://github.com/Engccer/gildongmu

Use the Right and Left arrow keys (or Page Down and Page Up) to move through the slides. Press `H` (or click "Hide UI") to hide the top and bottom controls during presentation, and press `H` or `Esc` to show them again. "Document mode" shows every slide on one page.

## Live Luma Review Launcher (Presenter Only)

To start the live A11Y UX review directly from Slide 5 and display the findings on Slide 12:

```bash
python3 demo_runner.py
```

It automatically opens `http://127.0.0.1:8765/` in your default browser (pass `--no-browser` to skip, or `--fresh` to ignore cached results). When `GEMINI_API_KEY` is set, Slide 12 also generates an audio briefing with Gemini TTS and shows a Listen button alongside the total review time. The launcher controls appear only on `localhost` and stay hidden on the public GitHub Pages site.

