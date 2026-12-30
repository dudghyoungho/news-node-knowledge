<div align="center" id="readme-top">
  <img src="https://img.shields.io/badge/extension-v1.4.7-blue.svg?style=for-the-badge" alt="extension version" />
  <img src="https://img.shields.io/badge/django-5.2_LTS-092E20?style=for-the-badge&logo=django&logoColor=white" alt="django" />
  <img src="https://img.shields.io/badge/python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="python" />
  <img src="https://img.shields.io/badge/PostgreSQL-15_+_pgvector-316192?style=for-the-badge&logo=postgresql&logoColor=white" alt="postgres" />
  <img src="https://img.shields.io/badge/docker-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="docker" />
  <a href="https://github.com/dudghyoungho/news-node-knowledge/actions/workflows/ci.yml"><img src="https://github.com/dudghyoungho/news-node-knowledge/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>

  <br />
  <br />

  <img src="https://github.com/user-attachments/assets/1293b1fe-9b95-4c92-b51b-78d509dbeff5" alt="Logo" width="100" height="100">

  <h3 align="center">News Node Knowledge</h3>

  <p align="center">
    <b>Your Personal AI Librarian & Knowledge Graph for the news you read</b>
    <br />
    <br />
    <a href="https://chromewebstore.google.com/detail/news-node-knowledge-ai-ne/onfldbkpmmcaepamcdfbkehekmpbmonj"><strong>Chrome Extension »</strong></a>
    ·
    <a href="#demo">Demo</a>
    ·
    <a href="#getting-started">Getting Started</a>
  </p>
</div>

<details>
  <summary>Table of Contents</summary>
  <ol>
    <li><a href="#about-the-project">About The Project</a></li>
    <li><a href="#core-features">Core Features</a></li>
    <li><a href="#demo">Demo</a></li>
    <li><a href="#system-architecture">System Architecture</a></li>
    <li><a href="#built-with">Built With</a></li>
    <li><a href="#engineering">Engineering</a></li>
    <li><a href="#getting-started">Getting Started</a></li>
    <li><a href="#project-structure">Project Structure</a></li>
    <li><a href="#license">License</a></li>
    <li><a href="#contact">Contact</a></li>
  </ol>
</details>

---

## About The Project

> **"Turn fleeting news into permanent knowledge."**

**News Node Knowledge** turns the news you read into a personal, searchable knowledge archive.
A Chrome extension sends the article you are reading to a Django backend. The backend extracts the article text, classifies and summarizes it with GPT, extracts named entities with spaCy, embeds it with a local multilingual model, and stores everything in PostgreSQL with `pgvector`.
The dashboard then connects your articles to each other (knowledge graph), recommends what to read next, and links a current story to the past articles that led to it ("Knowledge Bridge").

It supports two news regions, **Korea (KR)** and **Australia (AU)**, with region-specific prompts, categories and NER models.

---

## Core Features

### 1. 1-Click AI Summary (Chrome Extension)
* **3-line summary** of the current article, streamed as it is generated (`gpt-6-luna`).
* **Save** the article with its category, article type (fact / insight / opinion / tutorial), named entities and thumbnail.
* **Optional reading log**: reading activity (article address, title, dwell time, scroll, clicks) is sent only after the user agrees in the extension popup, and never in demo mode.

### 2. Personal Knowledge Archive
* Saved summaries stay in your archive even if the original page changes or disappears.
* **Your data, your control**: download everything you saved as JSON, or delete your account and all of its data, from the dashboard sidebar.

### 3. Interactive Knowledge Graph
* **Category clusters (blue):** articles grouped around their topic nodes.
* **Semantic links (red, dashed):** each article is linked to its nearest saved article when their cosine distance is below 0.40 (similarity 0.60 or higher), a threshold chosen from the embedding evaluation below.
* **Shared-entity links (green, dashed):** articles that share at least two named entities (e.g. `#OpenAI`, `#SamAltman`).

