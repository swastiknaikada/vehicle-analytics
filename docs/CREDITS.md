# Credits and third-party assets

## Demo traffic video

**Motorway A40 — on bridge above the traffic**
- Author: Kathinka Engels (photographer, video recordist, sound recordist)
- Source: <https://commons.wikimedia.org/wiki/File:Motorway_A40_-_on_bridge_above_the_traffic.webm>
- Original project: <http://www.soundsofchanges.eu/sound/motorway-a40-on-bridge-above-the-traffic>
- License: **Creative Commons Attribution 3.0** (CC BY 3.0)
  <https://creativecommons.org/licenses/by/3.0>

The video is looped by FFmpeg as the simulated camera feed. It is downloaded at
setup time and is not committed to the repository.

## Models

- **TrafficCamNet / ResNet-10** and **Secondary_CarColor / ResNet-18**: sample
  models bundled with the NVIDIA DeepStream SDK. Use is governed by the NVIDIA
  DeepStream SDK license.
- **YOLOv8n** weights (Windows fallback only): Ultralytics, AGPL-3.0.
  <https://github.com/ultralytics/ultralytics>

## Software

| Project | License |
|---|---|
| MediaMTX | MIT |
| NVIDIA DeepStream SDK | NVIDIA SDK license |
| PostgreSQL | PostgreSQL License |
| React / Vite / Recharts / hls.js | MIT |
| Express / pg | MIT |
| Ultralytics YOLOv8 | AGPL-3.0 |
| FFmpeg | LGPL/GPL (build dependent) |

## Icons

The dashboard icons are small original SVG paths defined in
`frontend/src/Icon.jsx`, not a third-party icon pack.
