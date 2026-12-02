<p align="center">
  <img src="docs/banner.svg" alt="Dossier" width="100%">
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12-AB92BF?style=flat-square&labelColor=1B1623&logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-API-AB92BF?style=flat-square&labelColor=1B1623&logo=fastapi&logoColor=white">
  <img alt="Celery" src="https://img.shields.io/badge/Celery-workers-AB92BF?style=flat-square&labelColor=1B1623&logo=celery&logoColor=white">
  <img alt="Redis" src="https://img.shields.io/badge/Redis-queue_and_cache-AB92BF?style=flat-square&labelColor=1B1623&logo=redis&logoColor=white">
  <img alt="ChromaDB" src="https://img.shields.io/badge/ChromaDB-vectors-AB92BF?style=flat-square&labelColor=1B1623">
  <img alt="React" src="https://img.shields.io/badge/React-Vite-AB92BF?style=flat-square&labelColor=1B1623&logo=react&logoColor=white">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-Compose-AB92BF?style=flat-square&labelColor=1B1623&logo=docker&logoColor=white">
  <img alt="Kubernetes" src="https://img.shields.io/badge/Kubernetes-kind-AB92BF?style=flat-square&labelColor=1B1623&logo=kubernetes&logoColor=white">
</p>

<p align="center">
  <b>Paste company and internship links. Ask questions. Get answers grounded in the real pages.</b>
</p>

## Overview

Dossier is a retrieval-augmented research agent for internship hunting. It indexes the pages you give it, then answers questions using only that content, and says so when the answer is not there.

| Index | Ask | Grounded |
| --- | --- | --- |
| Paste several links at once and watch each one finish live | One conversation per link, with markdown answers and follow-ups | Answers use only the scraped text, or state that they could not find it |

## Demo

[Watch the demo](docs/demo.mp4)

## Architecture

```mermaid
flowchart LR
    UI[React frontend]
    API[FastAPI]
    Q[(Redis)]
    W[Celery workers]
    PW[Playwright Chromium]
    DB[(ChromaDB)]
    LLM[Groq]

    UI -->|POST /index| API
    API -->|queue job| Q
    Q --> W
    W -->|JS-heavy pages| PW
    W -->|scrape, chunk, embed| DB
    UI -->|poll /status| API
    UI -->|POST /query| API
    API -->|top 5 chunks| DB
    API -->|prompt with chunks| LLM

    classDef ui fill:#AB92BF,stroke:#1B1623,stroke-width:3px,color:#1B1623
    classDef core fill:#655A7C,stroke:#1B1623,stroke-width:3px,color:#FDF1E2
    classDef store fill:#FDF1E2,stroke:#1B1623,stroke-width:3px,color:#1B1623
    class UI,LLM ui
    class API,W,PW core
    class Q,DB store
```

## Indexing flow

```mermaid
sequenceDiagram
    participant U as Browser
    participant A as FastAPI
    participant R as Redis
    participant W as Celery worker
    participant D as ChromaDB

    U->>A: POST /index with a URL
    A->>R: indexed flag set?
    A->>D: collection exists?
    alt flag set and collection exists
        A-->>U: cached = true, no polling needed
    else new URL or missing collection
        A->>R: queue job
        A-->>U: job_id
        R->>W: deliver job
        loop every 2 seconds
            U->>A: GET /status/job_id
            A-->>U: PENDING
        end
        W->>W: fetch page, render in Chromium if JS-heavy
        W->>D: chunk, embed, replace collection
        W->>R: store SUCCESS, set indexed flag
        U->>A: GET /status/job_id
        A-->>U: SUCCESS
    end
```

## Kubernetes deployment

