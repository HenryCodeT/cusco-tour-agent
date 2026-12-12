# Cusco Tours Agent — RAG agent on Amazon Bedrock AgentCore

A minimal, end-to-end **Retrieval-Augmented Generation (RAG) agent** for a **fictional** tour agency in Cusco, Peru.

- The agent runs on **Amazon Bedrock AgentCore Runtime**.
- It retrieves from an **Amazon Bedrock Knowledge Base**: documents live in **Amazon S3** and their embeddings in **Amazon S3 Vectors**.
- It generates grounded answers with **Claude on Amazon Bedrock**.
- Every answer comes back with the **source documents** it used.

> All data in `docs/` is fictional: the company, prices and schedules are made up. This repository is a technical demo.

---

## Table of contents
1. [What it does](#what-it-does)
2. [Architecture](#architecture)
3. [How a question is answered (request flow)](#how-a-question-is-answered-request-flow)
4. [How documents become searchable (ingestion flow)](#how-documents-become-searchable-ingestion-flow)
5. [Components explained](#components-explained)
6. [Code walkthrough](#code-walkthrough)
7. [Design decisions](#design-decisions)
8. [Project structure](#project-structure)
9. [Deploy step by step](#deploy-step-by-step)
10. [Try it](#try-it)
11. [Security](#security)
12. [Cost](#cost)
13. [Limitations and next steps](#limitations-and-next-steps)

---

## What it does

You ask a question in natural language, in Spanish or English:

```json
{ "prompt": "Si cancelo 10 días antes, ¿me devuelven el adelanto?" }
```

The agent finds the relevant passages in the agency's documents and asks Claude to answer **using only those passages**. It then returns the answer, the documents it used and a session id for follow-up questions:

```json
{
  "answer": "Sí, pero solo el 50% del adelanto: las cancelaciones entre 15 y 3 días antes del tour reciben un reembolso del 50%...",
  "sources": ["s3://<your-bucket>/docs/04-politicas-reserva.md"],
  "session_id": "1a2b3c..."
}
```

If the documents don't contain the answer, the model is grounded on the retrieved passages and should say it doesn't know instead of making something up.

---

## Architecture

```mermaid
flowchart LR
    U[Client<br/>agentcore CLI / app] -->|"invoke (IAM-authenticated)"| R

    subgraph AWS["AWS account (one region, e.g. us-east-1)"]
        R["AgentCore Runtime<br/>agent.py (container)"]
        KB["Bedrock Knowledge Base<br/>RetrieveAndGenerate"]
        V[("S3 Vectors<br/>embeddings index")]
        S3[("S3 bucket<br/>docs/*.md")]
        E["Titan Text Embeddings V2<br/>(Bedrock)"]
        C["Claude Haiku<br/>(Bedrock)"]
        CW["CloudWatch<br/>logs and traces"]

        R -->|"1. question"| KB
        KB -->|"2. embed question"| E
        KB -->|"3. similarity search"| V
        KB -->|"4. prompt + top passages"| C
        C -->|"5. grounded answer"| KB
        KB -->|"6. answer + citations"| R
        R -.-> CW

        S3 -. "sync (ingestion)" .-> KB
        KB -. "chunks to vectors" .-> E
        E -. "store" .-> V
    end

    R -->|"answer + sources + session_id"| U
```

Plain-text version:

```
                         ┌──────────────────────────── AWS ────────────────────────────┐
 client ── invoke ──►    │  AgentCore Runtime (agent.py)                               │
 (IAM auth)              │        │ RetrieveAndGenerate                                │
                         │        ▼                                                    │
                         │  Bedrock Knowledge Base ──► Titan Embeddings (embed query)  │
                         │        │          └──────► S3 Vectors (similarity search)   │
                         │        ▼                                                    │
                         │  Claude on Bedrock (prompt + retrieved passages)            │
                         │        │                                                    │
 client ◄── answer ──────│◄───────┘  answer + citations + session id                   │
          + sources      │                                                             │
                         │  S3 docs/*.md ──sync──► chunk ─► embed ─► S3 Vectors        │
                         └─────────────────────────────────────────────────────────────┘
```

There are **two flows**:
- **Ingestion** runs once, and again whenever the documents change.
- **Request** runs on every question.

---

## How a question is answered (request flow)

1. **Invoke:** the client (the `agentcore` CLI, or later a web app) calls the agent's AgentCore Runtime endpoint with `{"prompt": "..."}`. The call is signed with AWS credentials, so the endpoint is not public.
2. **Runtime:** AgentCore Runtime routes the request to an isolated session running the `agent.py` container and calls the `invoke()` entrypoint.
3. **RetrieveAndGenerate:** `invoke()` makes a single Bedrock call, `retrieve_and_generate`, passing the question, the Knowledge Base ID and the Claude model ARN.
4. **Retrieve:** the Knowledge Base embeds the question with Titan Text Embeddings V2 and runs a vector similarity search in S3 Vectors. It gets back the most relevant chunks of the documents.
5. **Generate:** the Knowledge Base builds a prompt from the question plus the retrieved chunks and sends it to Claude Haiku. Claude writes an answer grounded on those chunks.
6. **Citations:** Bedrock returns the answer, the citations (which chunk, from which S3 file, supports which part of the answer) and a `sessionId`.
7. **Response:** `invoke()` turns the citations into a deduplicated list of S3 URIs and returns `answer`, `sources` and `session_id`.
8. **Follow-ups:** if the client sends `session_id` back with the next question, Bedrock keeps the conversation context. For example, "¿Y para Machu Picchu?" is understood as a follow-up to the cancellation question.

## How documents become searchable (ingestion flow)

1. **Upload:** the Markdown files in `docs/` are copied to an S3 bucket.
2. **Sync:** you click Sync on the Knowledge Base data source (or call `StartIngestionJob`).
3. **Chunk:** Bedrock splits each document into chunks. This demo uses the default chunking strategy.
4. **Embed:** each chunk is turned into a vector with Titan Text Embeddings V2.
5. **Store:** the vectors and their metadata, including the source S3 URI, are written to the S3 Vectors index.
6. Re-run Sync whenever you add or change documents. Only changed files are re-processed.

---

## Components explained

| Component | What it is | Role in this project |
|---|---|---|
| **Amazon Bedrock** | AWS's managed service to use foundation models (Claude, Llama, Titan…) through an API, paying per token. No subscription, no servers. | Hosts Claude (generation) and Titan (embeddings). |
| **Claude Haiku (on Bedrock)** | Anthropic's fast, low-cost Claude model, served by AWS. | Writes the final answer from the retrieved passages. |
| **Titan Text Embeddings V2** | Amazon's embedding model: it turns text into vectors that capture meaning. | Embeds the document chunks (at sync time) and each question (at query time). |
| **Bedrock Knowledge Base** | Managed RAG: it handles chunking, embedding, vector storage, retrieval and prompt assembly. | The whole retrieve-then-generate pipeline, behind a single API call. |
| **Amazon S3** | Object storage. | Holds the source documents (`docs/*.md`). |
| **Amazon S3 Vectors** | Vector storage and similarity search inside S3, pay-per-use. | The vector database behind the Knowledge Base. |
| **AgentCore Runtime** | Serverless hosting for AI agents. You give it your code; it packages it in a container, gives each session an isolated environment and exposes an authenticated endpoint. It charges for the processing time used. | Runs `agent.py` and exposes it as an endpoint. |
| **AgentCore starter toolkit** (`agentcore` CLI) | Command-line tool to configure, deploy, invoke and remove AgentCore agents. | `configure`, `launch`, `invoke`, `destroy`. |
| **IAM** | AWS permissions. | The runtime's execution role may call only the Knowledge Base and the model (`iam-policy.json`). |
| **CloudWatch** | Logs and metrics. | Logs and traces of each invocation, for debugging. |

**In one sentence:** Bedrock provides the **models and the RAG**; AgentCore is **where the agent that uses them runs**.

---

## Code walkthrough

`agent.py` has about 50 lines and four parts:

```python
app = BedrockAgentCoreApp()                       # 1. AgentCore app: wraps the code as an HTTP service
kb_client = boto3.client("bedrock-agent-runtime") #    client for Knowledge Base queries
KB_ID, MODEL_ARN = os.environ[...]                #    configuration comes from environment variables

def sources_from(citations): ...                  # 2. citations -> unique list of S3 URIs

@app.entrypoint                                   # 3. what AgentCore calls on every invocation
def invoke(payload):
    question = payload["prompt"]
    response = kb_client.retrieve_and_generate(   #    retrieve + generate in a single call
        input={"text": question},
        retrieveAndGenerateConfiguration={"type": "KNOWLEDGE_BASE",
            "knowledgeBaseConfiguration": {"knowledgeBaseId": KB_ID, "modelArn": MODEL_ARN}},
        sessionId=payload.get("session_id"))      #    optional, for follow-up questions
    return {"answer": ..., "sources": ..., "session_id": ...}

if __name__ == "__main__":
    app.run()                                     # 4. local server on :8080/invocations for testing
```

- **`BedrockAgentCoreApp`** comes from the AgentCore SDK. It serves the `/invocations` endpoint that AgentCore Runtime calls. It also serves `/ping`, which Runtime uses as a health check. The same code runs locally and in the cloud.
- **No IDs are hard-coded:** `KB_ID`, `MODEL_ARN` and `AWS_REGION` are environment variables, so the repository holds no account-specific values.
- **Empty input** returns a helpful error instead of calling the model.

---

## Design decisions

| Decision | Why | Trade-off |
|---|---|---|
| **Managed `RetrieveAndGenerate` instead of a custom RAG pipeline** | The smallest possible code. Chunking, embedding, retrieval, prompting and citations are handled by Bedrock. | Less control over chunking, re-ranking and the prompt. See *next steps*. |
| **S3 Vectors as the vector store** | Pay-per-use with no monthly minimum, which suits a demo that is idle most of the time. | Fewer search features than OpenSearch. OpenSearch Serverless was avoided because it has a monthly minimum cost. |
| **AgentCore Runtime instead of Lambda or a server** | Built for agents: isolated sessions, long-running requests, authenticated endpoint, any framework, pay per processing time. Deployed with one command. | A newer service, so check the toolkit flags with `agentcore --help`. |
| **Claude Haiku** | Lowest cost and latency; it's enough for FAQ-style answers. | For complex multi-step reasoning, swap `MODEL_ARN` for a larger Claude model. |
| **No agent framework (yet)** | One retrieval tool doesn't need LangGraph or Strands; plain Python keeps it readable. | Multi-tool behaviour (for example, booking) would add a framework. AgentCore Runtime accepts any framework. |
| **Return the sources** | Lets the user check every answer against the original document, the core value of RAG. | — |
| **Configuration via environment variables** | No secrets or account IDs in git. The same code runs locally and in AWS. | — |

---

## Project structure

```
cusco-tours-agent/
├── agent.py            # the agent (AgentCore entrypoint + Knowledge Base query)
├── requirements.txt    # bedrock-agentcore, boto3
├── iam-policy.json     # minimum permissions for the runtime's execution role
├── .env.example        # environment variables for local runs (copy to .env)
├── .gitignore          # ignores .env, venv, AgentCore local config
├── docs/               # knowledge base content (fictional)
│   ├── 00-about.md
│   ├── 01-machu-picchu.md
│   ├── 02-valle-sagrado.md
│   ├── 03-montana-colores.md
│   ├── 04-politicas-reserva.md
│   └── 05-preguntas-frecuentes.md
├── LICENSE             # MIT
└── README.md
```

---

## Deploy step by step

**Prerequisites:**
- An AWS account and the AWS CLI configured (`aws configure`).
- Python 3.10+.
- Access to a Claude model in Amazon Bedrock.
- A region where **Bedrock, Claude, Knowledge Bases with S3 Vectors and AgentCore** are all available, for example `us-east-1`. Check the AWS docs.

**First of all, create an AWS Budgets alert** (for example USD 5).

### 1. Upload the documents
```bash
aws s3 mb s3://<your-bucket>
aws s3 cp docs/ s3://<your-bucket>/docs/ --recursive
```

### 2. Create the Knowledge Base
In the Bedrock console, go to **Knowledge Bases** → **Create**, and choose a knowledge base with a vector store.
- **Data source:** Amazon S3, `s3://<your-bucket>/docs/`.
- **Embeddings model:** Titan Text Embeddings V2.
- **Vector store:** **Amazon S3 Vectors** (quick-create a new vector store).
- Create it, then click **Sync** on the data source.
- Copy the **Knowledge Base ID**.

### 3. Choose the model ARN
In the Bedrock console, find a Claude Haiku model you have access to and copy its ARN. Use the foundation-model ARN, or the **inference-profile** ARN if your region requires cross-region inference.

### 4. Run locally (optional, recommended)
This step uses Bedrock from your machine; AgentCore comes in step 5.
```bash
python -m venv .venv
source .venv/bin/activate                 # Windows: .venv\Scripts\activate
pip install -r requirements.txt bedrock-agentcore-starter-toolkit
cp .env.example .env                      # fill in KB_ID, MODEL_ARN, AWS_REGION
export $(cat .env | xargs)                # Windows PowerShell: set each $env:KB_ID="..."
python agent.py
```
In another terminal:
```bash
curl -X POST http://localhost:8080/invocations \
     -H "Content-Type: application/json" \
     -d '{"prompt": "¿Cuánto cuesta el tour a Machu Picchu y qué incluye?"}'
```

### 5. Deploy to AgentCore Runtime
```bash
agentcore configure -e agent.py
agentcore launch --env KB_ID=<kb-id> --env MODEL_ARN=<model-arn> --env AWS_REGION=us-east-1
```
`configure` detects `requirements.txt` and creates the deployment config. `launch` builds the container, pushes it and creates the runtime and its execution role.
**Permissions:** if the first invocation fails with *AccessDenied*, attach the statements in `iam-policy.json` to that execution role in the IAM console.

### 6. Invoke
```bash
agentcore invoke '{"prompt": "¿Cuál es la política de cancelación?"}'
```

> The toolkit evolves quickly. If a flag differs, check `agentcore --help` and `agentcore launch --help`.

---

## Try it

| Question | Expected behaviour |
|---|---|
| ¿Cuánto cuesta el tour a Machu Picchu y qué incluye? | USD 320 per adult, with what it includes. Source: `01-machu-picchu.md` |
| ¿El Valle Sagrado incluye el Boleto Turístico? | No, it costs about USD 40 extra. Source: `02-valle-sagrado.md` |
| ¿Puedo llevar a mi hijo de 6 años a la Montaña de Colores? | Not recommended for children under 8. Source: `03-montana-colores.md` |
| Si cancelo 10 días antes, ¿me devuelven el adelanto? | 50% of the deposit. Source: `04-politicas-reserva.md` |
| ¿Hay descuento para estudiantes en Machu Picchu? | No: the 10% student discount doesn't apply to Machu Picchu. Source: `05-preguntas-frecuentes.md` |
| ¿Tienen tours a Arequipa? | Should say it has no information about that (not in the documents). |

Follow-up example: send the `session_id` from the previous answer back with the next question:
```bash
agentcore invoke '{"prompt": "¿Y si es el tour a Machu Picchu?", "session_id": "<id>"}'
```

---

## Security
- **Not public:** the AgentCore Runtime endpoint requires AWS credentials (IAM/SigV4), so nobody can invoke it without them.
- **Least privilege:** the execution role only needs to query the Knowledge Base and invoke the model (`iam-policy.json`). In production, restrict `Resource` to the specific Knowledge Base and model ARNs instead of `*`.
- **No secrets in git:** use `.env` locally (it's in `.gitignore`). Copy `.env.example` to start.
- **Isolated sessions:** AgentCore runs each session in its own environment.
- **If you add a public web UI later:** put it behind an API that authenticates users and rate-limits requests. Never put AWS keys in front-end code.

## Cost
Everything is **pay-per-use**; there is no subscription:
- Claude tokens: input (question plus retrieved passages) and output (answer).
- Embedding tokens: when you sync the documents, and once per question.
- AgentCore Runtime: processing time while a request is being handled.
- S3 and S3 Vectors: storage and queries. With a few small documents this is cents.
- CloudWatch logs: set a short retention, for example 7 days.

An idle deployment should cost only cents per month. Check the current prices for your region on the AWS pricing pages, and keep the budget alert on.

**To remove everything:**
1. Run `agentcore destroy`, or delete the runtime in the AgentCore console.
2. Delete the Knowledge Base, then the S3 Vectors bucket/index.
3. Delete the S3 bucket.

## Limitations and next steps
- **Evaluation:** add a small test set (questions plus expected facts) and a script that scores the answers, to catch regressions when documents or models change.
- **Custom RAG:** call `retrieve` and build the prompt yourself, to control chunk size, metadata filters and re-ranking.
- **Tools:** add a `check_availability` tool behind **AgentCore Gateway** (Lambda), using an agent framework such as LangGraph or Strands.
- **Memory:** use **AgentCore Memory** to remember user preferences across sessions.
- **Observability:** enable AgentCore observability dashboards to trace each step.
- **Web UI:** a small Next.js page (e.g. on Vercel) calling an authenticated, rate-limited API that invokes the runtime.
- **Infrastructure as code:** define the bucket, Knowledge Base and permissions with AWS CDK.

## License
MIT. See `LICENSE`.
