"""Knowledge Graph service for Neo4j operations."""

from typing import Any

from neo4j import AsyncGraphDatabase, AsyncDriver

from src.config import Settings
from src.context.org_context import OrgContext

# Default org for backward compatibility when no context is set
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"


class KnowledgeGraphService:
    """Service for managing the Neo4j knowledge graph."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._driver: AsyncDriver | None = None

    def _get_org_id(self) -> str:
        """Get the current org_id from context or fall back to default."""
        return OrgContext.get_optional() or DEFAULT_ORG_ID

    async def connect(self) -> None:
        """Connect to Neo4j."""
        self._driver = AsyncGraphDatabase.driver(
            self.settings.neo4j_uri,
            auth=(self.settings.neo4j_user, self.settings.neo4j_password),
        )
        # Verify connection
        await self._driver.verify_connectivity()

    async def close(self) -> None:
        """Close the Neo4j connection."""
        if self._driver:
            await self._driver.close()

    async def health_check(self) -> bool:
        """Verify Neo4j connection is healthy.

        Returns True if healthy, raises exception if not.
        """
        if self._driver is None:
            raise RuntimeError("Neo4j driver not initialized")
        await self._driver.verify_connectivity()
        return True

    @property
    def driver(self) -> AsyncDriver:
        """Get the Neo4j driver."""
        if self._driver is None:
            raise RuntimeError("Neo4j driver not initialized")
        return self._driver

    # Schema initialization
    async def init_schema(self) -> None:
        """Initialize Neo4j schema with constraints and indexes."""
        async with self.driver.session() as session:
            # Constraints for unique IDs
            constraints = [
                "CREATE CONSTRAINT person_id IF NOT EXISTS FOR (p:Person) REQUIRE p.id IS UNIQUE",
                "CREATE CONSTRAINT recording_id IF NOT EXISTS FOR (r:Recording) REQUIRE r.id IS UNIQUE",
                "CREATE CONSTRAINT segment_id IF NOT EXISTS FOR (s:TranscriptSegment) REQUIRE s.id IS UNIQUE",
                "CREATE CONSTRAINT decision_id IF NOT EXISTS FOR (d:Decision) REQUIRE d.id IS UNIQUE",
                "CREATE CONSTRAINT topic_id IF NOT EXISTS FOR (t:Topic) REQUIRE t.id IS UNIQUE",
                "CREATE CONSTRAINT insight_id IF NOT EXISTS FOR (i:Insight) REQUIRE i.id IS UNIQUE",
                "CREATE CONSTRAINT task_id IF NOT EXISTS FOR (t:Task) REQUIRE t.id IS UNIQUE",
                "CREATE CONSTRAINT concept_id IF NOT EXISTS FOR (c:Concept) REQUIRE c.id IS UNIQUE",
                "CREATE CONSTRAINT theme_id IF NOT EXISTS FOR (t:Theme) REQUIRE t.id IS UNIQUE",
                "CREATE CONSTRAINT tension_id IF NOT EXISTS FOR (t:Tension) REQUIRE t.id IS UNIQUE",
                "CREATE CONSTRAINT prediction_id IF NOT EXISTS FOR (p:Prediction) REQUIRE p.id IS UNIQUE",
            ]
            for constraint in constraints:
                await session.run(constraint)

            # Indexes for common queries
            indexes = [
                "CREATE INDEX person_name IF NOT EXISTS FOR (p:Person) ON (p.name)",
                "CREATE INDEX topic_name IF NOT EXISTS FOR (t:Topic) ON (t.name)",
                "CREATE INDEX recording_date IF NOT EXISTS FOR (r:Recording) ON (r.date)",
                "CREATE INDEX decision_title IF NOT EXISTS FOR (d:Decision) ON (d.title)",
                "CREATE INDEX concept_name IF NOT EXISTS FOR (c:Concept) ON (c.name)",
                "CREATE INDEX theme_label IF NOT EXISTS FOR (t:Theme) ON (t.label)",
                "CREATE INDEX tension_status IF NOT EXISTS FOR (t:Tension) ON (t.status)",
            ]
            for index in indexes:
                await session.run(index)

            # Fulltext indexes for text search
            fulltext_indexes = [
                """CREATE FULLTEXT INDEX decision_fulltext IF NOT EXISTS
                   FOR (d:Decision) ON EACH [d.title, d.summary]""",
                """CREATE FULLTEXT INDEX segment_fulltext IF NOT EXISTS
                   FOR (s:TranscriptSegment) ON EACH [s.text]""",
                """CREATE FULLTEXT INDEX topic_fulltext IF NOT EXISTS
                   FOR (t:Topic) ON EACH [t.name]""",
                """CREATE FULLTEXT INDEX concept_fulltext IF NOT EXISTS
                   FOR (c:Concept) ON EACH [c.name]""",
            ]
            for index in fulltext_indexes:
                try:
                    await session.run(index)
                except Exception as e:
                    # Fulltext index may already exist or have syntax differences
                    print(f"[KnowledgeGraph] Fulltext index creation note: {e}", flush=True)

    # Person operations
    async def create_or_update_person(
        self,
        person_id: str,
        name: str,
        role: str | None = None,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a person node."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run(
                """
                MERGE (p:Person {id: $id})
                SET p.name = $name, p.role = $role, p.org_id = $org_id
                RETURN p
                """,
                id=person_id,
                name=name,
                role=role,
                org_id=effective_org_id,
            )
            record = await result.single()
            return dict(record["p"]) if record else {}

    async def find_person_by_name(
        self,
        name: str,
        org_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Find a person by name (for entity resolution), filtered by org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run(
                """
                MATCH (p:Person)
                WHERE p.org_id = $org_id AND toLower(p.name) CONTAINS toLower($name)
                RETURN p
                LIMIT 1
                """,
                name=name,
                org_id=effective_org_id,
            )
            record = await result.single()
            return dict(record["p"]) if record else None

    # Recording operations
    async def create_recording(
        self,
        recording_id: str,
        date: str,
        origin: str,
        location: str | None = None,
        user_id: str | None = None,
        recorded_by: str | None = None,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a recording node with user/org attribution."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run(
                """
                MERGE (r:Recording {id: $id})
                SET r.date = $date, r.origin = $origin, r.location = $location,
                    r.user_id = $user_id, r.recorded_by = $recorded_by,
                    r.org_id = $org_id
                RETURN r
                """,
                id=recording_id,
                date=date,
                origin=origin,
                location=location,
                user_id=user_id,
                recorded_by=recorded_by,
                org_id=effective_org_id,
            )
            record = await result.single()
            return dict(record["r"]) if record else {}

    async def link_person_to_recording(
        self,
        person_id: str,
        recording_id: str,
    ) -> None:
        """Create PARTICIPATED_IN relationship."""
        async with self.driver.session() as session:
            await session.run(
                """
                MATCH (p:Person {id: $person_id})
                MATCH (r:Recording {id: $recording_id})
                MERGE (p)-[:PARTICIPATED_IN]->(r)
                """,
                person_id=person_id,
                recording_id=recording_id,
            )

    # Transcript segment operations
    async def create_transcript_segment(
        self,
        segment_id: str,
        text: str,
        start_time: float,
        recording_id: str,
        speaker_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a transcript segment and link to recording/speaker."""
        async with self.driver.session() as session:
            # Create segment
            result = await session.run(
                """
                MERGE (s:TranscriptSegment {id: $id})
                SET s.text = $text, s.start_time = $start_time
                WITH s
                MATCH (r:Recording {id: $recording_id})
                MERGE (r)-[:CONTAINS]->(s)
                RETURN s
                """,
                id=segment_id,
                text=text,
                start_time=start_time,
                recording_id=recording_id,
            )
            record = await result.single()

            # Link to speaker if provided
            if speaker_id:
                await session.run(
                    """
                    MATCH (p:Person {id: $speaker_id})
                    MATCH (s:TranscriptSegment {id: $segment_id})
                    MERGE (p)-[:SAID]->(s)
                    """,
                    speaker_id=speaker_id,
                    segment_id=segment_id,
                )

            return dict(record["s"]) if record else {}

    # Topic operations
    async def create_or_get_topic(
        self,
        name: str,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or get a topic node, scoped by org.

        The topic ID is MD5(org_id + name) so each org has isolated topics.
        """
        import hashlib
        effective_org_id = org_id or self._get_org_id()
        # Include org_id in hash so same topic name in different orgs = different nodes
        topic_id = hashlib.md5(f"{effective_org_id}:{name.lower()}".encode()).hexdigest()[:12]

        async with self.driver.session() as session:
            result = await session.run(
                """
                MERGE (t:Topic {id: $id})
                SET t.name = $name, t.org_id = $org_id
                RETURN t
                """,
                id=topic_id,
                name=name,
                org_id=effective_org_id,
            )
            record = await result.single()
            return dict(record["t"]) if record else {}

    async def link_segment_to_topic(
        self,
        segment_id: str,
        topic_name: str,
    ) -> None:
        """Link a transcript segment to a topic."""
        topic = await self.create_or_get_topic(topic_name)
        async with self.driver.session() as session:
            await session.run(
                """
                MATCH (s:TranscriptSegment {id: $segment_id})
                MATCH (t:Topic {id: $topic_id})
                MERGE (s)-[:ABOUT]->(t)
                """,
                segment_id=segment_id,
                topic_id=topic["id"],
            )

    # Decision operations
    async def create_decision(
        self,
        decision_id: str,
        title: str,
        summary: str,
        confidence: str,
        recording_id: str,
        segment_ids: list[str],
        maker_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a decision node with relationships."""
        async with self.driver.session() as session:
            result = await session.run(
                """
                MERGE (d:Decision {id: $id})
                SET d.title = $title, d.summary = $summary, d.confidence = $confidence
                WITH d
                MATCH (r:Recording {id: $recording_id})
                MERGE (d)-[:DISCUSSED_IN]->(r)
                RETURN d
                """,
                id=decision_id,
                title=title,
                summary=summary,
                confidence=confidence,
                recording_id=recording_id,
            )
            record = await result.single()

            # Link to segments
            for segment_id in segment_ids:
                await session.run(
                    """
                    MATCH (d:Decision {id: $decision_id})
                    MATCH (s:TranscriptSegment {id: $segment_id})
                    MERGE (d)-[:DERIVED_FROM]->(s)
                    """,
                    decision_id=decision_id,
                    segment_id=segment_id,
                )

            # Link to decision maker if provided
            if maker_id:
                await session.run(
                    """
                    MATCH (p:Person {id: $maker_id})
                    MATCH (d:Decision {id: $decision_id})
                    MERGE (p)-[:MADE]->(d)
                    """,
                    maker_id=maker_id,
                    decision_id=decision_id,
                )

            return dict(record["d"]) if record else {}

    async def link_decision_to_topic(
        self,
        decision_id: str,
        topic_name: str,
    ) -> None:
        """Link a decision to a topic."""
        topic = await self.create_or_get_topic(topic_name)
        async with self.driver.session() as session:
            await session.run(
                """
                MATCH (d:Decision {id: $decision_id})
                MATCH (t:Topic {id: $topic_id})
                MERGE (d)-[:ABOUT]->(t)
                """,
                decision_id=decision_id,
                topic_id=topic["id"],
            )

    # Insight operations
    async def create_insight(
        self,
        insight_id: str,
        title: str,
        summary: str,
        segment_ids: list[str],
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Create an insight node."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run(
                """
                MERGE (i:Insight {id: $id})
                SET i.title = $title, i.summary = $summary, i.org_id = $org_id
                RETURN i
                """,
                id=insight_id,
                title=title,
                summary=summary,
                org_id=effective_org_id,
            )
            record = await result.single()

            # Link to segments
            for segment_id in segment_ids:
                await session.run(
                    """
                    MATCH (i:Insight {id: $insight_id})
                    MATCH (s:TranscriptSegment {id: $segment_id})
                    MERGE (i)-[:DERIVED_FROM]->(s)
                    """,
                    insight_id=insight_id,
                    segment_id=segment_id,
                )

            return dict(record["i"]) if record else {}

    # Task operations
    async def create_task(
        self,
        task_id: str,
        title: str,
        status: str,
        recording_id: str,
        assignee_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a task node."""
        async with self.driver.session() as session:
            result = await session.run(
                """
                MERGE (t:Task {id: $id})
                SET t.title = $title, t.status = $status
                WITH t
                MATCH (r:Recording {id: $recording_id})
                MERGE (t)-[:ORIGINATED_FROM]->(r)
                RETURN t
                """,
                id=task_id,
                title=title,
                status=status,
                recording_id=recording_id,
            )
            record = await result.single()

            # Link to assignee if provided
            if assignee_id:
                await session.run(
                    """
                    MATCH (p:Person {id: $assignee_id})
                    MATCH (t:Task {id: $task_id})
                    MERGE (t)-[:ASSIGNED_TO]->(p)
                    """,
                    assignee_id=assignee_id,
                    task_id=task_id,
                )

            return dict(record["t"]) if record else {}

    # Query operations for retrieval
    async def query_by_topic(
        self,
        topic_name: str,
        limit: int = 10,
        org_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Find entities related to a topic, filtered by org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run(
                """
                MATCH (t:Topic)
                WHERE t.org_id = $org_id AND toLower(t.name) CONTAINS toLower($topic_name)
                OPTIONAL MATCH (d:Decision)-[:ABOUT]->(t)
                OPTIONAL MATCH (s:TranscriptSegment)-[:ABOUT]->(t)
                OPTIONAL MATCH (s)<-[:CONTAINS]-(r:Recording)
                WHERE r.org_id = $org_id
                RETURN DISTINCT
                    t.name as topic,
                    collect(DISTINCT {type: 'decision', id: d.id, title: d.title, summary: d.summary})[0..$limit] as decisions,
                    collect(DISTINCT {type: 'segment', id: s.id, text: s.text, recording_id: r.id})[0..$limit] as segments
                LIMIT 1
                """,
                topic_name=topic_name,
                limit=limit,
                org_id=effective_org_id,
            )
            record = await result.single()
            return dict(record) if record else {}

    async def query_by_person(
        self,
        person_name: str,
        limit: int = 10,
        org_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Find entities related to a person, filtered by org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run(
                """
                MATCH (p:Person)
                WHERE p.org_id = $org_id AND toLower(p.name) CONTAINS toLower($person_name)
                OPTIONAL MATCH (p)-[:MADE]->(d:Decision)
                OPTIONAL MATCH (p)-[:SAID]->(s:TranscriptSegment)
                OPTIONAL MATCH (p)-[:PARTICIPATED_IN]->(r:Recording)
                WHERE r.org_id = $org_id
                RETURN
                    p.name as person,
                    p.role as role,
                    collect(DISTINCT {type: 'decision', id: d.id, title: d.title})[0..$limit] as decisions,
                    collect(DISTINCT {type: 'segment', id: s.id, text: s.text})[0..$limit] as segments,
                    collect(DISTINCT {type: 'recording', id: r.id, origin: r.origin, date: r.date})[0..$limit] as recordings
                LIMIT 1
                """,
                person_name=person_name,
                limit=limit,
                org_id=effective_org_id,
            )
            record = await result.single()
            return dict(record) if record else {}

    async def query_decisions(
        self,
        keywords: list[str],
        limit: int = 10,
        org_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Find decisions matching keywords, filtered by org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            print(f"[KnowledgeGraph] Querying decisions with keywords: {keywords[:3]}... for org {effective_org_id}", flush=True)

            # First check how many decisions exist for this org
            count_result = await session.run(
                "MATCH (d:Decision)-[:DISCUSSED_IN]->(r:Recording) WHERE r.org_id = $org_id RETURN count(d) as count",
                org_id=effective_org_id
            )
            count_record = await count_result.single()
            decision_count = count_record["count"] if count_record else 0
            print(f"[KnowledgeGraph] Total Decision nodes for org: {decision_count}", flush=True)

            # Query with null-safe property checks and org filter
            result = await session.run(
                """
                MATCH (d:Decision)-[:DISCUSSED_IN]->(r:Recording)
                WHERE r.org_id = $org_id AND
                      d.title IS NOT NULL AND d.summary IS NOT NULL AND
                      any(keyword IN $keywords WHERE
                          toLower(d.title) CONTAINS toLower(keyword) OR
                          toLower(d.summary) CONTAINS toLower(keyword)
                      )
                OPTIONAL MATCH (p:Person)-[:MADE]->(d)
                RETURN d.id as id, d.title as title, d.summary as summary,
                       d.confidence as confidence, r.origin as recording_origin,
                       r.date as recording_date, p.name as made_by
                ORDER BY d.confidence DESC
                LIMIT $limit
                """,
                keywords=keywords,
                limit=limit,
                org_id=effective_org_id,
            )
            records = await result.data()
            print(f"[KnowledgeGraph] Found {len(records)} matching decisions", flush=True)
            return records

    async def query_related_to_recording(
        self,
        recording_id: str,
    ) -> dict[str, Any]:
        """Get all entities related to a recording."""
        async with self.driver.session() as session:
            result = await session.run(
                """
                MATCH (r:Recording {id: $recording_id})
                OPTIONAL MATCH (p:Person)-[:PARTICIPATED_IN]->(r)
                OPTIONAL MATCH (r)-[:CONTAINS]->(s:TranscriptSegment)
                OPTIONAL MATCH (d:Decision)-[:DISCUSSED_IN]->(r)
                OPTIONAL MATCH (t:Task)-[:ORIGINATED_FROM]->(r)
                RETURN
                    r as recording,
                    collect(DISTINCT p) as participants,
                    collect(DISTINCT s) as segments,
                    collect(DISTINCT d) as decisions,
                    collect(DISTINCT t) as tasks
                """,
                recording_id=recording_id,
            )
            record = await result.single()
            return dict(record) if record else {}

    async def full_text_search(
        self,
        query: str,
        limit: int = 20,
        org_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Full-text search across all node types, filtered by org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            print(f"[KnowledgeGraph] Full-text search for: {query[:50]}... in org {effective_org_id}", flush=True)

            # Search with null-safe property checks and org filter
            result = await session.run(
                """
                CALL {
                    WITH $org_id as org_id, $search_text as search_text
                    MATCH (d:Decision)-[:DISCUSSED_IN]->(r:Recording)
                    WHERE r.org_id = org_id AND
                          d.title IS NOT NULL AND d.summary IS NOT NULL AND
                          (toLower(d.title) CONTAINS toLower(search_text)
                           OR toLower(d.summary) CONTAINS toLower(search_text))
                    RETURN d.id as id, 'decision' as type, d.title as title,
                           d.summary as content, 1.0 as score

                    UNION

                    WITH $org_id as org_id, $search_text as search_text
                    MATCH (r:Recording)-[:CONTAINS]->(s:TranscriptSegment)
                    WHERE r.org_id = org_id AND
                          s.text IS NOT NULL AND toLower(s.text) CONTAINS toLower(search_text)
                    RETURN s.id as id, 'segment' as type, '' as title,
                           s.text as content, 0.8 as score

                    UNION

                    WITH $org_id as org_id, $search_text as search_text
                    MATCH (t:Topic)
                    WHERE (t.org_id IS NULL OR t.org_id = org_id) AND
                          t.name IS NOT NULL AND toLower(t.name) CONTAINS toLower(search_text)
                    RETURN t.id as id, 'topic' as type, t.name as title,
                           '' as content, 0.9 as score
                }
                RETURN id, type, title, content, score
                ORDER BY score DESC
                LIMIT $limit
                """,
                search_text=query,
                limit=limit,
                org_id=effective_org_id,
            )
            records = await result.data()
            print(f"[KnowledgeGraph] Full-text search found {len(records)} results", flush=True)
            return records

    async def get_recent_content(
        self,
        limit: int = 10,
        org_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Get recent decisions and transcript segments (for 'latest' queries), filtered by org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            print(f"[KnowledgeGraph] Getting recent content for org {effective_org_id}, limit={limit}", flush=True)

            result = await session.run(
                """
                CALL {
                    WITH $org_id as org_id, $limit as limit_val
                    MATCH (d:Decision)-[:DISCUSSED_IN]->(r:Recording)
                    WHERE r.org_id = org_id AND d.title IS NOT NULL
                    RETURN d.id as id, 'decision' as type, d.title as title,
                           d.summary as content, r.date as date
                    ORDER BY r.date DESC
                    LIMIT limit_val

                    UNION

                    WITH $org_id as org_id, $limit as limit_val
                    MATCH (r:Recording)-[:CONTAINS]->(s:TranscriptSegment)
                    WHERE r.org_id = org_id AND s.text IS NOT NULL
                    RETURN s.id as id, 'segment' as type, '' as title,
                           s.text as content, r.date as date
                    ORDER BY r.date DESC, s.start_time DESC
                    LIMIT limit_val
                }
                RETURN id, type, title, content, date
                ORDER BY date DESC
                LIMIT $limit
                """,
                limit=limit,
                org_id=effective_org_id,
            )
            records = await result.data()
            print(f"[KnowledgeGraph] Found {len(records)} recent items", flush=True)
            return records

    # Concept operations (for semantic relationships)
    async def create_or_get_concept(
        self,
        name: str,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or get a Concept node for semantic relationships, scoped by org.

        Concepts are business domains/areas like "pricing", "hiring", "timeline"
        that decisions and insights can IMPACT.
        The concept ID is MD5(org_id + name) so each org has isolated concepts.
        """
        import hashlib
        effective_org_id = org_id or self._get_org_id()
        # Include org_id in hash so same concept name in different orgs = different nodes
        concept_id = hashlib.md5(f"{effective_org_id}:{name.lower()}".encode()).hexdigest()[:12]

        async with self.driver.session() as session:
            result = await session.run(
                """
                MERGE (c:Concept {id: $id})
                SET c.name = $name, c.org_id = $org_id
                RETURN c
                """,
                id=concept_id,
                name=name.lower(),  # Normalize to lowercase
                org_id=effective_org_id,
            )
            record = await result.single()
            return dict(record["c"]) if record else {}

    async def create_impacts_relationship(
        self,
        source_id: str,
        source_type: str,  # "decision" or "insight"
        concept_name: str,
        relationship_type: str,  # "enables", "blocks", "changes", "informs"
        recording_id: str,
    ) -> None:
        """Create an IMPACTS relationship from a Decision/Insight to a Concept.

        This enables finding content through indirect relationships:
        - A marketing decision that IMPACTS pricing
        - An engineering insight that IMPACTS timeline
        """
        concept = await self.create_or_get_concept(concept_name)

        async with self.driver.session() as session:
            if source_type == "decision":
                await session.run(
                    """
                    MATCH (d:Decision {id: $source_id})
                    MATCH (c:Concept {id: $concept_id})
                    MERGE (d)-[r:IMPACTS]->(c)
                    SET r.relationship_type = $relationship_type,
                        r.recording_id = $recording_id
                    """,
                    source_id=source_id,
                    concept_id=concept["id"],
                    relationship_type=relationship_type,
                    recording_id=recording_id,
                )
            elif source_type == "insight":
                await session.run(
                    """
                    MATCH (i:Insight {id: $source_id})
                    MATCH (c:Concept {id: $concept_id})
                    MERGE (i)-[r:IMPACTS]->(c)
                    SET r.relationship_type = $relationship_type,
                        r.recording_id = $recording_id
                    """,
                    source_id=source_id,
                    concept_id=concept["id"],
                    relationship_type=relationship_type,
                    recording_id=recording_id,
                )

    async def link_recording_to_concepts(
        self,
        recording_id: str,
        concept_names: list[str],
    ) -> None:
        """Link a recording to concepts via cross-topic tags.

        This creates RELATES_TO relationships for conceptual discovery.
        """
        async with self.driver.session() as session:
            for concept_name in concept_names:
                concept = await self.create_or_get_concept(concept_name)
                await session.run(
                    """
                    MATCH (r:Recording {id: $recording_id})
                    MATCH (c:Concept {id: $concept_id})
                    MERGE (r)-[:RELATES_TO]->(c)
                    """,
                    recording_id=recording_id,
                    concept_id=concept["id"],
                )

    async def find_content_impacting_concept(
        self,
        concept_name: str,
        hops: int = 2,
        limit: int = 20,
        org_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Find decisions and insights that impact a concept (multi-hop), filtered by org.

        This enables queries like "what affects pricing?" to find marketing
        discussions that have pricing implications.
        """
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            print(f"[KnowledgeGraph] Finding content impacting concept: {concept_name} for org {effective_org_id}", flush=True)

            result = await session.run(
                """
                MATCH (c:Concept)
                WHERE c.org_id = $org_id AND toLower(c.name) CONTAINS toLower($concept_name)
                OPTIONAL MATCH (d:Decision)-[r:IMPACTS]->(c)
                OPTIONAL MATCH (d)-[:DISCUSSED_IN]->(rec:Recording)
                WHERE rec.org_id = $org_id
                OPTIONAL MATCH (i:Insight)-[r2:IMPACTS]->(c)
                WHERE i.org_id = $org_id
                RETURN DISTINCT
                    c.name as concept,
                    collect(DISTINCT {
                        type: 'decision',
                        id: d.id,
                        title: d.title,
                        summary: d.summary,
                        relationship: r.relationship_type,
                        recording_id: rec.id
                    }) as decisions,
                    collect(DISTINCT {
                        type: 'insight',
                        id: i.id,
                        title: i.title,
                        summary: i.summary,
                        relationship: r2.relationship_type
                    }) as insights
                LIMIT $limit
                """,
                concept_name=concept_name,
                limit=limit,
                org_id=effective_org_id,
            )
            records = await result.data()
            print(f"[KnowledgeGraph] Found {len(records)} concept matches", flush=True)
            return records

    async def find_recordings_by_concept(
        self,
        concept_name: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Find recordings related to a concept via cross-topic tags."""
        async with self.driver.session() as session:
            result = await session.run(
                """
                MATCH (c:Concept)
                WHERE toLower(c.name) CONTAINS toLower($concept_name)
                MATCH (r:Recording)-[:RELATES_TO]->(c)
                RETURN r.id as recording_id, r.date as date, r.origin as origin,
                       c.name as matched_concept
                ORDER BY r.date DESC
                LIMIT $limit
                """,
                concept_name=concept_name,
                limit=limit,
            )
            return await result.data()

    async def query_by_concept(
        self,
        concept_names: list[str],
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Query for all content related to given concepts.

        Combines:
        - Direct concept matches (RELATES_TO)
        - Indirect matches (IMPACTS)
        - Topic matches where topic name contains concept
        """
        async with self.driver.session() as session:
            print(f"[KnowledgeGraph] Querying by concepts: {concept_names[:3]}...", flush=True)

            result = await session.run(
                """
                UNWIND $concepts as concept_name
                CALL {
                    WITH concept_name
                    // Find via IMPACTS relationship
                    MATCH (d:Decision)-[:IMPACTS]->(c:Concept)
                    WHERE toLower(c.name) CONTAINS toLower(concept_name)
                    OPTIONAL MATCH (d)-[:DISCUSSED_IN]->(r:Recording)
                    RETURN d.id as id, 'decision' as type, d.title as title,
                           d.summary as content, r.id as recording_id,
                           'impacts_concept' as match_type

                    UNION

                    // Find via RELATES_TO relationship
                    WITH concept_name
                    MATCH (r:Recording)-[:RELATES_TO]->(c:Concept)
                    WHERE toLower(c.name) CONTAINS toLower(concept_name)
                    MATCH (r)-[:CONTAINS]->(s:TranscriptSegment)
                    RETURN s.id as id, 'segment' as type, '' as title,
                           s.text as content, r.id as recording_id,
                           'relates_to_concept' as match_type
                    LIMIT 5

                    UNION

                    // Find via Topic name match
                    WITH concept_name
                    MATCH (t:Topic)
                    WHERE toLower(t.name) CONTAINS toLower(concept_name)
                    MATCH (s:TranscriptSegment)-[:ABOUT]->(t)
                    MATCH (rec:Recording)-[:CONTAINS]->(s)
                    RETURN s.id as id, 'segment' as type, t.name as title,
                           s.text as content, rec.id as recording_id,
                           'topic_match' as match_type
                    LIMIT 5
                }
                RETURN DISTINCT id, type, title, content, recording_id, match_type
                LIMIT $limit
                """,
                concepts=concept_names,
                limit=limit,
            )
            records = await result.data()
            print(f"[KnowledgeGraph] Found {len(records)} concept-related items", flush=True)
            return records

    # =========================================================================
    # Gardener: Graph Context Queries (Phase 1)
    # =========================================================================

    async def get_graph_summary(self) -> dict[str, Any]:
        """Get a summary of the graph: node counts, stale nodes, etc."""
        async with self.driver.session() as session:
            result = await session.run("""
                MATCH (n)
                WITH labels(n) as lbls, count(n) as cnt
                UNWIND lbls as label
                WITH label, sum(cnt) as total
                RETURN collect({label: label, count: total}) as node_counts
            """)
            record = await result.single()
            node_counts = record["node_counts"] if record else []

            # Get relationship counts
            rel_result = await session.run("""
                MATCH ()-[r]->()
                WITH type(r) as rel_type, count(r) as cnt
                RETURN collect({type: rel_type, count: cnt}) as rel_counts
            """)
            rel_record = await rel_result.single()
            rel_counts = rel_record["rel_counts"] if rel_record else []

            return {
                "node_counts": node_counts,
                "relationship_counts": rel_counts,
            }

    async def get_all_concepts_with_relationships(self, org_id: str | None = None) -> list[dict[str, Any]]:
        """Get all Concept nodes with their IMPACTS relationships for an org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run("""
                MATCH (c:Concept)
                WHERE c.org_id = $org_id
                OPTIONAL MATCH (d:Decision)-[r:IMPACTS]->(c)
                WHERE d.org_id = $org_id
                OPTIONAL MATCH (i:Insight)-[r2:IMPACTS]->(c)
                WHERE i.org_id = $org_id
                RETURN c.id as id, c.name as name,
                       collect(DISTINCT {
                           type: 'decision', id: d.id, title: d.title,
                           relationship: r.relationship_type
                       }) as impacting_decisions,
                       collect(DISTINCT {
                           type: 'insight', id: i.id, title: i.title,
                           relationship: r2.relationship_type
                       }) as impacting_insights
                LIMIT 50
            """, org_id=effective_org_id)
            return await result.data()

    async def get_recent_decisions_with_context(self, limit: int = 15, org_id: str | None = None) -> list[dict[str, Any]]:
        """Get recent Decision nodes with their connections for an org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run("""
                MATCH (d:Decision)
                WHERE d.title IS NOT NULL AND d.org_id = $org_id
                OPTIONAL MATCH (d)-[:DISCUSSED_IN]->(r:Recording)
                WHERE r.org_id = $org_id
                OPTIONAL MATCH (d)-[:IMPACTS]->(c:Concept)
                WHERE c.org_id = $org_id
                OPTIONAL MATCH (p:Person)-[:MADE]->(d)
                WHERE p.org_id = $org_id
                RETURN d.id as id, d.title as title, d.summary as summary,
                       d.confidence as confidence,
                       r.id as recording_id, r.date as recording_date,
                       collect(DISTINCT c.name) as impacts_concepts,
                       p.name as made_by
                ORDER BY r.date DESC
                LIMIT $limit
            """, limit=limit, org_id=effective_org_id)
            return await result.data()

    async def get_all_people(self, org_id: str | None = None) -> list[dict[str, Any]]:
        """Get all Person nodes with their involvement counts for an org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run("""
                MATCH (p:Person)
                WHERE p.org_id = $org_id
                OPTIONAL MATCH (p)-[:PARTICIPATED_IN]->(r:Recording)
                WHERE r.org_id = $org_id
                OPTIONAL MATCH (p)-[:MADE]->(d:Decision)
                WHERE d.org_id = $org_id
                RETURN p.id as id, p.name as name, p.role as role,
                       count(DISTINCT r) as recordings_count,
                       count(DISTINCT d) as decisions_count
                ORDER BY recordings_count DESC
                LIMIT 30
            """, org_id=effective_org_id)
            return await result.data()

    # =========================================================================
    # Gardener: Theme/Tension/Prediction Node Operations (Phase 2)
    # =========================================================================

    async def create_or_update_theme(
        self,
        theme_id: str,
        label: str,
        summary: str,
        confidence: float,
        status: str,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a Theme node in the graph."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run(
                """
                MERGE (t:Theme {id: $id})
                SET t.label = $label, t.summary = $summary,
                    t.confidence = $confidence, t.status = $status,
                    t.org_id = $org_id, t.updated_at = datetime()
                RETURN t
                """,
                id=theme_id,
                label=label,
                summary=summary,
                confidence=confidence,
                status=status,
                org_id=effective_org_id,
            )
            record = await result.single()
            return dict(record["t"]) if record else {}

    async def link_theme_evidence(
        self,
        theme_id: str,
        evidence_ids: list[str],
    ) -> None:
        """Link a Theme to its evidence (Decisions, Insights, or Recordings)."""
        async with self.driver.session() as session:
            for evidence_id in evidence_ids:
                # Try linking to Decision, Insight, or Recording
                await session.run(
                    """
                    MATCH (t:Theme {id: $theme_id})
                    OPTIONAL MATCH (d:Decision {id: $evidence_id})
                    OPTIONAL MATCH (i:Insight {id: $evidence_id})
                    OPTIONAL MATCH (r:Recording {id: $evidence_id})
                    WITH t, coalesce(d, i, r) as evidence
                    WHERE evidence IS NOT NULL
                    MERGE (t)-[:EVIDENCED_BY]->(evidence)
                    """,
                    theme_id=theme_id,
                    evidence_id=evidence_id,
                )

    async def create_or_update_tension(
        self,
        tension_id: str,
        description: str,
        severity: str,
        status: str,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a Tension node in the graph."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run(
                """
                MERGE (t:Tension {id: $id})
                SET t.description = $description, t.severity = $severity,
                    t.status = $status, t.org_id = $org_id, t.updated_at = datetime()
                RETURN t
                """,
                id=tension_id,
                description=description,
                severity=severity,
                status=status,
                org_id=effective_org_id,
            )
            record = await result.single()
            return dict(record["t"]) if record else {}

    async def link_tension_signals(
        self,
        tension_id: str,
        source_ids: list[str],
    ) -> None:
        """Link a Tension to its signal sources (Recordings)."""
        async with self.driver.session() as session:
            for source_id in source_ids:
                await session.run(
                    """
                    MATCH (t:Tension {id: $tension_id})
                    OPTIONAL MATCH (r:Recording {id: $source_id})
                    WITH t, r
                    WHERE r IS NOT NULL
                    MERGE (t)-[:SIGNAL]->(r)
                    """,
                    tension_id=tension_id,
                    source_id=source_id,
                )

    async def create_or_update_prediction(
        self,
        prediction_id: str,
        prediction: str,
        reasoning: str,
        confidence: float,
        status: str,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a Prediction node in the graph."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run(
                """
                MERGE (p:Prediction {id: $id})
                SET p.prediction = $prediction, p.reasoning = $reasoning,
                    p.confidence = $confidence, p.status = $status,
                    p.org_id = $org_id, p.updated_at = datetime()
                RETURN p
                """,
                id=prediction_id,
                prediction=prediction,
                reasoning=reasoning,
                confidence=confidence,
                status=status,
                org_id=effective_org_id,
            )
            record = await result.single()
            return dict(record["p"]) if record else {}

    # =========================================================================
    # Gardener: Graph Maintenance Queries (Phase 3)
    # =========================================================================

    async def find_duplicate_concepts(
        self,
        org_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Find Concept nodes with similar names (candidates for merging), filtered by org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run("""
                MATCH (c1:Concept), (c2:Concept)
                WHERE c1.org_id = $org_id AND c2.org_id = $org_id
                  AND c1.id < c2.id
                  AND (toLower(c1.name) CONTAINS toLower(c2.name)
                       OR toLower(c2.name) CONTAINS toLower(c1.name))
                RETURN c1.id as id1, c1.name as name1,
                       c2.id as id2, c2.name as name2
                LIMIT 20
            """, org_id=effective_org_id)
            return await result.data()

    async def find_stale_nodes(
        self,
        days_threshold: int = 14,
        org_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Find Decision/Insight nodes not connected to recent recordings, filtered by org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run("""
                MATCH (d:Decision)-[:DISCUSSED_IN]->(r:Recording)
                WHERE r.org_id = $org_id
                  AND r.date IS NOT NULL
                  AND date(r.date) < date() - duration({days: $days})
                  AND d.confidence IS NOT NULL
                RETURN d.id as id, d.title as title, d.confidence as confidence,
                       r.date as last_recording_date, 'decision' as type
                LIMIT 30

                UNION

                MATCH (i:Insight)-[:DERIVED_FROM]->(s:TranscriptSegment)<-[:CONTAINS]-(r:Recording)
                WHERE r.org_id = $org_id
                  AND r.date IS NOT NULL
                  AND date(r.date) < date() - duration({days: $days})
                RETURN i.id as id, i.title as title, null as confidence,
                       r.date as last_recording_date, 'insight' as type
                LIMIT 30
            """, days=days_threshold, org_id=effective_org_id)
            return await result.data()

    async def find_orphan_nodes(
        self,
        org_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Find Concept/Topic nodes with zero relationships, filtered by org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run("""
                MATCH (c:Concept)
                WHERE c.org_id = $org_id AND NOT (c)--()
                RETURN c.id as id, c.name as name, 'concept' as type

                UNION

                MATCH (t:Topic)
                WHERE t.org_id = $org_id AND NOT (t)--()
                RETURN t.id as id, t.name as name, 'topic' as type
            """, org_id=effective_org_id)
            return await result.data()

    async def merge_concepts(self, keep_id: str, merge_ids: list[str]) -> None:
        """Merge duplicate Concept nodes by redirecting relationships to keep_id."""
        async with self.driver.session() as session:
            for merge_id in merge_ids:
                # Redirect all incoming IMPACTS relationships
                await session.run("""
                    MATCH (source)-[r:IMPACTS]->(c:Concept {id: $merge_id})
                    MATCH (keep:Concept {id: $keep_id})
                    MERGE (source)-[:IMPACTS]->(keep)
                    DELETE r
                """, merge_id=merge_id, keep_id=keep_id)

                # Redirect all RELATES_TO relationships
                await session.run("""
                    MATCH (source)-[r:RELATES_TO]->(c:Concept {id: $merge_id})
                    MATCH (keep:Concept {id: $keep_id})
                    MERGE (source)-[:RELATES_TO]->(keep)
                    DELETE r
                """, merge_id=merge_id, keep_id=keep_id)

                # Delete the merged node
                await session.run("""
                    MATCH (c:Concept {id: $merge_id})
                    DETACH DELETE c
                """, merge_id=merge_id)

    async def decay_confidence(self, days_threshold: int = 14) -> int:
        """Reduce confidence on old unreinforced Decision/Insight nodes.

        Returns count of decayed nodes.
        """
        async with self.driver.session() as session:
            result = await session.run("""
                MATCH (d:Decision)-[:DISCUSSED_IN]->(r:Recording)
                WHERE r.date IS NOT NULL
                  AND date(r.date) < date() - duration({days: $days})
                  AND d.confidence IS NOT NULL
                  AND d.confidence <> 'low'
                SET d.confidence = CASE
                    WHEN d.confidence = 'high' THEN 'medium'
                    WHEN d.confidence = 'medium' THEN 'low'
                    ELSE d.confidence
                END
                RETURN count(d) as decayed
            """, days=days_threshold)
            record = await result.single()
            return record["decayed"] if record else 0

    async def prune_orphans(self) -> int:
        """Remove Concept/Topic nodes with zero relationships.

        Returns count of pruned nodes.
        """
        async with self.driver.session() as session:
            result = await session.run("""
                MATCH (c:Concept)
                WHERE NOT (c)--()
                WITH count(c) as concept_count
                MATCH (t:Topic)
                WHERE NOT (t)--()
                WITH concept_count, count(t) as topic_count
                RETURN concept_count + topic_count as total
            """)
            record = await result.single()
            total = record["total"] if record else 0

            if total > 0:
                await session.run("""
                    MATCH (c:Concept) WHERE NOT (c)--() DELETE c
                """)
                await session.run("""
                    MATCH (t:Topic) WHERE NOT (t)--() DELETE t
                """)

            return total

    async def create_cross_connection(
        self,
        source_id: str,
        target_id: str,
        relationship: str = "RELATES_TO",
    ) -> None:
        """Create a cross-connection between any two nodes discovered by reflection."""
        async with self.driver.session() as session:
            # Generic node matching by ID across types
            await session.run("""
                MATCH (a) WHERE a.id = $source_id
                MATCH (b) WHERE b.id = $target_id
                MERGE (a)-[:RELATES_TO {discovered_by: 'gardener'}]->(b)
            """, source_id=source_id, target_id=target_id)

    # =========================================================================
    # Gardener: Theme/Tension queries for retrieval (Phase 4)
    # =========================================================================

    async def delete_recording_nodes(self, recording_id: str) -> int:
        """Delete all Neo4j nodes and relationships tied to a recording.

        Removes the Recording node, its TranscriptSegments, and any
        Decision/Insight/Task nodes that were DISCUSSED_IN / ORIGINATED_FROM
        / DERIVED_FROM that recording.
        Returns the number of deleted nodes.
        """
        async with self.driver.session() as session:
            result = await session.run(
                """
                MATCH (r:Recording {id: $recording_id})
                OPTIONAL MATCH (r)-[:CONTAINS]->(s:TranscriptSegment)
                OPTIONAL MATCH (d:Decision)-[:DISCUSSED_IN]->(r)
                OPTIONAL MATCH (t:Task)-[:ORIGINATED_FROM]->(r)
                OPTIONAL MATCH (i:Insight)-[:DERIVED_FROM]->(s)
                DETACH DELETE r, s, d, t, i
                RETURN count(*) as deleted
                """,
                recording_id=recording_id,
            )
            record = await result.single()
            deleted = record["deleted"] if record else 0
            print(f"[KnowledgeGraph] Deleted {deleted} nodes for recording {recording_id}", flush=True)
            return deleted

    async def query_themes(self, keywords: list[str], limit: int = 10, org_id: str | None = None) -> list[dict[str, Any]]:
        """Search Theme nodes by keywords, filtered by org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run("""
                MATCH (t:Theme)
                WHERE t.org_id = $org_id AND
                      t.label IS NOT NULL AND t.summary IS NOT NULL AND
                      any(keyword IN $keywords WHERE
                          toLower(t.label) CONTAINS toLower(keyword) OR
                          toLower(t.summary) CONTAINS toLower(keyword)
                      )
                OPTIONAL MATCH (t)-[:EVIDENCED_BY]->(evidence)
                RETURN t.id as id, t.label as label, t.summary as summary,
                       t.confidence as confidence, t.status as status,
                       collect(DISTINCT {id: evidence.id, title: evidence.title}) as evidence
                LIMIT $limit
            """, keywords=keywords, limit=limit, org_id=effective_org_id)
            return await result.data()

    async def query_tensions(self, keywords: list[str], limit: int = 10, org_id: str | None = None) -> list[dict[str, Any]]:
        """Search Tension nodes by keywords, filtered by org."""
        effective_org_id = org_id or self._get_org_id()
        async with self.driver.session() as session:
            result = await session.run("""
                MATCH (t:Tension)
                WHERE t.org_id = $org_id AND
                      t.description IS NOT NULL AND
                      any(keyword IN $keywords WHERE
                          toLower(t.description) CONTAINS toLower(keyword)
                      )
                OPTIONAL MATCH (t)-[:SIGNAL]->(r:Recording)
                RETURN t.id as id, t.description as description,
                       t.severity as severity, t.status as status,
                       collect(DISTINCT r.id) as signal_recordings
                LIMIT $limit
            """, keywords=keywords, limit=limit, org_id=effective_org_id)
            return await result.data()
