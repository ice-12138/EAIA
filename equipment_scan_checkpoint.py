"""Durable checkpoints for resumable, resilient equipment scans."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


CHECKPOINT_VERSION = 1


@dataclass
class ScanCheckpoint:
    """Persisted cursor and deduplication state for one logical scan."""

    path: Path
    database: str
    start_row: int
    start_column: int
    end_row: int
    end_column: int
    columns: int
    visible_rows: int
    screen_top_row: int
    next_row: int | None
    next_column: int | None
    claimed_ids: set[str] = field(default_factory=set)
    completed: int = 0
    status: str = "running"
    swipe_pending: bool = False
    last_selected_screen_row: int | None = None
    last_selected_column: int | None = None
    grid_signature: list[int] | None = None
    updated_at: str = ""

    @property
    def session_total(self) -> int:
        total = (self.end_row - 1) * self.columns + self.end_column
        skipped = (self.start_row - 1) * self.columns + (self.start_column - 1)
        return max(0, total - skipped)

    @property
    def is_complete(self) -> bool:
        return self.status == "completed" or self.next_row is None or self.next_column is None

    def to_dict(self) -> dict:
        return {
            "version": CHECKPOINT_VERSION,
            "database": self.database,
            "start_row": self.start_row,
            "start_column": self.start_column,
            "end_row": self.end_row,
            "end_column": self.end_column,
            "columns": self.columns,
            "visible_rows": self.visible_rows,
            "screen_top_row": self.screen_top_row,
            "next_row": self.next_row,
            "next_column": self.next_column,
            "claimed_ids": sorted(self.claimed_ids),
            "completed": self.completed,
            "status": self.status,
            "swipe_pending": self.swipe_pending,
            "last_selected_screen_row": self.last_selected_screen_row,
            "last_selected_column": self.last_selected_column,
            "grid_signature": self.grid_signature,
            "updated_at": self.updated_at,
        }

    def save(self) -> None:
        self.validate()
        self.updated_at = datetime.now().isoformat(timespec="seconds")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        try:
            with temporary.open("w", encoding="utf-8", newline="\n") as stream:
                json.dump(self.to_dict(), stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    @classmethod
    def from_dict(cls, path: Path, payload: dict) -> "ScanCheckpoint":
        if int(payload.get("version", 0)) != CHECKPOINT_VERSION:
            raise ValueError(f"Unsupported scan checkpoint version: {payload.get('version')!r}")
        required = (
            "database", "start_row", "start_column", "end_row", "end_column",
            "columns", "screen_top_row", "completed", "status",
        )
        missing = [key for key in required if key not in payload]
        if missing:
            raise ValueError(f"Scan checkpoint is missing fields: {', '.join(missing)}")
        checkpoint = cls(
            path=path,
            database=str(payload["database"]),
            start_row=int(payload["start_row"]),
            start_column=int(payload["start_column"]),
            end_row=int(payload["end_row"]),
            end_column=int(payload["end_column"]),
            columns=int(payload["columns"]),
            visible_rows=int(payload.get("visible_rows", 4)),
            screen_top_row=int(payload["screen_top_row"]),
            next_row=None if payload.get("next_row") is None else int(payload["next_row"]),
            next_column=None if payload.get("next_column") is None else int(payload["next_column"]),
            claimed_ids={str(value) for value in (payload.get("claimed_ids") or [])},
            completed=int(payload.get("completed", 0)),
            status=str(payload.get("status", "running")),
            swipe_pending=bool(payload.get("swipe_pending", False)),
            last_selected_screen_row=(
                None if payload.get("last_selected_screen_row") is None
                else int(payload["last_selected_screen_row"])
            ),
            last_selected_column=(
                None if payload.get("last_selected_column") is None
                else int(payload["last_selected_column"])
            ),
            grid_signature=[
                int(value) for value in (payload.get("grid_signature") or [])
            ] or None,
            updated_at=str(payload.get("updated_at") or ""),
        )
        checkpoint.validate()
        return checkpoint

    def validate(self) -> None:
        if self.columns < 1:
            raise ValueError("checkpoint columns must be at least 1")
        if self.visible_rows < 1:
            raise ValueError("checkpoint visible_rows must be at least 1")
        if self.start_row < 1 or self.end_row < 1:
            raise ValueError("checkpoint row values must be at least 1")
        if not 1 <= self.start_column <= self.columns:
            raise ValueError("checkpoint start_column is outside the column range")
        if not 1 <= self.end_column <= self.columns:
            raise ValueError("checkpoint end_column is outside the column range")
        start_index = (self.start_row - 1) * self.columns + self.start_column
        end_index = (self.end_row - 1) * self.columns + self.end_column
        if end_index < start_index:
            raise ValueError("checkpoint end position precedes its start position")
        if self.screen_top_row < 1:
            raise ValueError("checkpoint screen_top_row must be at least 1")
        if self.completed < 0 or self.completed > self.session_total:
            raise ValueError("checkpoint completed count is outside the scan range")
        if self.status not in {"running", "completed", "stopped", "failed"}:
            raise ValueError(f"unsupported checkpoint status: {self.status!r}")
        if (self.next_row is None) != (self.next_column is None):
            raise ValueError("checkpoint next row and column must both be set or both be None")
        if self.next_row is not None:
            if self.next_row < 1 or self.next_row > self.end_row:
                raise ValueError("checkpoint next_row is outside the scan range")
            last_column = self.end_column if self.next_row == self.end_row else self.columns
            if self.next_column is None or not 1 <= self.next_column <= last_column:
                raise ValueError("checkpoint next_column is outside the scan range")
            start_index = (self.start_row - 1) * self.columns + self.start_column
            next_index = (self.next_row - 1) * self.columns + self.next_column
            if next_index < start_index or self.completed != next_index - start_index:
                raise ValueError("checkpoint cursor and completed count are inconsistent")
            if self.completed == self.session_total:
                raise ValueError("completed checkpoint must not have a pending cursor")
        else:
            if self.status != "completed" or self.completed != self.session_total:
                raise ValueError("completed checkpoint cursor and completed count are inconsistent")

    def _save_with_rollback(self, restore) -> None:
        try:
            self.save()
        except Exception:
            restore()
            raise

    def mark_scroll_pending(self, signature: list[int] | None) -> None:
        previous = (self.swipe_pending, self.grid_signature)
        self.swipe_pending = True
        self.grid_signature = signature
        self._save_with_rollback(lambda: self._restore_attributes(
            swipe_pending=previous[0], grid_signature=previous[1]
        ))

    def finish_scroll(self) -> None:
        previous = (
            self.screen_top_row,
            self.swipe_pending,
            self.grid_signature,
            self.last_selected_screen_row,
        )
        self.screen_top_row += 1
        self.swipe_pending = False
        self.grid_signature = None
        if self.last_selected_screen_row is not None:
            self.last_selected_screen_row = (
                self.last_selected_screen_row - 1
                if self.last_selected_screen_row > 0
                else None
            )
        self._save_with_rollback(lambda: self._restore_attributes(
            screen_top_row=previous[0],
            swipe_pending=previous[1],
            grid_signature=previous[2],
            last_selected_screen_row=previous[3],
        ))

    def clear_scroll_pending(self) -> None:
        previous = (self.swipe_pending, self.grid_signature)
        self.swipe_pending = False
        self.grid_signature = None
        self._save_with_rollback(lambda: self._restore_attributes(
            swipe_pending=previous[0], grid_signature=previous[1]
        ))

    def _restore_attributes(self, **values: object) -> None:
        for key, value in values.items():
            setattr(self, key, value)

    def commit_record(
        self,
        *,
        next_row: int | None,
        next_column: int | None,
        completed: int,
        item_id: str | None,
        last_selected_screen_row: int,
        last_selected_column: int,
        status: str = "running",
    ) -> None:
        """Advance the cursor and claim state in one atomically saved update."""
        previous = {
            "next_row": self.next_row,
            "next_column": self.next_column,
            "completed": self.completed,
            "last_selected_screen_row": self.last_selected_screen_row,
            "last_selected_column": self.last_selected_column,
            "status": self.status,
            "updated_at": self.updated_at,
        }
        claimed = bool(item_id and item_id not in self.claimed_ids)
        self.next_row = next_row
        self.next_column = next_column
        self.completed = completed
        self.last_selected_screen_row = last_selected_screen_row
        self.last_selected_column = last_selected_column
        self.status = status
        if claimed:
            self.claimed_ids.add(str(item_id))

        def restore() -> None:
            self._restore_attributes(**previous)
            if claimed and item_id is not None:
                self.claimed_ids.discard(str(item_id))

        self._save_with_rollback(restore)

    def archive_existing(self) -> Path | None:
        if not self.path.exists():
            return None
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        archived = self.path.with_name(f"{self.path.stem}.{stamp}.bak{self.path.suffix}")
        shutil.move(str(self.path), str(archived))
        return archived

    @classmethod
    def open(
        cls,
        path: str | Path,
        *,
        database: str | Path,
        start_row: int,
        start_column: int,
        end_row: int,
        end_column: int,
        columns: int = 8,
        visible_rows: int = 4,
        restart: bool = False,
    ) -> "ScanCheckpoint":
        path = Path(path)
        database_text = str(Path(database).resolve())
        if columns < 1 or visible_rows < 1:
            raise ValueError("columns and visible_rows must be at least 1")
        if start_row < 1 or end_row < 1:
            raise ValueError("start_row and end_row must be at least 1")
        if start_column == columns + 1:
            start_row += 1
            start_column = 1
        if not 1 <= start_column <= columns or not 1 <= end_column <= columns:
            raise ValueError("start_column and end_column must be within the column range")
        if (end_row - 1) * columns + end_column < (start_row - 1) * columns + start_column:
            raise ValueError("end position must not precede the start position")
        if path.exists() and not restart:
            loaded = cls.load(path)
            same_scope = (
                loaded.database.casefold() == database_text.casefold()
                and loaded.start_row == start_row
                and loaded.start_column == start_column
                and loaded.end_row == end_row
                and loaded.end_column == end_column
                and loaded.columns == columns
                and loaded.visible_rows == visible_rows
            )
            if not same_scope:
                raise ValueError(
                    "Scan checkpoint belongs to a different database or scan range; "
                    "pass restart=True or choose another checkpoint path"
                )
            if not loaded.is_complete:
                return loaded
            loaded.archive_existing()

        existing = cls(
            path=path,
            database=database_text,
            start_row=start_row,
            start_column=start_column,
            end_row=end_row,
            end_column=end_column,
            columns=columns,
            visible_rows=visible_rows,
            screen_top_row=1,
            next_row=start_row,
            next_column=start_column,
            status="running",
        )
        existing.archive_existing()
        screen_start = min(visible_rows - 1, max(0, start_row - 1))
        existing.screen_top_row = start_row - screen_start
        existing.save()
        return existing

    @classmethod
    def load(cls, path: str | Path) -> "ScanCheckpoint":
        path = Path(path)
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Scan checkpoint root must be an object")
        return cls.from_dict(path, payload)
