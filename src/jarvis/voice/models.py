"""The on-device speech-to-text models (whisper.cpp), pinned like the language model.

English: Whisper base.en, 5-bit quantised (60 MB). Other languages (``[voice]
language`` set to a code such as "hi" or "fr", or "auto"): the multilingual
Whisper base of the same size and revision, chosen automatically.

base.en, measured on Apple Silicon with synthesized commands: every test sentence
transcribed exactly, in ~0.2 s per sentence on the CPU (0.08 s with ``[voice]
stt_use_gpu``, whose first use after a macOS shader-cache reset compiles Metal
shaders for ~7 s); loading takes ~0.07 s. Other whisper.cpp ``ggml-*.bin`` models work via
``[voice] stt_model_path`` but can't be verified by Jarvis.
"""

from __future__ import annotations

from pathlib import Path

from jarvis.ai.model_files import ModelFileError
from jarvis.ai.registry import ModelSpec

DEFAULT_STT_MODEL = ModelSpec(
    key="whisper-base.en-q5_1",
    display_name="Whisper base.en (whisper.cpp, q5_1)",
    repo="ggerganov/whisper.cpp",
    revision="5359861c739e955e79d9a303bcbc70fb988958b1",
    filename="ggml-base.en-q5_1.bin",
    size_bytes=59_721_011,
    sha256="4baf70dd0d7c4247ba2b81fafd9c01005ac77c2f9ef064e00dcf195d0e2fdd2f",
    license="MIT",
)

MULTILINGUAL_STT_MODEL = ModelSpec(
    key="whisper-base-q5_1",
    display_name="Whisper base, multilingual (whisper.cpp, q5_1)",
    repo="ggerganov/whisper.cpp",
    revision="5359861c739e955e79d9a303bcbc70fb988958b1",
    filename="ggml-base-q5_1.bin",
    size_bytes=59_707_625,
    sha256="422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898",
    license="MIT",
)
KNOWN_STT_MODELS = (DEFAULT_STT_MODEL, MULTILINGUAL_STT_MODEL)


def stt_model_for(language: str) -> ModelSpec:
    """base.en for English, the multilingual base for anything else (and "auto")."""
    return DEFAULT_STT_MODEL if language == "en" else MULTILINGUAL_STT_MODEL


def known_stt_model(path: Path) -> ModelSpec | None:
    """The pinned spec for a downloaded model file, by name (None for other files)."""
    return next((spec for spec in KNOWN_STT_MODELS if spec.filename == path.name), None)


GGML_MAGIC = b"lmgg"  # 0x67676d6c little-endian


def check_stt_model(path: Path, spec: ModelSpec | None = None) -> None:
    """Existence, the ggml magic number and (for the pinned model) the exact size."""
    if not path.is_file():
        raise ModelFileError(
            f"Speech model not found: {path}",
            hint="Download it with `jarvis voice download` (60 MB), or set "
            "[voice] stt_model_path to a whisper.cpp ggml-*.bin file.",
        )
    try:
        with path.open("rb") as fh:
            magic = fh.read(4)
    except OSError as exc:
        raise ModelFileError(f"Cannot read {path}: {exc.strerror}") from exc
    if magic != GGML_MAGIC:
        raise ModelFileError(f"{path} is not a whisper.cpp (ggml) model file.")
    if spec is not None and path.stat().st_size != spec.size_bytes:
        raise ModelFileError(
            f"{path.name} is incomplete or a different build.",
            hint="Delete it and run `jarvis voice download` again.",
        )
