---
name: text-analyzer
description: "Analyze any text to extract world, characters, relationships, events, conflicts, themes, and atmosphere, then recommend game types. Use when the user says 'analyze', '分析文本', '文本分析', '提取角色', '分析故事', 'recommend game', '推荐游戏', 'what game fits this text', or wants to understand a text's structure before game generation."
---

# Text Analyzer

Analyzes arbitrary text (stories, novels, articles, philosophical texts) to extract structured data and recommend suitable game types. This is the foundational step for all game generators.

## Quick Start

```bash
cd /path/to/text2game
uv run python -m pi_mode.analyze <text_file.txt> -o analysis.json
```

Output: `analysis.json` — structured analysis with world, characters, events, conflicts, themes, and recommended game types.

## Pipeline Overview

```
Input Text (.txt)
    ↓
Encoding Detection (utf-8, gb18030, gbk, etc.)
    ↓
Text Chunking (default 8000 chars per chunk)
    ↓
LLM Analysis per Chunk (prompts/analyze.txt)
    → world, characters, relationships, events, conflicts, themes, atmosphere
    ↓
LLM Merge (prompts/merge.txt)
    → deduplicate characters, merge worlds, consolidate events
    ↓
LLM Recommendation (prompts/recommend.txt)
    → recommend 3 game types with reasons
    ↓
analysis.json
```

## CLI Commands

### Analyze a text file

```bash
uv run python -m pi_mode.analyze <text_file.txt>
```

### Analyze with custom output

```bash
uv run python -m pi_mode.analyze <text_file.txt> -o my_analysis.json
```

### Show current LLM configuration

```bash
uv run python -m pi_mode.analyze --show-config
```

### Mock mode (no LLM, test pipeline)

```bash
uv run python -m pi_mode.analyze <text_file.txt> --mock
```

### Cache management

```bash
uv run python -m pi_mode.analyze --cache-info       # Show cache stats
uv run python -m pi_mode.analyze --clear-cache       # Clear all cache
```

### Common Flags

| Flag | Description |
|------|-------------|
| `-o <path>` | Output JSON file path (default: same name as input with .json) |
| `--chunk-size <N>` | Override text chunk size in characters |
| `--timeout <N>` | LLM request timeout in seconds |
| `--no-cache` | Disable caching, force re-analysis |
| `--mock` | Use mock data, skip LLM calls |
| `--show-config` | Display current LLM settings |

## How It Works

### Chunking Strategy

Long texts are split into chunks of ~8000 characters each. The splitter respects paragraph boundaries and tries not to break mid-sentence. Each chunk is analyzed independently, then results are merged.

### Analysis Output (per chunk)

- **world**: name, era, location, rules, description
- **characters**: name, role, traits (2-4), background, goal
- **relationships**: from, to, type, description
- **events**: order, title, description, characters, consequences
- **conflicts**: type, description
- **themes**: up to 3 core themes
- **atmosphere**: overall mood

### Merging Process

For multi-chunk texts:
1. Worlds are merged via LLM into a single coherent description
2. Characters are deduplicated (same name → merge; similar names like "王某"/"王某先生" → LLM detects and merges)
3. Events are re-ordered chronologically
4. Conflicts, themes, atmospheres are consolidated

### Game Type Recommendation

After analysis, the system recommends 3 game types from:
- **rpg** — character growth, skills, equipment
- **adventure** — exploration, puzzles, items
- **visual_novel** — dialogue, choices, branching story
- **strategy** — resources, decisions, building
- **action** — combat, reflexes, challenges
- **twine** — branching narrative, choice-driven, single-file HTML

## Output Structure

```json
{
  "source_file": "path/to/input.txt",
  "text_length": 12345,
  "config": {
    "api_url": "http://localhost:1234/v1",
    "model": "google/gemma-4-12b-qat",
    "chunk_size": 8000
  },
  "analysis": {
    "world": { "name": "...", "era": "...", "location": "...", "rules": "...", "description": "..." },
    "characters": [ { "name": "...", "role": "...", "traits": [...], "background": "...", "goal": "..." } ],
    "relationships": [ { "from": "...", "to": "...", "type": "...", "description": "..." } ],
    "events": [ { "order": 1, "title": "...", "description": "...", "characters": [...], "consequences": "..." } ],
    "conflicts": [ { "type": "...", "description": "..." } ],
    "themes": ["...", "..."],
    "atmosphere": "..."
  },
  "recommended_types": [
    { "type": "twine", "name": "交互式故事", "reason": "...", "features": ["...", "..."] }
  ]
}
```

## LLM Configuration

Requires a running LLM server (default: LM Studio at localhost:1234/v1).

Configure via `.env`:
```
LLM_API_URL=http://localhost:1234/v1
LLM_MODEL=your-model-name
LLM_TEMPERATURE=0.8
LLM_MAX_TOKENS=16384
LLM_TIMEOUT=180
CHUNK_SIZE=8000
```

## Using the Output

The `analysis.json` file is the input for all game generators:
```bash
# After analysis, generate any game type:
uv run python -m pi_mode.generate -a analysis.json -t twine -n my_game
uv run python -m pi_mode.generate -a analysis.json -t visual_novel -n my_game
uv run python -m pi_mode.generate -a analysis.json -t quiz -n my_game
```

## Troubleshooting

**LLM not available**: Check `LLM_API_URL` in `.env` and ensure LM Studio is running.

**Encoding errors**: The system auto-detects encoding (utf-8, gb18030, gbk, gb2312, latin-1). If detection fails, convert your file to UTF-8 first.

**Low quality analysis**: Use a larger model or increase `LLM_TEMPERATURE`. The `--mock` flag is useful for testing without an LLM.

**Cache issues**: Use `--no-cache` to force re-analysis, or `--clear-cache` to wipe all cached results.

**Partial results**: Some chunks may fail if the LLM times out. The system continues with available chunks and logs failures.
