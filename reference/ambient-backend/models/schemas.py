"""Pydantic schemas for API request/response models."""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


# Enums
class RecordingStatus(str, Enum):
    RECORDING = "recording"
    PROCESSING = "processing"
    COMPLETE = "complete"
    FAILED = "failed"


class InsightType(str, Enum):
    DECISION = "decision"
    TOPIC = "topic"
    INSIGHT = "insight"


class ConfidenceLevel(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"


class AgentabilityCategory(str, Enum):
    RESEARCH = "research"
    DRAFT = "draft"
    SYNTHESIS = "synthesis"
    EXTERNAL = "external"
    HUMAN_REQUIRED = "human_required"


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    AUTO_APPROVED = "auto_approved"


class TaskRunStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


# Base schemas
class Speaker(BaseModel):
    id: str
    name: str
    role: str | None = None


class TranscriptSegment(BaseModel):
    id: str
    speaker_id: str
    text: str
    timestamp: str  # HH:MM:SS format
    start_time: float  # seconds from start
    end_time: float | None = None


class Insight(BaseModel):
    id: str
    type: InsightType
    title: str
    summary: str
    confidence: ConfidenceLevel
    transcript_segment_ids: list[str]
    timestamp: str


class AgentTask(BaseModel):
    id: str
    title: str
    description: str
    suggested_prompt: str
    status: TaskStatus
    transcript_segment_ids: list[str]
    agentability_score: float | None = None
    agentability_category: AgentabilityCategory | None = None
    auto_execute: bool = False


# Recording schemas
class RecordingCreate(BaseModel):
    origin: str = Field(..., description="Context/title of the recording")
    location: str | None = None


class RecordingUpdate(BaseModel):
    status: RecordingStatus | None = None
    duration_seconds: int | None = None
    origin: str | None = None
    location: str | None = None


class Recording(BaseModel):
    id: str
    user_id: str
    created_at: datetime
    duration_seconds: int | None = None
    origin: str
    location: str | None = None
    status: RecordingStatus
    participants: list[Speaker] = []
    transcript: list[TranscriptSegment] = []
    insights: list[Insight] = []
    agent_tasks: list[AgentTask] = []


class RecordingListItem(BaseModel):
    id: str
    created_at: datetime
    duration_seconds: int | None
    origin: str
    location: str | None
    status: RecordingStatus
    insight_count: int = 0
    task_count: int = 0


# Chat schemas
class ChatSource(BaseModel):
    recording_id: str
    recording_origin: str
    segment_id: str
    text: str


class ChatMessage(BaseModel):
    id: str
    type: str  # "user" or "assistant"
    content: str
    sources: list[ChatSource] | None = None
    timestamp: datetime


class ChatRequest(BaseModel):
    message: str
    conversation_id: str | None = None


class ChatResponse(BaseModel):
    id: str
    content: str
    sources: list[ChatSource]
    conversation_id: str


class Conversation(BaseModel):
    id: str
    created_at: datetime
    updated_at: datetime
    message_count: int
    last_message_preview: str | None = None


# Search schemas
class SearchResult(BaseModel):
    type: str  # "recording", "insight", "segment"
    id: str
    title: str
    snippet: str
    recording_id: str | None = None
    timestamp: datetime | None = None
    relevance_score: float


class SearchResponse(BaseModel):
    query: str
    results: list[SearchResult]
    total_count: int


# WebSocket schemas
class TranscriptChunk(BaseModel):
    segment_id: str
    speaker_id: str | None
    text: str
    start_time: float
    end_time: float
    is_final: bool


class WebSocketMessage(BaseModel):
    type: str
    data: dict[str, Any]


# Day summary (for frontend sidebar)
class DaySummary(BaseModel):
    date: str  # ISO date
    display_date: str  # "Today", "Yesterday", etc.
    recordings: list[RecordingListItem]
    total_decisions: int
    total_topics: int
    total_insights: int
    pending_agent_tasks: int


# Extraction output schemas (internal)
class TopicBoundary(BaseModel):
    start_segment_id: str
    end_segment_id: str
    label: str


class ExtractedDecision(BaseModel):
    title: str
    summary: str
    confidence: ConfidenceLevel
    segment_ids: list[str]


class ExtractedInsight(BaseModel):
    title: str
    summary: str
    type: InsightType
    confidence: ConfidenceLevel
    segment_ids: list[str]


class ExtractedTask(BaseModel):
    title: str
    description: str
    suggested_prompt: str
    segment_ids: list[str]
    assignee: str | None = None


class ExtractedEntities(BaseModel):
    people: list[str]
    projects: list[str]
    dates: list[str]


class ImplicationRelationship(str, Enum):
    ENABLES = "enables"
    BLOCKS = "blocks"
    CHANGES = "changes"
    INFORMS = "informs"


class ExtractedImplication(BaseModel):
    """An implication extracted from a decision or insight.

    Represents how one thing (source) affects other business concepts.
    This enables finding content through indirect relationships.
    """
    source: str  # Brief description of what has the impact
    affects: list[str]  # Concepts that are affected (e.g., "pricing", "timeline")
    relationship: ImplicationRelationship
    segment_ids: list[str]


class ExtractionResult(BaseModel):
    topics: list[TopicBoundary]
    decisions: list[ExtractedDecision]
    insights: list[ExtractedInsight]
    tasks: list[ExtractedTask]
    entities: ExtractedEntities
    implications: list[ExtractedImplication] = []
    cross_topic_tags: list[str] = []


# Topic-centric schemas
class NewsFeedItemType(str, Enum):
    NEW_TOPIC = "new_topic"
    TOPIC_REVISITED = "topic_revisited"
    DECISION_MADE = "decision_made"
    MILESTONE = "milestone"
    INSIGHT = "insight"


class FeedbackTargetType(str, Enum):
    TOPIC = "topic"
    INSIGHT = "insight"
    DECISION = "decision"
    NEWS_ITEM = "news_item"


class Topic(BaseModel):
    id: str
    user_id: str
    label: str
    description: str | None = None
    total_mentions: int = 1
    importance_score: float = 0.5
    first_seen_at: datetime
    last_seen_at: datetime
    created_at: datetime


class TopicCreate(BaseModel):
    label: str
    description: str | None = None
    context_text: str | None = None  # For generating embedding


class TopicOccurrence(BaseModel):
    id: str
    topic_id: str
    recording_id: str
    context_summary: str | None = None
    start_time: float | None = None
    end_time: float | None = None
    segment_ids: list[str] = []
    created_at: datetime


class TopicOccurrenceCreate(BaseModel):
    topic_id: str
    recording_id: str
    context_summary: str | None = None
    start_time: float | None = None
    end_time: float | None = None
    segment_ids: list[str] = []


class TopicWithOccurrences(Topic):
    occurrences: list[TopicOccurrence] = []
    recording_origins: list[str] = []  # For display: list of recording origins


class TopicListItem(BaseModel):
    id: str
    label: str
    description: str | None = None
    total_mentions: int
    importance_score: float
    last_seen_at: datetime
    recent_recording_origin: str | None = None


class NewsFeedItem(BaseModel):
    id: str
    user_id: str
    type: NewsFeedItemType
    title: str
    summary: str | None = None
    topic_id: str | None = None
    recording_id: str | None = None
    metadata: dict[str, Any] = {}
    is_read: bool = False
    is_dismissed: bool = False
    created_at: datetime


class NewsFeedItemCreate(BaseModel):
    type: NewsFeedItemType
    title: str
    summary: str | None = None
    topic_id: str | None = None
    recording_id: str | None = None
    metadata: dict[str, Any] = {}


class Feedback(BaseModel):
    id: str
    user_id: str
    target_type: FeedbackTargetType
    target_id: str
    vote: int | None = None  # -1, 0, 1
    comment: str | None = None
    created_at: datetime
    updated_at: datetime


class FeedbackCreate(BaseModel):
    target_type: FeedbackTargetType
    target_id: str
    vote: int | None = None  # -1, 0, 1
    comment: str | None = None


class FeedbackUpdate(BaseModel):
    vote: int | None = None
    comment: str | None = None


class FeedbackAggregation(BaseModel):
    target_type: FeedbackTargetType
    target_id: str
    upvotes: int = 0
    downvotes: int = 0
    comment_count: int = 0
    user_vote: int | None = None  # Current user's vote
    user_comment: str | None = None  # Current user's comment


class MarkReadRequest(BaseModel):
    item_ids: list[str]


# Agent Task Run schemas
class ContextSource(BaseModel):
    """Source of context used for task enrichment."""
    type: str  # brain_file, company_state, recording
    path: str
    snippet: str


class OutputArtifact(BaseModel):
    """Artifact produced by task execution."""
    type: str  # document, list, summary
    title: str
    content: str


class AgentabilityScore(BaseModel):
    """Result of agentability scoring."""
    score: float  # 0.0 - 1.0
    category: AgentabilityCategory
    tool_plan: list[str]  # tools needed: brain_search, brain_read, web_search, draft
    blockers: list[str]  # what prevents automation
    enrichment_hints: list[str]  # suggested context to pull


class TaskEnrichment(BaseModel):
    """Enriched task with context."""
    enriched_prompt: str
    context_sources: list[ContextSource]
    success_criteria: list[str]
    estimated_turns: int = 5


class TokenUsage(BaseModel):
    """Token usage for a task run."""
    input_tokens: int
    output_tokens: int


class AgentTaskRun(BaseModel):
    """Execution record for an agent task."""
    id: str
    task_id: str

    # Agentability assessment
    agentability_score: float
    agentability_category: AgentabilityCategory
    tool_plan: list[str] = []
    blockers: list[str] = []

    # Enrichment
    enriched_prompt: str | None = None
    context_sources: list[ContextSource] = []
    success_criteria: list[str] = []

    # Approval
    approval_status: ApprovalStatus = ApprovalStatus.PENDING
    approved_by: str | None = None
    approved_at: datetime | None = None

    # Execution
    status: TaskRunStatus = TaskRunStatus.PENDING
    started_at: datetime | None = None
    completed_at: datetime | None = None
    current_turn: int = 0
    max_turns: int = 10

    # Results
    output_content: str | None = None
    output_artifacts: list[OutputArtifact] = []
    error_message: str | None = None
    token_usage: TokenUsage | None = None

    created_at: datetime


class AgentTaskRunCreate(BaseModel):
    """Create a new agent task run."""
    task_id: str
    agentability_score: float
    agentability_category: AgentabilityCategory
    tool_plan: list[str] = []
    blockers: list[str] = []


class AgentTaskRunUpdate(BaseModel):
    """Update an agent task run."""
    enriched_prompt: str | None = None
    context_sources: list[ContextSource] | None = None
    success_criteria: list[str] | None = None
    approval_status: ApprovalStatus | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    status: TaskRunStatus | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    current_turn: int | None = None
    output_content: str | None = None
    output_artifacts: list[OutputArtifact] | None = None
    error_message: str | None = None
    token_usage: TokenUsage | None = None
