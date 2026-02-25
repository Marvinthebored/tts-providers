#!/usr/bin/env python3
"""Config-driven TTS — one script, multiple providers.

Reads provider definitions from tts_providers.json (bundled or user-supplied).
Adding a new TTS provider = adding a JSON block. No code changes.

Usage:
  # Use default provider (from config)
  echo "Hello" | python3 tts.py -o hello.mp3

  # Specify provider
  python3 tts.py -p dashscope --text "Hello world" -o hello.mp3
  python3 tts.py -p speechify --text "Hello" --voice george -o hello.mp3

  # Instruction-controlled (DashScope instruct variant)
  python3 tts.py -p dashscope-instruct --instruct "Speak warmly" --text "Hi" -o hi.mp3

  # List providers
  python3 tts.py --list-providers

  # List voices for a provider
  python3 tts.py --list-voices -p dashscope

  # Dry run (show request without calling)
  python3 tts.py --dry-run --text "test" -p dashscope

  # Custom config file
  python3 tts.py --config my_providers.json --text "Hello" -o hello.mp3

Environment:
  Each provider reads its API key from the env var specified in its config
  (e.g. DASHSCOPE_API_KEY, SPEECHIFY_API_KEY). In OpenClaw, add these to
  openclaw.json → env.vars.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import urllib.request
import urllib.error
from pathlib import Path


def load_config(config_path: str | None) -> dict:
    """Load provider config. Searches: explicit path, script dir, cwd."""
    candidates = []
    if config_path:
        candidates.append(Path(config_path))
    candidates.append(Path(__file__).parent / "tts_providers.json")
    candidates.append(Path.cwd() / "tts_providers.json")

    for p in candidates:
        if p.is_file():
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)

    searched = ", ".join(str(c) for c in candidates)
    print(f"ERROR: No tts_providers.json found. Searched: {searched}", file=sys.stderr)
    sys.exit(2)


def resolve_path(obj: object, dotpath: str) -> object | None:
    """Traverse a nested dict by dot-separated path."""
    cur = obj
    for part in dotpath.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def template_substitute(obj: object, variables: dict[str, str]) -> object:
    """Recursively substitute {{var}} placeholders in strings/dicts/lists.
    Removes keys whose value is an unresolved placeholder (no matching var)."""
    if isinstance(obj, str):
        # Check if entire string is a single placeholder
        m = re.fullmatch(r"\{\{(\w+)\}\}", obj)
        if m:
            key = m.group(1)
            return variables.get(key)  # None if not provided → will be stripped
        # Partial substitution
        def replacer(match: re.Match) -> str:
            key = match.group(1)
            return variables.get(key, match.group(0))
        result = re.sub(r"\{\{(\w+)\}\}", replacer, obj)
        # If still has unresolved placeholders, return None to strip
        if re.search(r"\{\{(\w+)\}\}", result):
            return None
        return result
    elif isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            resolved = template_substitute(v, variables)
            if resolved is not None:  # Strip keys with None values (unresolved placeholders)
                out[k] = resolved
        return out
    elif isinstance(obj, list):
        return [template_substitute(item, variables) for item in obj if template_substitute(item, variables) is not None]
    else:
        return obj  # bools, numbers, etc. pass through


def api_call(endpoint: str, headers: dict[str, str], payload: dict) -> dict:
    """POST JSON, return parsed response."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(endpoint, data=data, method="POST")
    for k, v in headers.items():
        req.add_header(k, v)
    req.add_header("Content-Type", "application/json")

    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print(f"ERROR: HTTP {e.code} from {endpoint}", file=sys.stderr)
        print(body, file=sys.stderr)
        sys.exit(1)


