# GDrive Data Platform — Architecture Plan

A platform that sits on top of Google Drive, automatically enriches files with
metadata, and exposes the corpus via RAG and spatial queries with real‑time
results plotted on a map.

## 1. Goals & non‑goals

**Goals**
- Treat the user's Google Drive as the system of record for files.
- Detect new/changed/deleted files automatically and (re)process them.
- Extract structured metadata: MIME, size, hashes, EXIF, GPS, language,
  entities, OCR text, transcripts, file‑type‑specific fields, and embeddings.
- Answer two query modes:
  1. **RAG** — natural‑language Q&A grounded in the user's files.
  2. **Spatial** — bbox/radius/polygon filters over geocoded files.
- Render results on a live map; new ingest results stream in without refresh.

**Non‑goals (v1)**
- Not a Drive replacement — files stay in Drive; we never rehost them.
- No multi‑tenant SaaS. Single‑user / single‑workspace deployment.
- No write‑back to Drive. Read‑only OAuth scope.

## 2. High‑level architecture

```
                 ┌───────────────────────┐
                 │   Google Drive (SoR)  │
                 └─────────┬─────────────┘
                           │ Drive API v3
                           │ + push notifications (channels)
                           ▼
        ┌──────────────────────────────────┐
        │  Ingest service (FastAPI)        │
        │  - OAuth + refresh                │
        │  - changes.list cursor            │
        │  - webhook receiver               │
        └────────┬─────────────────────────┘
                 │ enqueue {file_id, change_type}
                 ▼
        ┌──────────────────────────────────┐
        │  Job queue  (Redis + RQ/Arq      │
        │             or NATS JetStream)   │
        └────────┬─────────────────────────┘
                 │
        ┌────────▼──────────────────────────────────────┐
        │  Worker pool — extractor pipeline             │
        │   1. fetch bytes (streamed) / Drive metadata  │
        │   2. type router                              │
        │   3. extractors (see §4)                      │
        │   4. geocoder + embedder                      │
        │   5. upserts to stores                        │
        │   6. publish "file_indexed" event             │
        └────────┬──────────────────────────────────────┘
                 │
   ┌─────────────┼──────────────────────────┐
   ▼             ▼                          ▼
┌────────┐  ┌──────────────┐         ┌──────────────┐
│ Postgres│  │ Object cache │         │ Pub/Sub      │
│ +PostGIS│  │ (S3/MinIO,   │         │ (Redis       │
│ +pgvector│ │ derived only)│         │  Streams)    │
└────┬────┘  └──────────────┘         └──────┬───────┘
     │                                        │
     │ SQL / vector / spatial queries         │ SSE/WebSocket
     ▼                                        ▼
┌──────────────────────┐            ┌────────────────────┐
│ Query API (FastAPI)  │◀──────────▶│ Web UI (React +    │
│  /search /rag /geo   │            │  MapLibre + chat)  │
└──────────────────────┘            └────────────────────┘
```

Single Postgres instance with `postgis` and `pgvector` keeps the stack small
and lets one query mix full‑text, vector ANN, and spatial predicates. Promote
to a dedicated vector DB only if recall/latency demands it.

## 3. Ingest & change detection

- **Auth**: Google OAuth 2.0, `drive.readonly` + `drive.metadata.readonly`.
  Refresh tokens stored encrypted (libsodium sealed box, key from KMS/env).
- **Initial backfill**: paginate `files.list` with `fields=files(id,name,
  mimeType,modifiedTime,md5Checksum,size,parents,trashed,owners,
  imageMediaMetadata,videoMediaMetadata)`, persist a `drive_files` row per
  result, enqueue extraction jobs.
- **Incremental**: maintain a `start_page_token` from `changes.getStartPageToken`,
  then poll `changes.list` every N seconds **and** register a
  `changes.watch` push channel pointing at `/webhooks/drive`. Webhooks are
  best‑effort, so polling is the floor; the page‑token cursor is the
  source of truth.
