---
title: "IT595 Applied Agentic AI Winter 2026-27"
url: "https://ecampus.daiict.ac.in/webapp/intranet/index.jsp"
category: "Academics - Course Policies"
scraped_by: "Codex"
scraped_date: "2026-12-19"
team: "Squad D"
source_type: "PDF"
pdf_name: "IT595_applied_agentic_ai - Parth Mehta.pdf"
course_code: "IT595"
semester: "Winter 2026-27"
academic_year: "2026-27"
is_latest: true
authorization: ["faculty", "student"]
---

# IT595: Applied Agentic AI

## Course Overview
| Field | Details |
|---|---|
| **Course Code** | IT595 |
| **Course Name** | Applied Agentic AI |
| **Instructor(s)** | To be announced (TBD) |
| **Slot** | 6 |
| **Credits** | 3-0-2-4 |
| **Semester Offered** | Winter 2026-27 |
| **Type** | Technical Elective |
| **Program(s)** | M.Tech AI, MSc Data Science and B.Tech |
| **Year / Semester in Program** | B.Tech VII with CPI above 8.0 or instructor approval |
| **Associated Lab** | Project-based practicals (2 hours/week) |
| **Prerequisites** | Python, basic machine learning, APIs, JSON, Git and command-line tools |
| **Foundation For** | Not stated in source document. |

## Course Description
The course trains students to design, build, evaluate, and operate agentic systems as they are used in industry. LLMs are treated as a component rather than as the subject: students learn how agents use memory, search, planning, and reasoning, how they handle uncertainty, and how harnesses, tools, guardrails, and evaluation make them dependable. The course then extends to multi-agent architectures and to the cost, latency, and production concerns of running these systems.

The course also includes a module on agentic software development to reflect how industry now works.

Objectives of the course are:

- Train students in how agentic systems are designed and built in industry: memory, search, planning, reasoning, uncertainty handling, tool use, and multi-agent architectures

- Ability to decide when an agent is justified, and to defend that choice against a simpler baseline

- Hands-on experience of agentic software development, including test-driven development and verification of agent-written code

- Ability to evaluate agents and diagnose their failures, and to apply guardrails and human approval

- Hands-on exposure to production concerns: cost, latency, reliability, observability, governance, and safety, including caching, quantization, and small language models

## Course Outcomes (COs)
| CO# | Description |
|---|---|
| 1 | Explain how agents use memory, search, planning, reasoning, uncertainty handling and tools, and decide when an agent is justified over a simpler baseline. |
| 2 | Design single-agent and multi-agent systems using established agentic design patterns and topologies. |
| 3 | Build software with coding agents using test-driven development, and verify and review agent-written code. |
| 4 | Evaluate agents, diagnose their failures, and apply guardrails and human approval. |
| 5 | Run agentic systems in production with attention to cost, latency, reliability, observability, governance and safety, including caching, quantization and small language models. |

## Program Outcome Mapping (PO Mapping)
| P1 | P2 | P3 | P4 | P5 | P6 | P7 | P8 | P9 | P10 | P11 | P12 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| X | X | X | X | X | X |  | X | X | X |  | X |

