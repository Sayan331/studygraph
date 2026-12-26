# StudyGraph

**Give it a topic ("RAG", "B-tree indexing", "machine learning and AI") and a team of LLM agents builds an interview-ready map of the concepts you must know, then finds the exact timestamped minutes of YouTube videos (or article sections) that teach each one, in prerequisite order.**

![The public sample roadmap (RAG, 26 concepts, 6 modules) in graph view: one lane per module, circle shape shows whether a concept has video or articles only](docs/images/sample-roadmap-graph.png)

*The public sample roadmap, taken from the local app. Filled circle = video segments, half = articles only.*

- **Live demo:** <https://studygraph.sayansadhukhan.dev>
- **Evaluation (first measurement, one run per topic):** core recall 61% on RAG (19 of 31) and 71% on machine learning (12 of 17); full recall 55% (21 of 38) and 45% (17 of 38). The machine-learning list is no longer a fair before-and-after test for the planner now being built. How it was measured: [Evaluation](#evaluation).

## How it works

```mermaid
flowchart LR
    B["Browser: Next.js app<br/>your LLM key stays here"] -->|"HTTPS + login token"| A["FastAPI backend<br/>agents, job runner, embeddings"]
    A --> D[("Supabase<br/>Postgres + pgvector + Auth")]
    A --> L["Your LLM provider<br/>Gemini, Claude, ChatGPT"]
    A --> Y["YouTube Data API"]
    A --> T["Transcript provider<br/>Supadata"]
    A --> W["Web search<br/>Tavily"]
```

The pipeline, in plain steps:

1. **Intake and profile.** A short form (topics, goal, background, hours a week, deadline). A *profiler* agent asks follow-up questions only where it has a real gap, then writes a learner profile with an honest feasibility note.
2. **Market check.** A *market analyst* agent lists the skills employers ask for in that role, with web sources when search is available. It changes emphasis only; prerequisites are never dropped.
3. **Curriculum.** An *architect* agent writes an outline (modules, concepts, prerequisite edges), then the details of each module (why it matters, key terms, interview questions with follow-ups). Code checks the concept count, rejects cycles and orders the modules.
4. **Find the minutes.** For each module, on demand: search YouTube and preferred channels, narrow the videos by embedding similarity, fetch transcripts (a shared cache means a video is paid for once), cut them into timed chunks and embed them, retrieve the nearest chunks per concept from pgvector, and let a *judge* agent score how well each chunk teaches the concept.
5. **Choose and order.** Code merges and scores the judged segments and picks a shortest-good-segment set cover per module; an *educator* agent writes the "why this comes next" lines and may veto a segment.
6. **Fill gaps and review.** Concepts without a video get article sections from web search, or a written note. A *reviewer* agent audits the whole path like a strict interviewer (at most two rounds).
7. **Explore.** An interactive graph and a linear path, in sync, with progress saved per learner.

## Key decisions

| Decision | Why |
|---|---|
| **LLMs judge, code computes.** Models decide what is relevant; counts, orders, budgets and limits are computed in Python. | A model must never do arithmetic or overspend a quota; code is testable and models are not. |
| **Kahn's algorithm** orders the modules and concepts (and finds the actual cycle to send back to the model when prerequisites loop). | The study order must be a valid prerequisite order; it is a pure function with unit tests, no LLM involved. |
| **pgvector HNSW retrieval** with a similarity floor (0.70) for candidate videos and a cap of 6 chunks per video. | Search by meaning, not by keyword. The floor came from a measured run (74% of chunks between 0.60 and 0.70 were judged irrelevant); the cap stops one long video from crowding out the rest. |
| **Model routing by tier.** Agents ask for a tier ("cheap" or "strong"), never a model name; `config/models.yaml` maps tiers to models per provider and says which tier writes the details, the educator lines and the review. Learners pick the models per tier and may mix providers. | Models change every few months, free tiers differ wildly in speed and daily caps (measured and logged), and expensive calls should be spent only where quality needs them. |
| **Bring your own key.** The LLM key lives in your browser and travels as a request header; the server does not store it. | Nobody should have to trust a portfolio server with a paid key, and I do not want to pay for strangers' tokens. |
| **Locked-down database, tested access.** Migration 010 removes every privilege the browser-facing database roles had in `public`; the backend alone reads and writes. Every route has an ownership rule listed in an inventory test (anonymous, stranger and owner against each route, on a private roadmap and on the public sample) that fails if a new endpoint is not classified. | Row-level security alone is easy to misconfigure; this is checked by tests and by a script against the real database (`scripts/smoke_ownership_db.py`). |
| **Invite list and per-learner quotas** read from job rows. Only verified emails on a list may start work; limits on roadmaps, jobs, transcript credits and searches are counted from each learner's own `roadmaps` and `jobs` rows, checked under a per-learner lock in the transaction that inserts the job. | The free quotas of YouTube, the transcript provider and web search are shared. Reading usage from rows that already exist needs no counter table that could drift; a test makes sure those rows are never deleted. |

## Tech stack

- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2 (async) with asyncpg, Pydantic v2, LiteLLM (one gateway for every provider), LangGraph (the run graph), fastembed (`bge-small` embeddings on ONNX), PyJWT.
- **Data:** Supabase (Postgres with pgvector, and sign-in with GitHub).
- **Frontend:** Next.js 16, React 19, TypeScript, Tailwind CSS 4, React Flow (`@xyflow/react`), TanStack Query, Zustand, Zod.
- **Tests:** pytest (973 backend tests), Vitest (100), Playwright browser flows with a mocked sign-in (51, run locally).
- **Pinned versions:** every backend dependency is pinned with `==` in `backend/requirements.txt`; frontend versions are exact in `package.json`.

## Run it locally

You need Python 3.12, Node.js, a free [Supabase](https://supabase.com) project, and a YouTube Data API key. Transcripts need a [Supadata](https://supadata.ai) key, and web search a [Tavily](https://tavily.com) key (the web search is optional). **You enter your own LLM key in the app's Settings page**; it never goes in a file. I develop on Windows (`cmd`); other systems need the equivalent commands.

```
:: 1. Backend
cd backend
python -m venv .venv
.venv\Scripts\activate.bat
pip install -r requirements.txt
copy .env.example .env             :: then fill in the values (see the names below)
python -m scripts.env_check        :: lists each variable as set / empty / missing, never prints a value
python -m scripts.run_migration 001   :: shows the SQL and asks you to type "yes"; repeat for 002 ... 011, in order
uvicorn app.main:app --reload      :: API on http://127.0.0.1:8000, docs at /docs

:: 2. Frontend (a second terminal)
cd frontend
copy .env.local.example .env.local :: then fill in the values
npm install
npm run dev                        :: http://localhost:3000

:: Tests
cd backend  && python -m pytest
cd frontend && npm run typecheck && npm run lint && npm test
```

**Backend variables** (`backend/.env`, names only; see `backend/.env.example` for what each one does): `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `YOUTUBE_API_KEY`, `SUPADATA_API_KEY`, `TAVILY_API_KEY` (or `SERPER_API_KEY`), `ALLOWED_ORIGINS`, `ALLOWED_EMAILS`, `APP_ENV`, `ALLOW_DEV_BYPASS`, `DEV_USER_ID`.
**Frontend variables** (`frontend/.env.local`): `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`, `NEXT_PUBLIC_SIGN_IN_METHODS`.

Notes: sign-in needs a GitHub OAuth app set up in your Supabase project. `ALLOWED_EMAILS` is empty by default, which means nobody is invited and only the sample is readable; add your own email to build roadmaps. `ALLOW_DEV_BYPASS` lets local scripts act without a login and works only with `APP_ENV=local` on the loopback address; the server refuses to start with it on in any other setting.

## Evaluation

First results, measured on 22 December 2026 on **one roadmap per topic**, each in its unedited form. The RAG roadmap is the public sample; the machine-learning one is not published. The two topics have their own gold lists, of different sizes and from different kinds of source, so they are reported side by side and not averaged.

| Measure | RAG | Machine learning |
|---|---|---|
| Core recall: gold concepts listed by both sources that the roadmap teaches | **61%** (19 of 31) | **71%** (12 of 17) |
| Full recall: all gold concepts | **55%** (21 of 38) | **45%** (17 of 38) |
| Concepts in the roadmap | 26 | 35 |
| Concepts with a good video | 19 of 26 (the other 7 have articles) | pending |
| Watch time | 80.8 minutes of chosen segments, from 10 videos that run 656.6 minutes in full | pending |
| Study-order violations | 0, over 31 prerequisite links | 0, over 37 prerequisite links |

These numbers describe the planner that runs today. A longer planner is being built, and its instructions were changed after looking at machine-learning plans, so **the machine-learning gold list is no longer a fair before-and-after test for it**.

How it was measured:

- The gold lists ([RAG](evals/gold/rag.json), from a survey paper and a framework's documentation; [machine learning](evals/gold/ml.json), from an exam syllabus and a textbook's contents) were written without looking at a generated roadmap, reviewed by the author, and committed before any recall number was computed ([method](evals/gold/README.md)).
- **Two independent LLM judges** decided which roadmap concept, if any, teaches each gold concept. They agreed on 35 of 38 for RAG, where the author resolved the 3 disagreements, and on 38 of 38 for machine learning, where there was nothing to resolve. Agreement between two language models does not show that a match is right. The judges saw each concept's title, description and key terms, not the videos.
- **"Good video" is decided by the app's own LLM judge** (a chosen segment scored 2 or higher out of 3). That is the system marking its own work, not a human rating.
- Code computes the study order, so the violation count checks that this holds; it says nothing about the model.
- The public sample's text was lightly corrected by hand after it was generated (article links and a few sentences). All numbers above come from unedited copies; for RAG, the copy saved before those corrections.

The RAG roadmap misses, among others: metadata filtering, HyDE, multi-query retrieval, query routing, context compression, knowledge-graph retrieval and agentic RAG. Most of the missed core concepts are advanced retrieval topics, and this run planned for a beginner.

The machine-learning roadmap misses 5 core concepts (regression versus classification, ridge regression, k-nearest neighbours, naive Bayes and linear discriminant analysis). Among its 16 missed extended concepts are lasso and other regression variants, convolutional and recurrent networks, and dropout.

**Still to come:** video coverage and watch time for machine learning (no module of that roadmap has been prepared yet), several runs per topic, a human rating of the segments, and cost and time per roadmap.

## Status and limits

Live at <https://studygraph.sayansadhukhan.dev>, invite-only: anyone can read the public sample roadmap, and building a roadmap needs an invited account. Built and tested: the planning agents, the transcript pipeline, the segment mapper, the path builder, gap filling, the reviewer, the web app, sign-in, ownership rules, rate limits and quotas. The evaluation above is one run per topic, and machine learning has no video results yet. Not done yet: the later features (Project mode, research papers, community picks). Videos and articles are linked and timestamped, never copied or re-hosted. ChatGPT support exists but has not been checked with a real key.

## Licence

[MIT](LICENSE), copyright 2026 Sayan Sadhukhan.
