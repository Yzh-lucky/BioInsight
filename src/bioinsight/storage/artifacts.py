import hashlib
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from bioinsight.core.errors import BioInsightError, ErrorCode


class ArtifactMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: Path
    size_bytes: int = Field(ge=0)
    checksum: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    modified_at: datetime


class ArtifactError(BioInsightError):
    pass


class ArtifactPathError(ArtifactError):
    def __init__(self, message: str) -> None:
        super().__init__(ErrorCode.PERMISSION_DENIED, message)


class ArtifactIntegrityError(ArtifactError):
    def __init__(self, message: str) -> None:
        super().__init__(ErrorCode.INVALID_ARGUMENT, message)


class ArtifactStore:
    """Filesystem-backed artifact storage constrained to one root directory."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, relative_path: str | Path) -> Path:
        candidate = (self.root / Path(relative_path)).resolve()
        if candidate == self.root or self.root not in candidate.parents:
            raise ArtifactPathError(f"artifact path escapes artifact root: {relative_path}")
        return candidate

    def save_bytes(self, relative_path: str | Path, content: bytes) -> ArtifactMetadata:
        target = self._resolve(relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        try:
            temporary_path.write_bytes(content)
            temporary_path.replace(target)
        finally:
            temporary_path.unlink(missing_ok=True)
        return self.read_metadata(target)

    def relative_path(self, path: str | Path) -> str:
        """Return the artifact-root-relative POSIX path for an absolute path."""

        resolved = Path(path).expanduser().resolve()
        try:
            return resolved.relative_to(self.root).as_posix()
        except ValueError as exc:
            raise ArtifactPathError(
                f"artifact path is outside artifact root: {path}"
            ) from exc

    def delete(self, relative_path: str | Path) -> bool:
        """Delete one artifact file; missing files are treated as already cleaned."""

        target = self._resolve(relative_path)
        try:
            target.unlink()
        except FileNotFoundError:
            return False
        return True

    def read_metadata(
        self,
        relative_path: str | Path,
        *,
        expected_checksum: str | None = None,
    ) -> ArtifactMetadata:
        target = self._resolve(relative_path)
        if not target.is_file():
            raise FileNotFoundError(target)

        stat = target.stat()
        digest = hashlib.sha256()
        with target.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        checksum = f"sha256:{digest.hexdigest()}"

        if expected_checksum is not None and checksum != expected_checksum:
            raise ArtifactIntegrityError(
                f"artifact checksum mismatch for {target.name}: "
                f"expected {expected_checksum}, got {checksum}"
            )

        return ArtifactMetadata(
            path=target,
            size_bytes=stat.st_size,
            checksum=checksum,
            modified_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
        )