### 4. AI Librarian Dashboard
* **Today's review:** one past article per day with a short quiz, debate or action question generated only from its summary.
* **Knowledge Bridge (Origin → Verdict):** for the article you are reading, finds an earlier article that is semantically close *and* shares named entities (Origin), plus a comparison article (Verdict), and explains the connection in one sentence.
* **Recommendations:** a three-slot mix (deep dive, broaden, discovery) based on a taste vector that moves toward the articles you read and save (moving average, no model training).

---

## Demo

### 1. 1-Click AI Summary (Chrome Extension)
<img width="1280" alt="Chrome Extension Popup" src="https://github.com/user-attachments/assets/14c9e99b-76cf-40e9-8eaa-5d95871fcaaf" />

### 2. Interactive Knowledge Graph
*Category clusters (blue), semantic links (red dashed) and shared-entity links (green dashed with #tags).*
<img width="1280" alt="Knowledge Graph Visualization" src="https://github.com/user-attachments/assets/7bcfaeea-103f-47d2-86c9-e2fee97f12ba" />

### 3. AI Librarian Dashboard
<img width="1280" alt="Librarian Dashboard View" src="https://github.com/user-attachments/assets/39102d5c-9608-43c2-a216-cc8abb6d6719" />

### 4. Knowledge Bridge
*Connects the "Origin" of a story to its current "Verdict".*
<img width="1280" alt="Knowledge Bridge Modal" src="https://github.com/user-attachments/assets/10115e26-d249-4007-baf1-651a23d41632" />

A guest demo is available from the landing page ("View Live Demo"). The demo account has strict daily summary limits.

---

## System Architecture

A single Django application (monolith) running in Docker Compose on one server.

```mermaid
graph LR
    User((User)) -->|Chrome Extension / Browser| NPM[Nginx Proxy Manager<br/>HTTPS]
    NPM --> Django[Django + DRF<br/>gunicorn 1 worker x 4 threads]
    Django -->|classify, summarize, explain| OpenAI[OpenAI API<br/>gpt-6-luna, text-embedding-3-large]
    Django -->|login| Google[Google OAuth2]
    Django -->|vector search| DB[(PostgreSQL 15<br/>+ pgvector)]
    Cron[Daily cron<br/>RSS + embeddings] --> Django

    subgraph In-process
        Crawler[Article extractor<br/>trafilatura]
        NER[spaCy NER<br/>ko / en]
    end
    Django --> Crawler --> NER --> DB
    Django -->|embeddings 768d| OpenAI
```

* **Frontend:** Chrome Extension (Manifest V3) and server-rendered Django templates (Tailwind, Chart.js, force-graph; third-party scripts are version-pinned and served locally).
* **Backend:** Django REST Framework (token and session auth) for summarization, saving, reading logs, graph data, recommendations and Bridge.
* **Data:** PostgreSQL with `pgvector` (768d OpenAI `text-embedding-3-large` vectors, each tagged with the model that produced it), entities stored as JSON.

---

## Built With

| Area | Stack |
|---|---|
| Backend | Python 3.11, Django 5.2 LTS, Django REST Framework, gunicorn, whitenoise |
| Database | PostgreSQL 15 + pgvector 0.5.1 |
| AI / NLP | OpenAI `gpt-6-luna` (classification, summary, explanations), OpenAI `text-embedding-3-large` at 768 dimensions (search, graph, Bridge, recommendations), spaCy `ko_core_news_sm` / `en_core_web_sm` |
| Collection | requests, trafilatura, BeautifulSoup, feedparser |
| Frontend | Django templates, Tailwind, Chart.js, d3 + force-graph |
| Extension | Chrome Manifest V3 |
| Infrastructure | Docker Compose, Nginx Proxy Manager, AWS Lightsail, GitHub Actions |

---

## Engineering

What keeps the service safe and maintainable, beyond the features:

* **Security:** server-side URL fetching is restricted to public addresses (SSRF protection), Google login checks the token audience, users can only see their own articles plus shared RSS articles, API rate limits protect the GPT budget, and the dashboard is opened with a 60-second one-time code instead of a token in the URL.
* **Embedding choice by evaluation:** six embedding models were compared on 1,200 real Korean and English articles. Each model's top-3 neighbours were pooled into 328 pairs, graded by GPT-4o, and 40 of them were checked blind (90% exact agreement). `text-embedding-3-large` (768d) beat the previous local model on top-3 precision (0.29 → 0.37, bootstrap 95% CI excludes zero) and on separating related from unrelated pairs (AUC 0.83 → 0.93). Graph and Bridge distance thresholds were re-set from the same labels. Removing the local model cut the web process from about 1 GB to under 300 MB. Script: `scripts/eval/embedding_eval.py`.
* **Tests and CI:** Django test suite against a real PostgreSQL + pgvector database, run on every push by GitHub Actions together with lint and a `healthcheck` command.
* **Operations:** daily database backups with a restore check (`scripts/backup_db.sh`, `scripts/verify_backup.sh`), a daily RSS + embedding job with a GPT cost cap (`scripts/daily_jobs.sh`), pinned dependency and image versions, and a one-command health check (`python backend/manage.py healthcheck`).

---

## Getting Started

### Prerequisites
* Docker with Docker Compose v2
* An OpenAI API key

### Installation

1. **Clone the repository**
   ```bash
   git clone https://github.com/dudghyoungho/news-node-knowledge.git
   cd news-node-knowledge
   ```

2. **Configure environment variables**
   ```bash
   cp .env.example .env
   ```
   Then edit `.env`: set `SECRET_KEY`, the database values and `OPENAI_API_KEY`. For local development set `DEBUG=True`.

3. **Run with Docker** (there is no default `docker-compose.yml`; always pass `-f`)
   ```bash
   docker compose -f docker-compose.dev.yml up -d --build
   docker compose -f docker-compose.dev.yml exec web python backend/manage.py migrate
   docker compose -f docker-compose.dev.yml exec web python backend/manage.py createsuperuser
   ```
   Open http://localhost:8000. The dashboard is at `/api/news/dashboard/`.

4. **Run the tests**
   ```bash
   docker compose -f docker-compose.dev.yml exec web python backend/manage.py test news
   ```

5. **Load the extension (developer mode)**
   ```bash
   python3 build_extension.py dev
   ```
   Open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked** and select `extension_build/dev`.

---

## Project Structure

```text
.
├── backend/
│   ├── config/                 # Django settings, URLs, WSGI
│   ├── gunicorn.conf.py
│   └── news/                   # the only Django app
│       ├── views/              # API and page views, one file per feature
│       ├── management/commands # collect_rss, vectorize_articles, healthcheck, ...
│       ├── ai_service.py       # OpenAI calls and the local embedding model
│       ├── crawler.py          # article extraction (with SSRF protection in url_safety.py)
│       ├── nlp_utils.py        # spaCy NER
│       ├── rag_service.py      # recommendations, daily review, external search
│       ├── knowledge_bridge.py # Origin / Verdict
│       ├── graph_service.py    # semantic links for the graph
│       ├── models.py           # Article, UserProfile, UserActionLog
│       ├── templates/ static/
│       └── tests.py
├── extension_src/              # Chrome extension source (+ *.template.* config files)
├── extension_tests/            # consent tests (node --test extension_tests/*.test.js)
├── dashboard_tests/            # article sheet tests (node --test dashboard_tests/*.test.js)
├── build_extension.py          # builds extension_build/{dev,prod,store}
├── scripts/                    # backup, restore, daily jobs, server setup and migration
├── docker-compose.dev.yml
├── docker-compose.prod.yml
└── .github/workflows/ci.yml
```

---

## License

No license file has been added yet, so all rights are reserved by default.

---

## Contact

**Youngho Shin** · younghoshin2001@gmail.com
<br />
**Project Link** - [https://github.com/dudghyoungho/news-node-knowledge](https://github.com/dudghyoungho/news-node-knowledge)

<p align="right">(<a href="#readme-top">back to top</a>)</p>
