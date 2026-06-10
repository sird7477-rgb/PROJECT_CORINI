from __future__ import annotations

import gzip
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable


SCHEMA_VERSION = "realistic_intraday_preprocessing.v1"
VALIDATOR_VERSION = "realistic_artifact_validator.v1"
CODE_VERSION = "realistic_intraday_v1"
HASH_ALGORITHM = "sha256"
POLICY_SCHEMAS = {
    "blacklist": "blacklist_policy.v1",
    "news_risk": "news_risk_policy.v1",
    "risk_defense": "risk_defense_policy.v1",
    "readiness": "readiness_signal.v1",
}


@dataclass(frozen=True)
class ArtifactValidationResult:
    artifact_status: str
    run_classification: str
    failure_reasons: tuple[str, ...]
    validated_at: str
    validation_as_of_utc: str
    validator_version: str = VALIDATOR_VERSION

    @property
    def ready(self) -> bool:
        return self.artifact_status == "ready"

    def as_dict(self) -> dict[str, object]:
        return {
            "artifact_status": self.artifact_status,
            "run_classification": self.run_classification,
            "failure_reasons": list(self.failure_reasons),
            "validated_at": self.validated_at,
            "validation_as_of_utc": self.validation_as_of_utc,
            "validator_version": self.validator_version,
        }


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_utc_datetime(value: str, *, field_name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field_name} must be ISO-8601") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def load_json(path: Path) -> dict[str, object]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return payload


def ensure_default_policy_files(policy_dir: Path, *, created_at: str | None = None) -> dict[str, Path]:
    timestamp = created_at or utc_now_iso()
    policy_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "blacklist": policy_dir / "blacklist-policy.json",
        "news_risk": policy_dir / "news-risk-policy.json",
        "risk_defense": policy_dir / "risk-defense-policy.json",
        "readiness": policy_dir / "readiness-signal.json",
    }
    defaults: dict[str, dict[str, object]] = {
        "blacklist": {
            "schema_version": POLICY_SCHEMAS["blacklist"],
            "updated_at": timestamp,
            "valid_until": None,
            "symbols": [],
            "reason": "empty policy",
        },
        "news_risk": {
            "schema_version": POLICY_SCHEMAS["news_risk"],
            "updated_at": timestamp,
            "valid_until": None,
            "windows": [],
        },
        "risk_defense": {
            "schema_version": POLICY_SCHEMAS["risk_defense"],
            "updated_at": timestamp,
            "valid_until": None,
            "windows": [],
        },
        "readiness": {
            "schema_version": POLICY_SCHEMAS["readiness"],
            "updated_at": timestamp,
            "valid_until": None,
            "ready": True,
            "reasons": [],
        },
    }
    for key, path in paths.items():
        if not path.exists():
            write_json(path, defaults[key])
    return paths


def validate_policy_file(path: Path, *, policy_kind: str, validation_as_of: datetime) -> list[str]:
    reasons: list[str] = []
    if not path.exists():
        return [f"missing_{policy_kind}_policy"]
    try:
        payload = load_json(path)
    except Exception as exc:  # noqa: BLE001 - converted to fail-closed reason.
        return [f"malformed_{policy_kind}_policy:{exc}"]
    expected_schema = POLICY_SCHEMAS[policy_kind]
    if payload.get("schema_version") != expected_schema:
        reasons.append(f"invalid_{policy_kind}_schema")
    _validate_policy_freshness(payload, validation_as_of=validation_as_of, policy_kind=policy_kind, reasons=reasons)
    if policy_kind == "blacklist":
        symbols = payload.get("symbols")
        if not isinstance(symbols, list) or not all(_valid_internal_symbol(str(symbol)) for symbol in symbols):
            reasons.append("invalid_blacklist_symbols")
    elif policy_kind in {"news_risk", "risk_defense"}:
        windows = payload.get("windows")
        if not isinstance(windows, list):
            reasons.append(f"invalid_{policy_kind}_windows")
        else:
            for index, window in enumerate(windows):
                reasons.extend(_validate_policy_window(window, index=index, policy_kind=policy_kind))
    elif policy_kind == "readiness":
        if not isinstance(payload.get("ready"), bool):
            reasons.append("invalid_readiness_ready")
        if payload.get("ready") is False:
            reasons.append("readiness_not_ready")
        if not isinstance(payload.get("reasons"), list):
            reasons.append("invalid_readiness_reasons")
        try:
            updated_at = parse_utc_datetime(str(payload.get("updated_at", "")), field_name="updated_at")
            if updated_at < validation_as_of - timedelta(hours=24):
                reasons.append("stale_readiness_signal")
        except ValueError:
            pass
    return reasons