def download(url: str, out_path: str) -> int:
    """Download URL to file. Returns bytes written."""
    with urllib.request.urlopen(url, timeout=120) as resp:
        data = resp.read()
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(data)
    return len(data)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Config-driven TTS — one script, multiple providers",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # Input
    input_g = ap.add_mutually_exclusive_group()
    input_g.add_argument("--text", "-t", help="Text to synthesize")
    input_g.add_argument("--file", "-f", help="Read text from file")

    # Output
    ap.add_argument("--out", "-o", help="Output audio file path")
    ap.add_argument("--url-only", action="store_true", help="Print audio URL (url-type providers only)")

    # Provider
    ap.add_argument("--provider", "-p", help="Provider name (from config)")
    ap.add_argument("--config", "-c", help="Path to tts_providers.json")

    # Voice/model overrides
    ap.add_argument("--voice", "-v", help="Voice name/id")
    ap.add_argument("--model", "-m", help="Model name")
    ap.add_argument("--lang", "-l", help="Language")
    ap.add_argument("--instruct", "-i", help="Instruction text (instruct models)")
    ap.add_argument("--api-key", help="API key override")

    # Info
    ap.add_argument("--list-providers", action="store_true", help="List configured providers")
    ap.add_argument("--list-voices", action="store_true", help="List voices for provider")
    ap.add_argument("--dry-run", action="store_true", help="Show request payload without calling API")

    args = ap.parse_args()

    config = load_config(args.config)
    providers = config.get("providers", {})

    # --list-providers
    if args.list_providers:
        default = config.get("default_provider", "")
        for pid, pconf in providers.items():
            marker = " (default)" if pid == default else ""
            name = pconf.get("name", pid)
            env = pconf.get("auth", {}).get("env", "?")
            print(f"  {pid:24s} {name:36s} key: ${env}{marker}")
        return 0

    # Resolve provider
    provider_id = args.provider or config.get("default_provider")
    if not provider_id:
        print("ERROR: No provider specified and no default_provider in config.", file=sys.stderr)
        return 2
    if provider_id not in providers:
        print(f"ERROR: Unknown provider '{provider_id}'. Use --list-providers.", file=sys.stderr)
        return 2

    pconf = providers[provider_id]

    # --list-voices
    if args.list_voices:
        voices = pconf.get("voices", {})
        if not voices:
            print(f"No voice list configured for '{provider_id}'. Check provider docs.")
            return 0
        for lang, vlist in voices.items():
            print(f"\n{lang}:")
            for v in vlist:
                print(f"  {v}")
        return 0

    # Resolve API key
    auth_conf = pconf.get("auth", {})
    api_key = args.api_key or os.environ.get(auth_conf.get("env", ""), "")
    if not api_key:
        env_var = auth_conf.get("env", "???")
        print(f"ERROR: No API key. Set ${env_var} or use --api-key.", file=sys.stderr)
        return 2

    # Resolve text
    if args.text:
        text = args.text
    elif args.file:
        with open(args.file, "r", encoding="utf-8") as f:
            text = f.read()
    elif not sys.stdin.isatty():
        text = sys.stdin.read()
    else:
        print("ERROR: No input text. Use --text, --file, or pipe to stdin.", file=sys.stderr)
        return 2

    text = text.strip()
    if not text:
        print("ERROR: Empty input text.", file=sys.stderr)
        return 2

    if not args.out and not args.url_only and not args.dry_run:
        print("ERROR: Specify --out FILE or --url-only.", file=sys.stderr)
        return 2

    # Build template variables
    defaults = pconf.get("defaults", {})
    variables = {
        "text": text,
        "voice": args.voice or defaults.get("voice", ""),
        "model": args.model or defaults.get("model", ""),
        "lang": args.lang or defaults.get("lang", ""),
        "instruct": args.instruct or "",
    }

    # Template the request payload
    template = pconf.get("request_template", {})
    payload = template_substitute(template, variables)

    endpoint = pconf["endpoint"]

    if args.dry_run:
        # Truncate text in display
        display_payload = json.loads(json.dumps(payload))
        print(f"Provider: {provider_id} ({pconf.get('name', '')})")
        print(f"Endpoint: {endpoint}")
        print(f"Payload:  {json.dumps(display_payload, indent=2, ensure_ascii=False)}")
        return 0

    # Build auth header
    prefix = auth_conf.get("prefix", "Bearer")
    header_name = auth_conf.get("header", "Authorization")
    headers = {header_name: f"{prefix} {api_key}"}

    # Call API
    response = api_call(endpoint, headers, payload)

    # Extract audio
    resp_conf = pconf.get("response", {})
    resp_type = resp_conf.get("type", "url")
    resp_path = resp_conf.get("path", "")

    audio_value = resolve_path(response, resp_path)
    if not audio_value:
        print(f"ERROR: Could not extract audio from response at path '{resp_path}'.", file=sys.stderr)
        print(f"Full response:\n{json.dumps(response, indent=2, ensure_ascii=False)}", file=sys.stderr)
        return 3

    if resp_type == "url":
        if args.url_only:
            print(audio_value)
            return 0
        size = download(audio_value, args.out)
        print(f"Wrote {args.out} ({size:,} bytes)")

    elif resp_type == "base64":
        if args.url_only:
            print("ERROR: This provider returns base64, not a URL. Use --out instead.", file=sys.stderr)
            return 2
        audio_bytes = base64.b64decode(audio_value)
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with open(args.out, "wb") as f:
            f.write(audio_bytes)
        print(f"Wrote {args.out} ({len(audio_bytes):,} bytes)")

    else:
        print(f"ERROR: Unknown response type '{resp_type}' in config.", file=sys.stderr)
        return 3

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
