"""Read-only manifest-last export of explicitly selected contact evidence."""

from __future__ import annotations

from argparse import ArgumentParser
from csv import DictReader, DictWriter
import errno
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable, Iterable

from company_registry.normalization import canonical_json, clean_text
from company_registry.schema import SCHEMA_VERSION
from company_registry.storage import open_registry_readonly


CONTACT_EXPORT_FORMAT = "company-registry-contact-evidence-v1"
CONTACT_EXPORT_SCHEMA_VERSION = 1
CONTACT_EXPORT_DIRECTORY = "contact-evidence-v1"
CONTACT_EXPORT_FIELDS = (
    "observation_id",
    "company_id",
    "source_discovery_run_id",
    "enrichment_run_id",
    "method",
    "source_url",
    "source_domain",
    "contact_value",
    "classification",
    "reason_codes_json",
    "evidence_hash",
    "observed_at",
)
FailureInjector = Callable[[str], None]


def _canonical_enrichment_runs(connection, run_ids: Iterable[str]) -> list[dict]:
    requested = {clean_text(run_id) for run_id in run_ids}
    requested.discard("")
    if not requested:
        raise ValueError("At least one enrichment run ID is required")
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version < 10:
        raise ValueError("Contact export requires company-registry schema v10")
    placeholders = ",".join("?" for _ in requested)
    records = connection.execute(
        f"""SELECT enrichment_run_id, source_discovery_run_id, provider,
                   operation, status, input_cohort_digest, authorization_id,
                   started_at, finished_at
              FROM contact_enrichment_runs
             WHERE enrichment_run_id IN ({placeholders})""",
        tuple(sorted(requested)),
    ).fetchall()
    found = {record["enrichment_run_id"] for record in records}
    missing = requested - found
    if missing:
        raise LookupError("Unknown enrichment runs: " + ", ".join(sorted(missing)))
    incomplete = {
        record["enrichment_run_id"]: record["status"]
        for record in records
        if record["status"] != "SUCCESS"
    }
    if incomplete:
        details = ", ".join(
            f"{run_id}={status}" for run_id, status in sorted(incomplete.items())
        )
        raise ValueError(f"Contact export requires SUCCESS runs; got {details}")
    return [
        dict(record)
        for record in sorted(
            records,
            key=lambda item: (item["started_at"], item["enrichment_run_id"]),
        )
    ]


def contact_export_projection(
    database: str | Path,
    enrichment_run_ids: Iterable[str],
) -> tuple[list[dict], list[dict]]:
    """Project all immutable observations from explicit successful runs."""
    connection = open_registry_readonly(Path(database))
    try:
        runs = _canonical_enrichment_runs(connection, enrichment_run_ids)
        ordered_ids = [run["enrichment_run_id"] for run in runs]
        placeholders = ",".join("?" for _ in ordered_ids)
        records = connection.execute(
            f"""SELECT observation_id, company_id, source_discovery_run_id,
                       enrichment_run_id, method, source_url, source_domain,
                       normalized_contact_value, classification,
                       reason_codes_json, evidence_hash, observed_at
                  FROM contact_observations
                 WHERE enrichment_run_id IN ({placeholders})
              ORDER BY company_id, enrichment_run_id, classification,
                       normalized_contact_value, observation_id""",
            tuple(ordered_ids),
        ).fetchall()
    finally:
        connection.close()
    rows = []
    for record in records:
        row = dict(record)
        row["contact_value"] = row.pop("normalized_contact_value")
        rows.append(row)
    return rows, runs


def _csv_bytes(rows: list[dict]) -> bytes:
    text = StringIO(newline="")
    writer = DictWriter(
        text,
        fieldnames=list(CONTACT_EXPORT_FIELDS),
        extrasaction="ignore",
        lineterminator="\r\n",
    )
    writer.writeheader()
    writer.writerows(rows)
    return b"\xef\xbb\xbf" + text.getvalue().encode("utf-8")