```mermaid
flowchart LR
    B[Browser]
    subgraph K["kind cluster, one node"]
        FS["frontend Service 30173"] --> FP[frontend pod]
        AS["api Service 30080"] --> AP[api pod]
        WP["worker pods, 1 to 3"]
        PVC[("chroma-data volume claim")]
        AP --- PVC
        WP --- PVC
    end
    R[(Upstash Redis)]
    G[Groq]

    B -->|host port 5173| FS
    B -->|host port 8000| AS
    AP -->|queue job| R
    R --> WP
    AP --> G

    classDef ui fill:#AB92BF,stroke:#1B1623,stroke-width:3px,color:#1B1623
    classDef core fill:#655A7C,stroke:#1B1623,stroke-width:3px,color:#FDF1E2
    classDef store fill:#FDF1E2,stroke:#1B1623,stroke-width:3px,color:#1B1623
    class B,G ui
    class FP,AP,WP,FS,AS core
    class PVC,R store
```

## API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/index` | Queue an indexing job, returns `job_id` (or `cached: true`) |
| POST | `/refresh` | Always queue a fresh indexing job |
| DELETE | `/index?url=` | Remove a URL's collection |
| GET | `/status/{job_id}` | PENDING, SUCCESS, or FAILURE |
| POST | `/query` | Answer a question about an indexed URL |
| POST | `/scrape` | Debug only: fetch a URL and return clean text |
| GET | `/health` | Liveness check |

## Usage

Prerequisites: Docker Desktop, a [Groq](https://console.groq.com) API key, and a free [Upstash](https://upstash.com) Redis database.

1. Clone the repository:

```
git clone https://github.com/lohorisinha/Dossier.git
cd Dossier
```

2. Create `backend/.env` with your keys. Upstash URLs must start with `rediss://` (two s's):

```
GROQ_API_KEY=your_groq_api_key
REDIS_URL=rediss://default:your_password@your_host:6379
```

3. Start everything with Docker Compose:

```
docker compose up --build
```

4. Open http://localhost:5173.

`docker compose down` stops the stack and keeps the index. Never add `-v`, it deletes the index volume.

<details>
<summary>Run on Kubernetes (kind)</summary>

```
kind create cluster --config k8s/kind-config.yaml
kubectl create secret generic dossier-secrets --from-env-file=backend/.env
kubectl apply -f k8s/configmap.yaml -f k8s/pvc.yaml -f k8s/api.yaml -f k8s/api-service.yaml -f k8s/worker.yaml -f k8s/frontend.yaml -f k8s/frontend-service.yaml
kubectl scale deployment/worker --replicas=3
```

The images are pulled from ghcr.io, where the GitHub Actions workflow in `.github/workflows/ci.yml` publishes them. The app is at http://localhost:5173.

</details>

<details>
<summary>Run natively (Python 3.12 and Node)</summary>

```
pip install -r requirements.txt
playwright install chromium
uvicorn backend.app.main:app
celery -A backend.app.celery_app worker --loglevel=info --pool=solo
cd frontend && npm install && npm run dev
```

Run each of the last three commands in its own terminal.

</details>

## Benchmarks

Test pages: one static page and two JavaScript-heavy pages, rendered through Playwright.

| What | Result |
| --- | --- |
| Native vs Docker, index time (JS-heavy page) | 27.85s vs 26.29s, no measurable overhead |
| Native vs Docker, cached query median | 0.056s vs 0.048s |
| Retrieval hits on 16 questions | 14 of 16 in both |
| Image size, compressed | backend 1.66 GB, frontend 29 MB |
| CI build, cold cache vs cached re-run | 8m47s vs 39s |
| Indexing 9 jobs, 1 worker | 137.98s median (3.91 jobs per minute) |
| Indexing 9 jobs, 3 workers | 49.57s median (10.89 jobs per minute) |
| Worker memory | 233 MiB idle, about 910 to 988 MiB under load |

Going from 1 to 3 workers gave a 2.78x speedup with 0 failed jobs over 3 runs each. Native vs Docker numbers are single runs. The scaling test indexes 3 pages three times each (`benchmark/scale_benchmark.py`).

## License

Copyright © 2026 [Lohori Sinha](https://github.com/lohorisinha). This project is [MIT](https://github.com/lohorisinha/Dossier/blob/main/LICENSE) licensed.