# mono2micro

mono2micro helps split a monolith into microservices. It proposes service
boundaries, scores them against a known correct split, waits for a person to
review and approve them, and then generates a runnable strangler-fig setup: the
extracted service plus a gateway in front of the old monolith.

By default it runs offline with a mock LLM that always gives the same output. Add
an Anthropic key and the same pipeline uses a real model. I didn't use an agent
framework. A small orchestrator runs six agents one after another, and each step
saves its output to a file you can open.

## Running it

```bash
make install          # create .venv and install deps (once)
make all              # everything from analysis to codegen, with the mock LLM
make test             # 65 tests, fully offline
make demo             # requests through the gateway (Docker if available)
```

To review the proposal in the browser instead of running `make approve`:

```bash
make analyze decompose
make review           # Streamlit: reassign, rename, approve
make generate demo
```

None of this needs an API key. To use a real LLM:

```bash
export LLM_MODE=real ANTHROPIC_API_KEY=sk-... ANTHROPIC_MODEL=claude-sonnet-5
make decompose
```

## Architecture

```mermaid
flowchart TB
    subgraph Input
        M[monolith/<br/>Flask e-commerce app]
        GT[eval/ground_truth.json<br/>reference labels]
    end

    subgraph Orchestrator["agents/orchestrator.py"]
        direction TB
        RA[repo_analyzer<br/>AST static analysis]
        DE[decomposition<br/>graph clustering + LLM refine]
        MT[core/metrics<br/>evaluation]
        CA[contract_agent<br/>OpenAPI 3.1]
        CG[codegen_agent<br/>FastAPI service]
        RT[routing_agent<br/>strangler gateway]
        CT[contract_test_agent<br/>schema-conformance tests]
    end

    LLM[llm_client<br/>Anthropic or mock]
    HITL[review_ui/app.py<br/>Streamlit review]

    M --> RA --> DE --> MT
    DE --> CA
    RA -. context packs .-> LLM
    DE -. refine/name .-> LLM
    MT --> HITL
    DE --> HITL
    HITL -- approved --> CG
    CA --> CG --> RT --> CT
    GT --> MT

    CT --> OUT[generated/<br/>services · gateway · tests · contracts]
```

Every arrow is a JSON, YAML or Markdown file on disk. In order, a full run looks
like this:

```mermaid
sequenceDiagram
    autonumber
    actor Dev
    participant O as Orchestrator
    participant RA as repo_analyzer
    participant DE as decomposition
    participant MT as metrics
    participant UI as Streamlit review
    participant CG as codegen

    Dev->>O: make analyze
    O->>RA: parse monolith (ast)
    RA-->>O: context_packs.json + dep_graph.json
    Dev->>O: make decompose
    O->>DE: cluster (IDF + hub-aware) + LLM refine
    DE-->>O: decomposition.json (algorithmic and refined)
    O->>MT: score vs ground truth
    MT-->>O: metrics.json + report.md
    Dev->>UI: make review
    UI->>UI: reassign / rename / inspect graph + metrics
    UI-->>O: approved_decomposition.json
    Dev->>O: make generate
    O->>CG: emit service + gateway + contract tests
    CG-->>Dev: generated/
```

## The sample monolith

A Flask e-commerce app with 14 modules: 6 bounded contexts plus a shared kernel.
Modules import across contexts, so splitting it isn't trivial.

| Context | Modules |
|---|---|
| Platform (shared kernel) | `app`, `config`, `db`, `models` |
| Users/Auth | `auth`, `users` |
| Catalog | `discovery`, `rating` |
| Inventory | `inventory` |
| Orders | `orders`, `basket`, `logistics` |
| Payments | `payments` |
| Notifications | `notifications` |

`orders.checkout()` imports Catalog, Inventory, Payments, Users and
Notifications. Clustering on the graph alone therefore merges these contexts, and
the content of each module is needed to separate them again.

A few modules are hard on purpose. `discovery`, `rating` and `basket` don't
say in their names which domain they belong to, so the tool has to go by what the
code does. `logistics` sits between two contexts: it is part of the order
lifecycle, but its code moves warehouse stock. The correct labels are in
`eval/ground_truth.json`, with notes on these cases under `realism_notes`.

## Dependency analysis

