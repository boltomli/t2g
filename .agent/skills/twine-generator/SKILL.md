---
name: twine-generator
description: "Generate interactive branching stories as self-contained HTML files using Twee/Chapbook format. Use when the user says 'twine', '交互故事', '分支故事', '互动小说', 'interactive story', 'branching narrative', 'choose your own adventure', 'CYOA', or wants to create a choice-driven story from text."
---

# Twine Generator

Generates interactive branching stories from analyzed text. Produces a Twee source file and compiles it to a self-contained HTML file playable in any browser.

## Quick Start

```bash
cd /path/to/text2game

# Step 1: Analyze text (if not already done)
uv run python -m pi_mode.analyze <text_file.txt> -o analysis.json

# Step 2: Generate Twine story
uv run python -m pi_mode.generate -a analysis.json -t twine -n my_story
```

Output: `generated_games/my_story/my_story.html` — open in browser.

## Pipeline Overview

```
analysis.json
    ↓
Character Extraction
    → build character profiles from analysis
    ↓
Event-based Chapter Generation
    → each event becomes a story passage
    ↓
LLM Branching (prompts/twine_branches.txt)
    → 2-3 meaningful choices per event with flags
    ↓
Twee Rendering
    → .twee file with passages, choices, and flags
    ↓
Compile to HTML
    → self-contained HTML with embedded Chapbook JS runtime
```

## CLI Commands

### Generate from analysis.json (recommended)

```bash
uv run python -m pi_mode.generate -a <analysis.json> -t twine -n my_story
```

### Generate directly via TwineGenerator

```bash
uv run python -m pi_mode.generators.twine -a <analysis.json> -n my_story
```

### Generate without LLM (template fallback)

```bash
uv run python -m pi_mode.generate -a <analysis.json> -t twine -n my_story --no-llm
```

### Common Flags

| Flag | Description |
|------|-------------|
| `-a <path>` | Analysis JSON file (required) |
| `-n <name>` | Output folder name (default: derived from world name) |
| `-o <dir>` | Output directory (default: ./generated_games) |
| `--no-llm` | Use template branching instead of LLM (lower quality) |

## How It Works

### Character Extraction

From the analysis, the generator builds character profiles with names, roles, traits, and backgrounds. Characters appear as dialogue speakers in the story.

### Event-to-Passage Mapping

Each event in the analysis becomes a Twee passage. The generator creates:
- **Narrative text**: 2-4 paragraphs of story content with character dialogue
- **Choices**: 2-3 branching options per event, each with:
  - `text`: Short choice description (≤15 chars)
  - `hint`: Inner monologue or hint (≤30 chars)
  - `flag`: State flag for tracking player decisions
  - `ending_bias`: Impact on ending (good/normal/bad/none)

### Twee Format

```twee
:: Start
Welcome to the story...
> [[Choice A->Chapter1_A]]
> [[Choice B->Chapter1_B]]

:: Chapter1_A [flagged]
You chose A. The story continues...
> [[Continue->Chapter2]]
```

### HTML Compilation

The Twee file is compiled to a self-contained HTML using an embedded Chapbook-compatible JavaScript runtime. The HTML includes:
- Full story logic (passages, choices, flags)
- Responsive design for mobile/desktop
- No external dependencies

## Output Structure

```
generated_games/<name>/
├── <name>.twee          # Twee source (editable in Twine editor)
├── <name>.html          # Compiled story (open this in browser)
├── analysis.json        # Copy of input analysis
└── metadata.json        # Generation metadata
```

## Prompt Templates

### twine_branches.txt — Branching Choices

Generates narrative text and 2-3 choices for each event. Each choice:
- Must lead to a meaningfully different story path
- Must be consistent with character personalities
- Must have a flag for state tracking
- Must indicate ending bias

## LLM Configuration

Requires a running LLM server (default: LM Studio at localhost:1234/v1).

Configure via `.env`:
```
LLM_API_URL=http://localhost:1234/v1
LLM_MODEL=your-model-name
LLM_TEMPERATURE=0.8
LLM_MAX_TOKENS=16384
```

## Troubleshooting

**LLM not available**: Use `--no-llm` for template-based branching, or check `LLM_API_URL` in `.env`.

**Compilation fails**: Run manually: `uv run python pi_mode/compile_twee.py <project_dir>`

**Story too short**: The number of passages equals the number of events in the analysis. Use a text with more events, or re-run analysis with different parameters.

**Choices feel repetitive**: Increase `LLM_TEMPERATURE` for more diverse branching, or use a larger model.
