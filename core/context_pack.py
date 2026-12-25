"""Pydantic models passed between the steps.

Each one is saved as JSON, so you can open the file and see what one step handed to the
next.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- #
# Static analysis
# --------------------------------------------------------------------------- #


class Route(BaseModel):
    """An HTTP route discovered from a Flask blueprint decorator."""

    method: str
    path: str
    handler: str


class Entity(BaseModel):
    """A persistent/domain entity (a dataclass or model class)."""

    name: str
    fields: list[str] = Field(default_factory=list)
    annotations: dict[str, str] = Field(default_factory=dict)  # field -> python type


class FunctionInfo(BaseModel):
    name: str
    args: list[str] = Field(default_factory=list)
    calls: list[str] = Field(default_factory=list)
    is_public: bool = True


class ClassInfo(BaseModel):
    name: str
    bases: list[str] = Field(default_factory=list)
    methods: list[str] = Field(default_factory=list)


class Dependency(BaseModel):
    """A dependency from this module on another internal module."""

    target: str
    kind: Literal["import", "call", "attr"] = "import"
    weight: int = 1


class ContextPack(BaseModel):
    """What is known about one module.

    ``responsibility`` is written by the LLM (or mock). Everything else comes from
    static analysis.
    """

    module: str
    path: str
    loc: int = 0
    url_prefix: str | None = None

    imports_internal: list[Dependency] = Field(default_factory=list)
    imports_external: list[str] = Field(default_factory=list)

    functions: list[FunctionInfo] = Field(default_factory=list)
    classes: list[ClassInfo] = Field(default_factory=list)
    routes: list[Route] = Field(default_factory=list)
    entities: list[Entity] = Field(default_factory=list)

    keywords: list[str] = Field(default_factory=list)
    public_interface: list[str] = Field(default_factory=list)

    # LLM-enriched fields
    responsibility: str = ""
    suggested_domain: str = ""

    def fan_out(self) -> list[str]:
        return [d.target for d in self.imports_internal]


class DependencyEdge(BaseModel):
    source: str
    target: str
    weight: int = 1
    kinds: list[str] = Field(default_factory=list)


class GraphArtifact(BaseModel):
    """The dependency graph as plain nodes and weighted edges."""

    nodes: list[str]
    edges: list[DependencyEdge]

    def edge_count(self) -> int:
        return len(self.edges)


class RepoAnalysis(BaseModel):
    """Result of static analysis: the context packs plus the dependency graph."""

    root: str
    packs: list[ContextPack]
    graph: GraphArtifact
    llm_mode: str = "mock"
    model: str = ""

    def pack_by_module(self) -> dict[str, ContextPack]:
        return {p.module: p for p in self.packs}


# --------------------------------------------------------------------------- #
# Decomposition
# --------------------------------------------------------------------------- #


class ServiceProposal(BaseModel):
    """A proposed microservice: a named cluster of modules."""

    name: str
    modules: list[str]
    description: str = ""
    rationale: str = ""
    kind: Literal["microservice", "shared-kernel"] = "microservice"


class Decomposition(BaseModel):
    """Output of the decomposition. The raw clusters and the refined services are kept
    separate so they can be compared.
    """

    algorithmic_clusters: list[list[str]]
    algorithmic_modularity: float = 0.0
    services: list[ServiceProposal]
    method: str = "greedy-modularity + llm-refine"
    llm_mode: str = "mock"
    model: str = ""

    def assignment(self) -> dict[str, str]:
        """module -> service-name mapping from the refined services."""
        out: dict[str, str] = {}
        for svc in self.services:
            for m in svc.modules:
                out[m] = svc.name
        return out


class ApprovedDecomposition(BaseModel):
    """What the reviewer approves; gates code generation."""

    approved: bool = False
    approved_by: str = ""
    services: list[ServiceProposal]
    extraction_target: str = ""
    notes: str = ""

    def assignment(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for svc in self.services:
            for m in svc.modules:
                out[m] = svc.name
        return out