def validate_artifact_manifest(manifest_path: Path, *, validation_as_of: datetime | None = None) -> ArtifactValidationResult:
    as_of = validation_as_of or datetime.now(timezone.utc)
    reasons: list[str] = []
    try:
        manifest = load_json(manifest_path)
    except Exception as exc:  # noqa: BLE001 - fail-closed.
        return _validation_result(as_of, [f"malformed_manifest:{exc}"])
    root = manifest_path.parent
    if manifest.get("schema_version") != SCHEMA_VERSION:
        reasons.append("invalid_schema_version")
    if manifest.get("status") != "ready":
        reasons.append("manifest_not_ready")
    if manifest.get("hash_algorithm") != HASH_ALGORITHM:
        reasons.append("invalid_hash_algorithm")
    if manifest.get("validator_version") != VALIDATOR_VERSION:
        reasons.append("invalid_validator_version")
    if manifest.get("code_version") != CODE_VERSION:
        reasons.append("invalid_code_version")
    try:
        created_at = parse_utc_datetime(str(manifest.get("created_at", "")), field_name="created_at")
        if created_at > as_of:
            reasons.append("created_at_in_future")
    except ValueError as exc:
        reasons.append(str(exc))
    required_files = [str(path) for path in manifest.get("required_files", []) if str(path)]
    input_hashes = manifest.get("input_hashes", {})
    if not isinstance(input_hashes, dict):
        reasons.append("invalid_input_hashes")
        input_hashes = {}
    for relative in required_files:
        path = root / relative
        if not path.exists():
            reasons.append(f"missing_required_file:{relative}")
            continue
        expected = input_hashes.get(relative)
        if expected and sha256_file(path) != expected:
            reasons.append(f"hash_mismatch:{relative}")
    policy_paths = {
        "blacklist": manifest.get("blacklist_policy_path"),
        "news_risk": manifest.get("news_risk_policy_path"),
        "risk_defense": manifest.get("risk_defense_policy_path"),
        "readiness": manifest.get("readiness_signal_path"),
    }
    for kind, raw_path in policy_paths.items():
        if not raw_path:
            reasons.append(f"missing_{kind}_policy_path")
            continue
        path = Path(str(raw_path))
        if not path.is_absolute():
            path = root / path
        reasons.extend(validate_policy_file(path, policy_kind=kind, validation_as_of=as_of))
    try:
        validated_at = parse_utc_datetime(str(manifest.get("validated_at", "")), field_name="validated_at")
        if validated_at > as_of:
            reasons.append("validated_at_in_future")
        if validated_at < as_of - timedelta(hours=24):
            reasons.append("stale_artifact_validation")
    except ValueError:
        reasons.append("missing_or_invalid_validated_at")
    return _validation_result(as_of, reasons)


def build_required_hashes(root: Path, relative_paths: Iterable[str]) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for relative in relative_paths:
        path = root / relative
        if path.exists():
            hashes[relative] = sha256_file(path)
    return hashes


def _validation_result(as_of: datetime, reasons: list[str]) -> ArtifactValidationResult:
    unique = tuple(dict.fromkeys(reasons))
    return ArtifactValidationResult(
        artifact_status="fail_closed" if unique else "ready",
        run_classification="research_only" if unique else "paper_eligible",
        failure_reasons=unique,
        validated_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        validation_as_of_utc=as_of.replace(microsecond=0).isoformat(),
    )


def _validate_policy_freshness(payload: dict[str, object], *, validation_as_of: datetime, policy_kind: str, reasons: list[str]) -> None:
    try:
        updated_at = parse_utc_datetime(str(payload.get("updated_at", "")), field_name="updated_at")
        if updated_at > validation_as_of:
            reasons.append(f"{policy_kind}_updated_at_in_future")
    except ValueError:
        reasons.append(f"invalid_{policy_kind}_updated_at")
    valid_until = payload.get("valid_until")
    if valid_until not in (None, ""):
        try:
            expires_at = parse_utc_datetime(str(valid_until), field_name="valid_until")
            if expires_at <= validation_as_of:
                reasons.append(f"stale_{policy_kind}_policy")
        except ValueError:
            reasons.append(f"invalid_{policy_kind}_valid_until")


def _validate_policy_window(window: object, *, index: int, policy_kind: str) -> list[str]:
    reasons: list[str] = []
    if not isinstance(window, dict):
        return [f"invalid_{policy_kind}_window_{index}"]
    try:
        start = parse_utc_datetime(str(window.get("start_utc", "")), field_name="start_utc")
        end = parse_utc_datetime(str(window.get("end_utc", "")), field_name="end_utc")
        if end <= start:
            reasons.append(f"invalid_{policy_kind}_window_range_{index}")
    except ValueError:
        reasons.append(f"invalid_{policy_kind}_window_time_{index}")
    symbols = window.get("symbols")
    if not isinstance(symbols, list) or not symbols:
        reasons.append(f"invalid_{policy_kind}_window_symbols_{index}")
    else:
        for symbol in symbols:
            if symbol != "*" and not _valid_internal_symbol(str(symbol)):
                reasons.append(f"invalid_{policy_kind}_window_symbol_{index}")
    if policy_kind == "news_risk" and window.get("severity") not in {"low", "medium", "high"}:
        reasons.append(f"invalid_news_risk_severity_{index}")
    if policy_kind == "risk_defense" and window.get("action") not in {"block_new_buys", "reduce_exposure", "fail_closed"}:
        reasons.append(f"invalid_risk_defense_action_{index}")
    if not isinstance(window.get("reason", ""), str):
        reasons.append(f"invalid_{policy_kind}_window_reason_{index}")
    return reasons


def _valid_internal_symbol(symbol: str) -> bool:
    if not symbol.endswith("-KRW"):
        return False
    base = symbol.removesuffix("-KRW")
    return bool(base) and "/" not in base and "KRW-" not in symbol
