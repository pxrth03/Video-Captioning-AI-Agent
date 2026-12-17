# Video-Captioning-AI-Agent
# Video Captioning AI Agent

An AI agent that watches a video clip and writes captions for it in four different tones.

## Caption styles

- Formal
- Sarcastic
- Tech humour
- Everyday humour

## How it works

1. Takes frames from the video clip.
2. Sends the frames to a vision-capable language model.
3. Asks for captions in a strict JSON schema.
4. Generates two caption sets at different temperatures.
5. Scores both sets for accuracy and tone, then keeps the best caption for each style.

```mermaid
flowchart LR
    A[Video clip] --> B[Extract frames]
    B --> C[Vision LLM]
    C --> D[Two caption sets]
    D --> E[Score and select]
    E --> F[JSON output]
```

## Reliability

- **Duplicate check:** if two styles get the same caption, only the repeated one is generated again.
- **Checkpoints:** output is filled in advance and saved during the run, so a failed clip does not leave missing fields.
- **Sequential processing:** clips are processed one at a time to avoid API failures.

## Tech stack

- Python
- Vision language models through Fireworks AI
- Docker

## Setup

You need Docker and a Fireworks AI API key. Never commit your API key or build it into a public image.