## Course Structure
| MODULE | TITLE & DESCRIPTION | LECTURES |
|---|---|---|
| 1 | Foundations • LLMs at a high level: context window, sampling, and the intuition for KV caching used later • Classic agents: agent, environment, percepts, actions, rationality (vacuum-cleaner world) • What an agent needs, at a high level: memory, search, planning, reasoning • The two course verticals, software development and research; when an agent is not needed | 3 |
| 2 | LLM as an Agent • Prompting techniques: zero-shot, few-shot, Chain-of-Thought • Structured outputs and schema validation; prompt versioning and regression testing | 2 |
| 3 | Agent Capabilities • Memory (2): working, episodic, and semantic memory; memory management; context engineering and compression • Search / RAG (3): document ingestion; vector and hybrid search, reranking; query reformulation, multi-hop retrieval; faithfulness and answer relevance • Planning (2): task decomposition, plan-and-execute, replanning • Reasoning (2): from Chain-of-Thought to ReAct, interleaving reasoning with actions, when a reasoning trace cannot be trusted; reflection and self-correction (Reflexion), verifying before acting, the cost of more reasoning • Uncertainty handling (1): confidence, abstaining, asking a human | 10 |
| 4 | Agentic Frameworks and Design Patterns • Harnesses and agent loops (1) • Tool calling, tool selection, Model Context Protocol (1) • Agentic design patterns I, workflow patterns: prompt chaining, routing, parallelization (sectioning and voting), evaluator- optimizer (1) • Agentic design patterns II, single-agent patterns: ReAct loop, plan-and-execute, reflection, human-in-the-loop, guardrails and escalation (1) Each pattern is taught through a common template: intent, structure, when to use and when not to, cost and latency, characteristic failure, and evaluation, with an example from each vertical. • Failure modes and their mitigation: loop failures, tool-argument hallucination, context blowup, prompt and tool-output injection; human approval before important actions (1) • Evaluation frameworks: trajectory evaluation, LLM-as-judge and its limits, human evaluation design, non-agent baselines (2) | 7 |
| 5 | Agentic Software Development • Agentic IDEs and project context files (1) • Test-driven development with agents (1) • Verifying and reviewing agent-written code (1) • Case study: hand-built versus agent-assisted build; development speed, code quality, where human judgment remained essential (1) | 4 |
| 6 | Multi-Agent Systems • Limits of a single agent; when multiple agents are justified (1) • Multi-agent topologies, compared with network topologies: supervisor or orchestrator-workers (star), hierarchical (tree), pipeline (bus), peer network with handoffs (mesh), blackboard (shared memory); debate and market-based allocation (Contract Net) in brief (1) • Agent communication, shared state, coordination (1) • Case study: a multi-agent research assistant, including its failures and evaluation (1) | 4 |
| 7 | Cost, Latency, SLMs, and Quantization • The cost / latency / data-residency triangle (1) • KV caching, prompt caching, semantic caching (1) • Quantization: performance versus efficiency, tested on agent tasks from the verticals (1) • Small language models for routing and task-specific classification; when to go small (1) | 4 |
| 8 | Production Systems • Scale and reliability: retries, fallbacks, rate limiting, cost budgeting (1) • Tracing and observability; state management at scale (1) • Governance and safety: PII handling, leakage risk, red-teaming basics (1) | 3 |
| Projects | Practical hours are used for three to four projects instead of separate labs. Each project covers the concepts of 2–3 labs. Tentative: • Project 1, research agent with memory and search (alongside Modules 1–3): a small, focused agent answering questions over a document set, compared with a non-agent baseline • Project 2, software development agent (alongside Modules 4– 5): an agent with at least two tools, guardrails, and an evaluation suite, built using test-driven development • Project 3, multi-agent production system (alongside Modules 6–8): extend a vertical to multiple agents, justify this against the single-agent version, and report cost, latency, and quantization results Each project submits its evaluation, error analysis, cost and latency results, safety controls, and reproducible code, scaled to its scope. | Practical hours |
|  | TOTAL | ~37 |

## Weekly Schedule / Lecture Plan
The source provides no separate weekly schedule.

## Evaluation / Grading Scheme
| Component | Weightage |
|---|---|
| Projects and vivas (weekly progress via GitHub commits, artifacts and prompt history) | 40 marks |
| Pop quizzes (3–4) | 20 marks |
| Mid-semester | 20 marks |
| End-semester | 20 marks |
| **Total** | **100 marks** |

Students are encouraged to use AI coding tools. Evaluation of each project includes a viva and submission of the prompt history for that project.

## Textbooks and References
Agentic Design Patterns: A Hands-on Guide to Building Intelligent Systems — Antonio Gulli AI Engineering: Building Applications with Foundation Models — Chip Huyen Artificial Intelligence: A Modern Approach — Stuart Russell and Peter Norvig (intelligent agents) Primary material: framework documentation and instructor notes. Papers are encouraged where useful for a project.

## Program Structure Context
Technical Elective for M.Tech AI, MSc Data Science and B.Tech (B.Tech VII with CPI above 8.0 or instructor approval). Lectures (3 hours/week) and practicals (2 hours/week). Practical hours are spent on three to four projects, with weekly progress evaluation, in place of separate lab assignments.

## Additional Notes
- **Teaching assignment:** The slot sheet marks the instructor TBD. Parth Mehta appears in the PDF filename only.
- **Policy status:** Latest course policy in the Winter 2026-27 collection.

## Downloads and Resources
| Resource | Type | Link |
|---|---|---|
| IT595_applied_agentic_ai - Parth Mehta.pdf | PDF | [Download IT595_applied_agentic_ai - Parth Mehta.pdf](https://ecampus.daiict.ac.in/webapp/intranet/index.jsp) |

## Document Metadata
| Field | Value |
|---|---|
| **Source PDF** | IT595_applied_agentic_ai - Parth Mehta.pdf |
| **Teaching assignment sources** | Slots_Win_2026-27_v4 (1).xlsx and Shortname of faculties.xlsx |
| **Scraped Date** | 2026-12-19 |
| **Intranet Portal** | [DA-IICT Intranet](https://ecampus.daiict.ac.in/webapp/intranet/index.jsp) |
| **Academic Guidelines** | [DAU Academics](https://daiict.ac.in/academics) |
