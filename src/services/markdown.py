"""Markdown Service - Generates .claude/suggestions/ files for IDE integration.

These files allow any Claude Code session to understand what suggestions
are pending for a project, their status, and how to review them.
"""

from datetime import datetime
from pathlib import Path
from typing import Any


class MarkdownService:
    """Service for generating markdown files for IDE integration."""

    def __init__(self) -> None:
        pass

    async def update_project_suggestions(
        self,
        project_path: str,
        suggestions: list[dict[str, Any]],
    ) -> None:
        """Update all suggestion markdown files for a project.

        Creates:
        - .claude/suggestions/index.md - Overview of all suggestions
        - .claude/suggestions/suggestion-{id}.md - Details for each suggestion
        """
        suggestions_dir = Path(project_path) / ".claude" / "suggestions"
        suggestions_dir.mkdir(parents=True, exist_ok=True)

        # Write index.md
        await self._write_index(suggestions_dir, suggestions)

        # Write individual suggestion files
        for suggestion in suggestions:
            await self._write_suggestion_file(suggestions_dir, suggestion)

        print(f"[Markdown] Updated {len(suggestions)} suggestion files in {suggestions_dir}", flush=True)

    async def _write_index(
        self,
        suggestions_dir: Path,
        suggestions: list[dict[str, Any]],
    ) -> None:
        """Write the index.md file."""
        # Group by status
        active = [s for s in suggestions if s["status"] in ["pending", "in_progress", "ready"]]
        merged = [s for s in suggestions if s["status"] == "merged"]
        rejected = [s for s in suggestions if s["status"] == "rejected"]

        content = """# Suggestions

This directory contains AI-generated implementation suggestions based on dev meetings.

"""

        if active:
            content += "## Active Suggestions\n\n"
            for s in active:
                status_emoji = {
                    "pending": "⏳",
                    "in_progress": "🔄",
                    "ready": "✅",
                }.get(s["status"], "❓")
                content += f"- {status_emoji} [{s['title']}](./suggestion-{s['id'][:8]}.md) - {s['status']}\n"
            content += "\n"

        if not active:
            content += "No active suggestions.\n\n"

        if merged:
            content += "## Recently Merged\n\n"
            for s in merged[-5:]:  # Last 5
                content += f"- ✓ {s['title']} (merged)\n"
            content += "\n"

        if rejected:
            content += "## Rejected\n\n"
            for s in rejected[-5:]:  # Last 5
                content += f"- ✗ {s['title']}\n"
            content += "\n"

        content += """---

## How to Review

1. Read the suggestion file for details
2. Check the diff: `git diff main...{branch_name}`
3. Navigate to the worktree to inspect changes
4. Approve or reject via the API or web UI

## Commands

- **List suggestions**: Ask Claude about pending suggestions
- **Review diff**: `git diff main...<branch>`
- **Visit worktree**: `cd <worktree_path>`
"""

        index_path = suggestions_dir / "index.md"
        index_path.write_text(content)

    async def _write_suggestion_file(
        self,
        suggestions_dir: Path,
        suggestion: dict[str, Any],
    ) -> None:
        """Write a single suggestion markdown file."""
        short_id = suggestion["id"][:8]
        filename = f"suggestion-{short_id}.md"

        status_details = {
            "pending": "Waiting to be executed",
            "in_progress": "Currently being implemented by AI",
            "ready": "Implementation complete, ready for review",
            "approved": "Approved, ready to merge",
            "rejected": "Rejected",
            "merged": "Merged into main",
        }

        content = f"""# Suggestion: {suggestion['title']}

**Status:** {suggestion['status']} - {status_details.get(suggestion['status'], '')}
**ID:** {suggestion['id']}
**Created:** {suggestion['created_at']}
**Type:** {suggestion.get('change_type', 'feature')}
"""

        if suggestion.get('branch_name'):
            content += f"**Branch:** {suggestion['branch_name']}\n"

        if suggestion.get('worktree_path'):
            content += f"**Worktree:** {suggestion['worktree_path']}\n"

        content += f"""
---

## Summary

{suggestion['summary']}

## Implementation Plan

{suggestion['plan']}
"""

        if suggestion.get('meeting_context'):
            content += f"""
## Meeting Context

> {suggestion['meeting_context'][:1000]}{'...' if len(suggestion.get('meeting_context', '')) > 1000 else ''}
"""

        if suggestion.get('org_context'):
            content += f"""
## Organization Context

{suggestion['org_context'][:1000]}{'...' if len(suggestion.get('org_context', '')) > 1000 else ''}
"""

        content += """
---

## How to Review

"""

        if suggestion.get('branch_name'):
            content += f"""### View Diff

```bash
git diff main...{suggestion['branch_name']}
```

"""

        if suggestion.get('worktree_path'):
            content += f"""### Inspect Worktree

```bash
cd {suggestion['worktree_path']}
```

"""

        content += """### Actions

- **Approve**: `POST /api/suggestions/{id}/approve`
- **Reject**: `POST /api/suggestions/{id}/reject`
- **Request changes**: Update status to pending and re-execute

"""

        file_path = suggestions_dir / filename
        file_path.write_text(content)

    async def remove_suggestion_file(
        self,
        project_path: str,
        suggestion_id: str,
    ) -> None:
        """Remove a suggestion file (e.g., after merge)."""
        short_id = suggestion_id[:8]
        file_path = Path(project_path) / ".claude" / "suggestions" / f"suggestion-{short_id}.md"

        if file_path.exists():
            file_path.unlink()
            print(f"[Markdown] Removed suggestion file: {file_path}", flush=True)

    async def cleanup_project_suggestions(
        self,
        project_path: str,
    ) -> None:
        """Remove all suggestion files for a project."""
        suggestions_dir = Path(project_path) / ".claude" / "suggestions"

        if suggestions_dir.exists():
            import shutil
            shutil.rmtree(suggestions_dir)
            print(f"[Markdown] Cleaned up suggestions directory: {suggestions_dir}", flush=True)
