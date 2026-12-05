---
name: visual-novel-generator
description: "Generate complete Godot 4.7 visual novel projects with branching dialogue, relationship tracking, multi-endings, and typewriter effects. Use when the user says 'visual novel', '视觉小说', 'VN', 'galgame', '互动小说游戏', 'dialogue game', or wants a polished dialogue-driven game from text."
---

# Visual Novel Generator

Generates a complete Godot 4.7 visual novel project with a sophisticated three-stage pipeline: outline → branch planning → dialogue generation. Produces a runnable Godot project with typewriter effects, choice systems, relationship tracking, and multiple endings.

## Quick Start

```bash
cd /path/to/text2game

# Step 1: Analyze text (if not already done)
uv run python -m pi_mode.analyze <text_file.txt> -o analysis.json

# Step 2: Generate visual novel
uv run python -m pi_mode.generate -a analysis.json -t visual_novel -n my_vn
```

Output: `generated_games/my_vn/` — a complete Godot 4.7 project. Open in Godot Editor or run with `godot --path generated_games/my_vn`.

## Pipeline Overview

```
analysis.json
    ↓
Stage 1: Outline Generation (prompts/outline.txt)
    → logline, 3-act structure, branch points, character arcs, ending variants
    ↓
Stage 2: Branch Planning (prompts/branch_planning.txt)
    → per-event: 2-3 directions with emotional tone, action, consequence, ending bias
    ↓
Stage 3: Dialogue Generation (prompts/vn_branches.txt)
    → chapter lines, choice points, branch-specific dialogue with consequences
    ↓
Godot Project Generation
    → project.godot, scenes (.tscn), scripts (.gd), data (JSON)
```

## CLI Commands

### Generate from analysis.json (recommended)

```bash
uv run python -m pi_mode.generate -a <analysis.json> -t visual_novel -n my_vn
```

### Generate without LLM (template fallback)

```bash
uv run python -m pi_mode.generate -a <analysis.json> -t visual_novel -n my_vn --no-llm
```

### Manage cache

```bash
uv run python -m pi_mode.generate --cache-info       # Show VN cache stats
uv run python -m pi_mode.generate --clear-cache       # Clear VN cache
```

### Common Flags

| Flag | Description |
|------|-------------|
| `-a <path>` | Analysis JSON file (required) |
| `-n <name>` | Output folder name (default: derived from world name) |
| `-o <dir>` | Output directory (default: ./generated_games) |
| `--no-llm` | Use template branching (skips all 3 LLM stages) |

## How It Works

### Stage 1: Outline Generation

Uses `prompts/outline.txt` to create a high-level story structure:
- **Logline**: One-sentence summary (protagonist + core conflict + ending direction)
- **3-act structure**: Setup → Conflict → Resolution with key events and emotional arcs
- **Branch points**: At least 2 meaningful divergence points
- **Character arcs**: Growth/transformation trajectories for 2-4 main characters
- **Ending variants**: Good/normal/bad endings with achievement conditions

### Stage 2: Branch Planning

For each event, plans 2-3 branching directions with:
- **Emotional tone**: How the scene feels
- **Key action**: What happens
- **Plot consequence**: How it affects the story
- **Character impact**: Effect on relationships
- **Ending bias**: Shift toward good/normal/bad ending

### Stage 3: Dialogue Generation

Based on branch plans, generates:
- **Chapter lines**: Narrative text with character dialogue
- **Choice points**: Player decisions with sub-text hints
- **Branch plays**: Branch-specific dialogue with relationship/flag consequences

### Godot Project Features

- **Typewriter effect**: Text appears character by character
- **Choice system**: Click choices with sub-text hints
- **Relationship tracking**: Values change based on choices
- **Flag system**: State management for branching paths
- **Multi-ending**: Good/normal/bad determined by accumulated choices
- **Knowledge fragments**: Collectible information pieces
- **Choice summary**: Review decisions before ending

## Output Structure

```
generated_games/<name>/
├── project.godot              # Project config (autoload added when media layer is on)
├── data/
│   ├── story.json             # All dialogue lines and choices
│   ├── characters.json        # Character profiles
│   ├── relationships.json     # Relationship definitions
│   ├── endings.json           # Ending text
│   ├── knowledge.json         # Collectible knowledge fragments
│   ├── world.json             # World setting
│   ├── analysis_full.json     # Full analysis result
│   ├── media_plan.json        # Media plan (only with --with-media-plan)
│   └── media_bind.json        # Media binding contract (runtime's only source)
├── scenes/
│   ├── game.tscn              # Main game scene
│   └── main_menu.tscn         # Main menu
├── scripts/
│   ├── game_scene.gd          # Typewriter / choices / endings / knowledge
│   ├── data_manager.gd        # Data loading and state
│   ├── main_menu.gd           # Main menu
│   └── t2g_media_layer.gd     # Optional media layer (autoload T2GMedia, deletable)
├── resources/
│   ├── images/                # Backgrounds / portraits (optional, degrades)
│   ├── video/                 # Animated backgrounds .ogv (optional, falls back to image)
│   ├── music/                 # BGM (optional, silent when missing)
│   └── sounds/
└── assets/                    # Media task table / report (after `pi_mode.media plan`)
```

Deleting `scripts/t2g_media_layer.gd` and the `[autoload]` block returns the project
to a no-media-layer state; deleting assets under `resources/` returns it to
solid color + silhouette + silence (the game stays playable either way).

## Prompt Templates

| Prompt | Purpose |
|--------|---------|
| `outline.txt` | Generate 3-act story structure with branch points |
| `branch_planning.txt` | Plan branching directions per event |
| `vn_branches.txt` | Generate specific dialogue from branch plans |
| `media_plan.txt` | Decide which backgrounds/portraits/videos/music are worth making (plan only) |

## Media (optional)

```bash
uv run python -m pi_mode.generate -a analysis.json -t visual_novel -n my_vn --with-media-plan
uv run python -m pi_mode.media generated_games/my_vn plan   # tasks + human-readable report
uv run python -m pi_mode.media generated_games/my_vn status # tasks / report / external caps
```

`--media-layer auto|off|force` controls whether the optional runtime layer
(`scripts/t2g_media_layer.gd`, autoload `T2GMedia`) is injected. In `auto` mode it
steps aside when the project already has an external media/audio layer.
See `docs/MEDIA_SKELETON.md` and the `media-generator` skill.

## LLM Configuration

Requires a running LLM server (default: LM Studio at localhost:1234/v1).

Configure via `.env`:
```
LLM_API_URL=http://localhost:1234/v1
LLM_MODEL=your-model-name
LLM_TEMPERATURE=0.8
LLM_MAX_TOKENS=16384
```

## Running the Generated Game

```bash
# Option 1: Godot Editor
godot --path generated_games/my_vn

# Option 2: Export to standalone executable (requires Godot export templates)
godot --path generated_games/my_vn --export-release "Windows Desktop" my_vn.exe
```

## Troubleshooting

**LLM not available**: Use `--no-llm` for template-based generation, or check `LLM_API_URL` in `.env`.

**Godot not found**: Install Godot 4.7 from https://godotengine.org. The generated project requires Godot 4.7+.

**Game crashes on start**: Check the Godot console for errors. The most common issue is missing data files — ensure the `data/` directory is complete.

**Story feels thin**: The quality depends on the analysis. Use a text with rich characters and events for best results.

**Generation is slow**: The three-stage LLM pipeline takes time. Each stage makes multiple LLM calls. Progress is logged to console.