`agents/repo_analyzer.py` parses each module and saves a context pack with its
imports (internal and external), functions, classes, Flask routes and entities.
`core/graph.py` builds a weighted directed graph from the internal imports. Nearly
every module imports the shared kernel, so those edges get a lower weight (IDF),
and the composition root and shared kernel are found from how many modules they
import or are imported by.

## Decomposition and evaluation

```mermaid
flowchart LR
    P[context packs] --> G[dependency graph<br/>networkx]
    G --> IDF[IDF edge weighting]
    G --> HUB[hub detection]
    IDF --> CD[greedy-modularity communities<br/>resolution search]
    HUB --> CD
    CD --> ALGO[[algorithmic clusters]]
    ALGO --> REF[LLM / mock refine]
    P --> REF
    REF --> SVC[[named bounded contexts]]
    ALGO -. scored .-> EVAL[metrics harness]
    SVC -. scored .-> EVAL
```

The clusters from the graph and the services after LLM refinement are saved and
scored separately, so you can see how much each step contributes.

`core/metrics.py` implements the metrics from scratch instead of calling sklearn or
scipy, and the unit tests check them against values worked out by hand. There are
three groups:

- Clustering agreement, with no label matching: Adjusted Rand Index, Rand Index,
  pairwise precision/recall/F1, NMI, homogeneity, completeness, V-measure.
- Per-service precision/recall/F1, after matching each predicted service to a
  ground-truth one with the Hungarian algorithm.
- Graph structure: Newman modularity, cohesion, afferent and efferent coupling,
  instability `I = Ce/(Ca+Ce)`, inter-service cut ratio.

### Results

With the mock LLM. `make eval` gives the same numbers:

| Partition | Services | ARI | NMI | Macro-F1 | Modularity Q | Cut ratio |
|---|---|---|---|---|---|---|
| refined (proposed) | 7 | 0.839 | 0.936 | 0.924 | −0.097 | 0.818 |
| algorithmic (graph only) | 4 | 0.169 | 0.582 | 0.403 | −0.041 | 0.709 |
| louvain | 2 | −0.050 | 0.208 | 0.121 | 0.107 | 0.315 |
| random (mean of 50) | 6 | 0.021 ± 0.112 | 0.583 | 0.460 | −0.082 | 0.835 |
| single service | 1 | 0.000 | 0.000 | 0.063 | 0.000 | 0.000 |
| per module | 14 | 0.000 | 0.814 | 0.748 | −0.103 | 1.000 |
| ground truth | 7 | 1.000 | 1.000 | 1.000 | −0.121 | 0.836 |

The graph alone reaches ARI 0.169. It finds too few services, because the contexts
really do depend on each other. Refining the clusters by module content raises it
to 0.839 (+0.67).

13 of 14 modules end up in the right service, including `discovery`, `rating` and
`basket`. The one mistake is `logistics`, which lands in Inventory instead of
Orders. That is why Orders has an F1 of 0.80 (lower recall) and Inventory 0.67
(lower precision), while every other service scores 1.00. I did not change the
ground-truth labels to raise the score.

For comparison, 50 random partitions average an ARI of 0.021 ± 0.112, and
maximising modularity gives −0.050, so 0.839 is well above chance. I use ARI as
the main metric because NMI favours many small services: putting every module in
its own service scores NMI 0.814 but ARI 0.000.

Modularity turned out to be a poor target here. The correct split itself scores
Q = −0.121, because the shared kernel is connected to everything, so maximising Q
moves away from the right answer. The coupling numbers do match what you'd expect:
Orders is the least stable service (it depends on almost everything) and Platform
the most stable (almost everything depends on it).

## Review step

`streamlit run review_ui/app.py` shows the main metrics and the dependency graph,
coloured by proposed service, with dashed edges between services. You can move
modules to another service, rename services or add new ones. Approving writes
`eval/approved_decomposition.json`.

`make generate` won't run until that file exists and is approved. `make approve`
writes the same file from the command line, and `make all` uses it.

## Service extraction

Once Orders is approved, three agents turn its contract into source code:

```
generated/
  contracts/Orders.yaml            OpenAPI 3.1, typed schemas from entity annotations
  services/orders/{main,models}.py FastAPI skeleton: pydantic models,
                                   stub handlers, /health, X-Served-By header
  gateway/{routing,main}.py        gateway + routes.yaml route table
  tests/test_orders_contract.py    pytest: status + JSON-Schema conformance
```

