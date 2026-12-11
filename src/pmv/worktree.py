"""Isolated git worktree builder and temporary instrumentation diff auditor."""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from pmv.sdk import run_cmd


class InstrumentationPolicyViolation(RuntimeError):
    """Raised when a temporary mock-data instrumentation patch touches protected buggy production files."""


@dataclass
class WorktreeSession:
    source_repo: Path
    worktree_dir: Path
    ref: str

    def cleanup(self) -> None:
        run_cmd(["git", "-C", str(self.source_repo), "worktree", "remove", "--force", str(self.worktree_dir)], check=False)
        if self.worktree_dir.exists():
            shutil.rmtree(self.worktree_dir, ignore_errors=True)


def create_isolated_worktree(source_repo: Path, ref: str, dest_dir: Path) -> WorktreeSession:
    """Create a detached git worktree at `ref` so temporary verification hooks never pollute user branches."""
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    if dest_dir.exists():
        run_cmd(["git", "-C", str(source_repo), "worktree", "remove", "--force", str(dest_dir)], check=False)
        if dest_dir.exists():
            shutil.rmtree(dest_dir, ignore_errors=True)
    run_cmd(["git", "-C", str(source_repo), "worktree", "add", "--detach", str(dest_dir), ref], check=True)
    return WorktreeSession(source_repo=source_repo, worktree_dir=dest_dir, ref=ref)


def apply_and_audit_harness_patch(
    worktree_dir: Path,
    patch_file: Path,
    protected_files: Iterable[str],
    evidence_diff_out: Optional[Path] = None,
) -> dict:
    """
    Apply a temporary data/account seeding patch inside an isolated worktree and verify it does NOT
    modify any file in `protected_files` (the core classes under bug investigation).
    """
    run_cmd(["git", "-C", str(worktree_dir), "apply", "--check", str(patch_file)], check=True)
    run_cmd(["git", "-C", str(worktree_dir), "apply", str(patch_file)], check=True)

    changed = run_cmd(["git", "-C", str(worktree_dir), "diff", "--name-only"], check=True).stdout.splitlines()
    protected_set = {p.strip("/") for p in protected_files if p.strip()}
    violations = [f for f in changed if f.strip("/") in protected_set]
    if violations:
        raise InstrumentationPolicyViolation(
            f"Temporary verification harness patch modified protected target file(s): {violations}. "
            "Temporary account/data seeding hooks must remain strictly separated from the buggy production classes."
        )

    diff_text = run_cmd(["git", "-C", str(worktree_dir), "diff"], check=True).stdout
    diff_sha256 = hashlib.sha256(diff_text.encode("utf-8")).hexdigest()
    if evidence_diff_out:
        evidence_diff_out.parent.mkdir(parents=True, exist_ok=True)
        evidence_diff_out.write_text(diff_text, encoding="utf-8")

    return {
        "patch_file": str(patch_file),
        "changed_files": changed,
        "protected_files_checked": sorted(protected_set),
        "harness_diff_sha256": diff_sha256,
        "harness_diff_path": str(evidence_diff_out) if evidence_diff_out else None,
    }
