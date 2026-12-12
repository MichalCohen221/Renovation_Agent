"""Shared state schema for agent workflows.

Every agent runs over a typed state. Nodes return *partial* updates that LangGraph
merges into the running state. Keep the schema flat and JSON-serializable so the UI
step-inspector and the tracing layer can render it directly.
"""

from __future__ import annotations

from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    # --- input ---
    user_input: str            # the raw user question / request
    agent_name: str            # which agent is running

    # --- working fields ---
    messages: list[dict]       # chat history sent to the provider
    history: list[dict]        # prior conversation turns (role/content) for multi-turn
    draft_answer: str          # provider output before output-guardrails
    final_answer: str          # what the user sees

    # --- RAG (used by retrieval agents like device_guide) ---
    retrieved: str             # retrieved context (manual chunks) for grounding
    sources: list[str]         # which documents the context came from

    # --- tool use (used by tool-calling agents like workbench) ---
    tool_calls: list[dict]     # log of executed tool calls: {tool, arguments, result, ok}
    attachments: list[dict]    # files the user attached this turn: {name, path, mime}

    # --- onboarding / learning (used by the onboarding_mentor agent) ---
    learner_id: str            # who is being onboarded (for per-user progress)
    learning_state: dict       # persisted progress: {lesson, step, completed[], percent, ...}
    curriculum: dict           # the loaded "route" (lessons/steps) the mentor follows

    # --- collections / quote intake (used by the collections agent) ---
    case_id: str                # which client case/quote is being worked on
    case_state: dict            # persisted quote-intake progress: {client_name, total_fee,
                                 # hourly_rate, detected_stages[], payment_model,
                                 # payment_schedule[], status, ...}

    # --- travel deals (used by the travel_agent) ---
    intent: str                 # "search" (new request) | "guide" (customer chose an option)
    profile: dict               # customer-built profile (memberships, loyalty, cards)
    trip_request: dict          # destination, dates, nights, travelers, budget_ils, preferences
    missing_fields: list[str]   # required trip fields still missing -> clarifying question
    benefits_context: str       # RAG: how the customer's benefit types work / stack
    search_approved: bool       # HITL answer for the web-search gate
    search_queries: list[str]   # exactly what was sent to the search engine
    deals_context: str          # web-search results (numbered) for grounding
    deal_links: list[str]       # URLs found by the search (allowed links for options)
    options: list[dict]         # ranked options: base price, benefits, final price, link
    eval_passed: bool           # evaluator verdict on the options
    eval_attempts: int          # how many evaluation rounds ran
    eval_feedback: str          # evaluator issues fed back into build_options
    selected_option: dict       # the option the customer chose
    booking_guide: str          # step-by-step booking instructions (the agent never buys)

    # --- human-in-the-loop (filled by the runtime) ---
    interrupt: dict             # pending HITL question when the graph stopped at a gate
    thread_id: str              # resume a stopped run with the same thread_id

    # --- control / safety ---
    blocked: bool              # set True if a guardrail blocked the turn
    block_reason: str          # human-readable reason

    # --- bookkeeping (filled by the runtime, not by nodes) ---
    usage: dict[str, Any]      # token usage accumulated across provider calls
    trace: list[dict]          # per-node events (start/end/timing)