```mermaid
flowchart LR
    C[client] --> GW[gateway :8080<br/>generated/gateway]
    GW -->|/orders, /cart| NEW[orders-service :8000<br/>generated FastAPI]
    GW -->|everything else| OLD[monolith :8000<br/>Flask, unchanged]
```

Requests for `/orders` and `/cart` go to the new service, and everything else goes
to the monolith. The gateway adds `X-Gateway-Backend` and `X-Served-By` headers, so
you can see where each request went.

`docker/` holds `Dockerfile.{monolith,service,gateway}`, `docker-compose.yml`
and a `.dockerignore`. With Docker available:

```bash
make generate
docker compose -f docker/docker-compose.yml up --build
curl -i localhost:8080/orders/1          # X-Gateway-Backend: orders-service
curl -i localhost:8080/catalog/products  # X-Gateway-Backend: monolith
docker compose -f docker/docker-compose.yml down
```

`make verify-runtime` checks the same thing without Docker. It starts the monolith,
the service and the gateway on localhost with the commands from the Dockerfiles,
sends real HTTP requests through the gateway, and checks that `/orders/*` reaches
the new service and other paths reach the monolith. Without Docker, `make demo`
runs this check, and falls back to an in-process demo if it can't use the ports.

## Layout

```
mono2micro/
  monolith/            sample Flask monolith
  agents/              orchestrator, six agents, llm_client
  core/                context_pack (pydantic) · graph · metrics
  review_ui/           Streamlit review app + review_logic
  generated/           output: services, gateway, contracts, tests, JSON files
  eval/                ground_truth.json · metrics.json · report.md
  docker/              Dockerfiles + docker-compose.yml
  tests/               unit tests and the end-to-end gateway test
  scripts/             demo.sh · local_demo.py · verify_runtime.sh
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `LLM_MODE` | `mock` | `mock` (offline) or `real` (Anthropic) |
| `ANTHROPIC_MODEL` | `claude-sonnet-5` | model id, read from env |
| `ANTHROPIC_API_KEY` | none | required only for `real` mode |
| `MONOLITH_URL` / `ORDERS_URL` | docker DNS | gateway backend URLs |

See `.env.example`.

## Design decisions

- **No agent framework.** The orchestrator is about 220 lines, and each command is a
  plain method that reads and writes JSON. LangChain or CrewAI would add
  control flow that I'd then have to explain.
- **Graph and refined results are scored separately.** One combined number would
  hide that the graph alone only gets to ARI 0.169 on this monolith.
- **Metrics written from scratch.** sklearn has most of them, but the evaluation
  depends on these numbers, so they are written out and tested. The same goes for the
  Hungarian matching.
- **Mock LLM by default.** The mock counts domain keywords in each module. Anyone can
  run the pipeline and get the same result without a key, but it is weaker than a
  real model on ambiguous modules.
- **Generated source code.** The service could be served straight from the OpenAPI
  file, but after a migration a team needs code it can read and edit.

## Limitations

- The sample monolith is made up and cleanly organised, and the mock only matches
  keywords, so these scores are optimistic. A real codebase with badly named
  modules would score lower.
- The analysis only sees imports and syntax. It misses dynamic dispatch, runtime
  dependency injection, reflection, and calls made through strings or config.
- The generated handlers are stubs that return example data. They have the right
  shape but no business logic or database.
- Splitting the shared database is the hardest part of a real migration, and this
  project doesn't do it. It finds the shared kernel but doesn't split it.

## Future work

- Run it with a real LLM on several open-source monoliths and report the spread of
  ARI and F1.
- Add call-graph and data-flow edges, and use git history to see which files change
  together.
- Learn the clustering resolution and hub thresholds instead of searching a grid.
- Plan the database split too (tables per service, anti-corruption layers), with
  saga/outbox code for transactions that cross services.
- Compare the extracted service with recorded monolith traffic, not only with the
  schema.
- Run the pipeline in CI and fail a PR that lowers ARI or F1.

## Tests

```bash
make test        # 65 tests, ~1s, offline
```

They cover the analyzer, the graph, the metrics (against values worked out by hand),
the decomposition, the OpenAPI specs, the LLM client in both modes, checkout in the
monolith, the review and approval step, the generated contract tests, and requests
going through the gateway.
