"""Execution Service - Spawns Claude Code to implement suggestions in worktrees.

The execution engine:
1. Creates a worktree for the suggestion
2. Writes context files for Claude Code to read
3. Spawns Claude Code subprocess
4. Monitors execution and captures output
5. Commits changes when complete
"""

import asyncio
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from src.config import Settings
from src.models.database import SupabaseClient
from src.services.worktree import WorktreeService, WorktreeError
from src.services.markdown import MarkdownService


class ExecutionService:
    """Service for executing suggestions using Claude Code."""

    def __init__(
        self,
        settings: Settings,
        db: SupabaseClient,
        worktree_service: WorktreeService,
        markdown_service: MarkdownService,
    ) -> None:
        self.settings = settings
        self.db = db
        self.worktree_service = worktree_service
        self.markdown_service = markdown_service

    async def execute_suggestion(
        self,
        suggestion_id: str,
        timeout_seconds: int = 600,  # 10 minute default timeout
    ) -> dict[str, Any]:
        """Execute a suggestion using Claude Code.

        Args:
            suggestion_id: ID of the suggestion to execute
            timeout_seconds: Maximum execution time

        Returns:
            Execution result with status, logs, and commit info
        """
        # Get suggestion with project
        suggestion = await self.db.get_suggestion_with_project(suggestion_id)
        if not suggestion:
            raise ValueError(f"Suggestion not found: {suggestion_id}")

        project = suggestion.get("projects")
        if not project:
            raise ValueError(f"Project not found for suggestion: {suggestion_id}")

        # Create execution record
        execution = await self.db.create_execution(suggestion_id)
        execution_id = execution["id"]

        # Update execution status to running
        await self.db.update_execution(
            execution_id,
            status="running",
            started_at=datetime.utcnow().isoformat(),
        )

        # Update suggestion status
        await self.db.update_suggestion(suggestion_id, status="in_progress")

        try:
            # Step 1: Create worktree
            print(f"[Execution] Creating worktree for suggestion {suggestion_id}", flush=True)
            worktree_info = self.worktree_service.create_worktree(
                project_path=project["path"],
                suggestion_id=suggestion_id,
            )
            worktree_path = worktree_info["path"]
            branch_name = worktree_info["branch_name"]

            # Update suggestion with worktree info
            await self.db.update_suggestion(
                suggestion_id,
                worktree_path=worktree_path,
                branch_name=branch_name,
            )

            # Step 2: Write context files
            await self._write_context_files(worktree_path, suggestion, project)

            # Step 3: Update markdown files in main project
            suggestions = await self.db.list_suggestions(
                project_id=project["id"],
                status="in_progress",
            )
            await self.markdown_service.update_project_suggestions(
                project_path=project["path"],
                suggestions=suggestions,
            )

            # Step 4: Run Claude Code
            print(f"[Execution] Running Claude Code in {worktree_path}", flush=True)
            result = await self._run_claude_code(
                worktree_path=worktree_path,
                suggestion=suggestion,
                timeout_seconds=timeout_seconds,
            )

            # Step 5: Commit changes if successful
            commit_info = None
            if result["success"]:
                try:
                    commit_info = self.worktree_service.commit_changes(
                        project_path=project["path"],
                        suggestion_id=suggestion_id,
                        message=f"Implement: {suggestion['title']}\n\nSuggestion ID: {suggestion_id}",
                    )
                except WorktreeError as e:
                    print(f"[Execution] Commit failed: {e}", flush=True)
                    result["logs"] += f"\n\nCommit failed: {e}"

            # Update execution record
            await self.db.update_execution(
                execution_id,
                status="completed" if result["success"] else "failed",
                logs=result["logs"],
                commit_sha=commit_info["sha"] if commit_info else None,
                completed_at=datetime.utcnow().isoformat(),
                error_message=result.get("error"),
            )

            # Update suggestion status
            new_status = "ready" if result["success"] else "pending"
            await self.db.update_suggestion(suggestion_id, status=new_status)

            # Update markdown with final status
            suggestions = await self.db.list_suggestions(project_id=project["id"])
            await self.markdown_service.update_project_suggestions(
                project_path=project["path"],
                suggestions=suggestions,
            )

            return {
                "execution_id": execution_id,
                "status": "completed" if result["success"] else "failed",
                "commit_sha": commit_info["sha"] if commit_info else None,
                "logs": result["logs"],
                "error": result.get("error"),
            }

        except Exception as e:
            print(f"[Execution] ERROR: {e}", flush=True)

            # Update execution as failed
            await self.db.update_execution(
                execution_id,
                status="failed",
                error_message=str(e),
                completed_at=datetime.utcnow().isoformat(),
            )

            # Update suggestion status
            await self.db.update_suggestion(suggestion_id, status="pending")

            return {
                "execution_id": execution_id,
                "status": "failed",
                "error": str(e),
            }

    async def _write_context_files(
        self,
        worktree_path: str,
        suggestion: dict[str, Any],
        project: dict[str, Any],
    ) -> None:
        """Write context files for Claude Code to read."""
        claude_dir = Path(worktree_path) / ".claude"
        claude_dir.mkdir(exist_ok=True)

        # Write task file
        task_content = f"""# Current Task

## {suggestion['title']}

### Summary
{suggestion['summary']}

### Implementation Plan
{suggestion['plan']}

### Meeting Context
{suggestion.get('meeting_context', 'No meeting context available.')}

### Organization Context
{suggestion.get('org_context', 'No organization context available.')}

---

## Instructions

1. Implement the changes described above
2. Follow the existing patterns in the codebase
3. Run tests if available
4. When done, the changes will be reviewed before merging

**Suggestion ID:** {suggestion['id']}
**Branch:** {suggestion.get('branch_name', 'unknown')}
"""

        task_file = claude_dir / "current_task.md"
        task_file.write_text(task_content)

        print(f"[Execution] Wrote task file: {task_file}", flush=True)

    async def _run_claude_code(
        self,
        worktree_path: str,
        suggestion: dict[str, Any],
        timeout_seconds: int,
    ) -> dict[str, Any]:
        """Run Claude Code in the worktree.

        Returns:
            Dict with success (bool), logs (str), error (str or None)
        """
        prompt = f"""You are implementing a code change based on the task in .claude/current_task.md

Please read the task file and implement the requested changes.

Summary: {suggestion['title']}

When you're done:
1. Make sure all changes are complete
2. Run tests if they exist
3. The changes will be committed automatically

Work in this directory: {worktree_path}
"""

        try:
            # Run claude command
            process = await asyncio.create_subprocess_exec(
                "claude",
                "--print",  # Non-interactive mode
                "-p", prompt,
                cwd=worktree_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=timeout_seconds,
                )
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
                return {
                    "success": False,
                    "logs": "Execution timed out",
                    "error": f"Timed out after {timeout_seconds} seconds",
                }

            logs = stdout.decode() if stdout else ""
            errors = stderr.decode() if stderr else ""

            if process.returncode != 0:
                return {
                    "success": False,
                    "logs": f"STDOUT:\n{logs}\n\nSTDERR:\n{errors}",
                    "error": f"Process exited with code {process.returncode}",
                }

            return {
                "success": True,
                "logs": logs,
                "error": None,
            }

        except FileNotFoundError:
            return {
                "success": False,
                "logs": "",
                "error": "Claude CLI not found. Install with: npm install -g @anthropic-ai/claude-code",
            }
        except Exception as e:
            return {
                "success": False,
                "logs": "",
                "error": str(e),
            }

    async def get_execution_status(
        self,
        execution_id: str,
    ) -> dict[str, Any] | None:
        """Get the status of an execution."""
        return await self.db.get_execution(execution_id)

    async def list_executions(
        self,
        suggestion_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """List executions with optional filters."""
        return await self.db.list_executions(
            suggestion_id=suggestion_id,
            status=status,
        )
