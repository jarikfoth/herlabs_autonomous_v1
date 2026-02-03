"""Hybrid retrieval service combining graph and vector search with reranking."""

import json
from datetime import datetime, timezone
from typing import Any, TYPE_CHECKING
from uuid import uuid4

from anthropic import AsyncAnthropic

from src.config import Settings
from src.context.org_context import OrgContext
from src.models.company_state import Signal
from src.services.knowledge_graph import KnowledgeGraphService
from src.services.embeddings import EmbeddingService
from src.utils.prompts import QUERY_EXPANSION_PROMPT, RERANK_SYSTEM_PROMPT, RERANK_USER_PROMPT

if TYPE_CHECKING:
    from src.services.gardener import KnowledgeGardener


class RetrievalService:
    """Service for hybrid retrieval from knowledge graph and vector store."""

    def __init__(
        self,
        settings: Settings,
        knowledge_graph: KnowledgeGraphService,
        embedding_service: EmbeddingService,
        gardener: "KnowledgeGardener | None" = None,
    ) -> None:
        self.settings = settings
        self.knowledge_graph = knowledge_graph
        self.embedding_service = embedding_service
        self.gardener = gardener
        self.anthropic = AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.rerank_model = "claude-opus-4-5-20251101"

    async def retrieve(
        self,
        query: str,
        limit: int = 8,
        expand_query: bool = True,
    ) -> list[dict[str, Any]]:
        """Retrieve relevant context using hybrid search + reranking.

        Pipeline:
        1. Query expansion (optional)
        2. Graph query for entities/relationships
        3. Vector similarity search
        4. Merge and dedupe results
        5. Rerank with Claude
        """
        # Step 1: Query expansion
        search_terms = [query]
        if expand_query:
            expanded = await self._expand_query(query)
            search_terms.extend(expanded)

        # Step 2 & 3: Parallel graph and vector search
        graph_results = await self._graph_search(search_terms)
        vector_results = await self._vector_search(query)

        # Step 4: Merge and dedupe
        merged = self._merge_results(graph_results, vector_results)

        if not merged:
            return []

        # Step 5: Rerank
        reranked = await self._rerank(query, merged, limit)

        # Report retrieval miss signal if results are poor
        self._report_retrieval_signal(query, reranked)

        return reranked

    async def _expand_query(self, query: str) -> list[str]:
        """Expand query terms using Claude."""
        try:
            response = await self.anthropic.messages.create(
                model=self.rerank_model,
                max_tokens=256,
                messages=[{
                    "role": "user",
                    "content": QUERY_EXPANSION_PROMPT.format(query=query),
                }],
            )

            content = response.content[0].text.strip()

            # Handle markdown code blocks
            if "```" in content:
                content = content.split("```")[1].split("```")[0]
                if content.startswith("json"):
                    content = content[4:]

            terms = json.loads(content)
            return terms if isinstance(terms, list) else []

        except Exception:
            # On failure, return empty list (original query still used)
            return []

    async def _graph_search(self, search_terms: list[str]) -> list[dict[str, Any]]:
        """Search the knowledge graph for relevant entities.

        Uses multiple search strategies:
        1. Recency queries (latest, recent, etc.)
        2. Direct decision/keyword matching
        3. Concept-based search (IMPACTS and RELATES_TO relationships)
        4. Full-text search
        """
        results = []
        original_query = search_terms[0].lower() if search_terms else ""
        print(f"[Retrieval] Graph search with terms: {search_terms[:3]}...", flush=True)

        # Check if this is a "recent/latest" type query
        recency_keywords = ["latest", "recent", "last", "new", "today", "just"]
        is_recency_query = any(kw in original_query for kw in recency_keywords)

        if is_recency_query:
            print("[Retrieval] Detected recency query, fetching recent content", flush=True)
            recent_content = await self.knowledge_graph.get_recent_content(limit=15)
            for r in recent_content:
                results.append({
                    "id": r.get("id", ""),
                    "type": r.get("type", "unknown"),
                    "content": r.get("content") or r.get("title", ""),
                    "metadata": {"title": r.get("title"), "date": r.get("date")},
                    "source": "graph",
                })
            print(f"[Retrieval] Found {len(recent_content)} recent items", flush=True)

        # Search for decisions matching keywords
        decisions = await self.knowledge_graph.query_decisions(
            keywords=search_terms,
            limit=10,
        )
        for d in decisions:
            if d.get("id") not in [x.get("id") for x in results]:
                results.append({
                    "id": d.get("id", ""),
                    "type": "decision",
                    "content": f"{d.get('title', '')}: {d.get('summary', '')}",
                    "metadata": {
                        "recording_origin": d.get("recording_origin"),
                        "recording_date": d.get("recording_date"),
                        "made_by": d.get("made_by"),
                        "confidence": d.get("confidence"),
                    },
                    "source": "graph",
                })

        print(f"[Retrieval] Found {len(decisions)} decisions from graph", flush=True)

        # Concept-based search (IMPACTS and RELATES_TO relationships)
        # This is the key intelligence layer - finds content through indirect relationships
        print(f"[Retrieval] Searching by concepts: {search_terms[:5]}...", flush=True)
        concept_results = await self.knowledge_graph.query_by_concept(
            concept_names=search_terms[:10],  # Use expanded terms as concepts
            limit=15,
        )
        for r in concept_results:
            if r.get("id") and r.get("id") not in [x.get("id") for x in results]:
                results.append({
                    "id": r.get("id", ""),
                    "type": r.get("type", "unknown"),
                    "content": r.get("content") or r.get("title", ""),
                    "metadata": {
                        "title": r.get("title"),
                        "recording_id": r.get("recording_id"),
                        "match_type": r.get("match_type"),
                    },
                    "source": "graph_concept",
                })
        print(f"[Retrieval] Found {len(concept_results)} concept-related items", flush=True)

        # Full-text search across all entities
        full_text_results = await self.knowledge_graph.full_text_search(
            query=search_terms[0],  # Use original query
            limit=15,
        )
        print(f"[Retrieval] Full-text search returned {len(full_text_results)} results", flush=True)
        for r in full_text_results:
            # Avoid duplicates
            if r.get("id") not in [x.get("id") for x in results]:
                results.append({
                    "id": r.get("id", ""),
                    "type": r.get("type", "unknown"),
                    "content": r.get("content") or r.get("title", ""),
                    "metadata": {"title": r.get("title")},
                    "source": "graph",
                })

        # Search Theme nodes (gardener's understanding)
        theme_results = await self.knowledge_graph.query_themes(
            keywords=search_terms[:5],
            limit=5,
        )
        for t in theme_results:
            if t.get("id") and t.get("id") not in [x.get("id") for x in results]:
                results.append({
                    "id": t.get("id", ""),
                    "type": "theme",
                    "content": f"Theme: {t.get('label', '')} - {t.get('summary', '')}",
                    "metadata": {
                        "confidence": t.get("confidence"),
                        "status": t.get("status"),
                    },
                    "source": "graph_theme",
                })

        # Search Tension nodes
        tension_results = await self.knowledge_graph.query_tensions(
            keywords=search_terms[:5],
            limit=5,
        )
        for t in tension_results:
            if t.get("id") and t.get("id") not in [x.get("id") for x in results]:
                results.append({
                    "id": t.get("id", ""),
                    "type": "tension",
                    "content": f"Tension: {t.get('description', '')} (severity: {t.get('severity', 'unknown')})",
                    "metadata": {
                        "severity": t.get("severity"),
                        "status": t.get("status"),
                    },
                    "source": "graph_tension",
                })

        return results

    async def _vector_search(self, query: str) -> list[dict[str, Any]]:
        """Search vector store for similar content."""
        print(f"[Retrieval] Vector search for: {query[:50]}...", flush=True)
        results = await self.embedding_service.search_similar(
            query=query,
            limit=20,
            threshold=0.3,  # Low threshold to catch semantic matches
        )
        print(f"[Retrieval] Vector search returned {len(results)} results", flush=True)

        return [
            {
                "id": r.get("id", ""),
                "type": "segment",
                "content": r.get("chunk_text", ""),
                "metadata": {
                    "segment_id": r.get("segment_id"),
                    "topic_label": r.get("topic_label"),
                    "similarity": r.get("similarity"),
                },
                "source": "vector",
            }
            for r in results
        ]

    def _merge_results(
        self,
        graph_results: list[dict[str, Any]],
        vector_results: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Merge and deduplicate results from different sources."""
        print(f"[Retrieval] Merging {len(graph_results)} graph + {len(vector_results)} vector results", flush=True)
        seen_ids = set()
        merged = []

        # Prioritize graph results (more structured)
        for r in graph_results:
            rid = r.get("id")
            if rid and rid not in seen_ids:
                seen_ids.add(rid)
                merged.append(r)

        # Add vector results
        for r in vector_results:
            rid = r.get("id")
            if rid and rid not in seen_ids:
                seen_ids.add(rid)
                merged.append(r)

        return merged

    async def _get_company_context_for_rerank(self) -> str:
        """Get company context (themes, tensions) for reranking boost."""
        if not self.gardener:
            return ""

        try:
            state = await self.gardener.get_company_state()
            if not state.active_themes and not state.open_tensions:
                return ""

            parts = ["COMPANY CONTEXT:"]

            if state.active_themes:
                active = [t for t in state.active_themes if t.status == "active"]
                if active:
                    theme_strs = [f"- {t.label}: {t.summary}" for t in active[:5]]
                    parts.append("Active themes:\n" + "\n".join(theme_strs))

            if state.open_tensions:
                active_tensions = [t for t in state.open_tensions if t.status.value == "active"]
                if active_tensions:
                    tension_strs = [f"- {t.description}" for t in active_tensions[:3]]
                    parts.append("Open tensions:\n" + "\n".join(tension_strs))

            if state.trajectory and state.trajectory.summary:
                parts.append(f"Current trajectory: {state.trajectory.summary}")

            return "\n".join(parts)
        except Exception as e:
            print(f"[Retrieval] Warning: Could not get company context: {e}", flush=True)
            return ""

    async def _rerank(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        limit: int,
    ) -> list[dict[str, Any]]:
        """Rerank candidates using Claude with company context."""
        if not candidates:
            return []

        # Format chunks for reranking
        chunks_text = "\n\n".join([
            f"CHUNK {i} (ID: {c.get('id')}):\n{c.get('content', '')[:500]}"
            for i, c in enumerate(candidates)
        ])

        # Get company context for relevance boost
        company_context = await self._get_company_context_for_rerank()

        try:
            response = await self.anthropic.messages.create(
                model=self.rerank_model,
                max_tokens=1024,
                system=RERANK_SYSTEM_PROMPT,
                messages=[{
                    "role": "user",
                    "content": RERANK_USER_PROMPT.format(
                        query=query,
                        chunks=chunks_text,
                        company_context=company_context,
                    ),
                }],
            )

            content = response.content[0].text.strip()

            # Handle markdown code blocks
            if "```" in content:
                content = content.split("```")[1].split("```")[0]
                if content.startswith("json"):
                    content = content[4:]

            rankings = json.loads(content)

            # Sort by score and apply limit
            id_to_candidate = {c.get("id"): c for c in candidates}
            ranked = []

            for r in sorted(rankings, key=lambda x: x.get("score", 0), reverse=True):
                chunk_id = r.get("chunk_id")
                if chunk_id in id_to_candidate:
                    candidate = id_to_candidate[chunk_id]
                    candidate["relevance_score"] = r.get("score", 0)
                    candidate["relevance_reason"] = r.get("reason", "")
                    ranked.append(candidate)

                if len(ranked) >= limit:
                    break

            return ranked

        except Exception:
            # On failure, return top candidates by original order
            return candidates[:limit]

    def _report_retrieval_signal(self, query: str, results: list[dict[str, Any]]) -> None:
        """Report a retrieval miss signal if results are empty or low quality."""
        if not self.gardener:
            return

        is_miss = (
            not results
            or all(r.get("relevance_score", 0) < 0.3 for r in results)
        )
        if not is_miss:
            return

        try:
            self.gardener.ingest_signal(Signal(
                id=f"sig_{uuid4().hex[:8]}",
                source="retrieval",
                signal_type="retrieval_miss",
                payload={"query": query[:200], "result_count": len(results)},
                timestamp=datetime.now(timezone.utc),
            ))
        except Exception as e:
            print(f"[Retrieval] Failed to report signal: {e}", flush=True)

    async def get_context_for_chat(
        self,
        query: str,
        limit: int = 5,
    ) -> str:
        """Retrieve and format context for chat."""
        results = await self.retrieve(query, limit=limit)

        if not results:
            return ""

        # Format as context string
        context_parts = []
        for r in results:
            source_info = ""
            metadata = r.get("metadata", {})

            if r.get("type") == "decision":
                source_info = f"[Decision"
                if metadata.get("recording_origin"):
                    source_info += f" from '{metadata['recording_origin']}'"
                if metadata.get("recording_date"):
                    source_info += f" on {metadata['recording_date']}"
                if metadata.get("made_by"):
                    source_info += f", made by {metadata['made_by']}"
                source_info += "]"
            elif r.get("type") == "segment":
                source_info = f"[Transcript"
                if metadata.get("topic_label"):
                    source_info += f" - Topic: {metadata['topic_label']}"
                source_info += "]"
            else:
                source_info = f"[{r.get('type', 'Unknown')}]"

            context_parts.append(f"{source_info}\n{r.get('content', '')}")

        return "\n\n---\n\n".join(context_parts)

    async def get_sources_for_response(
        self,
        results: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Format retrieval results as source citations."""
        sources = []
        for r in results:
            metadata = r.get("metadata", {})
            source = {
                "type": r.get("type"),
                "id": r.get("id"),
                "content_preview": r.get("content", "")[:200],
            }

            if r.get("type") == "decision":
                source["recording_origin"] = metadata.get("recording_origin")
                source["recording_date"] = metadata.get("recording_date")
            elif r.get("type") == "segment":
                source["segment_id"] = metadata.get("segment_id")
                source["topic"] = metadata.get("topic_label")

            sources.append(source)

        return sources
