"""KG-21 §21 · REQ-015 · T-DOC-01: the validation export package. Done: identical inputs ⇒ identical checksum."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from kg21_testlib import DEV, EVAL, ROOT, make_results
from sl_eval.api.app import create_app
from sl_eval.api.export import ExportRefused, build_export

CONTRACTS = ROOT / "packages" / "contracts"


@pytest.fixture
def results(tmp_path: Path) -> Callable[..., Path]:
    return make_results(tmp_path)


def _sha(b: bytes) -> str:
    return "sha256:" + hashlib.sha256(b).hexdigest()


def test_KG_21_identical_inputs_identical_checksum_T_DOC_01(results: Callable[..., Path], tmp_path: Path) -> None:
    root = results()
    a = build_export(root / DEV, contracts_dir=CONTRACTS)
    copy = tmp_path / "copy" / DEV
    shutil.copytree(root / DEV, copy)
    for p in copy.rglob("*"):  # different mtimes must not change the bytes
        os.utime(p, (1_000_000_000, 1_000_000_000))
    b = build_export(copy, contracts_dir=CONTRACTS)
    assert a["status"] == b["status"] == "READY"
    assert a["package_sha256"] == b["package_sha256"]


def test_KG_21_package_sha_matches_zip_and_files_list(results: Callable[..., Path]) -> None:
    root = results()
    status = build_export(root / DEV, contracts_dir=CONTRACTS)
    blob = (root / DEV / "export" / "package.zip").read_bytes()
    assert status["package_sha256"] == _sha(blob) and status["size_bytes"] == len(blob)
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = z.namelist()
        assert names == sorted(names)
        # no wall clock, host or umask in the bytes: what makes identical inputs give identical checksums
        assert {(i.date_time, i.external_attr, i.create_system) for i in z.infolist()} == {
            ((1980, 1, 1, 0, 0, 0), 0o644 << 16, 3)
        }
        listed = {f["path"]: f["sha256"] for f in status["files"]}
        assert set(listed) == set(names) - {"SHA256SUMS"}
        for n, s in listed.items():
            assert _sha(z.read(n)) == s
        assert {"campaign.json", "runs.jsonl", "metrics_report.json", "package/manifest.json"} <= set(names)
        assert not any(n.startswith("export/") for n in names)  # never packs its own output


def test_KG_21_a_changed_input_changes_the_checksum(results: Callable[..., Path]) -> None:
    root = results()
    a = build_export(root / DEV, contracts_dir=CONTRACTS)["package_sha256"]
    (root / DEV / "package" / "limitations.md").write_text("# Limits\nmore\n")
    assert build_export(root / DEV, contracts_dir=CONTRACTS)["package_sha256"] != a


@pytest.mark.parametrize(
    "payload",
    [
        '{"root_cause": "x"}',
        "note SLCANARY-00ab",
        '{"truth_ref": "t"}',
        "root_cause: x\n",
        "| `Allowed_Outcomes` |",
        "{'expected_state_delta': 1}",
    ],
)
def test_KG_21_export_refuses_hidden_truth_golden_rule_4(results: Callable[..., Path], payload: str) -> None:
    root = results()
    (root / DEV / "package" / "leak.json").write_text(payload)
    with pytest.raises(ExportRefused, match=r"leak\.json"):
        build_export(root / DEV, contracts_dir=CONTRACTS)
    assert not (root / DEV / "export" / "package.zip").exists()


def test_KG_21_held_out_campaign_not_exported_before_ANALYZED_golden_rule_5(results: Callable[..., Path]) -> None:
    root = results()
    with pytest.raises(ExportRefused, match="ANALYZED"):
        build_export(root / EVAL, contracts_dir=CONTRACTS)


def test_KG_21_chain_verification_from_verifier_output(results: Callable[..., Path]) -> None:
    cv = {
        "status": "VERIFIED",
        "verifier_version": "0.1.0",
        "checked_at": "2026-12-07T12:29:00Z",
        "runs_verified": 1,
        "runs_failed": 0,
        "checkpoint_anchored": True,
    }
    root = results(package={"manifest.json": "{}\n", "receipts/chain_verification.json": json.dumps(cv)})
    assert build_export(root / DEV, contracts_dir=CONTRACTS)["chain_verification"] == cv


def test_KG_21_no_verifier_output_is_NOT_RUN_never_VERIFIED(results: Callable[..., Path]) -> None:
    root = results()
    assert build_export(root / DEV, contracts_dir=CONTRACTS)["chain_verification"] == {"status": "NOT_RUN"}


def test_KG_21_api_serves_the_built_package_byte_for_byte(results: Callable[..., Path]) -> None:
    root = results()
    status = build_export(root / DEV, contracts_dir=CONTRACTS)
    c = TestClient(create_app(root, contracts_dir=CONTRACTS))
    assert c.get(f"/v1/campaigns/{DEV}/export").json() == status
    z = c.get(f"/v1/campaigns/{DEV}/export.zip")
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    assert _sha(z.content) == status["package_sha256"]


def test_KG_21_unbuilt_export_is_NOT_READY_and_zip_409(results: Callable[..., Path]) -> None:
    c = TestClient(create_app(results(), contracts_dir=CONTRACTS))
    assert c.get(f"/v1/campaigns/{DEV}/export").json() == {
        "campaign_id": DEV,
        "status": "NOT_READY",
        "chain_verification": {"status": "NOT_RUN"},
    }
    assert c.get(f"/v1/campaigns/{DEV}/export.zip").status_code == 409


def test_KG_21_tampered_package_is_not_served(results: Callable[..., Path]) -> None:
    root = results()
    build_export(root / DEV, contracts_dir=CONTRACTS)
    (root / DEV / "export" / "package.zip").write_bytes(b"PK tampered")
    c = TestClient(create_app(root, contracts_dir=CONTRACTS))
    r = c.get(f"/v1/campaigns/{DEV}/export.zip")
    assert r.status_code == 409 and r.json()["error_code"] == "STATE_CONFLICT"
