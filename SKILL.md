---
name: tts-providers
description: Config-driven text-to-speech via multiple providers (DashScope Qwen3-TTS, Speechify, extensible). Use when the user wants to generate speech audio from text. Supports multiple voices, languages, instruction-controlled expressiveness. Adding a new TTS provider requires only a JSON config block — no code changes. Requires provider-specific API keys in environment.
---

# TTS Providers

Config-driven text-to-speech. One script (`tts.py`), multiple providers defined in `tts_providers.json`.

## Quick Reference

```bash
# Default provider
echo "Hello" | python3 tts.py -o hello.mp3

# Specify provider/voice/language
python3 tts.py -p dashscope --text "こんにちは" --voice Cherry --lang Japanese -o jp.mp3

# Instruction-controlled
python3 tts.py -p dashscope-instruct --instruct "Speak slowly, warmly" --text "Welcome" -o warm.mp3

# List providers / voices
python3 tts.py --list-providers
python3 tts.py --list-voices -p dashscope
```

## Adding Providers

Add a JSON block to `tts_providers.json`. Template variables: `{{text}}`, `{{voice}}`, `{{model}}`, `{{lang}}`, `{{instruct}}`. Response types: `url` (download) or `base64` (decode). See README.md for full schema.

## Setup

Set the API key for your chosen provider as an environment variable (e.g. `DASHSCOPE_API_KEY`). In OpenClaw: add to `openclaw.json` → `env.vars`.