def _fsync_directory(directory: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(directory, flags)
    except OSError as error:
        if error.errno in {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}:
            return
        raise
    try:
        try:
            os.fsync(descriptor)
        except OSError as error:
            if error.errno not in {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}:
                raise
    finally:
        os.close(descriptor)


def _write_temporary(directory: Path, payload: bytes, prefix: str) -> Path:
    with NamedTemporaryFile(
        "wb", dir=directory, prefix=prefix, suffix=".tmp", delete=False,
    ) as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
        return Path(handle.name)


def _dataset_token(run_ids: list[str]) -> str:
    digest = sha256(canonical_json(run_ids).encode("utf-8")).hexdigest()[:16]
    return f"selected-{digest}"


def verify_contact_export(manifest_path: str | Path) -> dict:
    """Verify one contact evidence CSV against its manifest."""
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != CONTACT_EXPORT_FORMAT:
        raise ValueError("Contact export manifest has an unsupported format")
    if manifest.get("export_schema_version") != CONTACT_EXPORT_SCHEMA_VERSION:
        raise ValueError("Contact export manifest has an unsupported schema")
    if manifest.get("registry_schema_version") != SCHEMA_VERSION:
        raise ValueError("Contact export registry schema version does not match")
    if manifest.get("csv_file") != "contact_evidence.csv":
        raise ValueError("Contact export manifest has an invalid CSV path")
    selected = manifest.get("enrichment_run_ids")
    if not isinstance(selected, list) or not selected:
        raise ValueError("Contact export manifest lacks enrichment run IDs")
    csv_path = manifest_path.parent / manifest["csv_file"]
    if not csv_path.is_file():
        raise FileNotFoundError(f"Contact export CSV does not exist: {csv_path}")
    digest = sha256(csv_path.read_bytes()).hexdigest()
    if digest != manifest.get("csv_sha256"):
        raise ValueError("Contact export CSV hash does not match its manifest")
    with csv_path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = DictReader(handle)
        if tuple(reader.fieldnames or ()) != CONTACT_EXPORT_FIELDS:
            raise ValueError("Contact export CSV schema does not match")
        rows = list(reader)
    observation_ids = [row["observation_id"] for row in rows]
    if len(rows) != manifest.get("row_count"):
        raise ValueError("Contact export row count does not match its manifest")
    if observation_ids != manifest.get("observation_ids"):
        raise ValueError("Contact export observation IDs do not match its manifest")
    if len(observation_ids) != len(set(observation_ids)):
        raise ValueError("Contact export observation IDs are not unique")
    for row in rows:
        if row["enrichment_run_id"] not in selected:
            raise ValueError("Contact export row has unselected run provenance")
        if row["classification"] not in {"ACCEPT", "REVIEW", "REJECT"}:
            raise ValueError("Contact export row has invalid classification")
        try:
            reasons = json.loads(row["reason_codes_json"])
        except ValueError as error:
            raise ValueError("Contact export row has invalid reasons") from error
        if not isinstance(reasons, list) or not reasons:
            raise ValueError("Contact export row lacks reason codes")
    counts = {
        decision: sum(row["classification"] == decision for row in rows)
        for decision in ("ACCEPT", "REVIEW", "REJECT")
    }
    if counts != manifest.get("classification_counts"):
        raise ValueError("Contact export classification counts do not match")
    return {
        "valid": True,
        "csv": csv_path,
        "manifest": manifest_path,
        "rows": len(rows),
        "sha256": digest,
        "observation_ids": observation_ids,
        "classification_counts": counts,
    }


def export_contact_evidence(
    database: str | Path,
    enrichment_run_ids: Iterable[str],
    output_directory: str | Path,
    *,
    failure_injector: FailureInjector | None = None,
) -> dict:
    """Publish one immutable contact dataset selected by exact run IDs."""
    database = Path(database)
    output_root = Path(output_directory)
    if output_root.exists() and not output_root.is_dir():
        raise ValueError("Contact export destination must be a directory")
    rows, runs = contact_export_projection(database, enrichment_run_ids)
    selected = [run["enrichment_run_id"] for run in runs]
    destination = output_root / CONTACT_EXPORT_DIRECTORY / _dataset_token(selected)
    csv_path = destination / "contact_evidence.csv"
    manifest_path = destination / "contact_evidence.manifest.json"
    database_resolved = database.resolve()
    if database_resolved in {csv_path.resolve(), manifest_path.resolve()}:
        raise ValueError("Contact export path collides with the source database")
    destination.mkdir(parents=True, exist_ok=True)

    csv_payload = _csv_bytes(rows)
    counts = {
        decision: sum(row["classification"] == decision for row in rows)
        for decision in ("ACCEPT", "REVIEW", "REJECT")
    }
    manifest = {
        "format": CONTACT_EXPORT_FORMAT,
        "export_schema_version": CONTACT_EXPORT_SCHEMA_VERSION,
        "registry_schema_version": SCHEMA_VERSION,
        "enrichment_run_ids": selected,
        "enrichment_runs": [
            {
                "enrichment_run_id": run["enrichment_run_id"],
                "source_discovery_run_id": run["source_discovery_run_id"],
                "provider": run["provider"],
                "operation": run["operation"],
                "status": run["status"],
                "input_cohort_digest": run["input_cohort_digest"],
                "authorization_id": run["authorization_id"],
            }
            for run in runs
        ],
        "csv_file": csv_path.name,
        "csv_sha256": sha256(csv_payload).hexdigest(),
        "row_count": len(rows),
        "observation_ids": [row["observation_id"] for row in rows],
        "classification_counts": counts,
    }
    manifest_payload = (canonical_json(manifest) + "\n").encode("utf-8")

    if manifest_path.exists():
        verified = verify_contact_export(manifest_path)
        if csv_path.read_bytes() == csv_payload and manifest_path.read_bytes() == manifest_payload:
            return {
                **verified,
                "destination": destination,
                "enrichment_run_ids": selected,
                "reused": True,
            }
        raise FileExistsError(
            "Contact export destination already contains a different committed export"
        )
    if csv_path.exists() and csv_path.read_bytes() != csv_payload:
        raise FileExistsError("Contact export CSV path collides with an existing artifact")

    staged_csv = staged_manifest = None
    try:
        if not csv_path.exists():
            staged_csv = _write_temporary(destination, csv_payload, ".contact-evidence.")
            if failure_injector:
                failure_injector("before_csv_publish")
            os.replace(staged_csv, csv_path)
            staged_csv = None
            _fsync_directory(destination)
        staged_manifest = _write_temporary(
            destination, manifest_payload, ".contact-evidence-manifest.",
        )
        if failure_injector:
            failure_injector("before_manifest_publish")
        os.replace(staged_manifest, manifest_path)
        staged_manifest = None
        _fsync_directory(destination)
    finally:
        for temporary in (staged_csv, staged_manifest):
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    verified = verify_contact_export(manifest_path)
    return {
        **verified,
        "destination": destination,
        "enrichment_run_ids": selected,
        "reused": False,
    }


def build_parser() -> ArgumentParser:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database", type=Path, required=True,
        help="Existing schema-v10 company registry opened read-only",
    )
    parser.add_argument(
        "--enrichment-run-id", action="append", required=True,
        dest="enrichment_run_ids",
        help="Completed SUCCESS enrichment run to include; repeat as needed",
    )
    parser.add_argument(
        "--output-dir", type=Path, required=True,
        help="Root for the separate contact-evidence-v1 destination",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    result = export_contact_evidence(
        arguments.database,
        arguments.enrichment_run_ids,
        arguments.output_dir,
    )
    print(canonical_json({
        "csv": str(result["csv"]),
        "manifest": str(result["manifest"]),
        "rows": result["rows"],
        "sha256": result["sha256"],
        "enrichment_run_ids": result["enrichment_run_ids"],
        "reused": result["reused"],
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
