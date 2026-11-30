#!/usr/bin/env python3
import argparse
import os
import sys
import yaml


def load_config(path: str) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def resolve_env(value: str) -> str:
    if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
        var = value[2:-1]
        resolved = os.environ.get(var)
        if not resolved:
            print(f"Error: environment variable {var} is not set", file=sys.stderr)
            sys.exit(1)
        return resolved
    return value


def build_stt(provider: str, cfg: dict, sample_rate: int = 16000):
    if provider == "whisper-local":
        from adapters.stt.whisper_local import WhisperLocalAdapter
        return WhisperLocalAdapter(model_size=cfg.get("model_size", "tiny"))
    elif provider == "openai-whisper":
        from adapters.stt.openai_whisper import OpenAIWhisperAdapter
        return OpenAIWhisperAdapter(
            api_key=resolve_env(cfg["api_key"]),
            model=cfg.get("model", "whisper-1"),
        )
    elif provider == "groq":
        from adapters.stt.groq_whisper import GroqWhisperAdapter
        return GroqWhisperAdapter(
            api_key=resolve_env(cfg.get("api_key", "${GROQ_API_KEY}")),
            model=cfg.get("model", "whisper-large-v3-turbo"),
            sample_rate=sample_rate,
        )
    else:
        print(f"Unknown STT provider: {provider}", file=sys.stderr)
        sys.exit(1)


def build_llm(provider: str, cfg: dict):
    if provider == "anthropic":
        from adapters.llm.anthropic_adapter import AnthropicAdapter
        return AnthropicAdapter(
            api_key=resolve_env(cfg.get("api_key", "${ANTHROPIC_API_KEY}")),
            model=cfg.get("model", "claude-haiku-4-5-20251001"),
        )
    elif provider == "openai":
        from adapters.llm.openai_adapter import OpenAIAdapter
        return OpenAIAdapter(
            api_key=resolve_env(cfg["api_key"]),
            model=cfg.get("model", "gpt-4o-mini"),
        )
    elif provider == "ollama":
        from adapters.llm.ollama_adapter import OllamaAdapter
        return OllamaAdapter(
            model=cfg.get("model", "llama3.2"),
            base_url=cfg.get("base_url", "http://localhost:11434"),
        )
    else:
        print(f"Unknown LLM provider: {provider}", file=sys.stderr)
        sys.exit(1)


def build_source(args, pipeline_cfg: dict):
    sample_rate = pipeline_cfg.get("sample_rate", 16000)
    chunk_seconds = pipeline_cfg.get("chunk_seconds", 5)

    source = args.source or "mic"

    if source == "file":
        if not args.file:
            print("Error: --file required with --source file", file=sys.stderr)
            sys.exit(1)
        from transport.file import FileAudioSource
        return FileAudioSource(args.file, chunk_seconds=chunk_seconds, sample_rate=sample_rate)
    elif source == "stream":
        if not args.url:
            print("Error: --url required with --source stream", file=sys.stderr)
            sys.exit(1)
        from transport.stream_url import StreamURLAudioSource
        return StreamURLAudioSource(args.url, chunk_seconds=chunk_seconds, sample_rate=sample_rate)
    elif source == "youtube":
        if not args.url:
            print("Error: --url required with --source youtube", file=sys.stderr)
            sys.exit(1)
        from transport.youtube import YouTubeAudioSource
        return YouTubeAudioSource(args.url, chunk_seconds=chunk_seconds, sample_rate=sample_rate)
    elif source == "mic":
        from transport.microphone import MicrophoneAudioSource
        return MicrophoneAudioSource(chunk_seconds=chunk_seconds, sample_rate=sample_rate)
    elif source == "phone":
        from transport.phone_client import PhoneClientAudioSource
        phone_cfg = pipeline_cfg.get("phone", {})
        return PhoneClientAudioSource(
            host=phone_cfg.get("host", "0.0.0.0"),
            port=phone_cfg.get("port", 8765),
            chunk_seconds=chunk_seconds,
            sample_rate=sample_rate,
        )
    else:
        print(f"Unknown source: {source}", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Real-time logical fallacy detector")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--source", choices=["file", "stream", "youtube", "mic", "phone"], default="mic")
    parser.add_argument("--file", help="Path to audio file (with --source file)")
    parser.add_argument("--url", help="URL for --source stream or youtube")
    parser.add_argument("--realtime", action="store_true", help="Classify each chunk as it arrives instead of waiting for the full transcript")
    parser.add_argument("--llm", help="LLM profile to use, e.g. ollama or anthropic (overrides config default)")
    parser.add_argument("--stt", help="STT profile to use, e.g. whisper-local or groq (overrides config default)")
    args = parser.parse_args()

    config = load_config(args.config)
    pipeline_cfg = config.get("pipeline", {})
    sample_rate = pipeline_cfg.get("sample_rate", 16000)

    stt_cfg = config.get("stt", {})
    stt_provider = args.stt or stt_cfg.get("default", "whisper-local")
    stt_profile = stt_cfg.get(stt_provider, {})

    llm_cfg = config.get("llm", {})
    llm_provider = args.llm or llm_cfg.get("default", "ollama")
    llm_profile = llm_cfg.get(llm_provider, {})

    stt = build_stt(stt_provider, stt_profile, sample_rate)
    llm = build_llm(llm_provider, llm_profile)
    source = build_source(args, pipeline_cfg)

    from core.pipeline import Pipeline
    pipeline = Pipeline(
        source=source,
        stt=stt,
        llm=llm,
        context_window=pipeline_cfg.get("context_window", 3),
    )

    try:
        if args.realtime:
            pipeline.run()
        else:
            pipeline.run_batch()
    except KeyboardInterrupt:
        print("\nStopped.")
    except Exception as e:
        print(f"\nFatal error: {type(e).__name__}: {e}", file=sys.stderr)
        raise


if __name__ == "__main__":
    main()