- **Idempotency**: job key = `(file_id, md5Checksum or modifiedTime)`. Re‑runs
  short‑circuit if the content hash hasn't changed.
- **Deletes / trash**: tombstone the row, remove vectors, keep an audit trail.

## 4. Metadata extraction pipeline

Type router dispatches by MIME. Each extractor is a pure function
`bytes + drive_meta → ExtractedDoc`.

| File class           | Extractors                                                        |
| -------------------- | ----------------------------------------------------------------- |
| Images (jpg/png/heic)| EXIF (Pillow/exiftool), GPS lat/lon, capture time, camera, OCR     |
|                      | (Tesseract or Vision), CLIP embedding, optional caption (VLM)      |
| PDFs                 | text via pdfminer/pypdfium2, per‑page OCR fallback, page count,    |
|                      | extracted geo entities                                             |
| Office docs          | LibreOffice headless → PDF, then PDF path; tabular sheets parsed   |
|                      | with openpyxl/pandas                                               |
| Plain text / md      | direct read, language detect (fastText/lingua)                     |
| Audio / video        | ffprobe metadata, Whisper transcript, scene/keyframe sampling      |
| GeoJSON / KML / GPX  | parse features straight into `geometries` table                    |
| CSV / Parquet        | column profiling, geo column sniffing (lat/lon, WKT, H3)           |
| Email (eml/mbox)     | headers, body, attachments recurse                                 |

After extraction:
1. **Geocoding** — if no GPS, run NER → location entities → geocoder
   (Nominatim self‑hosted; Google Geocoding only as paid fallback). Store
   `geom geometry(Point,4326)` plus a `geocode_confidence` and `geocode_source`.
2. **Chunking** — token‑aware splitter (~800 tokens, 100 overlap), one row per
   chunk in `chunks` with `embedding vector(1024)` (Voyage/OpenAI/BGE; pin a
   single model per deployment, store `embedding_model` column to allow
   re‑embedding migrations).
3. **Summary + tags** — short Claude Haiku call per doc for title/summary/
   tags (cached on content hash).

All extractors run in containers with strict CPU/mem limits and a 5‑min wall
clock. Failures land in a dead‑letter queue with the raw error; retried with
exponential backoff up to 3 times.

## 5. Data model (Postgres)

```sql
create extension if not exists postgis;
create extension if not exists vector;

create table drive_files (
  id              text primary key,           -- Drive file id
  name            text not null,
  mime_type       text not null,
  size_bytes      bigint,
  md5             text,
  modified_time   timestamptz not null,
  trashed         boolean not null default false,
  parents         text[],
  raw             jsonb not null,             -- full Drive metadata
  indexed_at      timestamptz,
  index_status    text not null,              -- pending|ok|error|skipped
  index_error     text
);

create table documents (
  file_id         text primary key references drive_files(id) on delete cascade,
  title           text,
  summary         text,
  tags            text[],
  language        text,
  captured_at     timestamptz,                -- EXIF / doc date
  geom            geometry(Point, 4326),      -- canonical location
  geocode_source  text,
  geocode_conf    real,
  extra           jsonb                       -- type-specific fields
);
create index on documents using gist (geom);
create index on documents using gin (tags);

create table chunks (
  id              bigserial primary key,
  file_id         text references drive_files(id) on delete cascade,
  ordinal         int not null,
  text            text not null,
  embedding       vector(1024) not null,
  embedding_model text not null,
  geom            geometry(Point, 4326),      -- inherits doc geom unless
                                              -- chunk overrides
  meta            jsonb
);
create index on chunks using hnsw (embedding vector_cosine_ops);
create index on chunks using gist (geom);

create table geometries (                     -- GeoJSON/KML features
  id              bigserial primary key,
  file_id         text references drive_files(id) on delete cascade,
  geom            geometry(Geometry, 4326) not null,
  props           jsonb
);
create index on geometries using gist (geom);
```

## 6. Query API

FastAPI service, three primary endpoints:

