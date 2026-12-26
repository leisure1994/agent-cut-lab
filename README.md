# Agent Cut Lab

An agent-first, local command-line editing workspace. The aim is to carry precise editing decisions from an AI agent to reproducible media output without a human-oriented editing interface. This source-only candidate is based on the existing 0.18.2 core; it is not a finished general-purpose editor.

## What is implemented

- Versioned frame-exact editing decisions and local, non-overwriting project operations.
- Separate picture and sound clocks; independent dialogue, music and effect tracks; ducking, subtitles and checked previews.
- Local media inspection and repeatable output verification, including source/version checksums.
- CLI and local stdio MCP entry point. No hosted service is required for the core.
- Optional OTIO exchange and offline ASR/super-resolution adapters, not a full reversible import of Jianying or DaVinci projects. Input requirements and current limitations are documented.

## Local setup

Use Python 3.13.7 (verified Windows baseline; other Python/OS combinations are not yet validated), a working FFmpeg executable with H.264/AAC support, and the Python dependencies in `requirements-core.txt`. Do not use any private media for testing. FFmpeg and its codecs carry their own licenses; they are not included in this repository. Optional ASR/model and OTIO installations are separate and are not required by this quick-start.

```sh
python -m venv .venv
# Activate the virtual environment for your OS.
python -m pip install -r requirements-core.txt
python -B engine.py --help
python -B avtest.py qa-av
python -B engine_test.py
```

`avtest.py` creates an entirely synthetic color-and-test-tone fixture in a **new** directory. All input/output paths are local. The test tones are diagnostic signals, not song assets. `engine_test.py` uses the generated fixture. Never put API keys, signed URLs, keys, user media or a real editing project into this repo. Synthetic outputs can be regenerated; they should not be committed.

## Usage boundaries

The project core is built around 30 fps frame indices and 48 kHz audio. See `formats-guide.md`, `mixdown.md`, `Review-Tracks.md`, `Baseline-Ingest.md`, and `profiles_README.md`. A flattened exported video is not the original editable multitrack timeline. OTIO round-trip does not guarantee proprietary editor interchange. No private projects, footage, music or model weights are distributed.

## License

The original source and accompanying documentation are available under the MIT License; see [LICENSE](LICENSE). External libraries remain under their own licenses.

## Verified initial release candidate

Windows / Python 3.13.7, using the installed local Python/FFmpeg dependencies: `avtest.py` generated and decoded a 120-frame synthetic example, five rejection cases passed, separate picture and audio clocks were retained, measured ducking was -13.74 dB with primary diagnostic-tone variation 0.03 dB. `engine_test.py` passed real CLI/stdio tests, 120 decoded frames and 192,000 audio samples per channel at 48 kHz, 18 exposed MCP tools, immutable revisions, stale base checks, lock/rollback, and output gates. This is not an artistic listening test. Optional OTIO/ASR installation, a fresh Linux environment, full-length performance and every module have not been validated for this candidate.
