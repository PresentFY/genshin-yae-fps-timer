# Yae Miko Totem & FPS Timer (for Genshin Impact)

A lightweight, transparent desktop overlay that keeps Yae Miko's totem attacks, 3E charge readiness, VV 4pc shred, and Odette's Cryo partner attacks synced to your real framerate.

> **[Download the latest Windows release here](https://github.com/PresentFY/genshin-yae-fps-timer/releases)** — No Python installation required.

## Why This Tool?

In Genshin Impact, playing at higher framerates (like 116, 120, 177, or 384 FPS) changes how fast Yae Miko's totems attack. Standard fixed timers drift out of sync, and simple key listeners misfire when you mash `E` or use a macro. This overlay tracks your real framerate and checks the small skill charge icons on screen so your timers stay accurate in combat.

## What You See on Screen

<table>
  <tr>
    <td align="center" valign="middle">
      <img width="220" alt="Full HUD Preview 1" src="https://github.com/user-attachments/assets/5a3a8f2d-864d-4a6b-8a27-40400e83fda0" />
    </td>
    <td align="center" valign="middle">
      <img width="220" alt="Full HUD Preview 2" src="https://github.com/user-attachments/assets/96d20e18-edfd-4331-ba6e-c289847d8998" />
    </td>
    <td align="center" valign="middle">
      <img width="190" alt="Minimal Dual-Lamp 1" src="https://github.com/user-attachments/assets/c1c77bfb-5985-4311-9d71-0f2a84e3da70" /><br /><br />
      <img width="190" alt="Minimal Dual-Lamp 2" src="https://github.com/user-attachments/assets/c12cb94a-8a70-4dc9-8a86-71ff22170814" />
    </td>
  </tr>
  <tr>
    <td align="center" colspan="2"><sub><b>Full Trefoil HUD</b> (Recommended)</sub></td>
    <td align="center"><sub><b>Minimal Dual-Lamp</b> (<code>Alt+M</code>)</sub></td>
  </tr>
</table>

- **3 Purple Totem Bars (Outer Trefoil)**: Tracks each Sesshou Sakura's countdown until its next strike in clockwise order (`12 o'clock` = oldest totem to overwrite, `8 o'clock` = second oldest, `4 o'clock` = newest). Slot positions briefly freeze during rapid `E` combos so they never jump around while you cast.
- **3E Readiness Brightness Cue**: The entire purple trefoil **lights up** when your skill charges will be ready for a full 3E rotation by the end of the current cycle, and **dims** when you don't have enough charges yet.
- **Center FPS & Cast-Beat Ring**: Shows your live (or locked) FPS in the center, plus a **white inner ring** that sweeps for `0.5s` each time you press `E` to help you pace rapid 3E casts.
- **Inner 3 Sectors (VV 4pc & Odette Cryo Link)**:
  - **Green (VV 4pc 10s Shred)**: Starts a 10-second countdown when you press `E` or `Q` on your Anemo slot.
  - **Ice-Blue (Odette 2.0s Cryo Partner)**: During the **final 1/3 of VV duration (≤ 3.3s)** or when VV is inactive, the sectors automatically switch back to ice-blue to show Odette's 2.0-second Cryo attack interval.
- **Tip Dots (Electro ICD — Experimental)**: Small dots at the tip of each blade attempt to highlight which hit applies Electro. *Note: This prediction is not very accurate in real combat—feel free to ignore it.*
- **Minimal Dual-Lamp View (`Alt+M`)**: A stripped-down view showing only a purple lamp, FPS number, and blue lamp. *Note: This simplified mode has not been actively updated for a while; the default Full HUD is recommended.*

## Right-Click Menu & All Settings

<table>
  <tr>
    <td valign="top" width="320">
      <img width="300" alt="Right-Click Menu" src="https://github.com/user-attachments/assets/be3269a9-587f-4b6a-bcf7-72b97493d382" />
    </td>
    <td valign="top">
      <p>Right-click the overlay anytime to configure everything (all settings and screen position are saved automatically):</p>
      <ul>
        <li><b>FPS Mode</b>:
          <ul>
            <li><b>RTSS Live FPS</b> — Reads real-time frame timing directly from RTSS.</li>
            <li><b>Manual Fixed FPS (External Cap)</b> — For RTSS / GPU driver caps (no offset).</li>
            <li><b>Manual Fixed FPS (Internal Cap)</b> — For in-game / unlocker caps (includes <code>-0.1ms</code> offset), with common presets (<code>60</code>–<code>384</code>) and custom decimal input (<code>20</code>–<code>1666</code>).</li>
            <li><b>RTSS Fallback FPS</b> — Choose <code>60</code> or <code>120</code> FPS when RTSS is not running.</li>
          </ul>
        </li>
        <li><b>Audio Cues</b>:
          <ul>
            <li><b>Odette Cryo-Hit Chime</b> (ON by default) — Plays a crisp audio chime whenever Odette's Cryo partner strikes.</li>
            <li><b>Yae Safe-Overwrite Cue</b> (OFF by default) — Optional soft chime when the oldest totem enters the overwrite window.</li>
          </ul>
        </li>
        <li><b>Kit &amp; Party Slots</b>:
          <ul>
            <li><b>Kit Mode</b> — Switch between <b>7.x Enhanced</b> (<code>24.5s</code> duration, Burst keeps totems) and <b>Base</b> (<code>14.5s</code>, Burst clears totems).</li>
            <li><b>Yae Key Mode &amp; Slot</b> — Global <code>E</code> (default) or locked to Party Slot <code>1–4</code>.</li>
            <li><b>Odette Cryo Link &amp; Q Refresh Slot</b> — Auto-detects Odette's <code>E1</code> blue icon; optionally bind Slot <code>1–4</code> so pressing <code>Q</code> refreshes her 21s partner duration.</li>
            <li><b>Anemo / VV 4pc Slot</b> — Bound to Slot <code>4</code> by default (change to <code>1–4</code> or disable).</li>
          </ul>
        </li>
        <li><b>Pixel Verifier</b>: Reads the 3 cyan skill charge diamonds (prevents spam-<code>E</code> / macro misfires) and Odette's <code>E2</code> blue icon. Automatically falls back to <code>0.42s</code> key debounce if disabled or unavailable.</li>
        <li><b>Position &amp; Language</b>: <b>Recenter Above Character</b> (avoids the center cursor area) and <b>English / Chinese</b> toggle (auto-detects your Windows language on first launch).</li>
      </ul>
    </td>
  </tr>
</table>

## Download & Quick Start

1. Go to **[Releases](https://github.com/PresentFY/genshin-yae-fps-timer/releases)**:
   - **`v7.2.1` (`YaeFPSTimer-win64.zip`) — Recommended**: Latest optimized build with lower CPU usage and manual Fixed FPS switching.
   - **`v7.2.0` (`YaeFPSTimer-Legacy-win64.zip`) — Fallback**: Original unoptimized stable build kept as a backup.
2. **Extract the entire `.zip` folder first** (do not run the `.exe` directly inside the zip preview).
3. Run **`YaeFPSTimer.exe`** and click **Yes** on the Windows administrator prompt (required so global hotkeys work while Genshin Impact is focused).

## Hotkeys

| Key | Action |
| :--- | :--- |
| **Left Drag** | Move overlay |
| **Right-Click** | Open settings menu |
| **`F10`** | Calibrate skill icons (hover over each of the 3 cyan charge diamonds in-game and press `F10` three times) |
| **`F9`** / **`Alt+R`** | Reset all timers |
| **`Alt+M`** | Toggle Full HUD / Minimal mode |
| **`Alt+T`** / **`Alt+V`** / **`Alt+O`** | Test Yae / VV / Odette timers on desktop |

## Is It Safe?

**Yes.** It never reads or modifies game files or game memory. It only checks your framerate, listens to `E` / `Q` / `1-4` keys, and reads a tiny pixel area around the skill icon. Official `.zip` releases are compiled directly from this public source code via **GitHub Actions** (Windows Defender warnings on PyInstaller `.exe` files are common false positives).

## Run from Source (Optional)

```bash
pip install -r requirements.txt
python yae_fps_timer.py
```


*Built with AI-assisted coding; all timing logic, HUD design, and in-game testing were directed and verified by me.*