- `POST /search` — hybrid: BM25 (`tsvector`) + vector ANN, optional spatial
  filter. Returns ranked chunks with `file_id`, snippet, geom.
- `POST /rag` — runs `/search` with the user's question, packs top‑k chunks
  into a Claude prompt (with citations preserved), streams the answer via
  SSE. Citations carry `(file_id, ordinal, geom)` so the UI can plot them.
- `GET /geo` — bbox/radius/polygon → returns clustered points (server‑side
  supercluster or `ST_ClusterDBSCAN`) plus the underlying file refs.

All endpoints support a `filter` param: tags, mime, date range, owner,
folder path, geocode confidence floor.

## 7. Real‑time channel

- Workers publish `file_indexed`, `file_failed`, `progress` to a Redis Stream
  per workspace.
- Query API exposes `GET /events` (SSE) and `WS /events` (WebSocket fallback)
  that fan‑out the stream to subscribers.
- The map subscribes on mount; new pins drop in as files finish indexing.
- During an active RAG response, the chat panel multiplexes `token` events
  (LLM stream) and `citation` events (so map highlights light up as Claude
  cites them).

## 8. Frontend

- React + Vite + TypeScript.
- Map: **MapLibre GL** with a vector basemap (Protomaps PMTiles served
  locally → no per‑tile billing). Cluster layer for documents, heatmap
  toggle, polygon‑draw tool (`@mapbox/mapbox-gl-draw`) feeding `/geo`.
- Chat panel uses Vercel AI SDK style streaming; citation chips link to
  Drive (`https://drive.google.com/file/d/<id>/view`) and pan/zoom the map.
- Right rail: file inspector with extracted metadata, a "re‑index" button,
  and a raw‑JSON view.

## 9. Deployment

- Local‑first: `docker compose up` brings Postgres+PostGIS+pgvector, Redis,
  MinIO (derived‑artifact cache), Nominatim, the API, the worker pool, and
  the web UI.
- Single‑binary fallback path with SQLite + `sqlite-vec` + Spatialite for
  ultralight installs (tradeoff: smaller corpus, no concurrent workers).
- Secrets via `.env` locally; SOPS/age‑encrypted in the repo for prod.
- Observability: OpenTelemetry traces from ingest → worker → API; Prometheus
  metrics; structured JSON logs.

## 10. Security & privacy

- OAuth tokens encrypted at rest; never logged.
- Per‑file ACL inherited from Drive — every API call re‑checks the user
  still has access (`files.get` with `fields=capabilities`) before serving
  content. Cache TTL: 5 min.
- LLM calls scrub PII patterns optionally; user can disable third‑party
  embedders and pin to a local model (BGE‑M3, Nomic).
- All extracted text/embeddings can be wiped per‑file via a "forget" action
  that cascades through `chunks`/`documents`.

## 11. Build order (suggested milestones)

1. **M1 — Skeleton**: Drive OAuth + backfill + `drive_files` table + simple
   list UI. No extraction yet.
2. **M2 — Metadata core**: extractor framework, EXIF/PDF/text/markdown,
   Postgres schema, `/search` (BM25 only).
3. **M3 — Geo**: PostGIS, GPS extraction, geocoder, MapLibre map with
   clustering, `/geo`.
4. **M4 — RAG**: chunker, embeddings, pgvector, `/rag` with streaming
   citations.
5. **M5 — Realtime**: Redis Streams, SSE, live pin drops, change‑watch
   webhook.
6. **M6 — Hardening**: dead‑letter UI, re‑index controls, OTel, auth
   tightening, Nominatim self‑host.

## 12. Open questions for the user

- Single user or shared workspace? (drives auth model + row‑level security)
- Hosted (cloud) or local‑first deployment as the primary target?
- Embedding model preference: hosted (Voyage/OpenAI) vs local (BGE‑M3)?
- Are there file types beyond §4 that matter (DICOM, shapefiles, LAS, …)?
- Budget tolerance for paid geocoding when Nominatim fails?
