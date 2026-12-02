import hashlib
from datetime import UTC
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from bioinsight.storage.artifacts import (
    ArtifactIntegrityError,
    ArtifactPathError,
    ArtifactStore,
)


def test_artifact_store_saves_fasta_and_reads_metadata() -> None:
    project_root = Path(__file__).resolve().parents[2]
    fasta = b">NM_000546.6 TP53\nATGCGTACGTAG\n"

    with TemporaryDirectory(dir=project_root) as temp_dir:
        root = Path(temp_dir) / "artifacts"
        store = ArtifactStore(root)

        metadata = store.save_bytes("sequences/NM_000546.6.fasta", fasta)

        expected_checksum = f"sha256:{hashlib.sha256(fasta).hexdigest()}"
        assert metadata.path == (root / "sequences" / "NM_000546.6.fasta").resolve()
        assert metadata.path.read_bytes() == fasta
        assert metadata.size_bytes == len(fasta)
        assert metadata.checksum == expected_checksum
        assert metadata.modified_at.tzinfo is UTC

        loaded = store.read_metadata(metadata.path, expected_checksum=expected_checksum)
        assert loaded == metadata


def test_artifact_store_detects_checksum_mismatch() -> None:
    project_root = Path(__file__).resolve().parents[2]

    with TemporaryDirectory(dir=project_root) as temp_dir:
        store = ArtifactStore(Path(temp_dir) / "artifacts")
        metadata = store.save_bytes("sequence.fasta", b">TP53\nATGC\n")

        metadata.path.write_bytes(b">TP53\nTAMPERED\n")

        with pytest.raises(ArtifactIntegrityError):
            store.read_metadata(metadata.path, expected_checksum=metadata.checksum)


@pytest.mark.parametrize("relative_path", ["../escape.fasta", "../../outside.fasta"])
def test_artifact_store_rejects_parent_directory_traversal(relative_path: str) -> None:
    project_root = Path(__file__).resolve().parents[2]

    with TemporaryDirectory(dir=project_root) as temp_dir:
        base = Path(temp_dir)
        store = ArtifactStore(base / "artifacts")

        with pytest.raises(ArtifactPathError):
            store.save_bytes(relative_path, b"escape")

        with pytest.raises(ArtifactPathError):
            store.read_metadata(relative_path)


def test_artifact_store_rejects_absolute_path_outside_root() -> None:
    project_root = Path(__file__).resolve().parents[2]

    with TemporaryDirectory(dir=project_root) as temp_dir:
        base = Path(temp_dir)
        store = ArtifactStore(base / "artifacts")
        outside_path = base / "outside.fasta"

        with pytest.raises(ArtifactPathError):
            store.save_bytes(outside_path, b"outside")

        assert not outside_path.exists()
