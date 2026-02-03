"""Worktree Service - Manages git worktrees for isolated suggestion execution.

Each suggestion gets its own worktree where the AI agent can work safely
without affecting the main codebase. Changes are only merged on approval.
"""

import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from src.config import Settings


class WorktreeError(Exception):
    """Exception raised for worktree-related errors."""
    pass


class WorktreeService:
    """Service for managing git worktrees."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base_path = settings.worktree_base_path

        # Ensure base path exists
        self.base_path.mkdir(parents=True, exist_ok=True)

    def _run_git(
        self,
        args: list[str],
        cwd: str | Path,
        check: bool = True,
    ) -> subprocess.CompletedProcess:
        """Run a git command."""
        cmd = ["git"] + args
        result = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
        )
        if check and result.returncode != 0:
            raise WorktreeError(f"Git command failed: {' '.join(cmd)}\n{result.stderr}")
        return result

    def _ensure_has_commits(self, project: Path) -> str:
        """Ensure the repo has at least one commit. Returns the base branch name."""
        # Check if HEAD exists (repo has commits)
        result = self._run_git(
            ["rev-parse", "HEAD"],
            project,
            check=False,
        )

        if result.returncode != 0:
            # No commits - create an initial commit
            print(f"[Worktree] Empty repo detected, creating initial commit", flush=True)

            # Create a README if nothing exists
            readme = project / "README.md"
            if not readme.exists():
                readme.write_text("# Project\n\nInitialized by Autonomous Codebase Engine.\n")

            # Stage and commit
            self._run_git(["add", "-A"], project)
            self._run_git(
                ["commit", "-m", "Initial commit", "--allow-empty"],
                project,
            )
            print(f"[Worktree] Created initial commit", flush=True)

        # Get current branch name
        result = self._run_git(["rev-parse", "--abbrev-ref", "HEAD"], project)
        return result.stdout.strip()

    def create_worktree(
        self,
        project_path: str,
        suggestion_id: str,
        branch_name: str | None = None,
    ) -> dict[str, Any]:
        """Create a new worktree for a suggestion.

        Args:
            project_path: Path to the main project repository
            suggestion_id: Unique ID for this suggestion
            branch_name: Optional branch name (defaults to suggestion-{id})

        Returns:
            Dict with worktree info: path, branch_name, created_at
        """
        project = Path(project_path)

        if not project.exists():
            raise WorktreeError(f"Project path does not exist: {project_path}")

        # Check if it's a git repo
        if not (project / ".git").exists():
            raise WorktreeError(f"Not a git repository: {project_path}")

        # Generate branch name if not provided
        if not branch_name:
            short_id = suggestion_id[:8] if len(suggestion_id) > 8 else suggestion_id
            branch_name = f"suggestion-{short_id}"

        # Create worktree path
        worktree_path = self.base_path / suggestion_id

        if worktree_path.exists():
            # Clean up existing worktree
            self.remove_worktree(project_path, suggestion_id)

        # Ensure repo has at least one commit and get base branch
        base_branch = self._ensure_has_commits(project)

        # Create the worktree with a new branch
        try:
            self._run_git(
                ["worktree", "add", "-b", branch_name, str(worktree_path), base_branch],
                project,
            )
        except WorktreeError:
            # Branch might already exist, try without -b
            self._run_git(
                ["worktree", "add", str(worktree_path), branch_name],
                project,
            )

        print(f"[Worktree] Created worktree at {worktree_path}", flush=True)

        return {
            "path": str(worktree_path),
            "branch_name": branch_name,
            "base_branch": base_branch,
            "created_at": datetime.utcnow().isoformat(),
        }

    def remove_worktree(
        self,
        project_path: str,
        suggestion_id: str,
        delete_branch: bool = False,
    ) -> None:
        """Remove a worktree.

        Args:
            project_path: Path to the main project repository
            suggestion_id: ID of the suggestion whose worktree to remove
            delete_branch: Whether to also delete the associated branch
        """
        worktree_path = self.base_path / suggestion_id

        if not worktree_path.exists():
            print(f"[Worktree] Worktree already removed: {worktree_path}", flush=True)
            return

        # Get branch name before removing
        branch_name = None
        if delete_branch:
            try:
                result = self._run_git(
                    ["rev-parse", "--abbrev-ref", "HEAD"],
                    worktree_path,
                    check=False,
                )
                if result.returncode == 0:
                    branch_name = result.stdout.strip()
            except Exception:
                pass

        # Remove the worktree
        project = Path(project_path)
        try:
            self._run_git(["worktree", "remove", str(worktree_path), "--force"], project)
        except WorktreeError:
            # Force remove if git worktree command fails
            shutil.rmtree(worktree_path, ignore_errors=True)
            # Prune worktree references
            self._run_git(["worktree", "prune"], project, check=False)

        # Delete branch if requested
        if delete_branch and branch_name:
            self._run_git(["branch", "-D", branch_name], project, check=False)

        print(f"[Worktree] Removed worktree: {worktree_path}", flush=True)

    def get_worktree_info(
        self,
        project_path: str,
        suggestion_id: str,
    ) -> dict[str, Any] | None:
        """Get information about a worktree.

        Returns:
            Dict with worktree info, or None if not found
        """
        worktree_path = self.base_path / suggestion_id

        if not worktree_path.exists():
            return None

        # Get branch name
        try:
            result = self._run_git(
                ["rev-parse", "--abbrev-ref", "HEAD"],
                worktree_path,
            )
            branch_name = result.stdout.strip()
        except WorktreeError:
            branch_name = "unknown"

        # Get last commit
        try:
            result = self._run_git(
                ["log", "-1", "--format=%H|%s|%ai"],
                worktree_path,
            )
            parts = result.stdout.strip().split("|")
            last_commit = {
                "sha": parts[0],
                "message": parts[1] if len(parts) > 1 else "",
                "date": parts[2] if len(parts) > 2 else "",
            }
        except WorktreeError:
            last_commit = None

        # Check for uncommitted changes
        result = self._run_git(["status", "--porcelain"], worktree_path, check=False)
        has_changes = bool(result.stdout.strip())

        return {
            "path": str(worktree_path),
            "branch_name": branch_name,
            "last_commit": last_commit,
            "has_uncommitted_changes": has_changes,
        }

    def list_worktrees(self, project_path: str) -> list[dict[str, Any]]:
        """List all worktrees for a project.

        Returns:
            List of worktree info dicts
        """
        project = Path(project_path)
        result = self._run_git(["worktree", "list", "--porcelain"], project)

        worktrees = []
        current: dict[str, Any] = {}

        for line in result.stdout.split("\n"):
            if line.startswith("worktree "):
                if current:
                    worktrees.append(current)
                current = {"path": line.split(" ", 1)[1]}
            elif line.startswith("HEAD "):
                current["head"] = line.split(" ", 1)[1]
            elif line.startswith("branch "):
                current["branch"] = line.split(" ", 1)[1].replace("refs/heads/", "")
            elif line == "bare":
                current["bare"] = True
            elif line == "detached":
                current["detached"] = True

        if current:
            worktrees.append(current)

        # Filter to only our managed worktrees
        managed = []
        for wt in worktrees:
            if str(self.base_path) in wt.get("path", ""):
                # Extract suggestion ID from path
                path = Path(wt["path"])
                wt["suggestion_id"] = path.name
                managed.append(wt)

        return managed

    def commit_changes(
        self,
        project_path: str,
        suggestion_id: str,
        message: str,
    ) -> dict[str, Any] | None:
        """Commit all changes in a worktree.

        Args:
            project_path: Path to main project
            suggestion_id: Suggestion ID
            message: Commit message

        Returns:
            Commit info, or None if no changes
        """
        worktree_path = self.base_path / suggestion_id

        if not worktree_path.exists():
            raise WorktreeError(f"Worktree not found: {worktree_path}")

        # Check for changes
        result = self._run_git(["status", "--porcelain"], worktree_path)
        if not result.stdout.strip():
            print(f"[Worktree] No changes to commit in {worktree_path}", flush=True)
            return None

        # Stage all changes
        self._run_git(["add", "-A"], worktree_path)

        # Commit
        self._run_git(["commit", "-m", message], worktree_path)

        # Get commit info
        result = self._run_git(
            ["log", "-1", "--format=%H|%s"],
            worktree_path,
        )
        parts = result.stdout.strip().split("|")

        return {
            "sha": parts[0],
            "message": parts[1] if len(parts) > 1 else message,
        }

    def get_diff(
        self,
        project_path: str,
        suggestion_id: str,
    ) -> dict[str, Any]:
        """Get diff between worktree branch and main.

        Returns:
            Dict with diff info: diff text, files changed, insertions, deletions
        """
        project = Path(project_path)
        worktree_path = self.base_path / suggestion_id

        if not worktree_path.exists():
            raise WorktreeError(f"Worktree not found: {worktree_path}")

        # Get branch name
        result = self._run_git(
            ["rev-parse", "--abbrev-ref", "HEAD"],
            worktree_path,
        )
        branch_name = result.stdout.strip()

        # Get base branch (main or master)
        result = self._run_git(
            ["symbolic-ref", "refs/remotes/origin/HEAD"],
            project,
            check=False,
        )
        if result.returncode == 0:
            base_branch = result.stdout.strip().replace("refs/remotes/origin/", "")
        else:
            # Try common defaults
            for branch in ["main", "master"]:
                result = self._run_git(
                    ["rev-parse", "--verify", branch],
                    project,
                    check=False,
                )
                if result.returncode == 0:
                    base_branch = branch
                    break
            else:
                base_branch = "HEAD~1"

        # Get diff
        result = self._run_git(
            ["diff", f"{base_branch}...{branch_name}"],
            project,
        )
        diff_text = result.stdout

        # Get stats
        result = self._run_git(
            ["diff", "--stat", f"{base_branch}...{branch_name}"],
            project,
        )
        stats = result.stdout

        # Parse files changed
        files_changed = []
        insertions = 0
        deletions = 0

        for line in stats.split("\n"):
            if "|" in line:
                parts = line.split("|")
                file_path = parts[0].strip()
                if file_path:
                    files_changed.append(file_path)
                if len(parts) > 1:
                    changes = parts[1].strip()
                    insertions += changes.count("+")
                    deletions += changes.count("-")

        return {
            "diff": diff_text,
            "files_changed": files_changed,
            "insertions": insertions,
            "deletions": deletions,
            "branch_name": branch_name,
            "base_branch": base_branch,
        }

    def merge_to_main(
        self,
        project_path: str,
        suggestion_id: str,
    ) -> dict[str, Any]:
        """Merge worktree branch into main.

        Args:
            project_path: Path to main project
            suggestion_id: Suggestion ID

        Returns:
            Merge info: commit_sha, merged_branch
        """
        project = Path(project_path)
        worktree_path = self.base_path / suggestion_id

        if not worktree_path.exists():
            raise WorktreeError(f"Worktree not found: {worktree_path}")

        # Get branch name
        result = self._run_git(
            ["rev-parse", "--abbrev-ref", "HEAD"],
            worktree_path,
        )
        branch_name = result.stdout.strip()

        # Switch to main in the main project
        result = self._run_git(
            ["symbolic-ref", "refs/remotes/origin/HEAD"],
            project,
            check=False,
        )
        if result.returncode == 0:
            main_branch = result.stdout.strip().replace("refs/remotes/origin/", "")
        else:
            main_branch = "main"

        # Checkout main
        self._run_git(["checkout", main_branch], project)

        # Merge the suggestion branch
        self._run_git(["merge", branch_name, "--no-ff", "-m", f"Merge suggestion: {suggestion_id}"], project)

        # Get merge commit SHA
        result = self._run_git(["rev-parse", "HEAD"], project)
        commit_sha = result.stdout.strip()

        print(f"[Worktree] Merged {branch_name} into {main_branch}", flush=True)

        return {
            "commit_sha": commit_sha,
            "merged_branch": branch_name,
            "target_branch": main_branch,
        }
