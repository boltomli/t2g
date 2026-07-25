---
name: philosophy-story
description: "Convert philosophical texts into interactive story games with philosophy-tagged choices. Supports Chinese classical philosophy (Mencius, Confucius, Laozi, Zhuangzi), Western philosophy (Plato, Aristotle, Kant), and modern philosophical texts. Use when the user says 'philosophy', '哲学', '哲学故事', '哲学游戏', '孟子', '孔子', '老子', '庄子', '伦理困境', or wants to turn philosophical ideas into playable experiences."
---

# Philosophy Story Generator

Analyzes philosophical texts to extract core concepts, value systems, and story themes, then generates multi-chapter interactive stories with philosophy-tagged choices. Each choice reflects a philosophical perspective (power/wisdom/compassion/justice/freedom), leading to different endings.

## Quick Start

```bash
cd /path/to/text2game

# Generate directly from philosophical text
uv run python -c "
from pi_mode.generators.philosophy import generate_philosophy_game
text = open('<text_file.txt>', encoding='utf-8').read()
generate_philosophy_game(text, num_chapters=5)
"
```

Output: `generated_games/<name>/` — contains Twee story file and JSON story data.

## Pipeline Overview

```
Philosophical Text
    ↓
Stage 1: Philosophy Analysis (prompts/philosophy_analysis.txt)
    → concepts (core/supporting/metaphor/action/value)
    → values (primary + secondary)
    → key quotes, story themes, conflict/character suggestions
    ↓
Stage 2: Story Generation (prompts/philosophy_chapters.txt)
    → multi-chapter narrative with philosophy-tagged choices
    → 3 choices per chapter, each tagged: power/wisdom/compassion/justice/freedom
    ↓
Stage 3: Ending Determination
    → based on accumulated choice tags
    → 4 ending types: victory, sacrifice, compromise, transformation
    ↓
Output: Twee + JSON
```

## CLI Commands

### Generate from text file

```bash
uv run python -c "
from pi_mode.generators.philosophy import generate_philosophy_game
text = open('my_philosophy.txt', encoding='utf-8').read()
generate_philosophy_game(text, num_chapters=5, output_dir='./generated_games')
"
```

### Generate with metadata

```bash
uv run python -c "
from pi_mode.generators.philosophy import generate_philosophy_game
text = open('mencius.txt', encoding='utf-8').read()
generate_philosophy_game(text, metadata={'title': '孟子', 'author': '孟子', 'era': '战国'}, num_chapters=6)
"
```

### Common Parameters

| Parameter | Description |
|-----------|-------------|
| `text` | The philosophical text content (string) |
| `metadata` | Optional dict with title, author, era |
| `num_chapters` | Number of story chapters (default: 5) |
| `output_dir` | Output directory (default: ./generated_games) |

## How It Works

### Stage 1: Philosophy Analysis

Uses `prompts/philosophy_analysis.txt` to extract:

- **Concepts**: Classified as core, supporting, metaphor, action, or value
- **Values**: Primary values (2-3) and secondary values (2-3)
- **Key quotes**: 2-3 most representative passages
- **Story themes**: 3 suggestions for interactive story adaptation
- **Character suggestions**: 2-3 characters that embody the philosophy

### Stage 2: Chapter Generation

Uses `prompts/philosophy_chapters.txt` to generate each chapter with:
- **Narrative**: 3-5 paragraphs with concrete情节, dialogue, and action
- **3 choices**: Each tagged with a philosophical perspective:
  - `power` — dominance, control, strength
  - `wisdom` — knowledge, truth, understanding
  - `compassion` — empathy, kindness, mercy
  - `justice` — fairness, law, rights
  - `freedom` — autonomy, choice, liberation

### Stage 3: Ending System

Endings are determined by accumulated choice tags:
- **Victory** (胜利): Player's dominant philosophy prevails
- **Sacrifice** (牺牲): Player gives up something for their philosophy
- **Compromise** (妥协): Competing philosophies find balance
- **Transformation** (转变): Player's philosophy evolves through the journey

### Design Principles

1. **Narrative over didactic**: Philosophy emerges through story, not lectures
2. **Conflict-driven**: Each chapter presents genuine dilemmas
3. **Character-driven**: Philosophies are embodied in characters' actions
4. **Immersive**: Players experience philosophy through choices, not explanations

## Output Structure

```
generated_games/<name>/
├── <name>.twee              # Twee story source
├── story.json               # Complete story data (all chapters, choices, endings)
├── analysis.json            # Philosophy analysis (concepts, values, quotes)
└── metadata.json            # Generation metadata
```

### story.json Structure

```json
{
  "title": "...",
  "chapters": [
    {
      "num": 1,
      "title": "...",
      "narrative": "...",
      "choices": [
        {
          "id": "choice_a",
          "text": "...",
          "philosophy_tag": "compassion",
          "analysis": "体现仁爱思想"
        }
      ]
    }
  ],
  "endings": {
    "victory": "...",
    "sacrifice": "...",
    "compromise": "...",
    "transformation": "..."
  }
}
```

## Supported Philosophical Traditions

| Tradition | Examples | Special Handling |
|-----------|----------|------------------|
| Chinese Classical | 孟子, 孔子, 老子, 庄子, 墨子 | Value tags align with Confucian/Taoist concepts |
| Western Classical | Plato, Aristotle, Stoicism | Maps to Greek virtue ethics |
| Modern Western | Kant, Mill, Nietzsche | Categorical imperative, utilitarianism |
| General | Any philosophical text | Default value tag mapping |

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

**LLM not available**: The philosophy generator requires LLM for both analysis and story generation. Ensure your LLM server is running.

**Analysis is shallow**: Use a text with clear philosophical arguments. Short excerpts may not provide enough material for rich analysis.

**Stories feel preachy**: The prompt explicitly instructs the LLM to show, not tell. If results are still didactic, try a larger model or lower temperature.

**Wrong philosophical tradition detected**: Provide metadata to guide the analysis:
```python
generate_philosophy_game(text, metadata={'title': '孟子', 'era': '战国'})
```

**Chapter count**: Default is 5 chapters. For longer texts, increase `num_chapters`. For shorter texts, reduce to 3-4.
