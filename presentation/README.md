# Smart Campus 3D Defense: source

## Files
- `index.html`: the whole presentation (HTML, CSS and JavaScript in one file). Edit text, slides, colors and the 3D scenes here.
- `three.min.js`: the three.js library (MIT) that draws the 3D.
- `campus_model.json`: the maquette's 3D model (the SolidWorks/CAD export, converted from campus_model.glb).
- `img/`: component photos, wiring schematic and dashboard screenshots.
- `tools/`: helper scripts (see below).

## Run it
The page loads the model with fetch, so open it through a small local server, not by double-click:

    cd SmartCampus_Defense_source
    python -m http.server 8000

Then open http://localhost:8000 in Chrome or Edge. Arrow keys move between slides; F11 for full screen.

## Where things are in index.html
- Colors: the `:root` line at the top of `<style>`.
- Slide text: the `<section class="s" data-id="...">` blocks, one per slide.
- Team names and speaker order: the `TEAM` array at the start of the script.
- Camera, time of day and animation of each slide: the `SL` array (one entry per slide, same ids as the sections).
- Day simulation (schedule, rules, energy): the `simApi` block; lecture times are in `LEC`.

## Tools
- `python tools/build_offline.py`: makes `SmartCampus_Defense_offline.html`, one file that works by double-click without internet.
- `python tools/glb_to_json.py campus_model.glb`: regenerates `campus_model.json` if the CAD model changes.
- `tools/capture_slides.js` and `tools/build_pptx.js`: the scripts used for the PowerPoint backup (Node.js with Playwright and pptxgenjs). Paths inside them point to the build machine, so adjust them before use.
