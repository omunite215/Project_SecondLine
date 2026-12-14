"""KG-10 S7 / review #194 must-fix 1: the spend ledger never loses an update when runs finish concurrently (threads
of one runner, or two pilot shards sharing <campaign>/spend/<profile>.json), and a failed write never masks a unit."""

from __future__ import annotations

import subprocess
import sys
import threading
from decimal import Decimal
from pathlib import Path

import pytest
from sl_agent.llm import spend
from sl_agent.llm.spend import SpendLedger

N = 40


def _hammer(path: str, n: int) -> None:
    led = SpendLedger(Path(path), profile="fr", cap=Decimal("1000"))
    for _ in range(n):
        led.add(Decimal("0.01"))


def _slow_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Widen the read→write window so an unlocked ledger loses updates deterministically."""
    real = SpendLedger._read

    def slow(self: SpendLedger) -> dict[str, str] | None:
        d = real(self)
        threading.Event().wait(0.002)
        return d

    monkeypatch.setattr(SpendLedger, "_read", slow)


def test_KG_10_S7_T_COST_01_two_threads_lose_no_spend_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _slow_reads(monkeypatch)
    path = tmp_path / "spend" / "fr.json"
    ts = [threading.Thread(target=_hammer, args=(str(path), N)) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    led = SpendLedger(path, profile="fr", cap=Decimal("1000"))
    assert led.spent() == Decimal("0.01") * 2 * N
    assert led.runs() == 2 * N
    assert not list(path.parent.glob("*.tmp*"))  # unique tmp files are all renamed or removed


WORKER = (
    "import sys; from decimal import Decimal; from pathlib import Path; from sl_agent.llm.spend import SpendLedger\n"
    "led = SpendLedger(Path(sys.argv[1]), profile='fr', cap=Decimal('1000'))\n"
    "for _ in range(int(sys.argv[2])): led.add(Decimal('0.01'))\n"
)


def test_KG_10_S7_T_COST_01_two_processes_lose_no_spend_update(tmp_path: Path) -> None:
    """Two pilot shards on one Mac share <campaign>/spend/<profile>.json: flock serialises them."""
    path = tmp_path / "spend" / "fr.json"
    ps = [subprocess.Popen([sys.executable, "-c", WORKER, str(path), str(N)]) for _ in range(2)]
    assert [p.wait(60) for p in ps] == [0, 0]
    assert SpendLedger(path, profile="fr", cap=Decimal("1000")).spent() == Decimal("0.01") * 2 * N


def test_KG_10_S7_T_COST_01_ledger_writes_use_a_unique_tmp_and_a_sidecar_lock(tmp_path: Path) -> None:
    path = tmp_path / "fr.json"
    seen: list[str] = []
    real = spend._atomic_write

    def spy(target: Path, text: str) -> None:
        seen.append(target.name)
        real(target, text)

    led = SpendLedger(path, profile="fr", cap=Decimal("5"))
    spend._atomic_write = spy  # type: ignore[assignment]
    try:
        led.add(Decimal("1"))
    finally:
        spend._atomic_write = real  # type: ignore[assignment]
    assert seen == ["fr.json"] and (tmp_path / "fr.json.lock").exists()
