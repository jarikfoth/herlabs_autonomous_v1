"""Task executor service for autonomous agent execution.

This service handles background execution of enriched tasks,
providing progress streaming and result storage.
"""

import asyncio
import json
from datetime import datetime
from typing import Any, AsyncGenerator, TYPE_CHECKING

from anthropic import AsyncAnthropic

from src.config import Settings
from src.models.schemas import (
    TaskRunStatus,
    ApprovalStatus,
    OutputArtifact,
    TokenUsage,
)

if TYPE_CHECKING:
    from src.services.retrieval import RetrievalService
    from src.services.gardener import KnowledgeGardener
    from src.models.database import SupabaseClient


# Execution limits
MAX_TURNS = 10
MAX_INPUT_TOKENS = 40000
MAX_OUTPUT_TOKENS = 10000


class TaskExecutorService:
    """Service for executing enriched tasks in the background."""

    def __init__(
        self,
        settings: Settings,
        retrieval_service: "RetrievalService | None" = None,
        gardener_service: "KnowledgeGardener | None" = None,
    ) -> None:
        self.settings = settings
        self.retrieval_service = retrieval_service
        self.gardener_service = gardener_service
        self.anthropic = AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.model = "claude-sonnet-4-20250514"  # Use Sonnet for task execution
        self._supabase: "SupabaseClient | None" = None
        self._cancelled_runs: set[str] = set()
        self._progress_queues: dict[str, asyncio.Queue] = {}

    async def connect(self, supabase: "SupabaseClient") -> None:
        """Connect to Supabase client."""
        self._supabase = supabase

    def _get_tools(self) -> list[dict[str, Any]]:
        """Get the tools available for task execution."""
        return [
            {
                "name": "brain_search",
                "description": "Search the company knowledge base (Brain) for relevant information. Use this to find context about company decisions, topics, people, and projects.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "The search query to find relevant company knowledge"
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum number of results to return (default: 5)",
                            "default": 5
                        }
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "web_search",
                "description": "Search the web for information. Use this for external research, finding public information, or verifying facts.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "The search query"
                        }
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "create_artifact",
                "description": "Create an output artifact (document, list, or summary) as part of the task result. Use this to produce deliverables.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "type": {
                            "type": "string",
                            "enum": ["document", "list", "summary"],
                            "description": "The type of artifact to create"
                        },
                        "title": {
                            "type": "string",
                            "description": "Title of the artifact"
                        },
                        "content": {
                            "type": "string",
                            "description": "The content of the artifact"
                        }
                    },
                    "required": ["type", "title", "content"]
                }
            },
            {
                "name": "complete_task",
                "description": "Mark the task as complete with a final summary. Call this when you have finished the task.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "summary": {
                            "type": "string",
                            "description": "A summary of what was accomplished"
                        }
                    },
                    "required": ["summary"]
                }
            },
            {
                "name": "search_transcripts",
                "description": "Search raw transcripts when the Brain doesn't have the answer. Use this to find information not yet crystallized in the knowledge base.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "The search query to find in transcripts"
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum number of results (default: 10)",
                            "default": 10
                        }
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "save_to_brain",
                "description": "Write discovered information back to the Brain for future tasks. Use this when you find useful information that should be crystallized.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "content_type": {
                            "type": "string",
                            "enum": ["fact", "insight", "connection"],
                            "description": "Type of content to save"
                        },
                        "topic": {
                            "type": "string",
                            "description": "The topic this content relates to"
                        },
                        "content": {
                            "type": "object",
                            "description": "The content to save. For 'fact': {category, key, value, evidence}. For 'insight': {summary, evidence}. For 'connection': {source, target, relationship}."
                        }
                    },
                    "required": ["content_type", "topic", "content"]
                }
            }
        ]

    async def _handle_tool_call(
        self,
        tool_name: str,
        tool_input: dict[str, Any],
        run_id: str,
        task_id: str,
        artifacts: list[OutputArtifact],
    ) -> tuple[str, bool]:
        """Handle a tool call from the agent.

        Returns:
            Tuple of (result_text, is_complete)
        """
        if tool_name == "brain_search":
            return await self._tool_brain_search(tool_input), False

        elif tool_name == "web_search":
            return await self._tool_web_search(tool_input), False

        elif tool_name == "search_transcripts":
            return await self._tool_search_transcripts(tool_input), False

        elif tool_name == "save_to_brain":
            return await self._tool_save_to_brain(tool_input, task_id), False

        elif tool_name == "create_artifact":
            artifact = OutputArtifact(
                type=tool_input.get("type", "document"),
                title=tool_input.get("title", "Untitled"),
                content=tool_input.get("content", ""),
            )
            artifacts.append(artifact)
            return f"Created artifact: {artifact.title}", False

        elif tool_name == "complete_task":
            return tool_input.get("summary", "Task completed."), True

        else:
            return f"Unknown tool: {tool_name}", False

    async def _tool_brain_search(self, tool_input: dict[str, Any]) -> str:
        """Execute brain_search tool."""
        if not self.retrieval_service:
            return "Brain search is not available."

        query = tool_input.get("query", "")
        limit = tool_input.get("limit", 5)

        try:
            chunks = await self.retrieval_service.retrieve(query=query, limit=limit)
            if not chunks:
                return f"No results found for: {query}"

            results = []
            for chunk in chunks:
                text = chunk.get("chunk_text", chunk.get("text", ""))
                topic = chunk.get("topic_label", "")
                if text:
                    if topic:
                        results.append(f"[{topic}] {text[:500]}")
                    else:
                        results.append(text[:500])

            return "\n\n---\n\n".join(results)
        except Exception as e:
            return f"Brain search error: {e}"

    async def _tool_web_search(self, tool_input: dict[str, Any]) -> str:
        """Execute web_search tool (placeholder - needs real implementation)."""
        query = tool_input.get("query", "")
        # In production, integrate with a real web search API
        return f"Web search for '{query}' is not yet implemented. Please use brain_search for company knowledge."

    async def _tool_search_transcripts(self, tool_input: dict[str, Any]) -> str:
        """Search raw transcripts when Brain doesn't have the answer."""
        if not self._supabase:
            return "Transcript search is not available."

        query = tool_input.get("query", "")
        limit = tool_input.get("limit", 10)

        try:
            # Use text search on transcript_segments
            result = await self._supabase.client.table("transcript_segments").select(
                "id, recording_id, text, start_time, speaker_id"
            ).ilike("text", f"%{query}%").limit(limit).execute()

            segments = result.data or []

            if not segments:
                return f"No transcript results found for: {query}"

            # Get recording origins for context
            recording_ids = list(set(s.get("recording_id") for s in segments if s.get("recording_id")))
            recording_map = {}

            if recording_ids:
                recordings_result = await self._supabase.client.table("recordings").select(
                    "id, origin"
                ).in_("id", recording_ids).execute()
                recording_map = {r["id"]: r.get("origin", "Unknown") for r in (recordings_result.data or [])}

            results = []
            for s in segments:
                recording_id = s.get("recording_id", "")
                origin = recording_map.get(recording_id, "Unknown")
                text = s.get("text", "")[:500]
                results.append(f"[{origin}] {text}")

            return "\n\n---\n\n".join(results)
        except Exception as e:
            return f"Transcript search error: {e}"

    async def _tool_save_to_brain(self, tool_input: dict[str, Any], task_id: str) -> str:
        """Write discovered information back to Brain for future tasks."""
        if not self.gardener_service:
            return "Brain save is not available (no gardener service)."

        content_type = tool_input.get("content_type", "")
        topic = tool_input.get("topic", "")
        content = tool_input.get("content", {})

        try:
            # Trigger gardener to crystallize this information
            result = await self.gardener_service.trigger_task_gap(
                topic=topic,
                task_id=task_id,
                content_type=content_type,
            )

            changes_made = result.get("changes_made", 0)
            if changes_made > 0:
                return f"Saved to Brain: {content_type} about '{topic}'. Gardener made {changes_made} changes."
            else:
                return f"Notified gardener about '{topic}'. The information will be crystallized if it meets confidence thresholds."
        except Exception as e:
            return f"Brain save error: {e}"

    async def execute_task(self, run_id: str) -> None:
        """Execute an enriched task in the background.

        Args:
            run_id: The agent_task_run ID to execute
        """
        print(f"[TaskExecutor] execute_task called for run {run_id}", flush=True)

        if not self._supabase:
            raise RuntimeError("Supabase client not connected")

        # Get the run
        print(f"[TaskExecutor] Getting run from DB...", flush=True)
        run = await self._supabase.get_agent_task_run(run_id)
        if not run:
            raise ValueError(f"Task run not found: {run_id}")
        print(f"[TaskExecutor] Got run, approval_status={run.get('approval_status')}", flush=True)

        # Check approval status
        if run["approval_status"] not in ["approved", "auto_approved"]:
            raise ValueError(f"Task run not approved: {run_id}")

        # Initialize progress queue
        self._progress_queues[run_id] = asyncio.Queue()

        try:
            # Update status to running
            print(f"[TaskExecutor] Updating run status to running...", flush=True)
            await self._supabase.update_agent_task_run(
                run_id,
                status="running",
                started_at=datetime.utcnow().isoformat(),
            )
            await self._emit_progress(run_id, "started", "Task execution started")
            print(f"[TaskExecutor] Status updated, starting execution loop", flush=True)

            # Get task_id from run
            task_id = run.get("task_id", run_id)

            # Get enriched prompt
            enriched_prompt = run.get("enriched_prompt", "")
            print(f"[TaskExecutor] Enriched prompt length: {len(enriched_prompt)}", flush=True)
            if not enriched_prompt:
                raise ValueError("No enriched prompt available")

            # Build system prompt
            system_prompt = """You are an AI research assistant executing a task for a company.

You have access to the following tools:
- brain_search: Search company knowledge (crystallized facts, themes, decisions)
- search_transcripts: Search raw meeting transcripts when Brain doesn't have the answer
- save_to_brain: Write discovered information back to Brain for future tasks
- web_search: Search the web (limited availability)
- create_artifact: Create output documents/lists
- complete_task: Mark task as complete

Guidelines:
1. Start by searching the Brain for relevant company context
2. If the Brain doesn't have information you need, use search_transcripts to find it in raw meeting data
3. If you find useful information not yet in the Brain, use save_to_brain to crystallize it for future tasks
4. Be thorough but efficient - don't make unnecessary searches
5. Create artifacts as you gather information
6. Call complete_task when you've accomplished the goal
7. If you can't complete the task, explain what's blocking you

You're not just completing tasks - you're improving the Brain as you work.
Focus on research and information gathering. Do not make up information."""

            # Execute agentic loop
            messages = [{"role": "user", "content": enriched_prompt}]
            artifacts: list[OutputArtifact] = []
            total_input_tokens = 0
            total_output_tokens = 0
            turn = 0
            max_turns = run.get("max_turns", MAX_TURNS)

            while turn < max_turns:
                # Check for cancellation
                if run_id in self._cancelled_runs:
                    await self._supabase.update_agent_task_run(
                        run_id,
                        status="cancelled",
                        completed_at=datetime.utcnow().isoformat(),
                        current_turn=turn,
                    )
                    await self._emit_progress(run_id, "cancelled", "Task execution cancelled")
                    return

                turn += 1
                print(f"[TaskExecutor] Turn {turn}/{max_turns}", flush=True)
                await self._emit_progress(run_id, "turn", f"Executing turn {turn}/{max_turns}")

                # Update turn in database
                await self._supabase.update_agent_task_run(run_id, current_turn=turn)

                # Call Claude
                print(f"[TaskExecutor] Calling Claude API...", flush=True)
                response = await self.anthropic.messages.create(
                    model=self.model,
                    max_tokens=4096,
                    system=system_prompt,
                    messages=messages,
                    tools=self._get_tools(),
                )
                print(f"[TaskExecutor] Claude responded, stop_reason={response.stop_reason}", flush=True)

                # Track token usage
                total_input_tokens += response.usage.input_tokens
                total_output_tokens += response.usage.output_tokens

                # Check token budget
                if total_input_tokens > MAX_INPUT_TOKENS or total_output_tokens > MAX_OUTPUT_TOKENS:
                    await self._emit_progress(run_id, "warning", "Approaching token limit")

                # Process response
                assistant_content = []
                tool_results = []
                is_complete = False

                for block in response.content:
                    if block.type == "text":
                        assistant_content.append({"type": "text", "text": block.text})
                        await self._emit_progress(run_id, "text", block.text[:200])

                    elif block.type == "tool_use":
                        assistant_content.append({
                            "type": "tool_use",
                            "id": block.id,
                            "name": block.name,
                            "input": block.input,
                        })

                        await self._emit_progress(run_id, "tool", f"Using tool: {block.name}")

                        # Execute tool
                        result, completed = await self._handle_tool_call(
                            block.name,
                            block.input,
                            run_id,
                            task_id,
                            artifacts,
                        )

                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": result,
                        })

                        if completed:
                            is_complete = True

                # Add assistant message
                messages.append({"role": "assistant", "content": assistant_content})

                # Add tool results if any
                if tool_results:
                    messages.append({"role": "user", "content": tool_results})

                # Check if complete
                if is_complete or response.stop_reason == "end_turn":
                    break

            # Get final output
            output_content = ""
            for msg in reversed(messages):
                if msg["role"] == "assistant":
                    for block in msg["content"]:
                        if isinstance(block, dict) and block.get("type") == "text":
                            output_content = block.get("text", "")
                            break
                    if output_content:
                        break

            # Update run with results
            await self._supabase.update_agent_task_run(
                run_id,
                status="completed",
                completed_at=datetime.utcnow().isoformat(),
                current_turn=turn,
                output_content=output_content,
                output_artifacts=[a.model_dump() for a in artifacts],
                token_usage={"input": total_input_tokens, "output": total_output_tokens},
            )

            await self._emit_progress(run_id, "completed", "Task execution completed")

        except Exception as e:
            import traceback
            error_msg = str(e)
            print(f"[TaskExecutor] Error executing task {run_id}: {error_msg}", flush=True)
            print(f"[TaskExecutor] Traceback: {traceback.format_exc()}", flush=True)

            await self._supabase.update_agent_task_run(
                run_id,
                status="failed",
                completed_at=datetime.utcnow().isoformat(),
                error_message=error_msg,
            )

            await self._emit_progress(run_id, "error", error_msg)

        finally:
            # Clean up progress queue after a delay
            await asyncio.sleep(60)
            if run_id in self._progress_queues:
                del self._progress_queues[run_id]

    async def _emit_progress(self, run_id: str, event_type: str, data: str) -> None:
        """Emit a progress event to the queue."""
        if run_id in self._progress_queues:
            await self._progress_queues[run_id].put({
                "type": event_type,
                "data": data,
                "timestamp": datetime.utcnow().isoformat(),
            })

    async def stream_progress(self, run_id: str) -> AsyncGenerator[dict[str, Any], None]:
        """Stream progress events for a task run.

        Args:
            run_id: The agent_task_run ID

        Yields:
            Progress events as dicts
        """
        # Create queue if not exists
        if run_id not in self._progress_queues:
            self._progress_queues[run_id] = asyncio.Queue()

        queue = self._progress_queues[run_id]

        try:
            while True:
                try:
                    # Wait for event with timeout
                    event = await asyncio.wait_for(queue.get(), timeout=30.0)
                    yield event

                    # Stop on terminal events
                    if event["type"] in ["completed", "error", "cancelled"]:
                        break

                except asyncio.TimeoutError:
                    # Send keepalive
                    yield {"type": "keepalive", "data": "", "timestamp": datetime.utcnow().isoformat()}

        except asyncio.CancelledError:
            pass

    async def cancel_task(self, run_id: str) -> bool:
        """Cancel a running task execution.

        Args:
            run_id: The agent_task_run ID

        Returns:
            True if cancellation was requested
        """
        if not self._supabase:
            raise RuntimeError("Supabase client not connected")

        # Get the run
        run = await self._supabase.get_agent_task_run(run_id)
        if not run:
            return False

        # Can only cancel running tasks
        if run["status"] != "running":
            return False

        # Mark for cancellation
        self._cancelled_runs.add(run_id)
        return True

    async def approve_and_execute(
        self,
        run_id: str,
        approved_by: str = "user",
    ) -> None:
        """Approve a task run and start execution.

        Args:
            run_id: The agent_task_run ID
            approved_by: Who approved the execution
        """
        if not self._supabase:
            raise RuntimeError("Supabase client not connected")

        # Update approval status
        await self._supabase.update_agent_task_run(
            run_id,
            approval_status="approved",
            approved_by=approved_by,
            approved_at=datetime.utcnow().isoformat(),
        )

        # Start execution (will run in background)
        async def _run_with_error_handling():
            try:
                print(f"[TaskExecutor] Starting background execution for run {run_id}", flush=True)
                await self.execute_task(run_id)
            except Exception as e:
                import traceback
                print(f"[TaskExecutor] Background task {run_id} failed: {e}", flush=True)
                print(f"[TaskExecutor] Traceback: {traceback.format_exc()}", flush=True)

        asyncio.create_task(_run_with_error_handling())
