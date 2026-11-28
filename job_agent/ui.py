"""Terminal progress output. `step()` always prints; `stream()` echoes model tokens only in --live mode."""

import sys
import time

LIVE = False
_COLOR = sys.stdout.isatty()


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def step(msg: str) -> None:
    print(f"{_c('36', time.strftime('[%H:%M:%S]'))} {msg}", flush=True)


def ok(msg: str) -> None:
    step(_c("32", msg))


def warn(msg: str) -> None:
    step(_c("33", msg))


def stream_start(label: str) -> None:
    if LIVE:
        sys.stdout.write(_c("2", f"    ┌ model ({label}) ─────────\n    │ "))
        sys.stdout.flush()


def stream(piece: str) -> None:
    if LIVE and piece:
        sys.stdout.write(_c("2", piece.replace("\n", "\n    │ ")))
        sys.stdout.flush()


def stream_end(seconds: float, tokens: int | None = None) -> None:
    if LIVE:
        rate = f", {tokens / seconds:.1f} tok/s" if tokens and seconds else ""
        sys.stdout.write(_c("2", f"\n    └ done in {seconds:.0f}s{rate}\n"))
        sys.stdout.flush()
