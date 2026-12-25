"""Builds the dependency graph and runs community detection on it.

The graph is used twice: here to find clusters, and in ``core.metrics`` to measure
modularity, cohesion and coupling.
"""
from __future__ import annotations

import math

import networkx as nx

from core.context_pack import ContextPack, DependencyEdge, GraphArtifact


def build_digraph(packs: list[ContextPack]) -> nx.DiGraph:
    """Directed, weighted graph. An edge u -> v means u imports or uses v."""
    g = nx.DiGraph()
    for pack in packs:
        g.add_node(pack.module)
    for pack in packs:
        for dep in pack.imports_internal:
            if dep.target == pack.module:
                continue
            if g.has_edge(pack.module, dep.target):
                g[pack.module][dep.target]["weight"] += dep.weight
                g[pack.module][dep.target]["kinds"] = sorted(
                    set(g[pack.module][dep.target]["kinds"]) | {dep.kind}
                )
            else:
                g.add_edge(pack.module, dep.target, weight=dep.weight, kinds=[dep.kind])
    return g


def to_undirected_weighted(digraph: nx.DiGraph) -> nx.Graph:
    """Undirected version of the graph, with the weights of both directions added up.

    Community detection uses this one: two modules are close if either depends heavily
    on the other.
    """
    ug = nx.Graph()
    ug.add_nodes_from(digraph.nodes())
    for u, v, data in digraph.edges(data=True):
        w = data.get("weight", 1)
        if ug.has_edge(u, v):
            ug[u][v]["weight"] += w
        else:
            ug.add_edge(u, v, weight=w)
    return ug


def idf_weighted_graph(digraph: nx.DiGraph) -> nx.Graph:
    """Undirected graph with inverse-dependency-frequency weights.

    Nearly every module imports the shared kernel (``models``, ``db``), so those edges
    say little about which modules belong together, like stop words in text. Each edge
    ``u -> v`` is scaled by ``idf(v) = log(N / (1 + indeg(v)))``, so common targets
    count less.
    """
    n = digraph.number_of_nodes()
    indeg = dict(digraph.in_degree())
    ug = nx.Graph()
    ug.add_nodes_from(digraph.nodes())
    for u, v, data in digraph.edges(data=True):
        idf = math.log((n + 1) / (1 + indeg.get(v, 0))) + 0.1
        w = data.get("weight", 1) * max(idf, 0.0)
        if ug.has_edge(u, v):
            ug[u][v]["weight"] += w
        else:
            ug.add_edge(u, v, weight=w)
    return ug


def infrastructure_hubs(
    digraph: nx.DiGraph, source_frac: float = 0.6, sink_frac: float = 0.5
) -> set[str]:
    """Find the composition root and the shared-kernel modules.

    * Source hub: imports a large share of all modules and is imported by almost none,
      like an app factory. The second condition matters, because ``orders`` also imports
      many modules but is itself imported by the composition root.
    * Sink hub: imported by a large share of all modules (models, db and so on).

    Both are left out of community detection, since they would pull unrelated domains
    into one cluster, and are added back as a Platform service.
    """
    n = digraph.number_of_nodes()
    if n <= 2:
        return set()
    denom = n - 1
    hubs: set[str] = set()
    for node in digraph.nodes():
        out_frac = digraph.out_degree(node) / denom
        in_frac = digraph.in_degree(node) / denom
        if out_frac >= source_frac and digraph.in_degree(node) == 0:
            hubs.add(node)  # composition root: imports many, imported by none
        if in_frac >= sink_frac:
            hubs.add(node)  # shared kernel
    return hubs


def graph_artifact(digraph: nx.DiGraph) -> GraphArtifact:
    edges = [
        DependencyEdge(
            source=u, target=v, weight=data.get("weight", 1),
            kinds=data.get("kinds", []),
        )
        for u, v, data in digraph.edges(data=True)
    ]
    return GraphArtifact(nodes=sorted(digraph.nodes()), edges=edges)


def detect_communities(
    undirected: nx.Graph, resolution: float = 1.0
) -> list[list[str]]:
    """Greedy modularity communities (Clauset-Newman-Moore).

    Returns sorted lists of module names, largest community first. The result is the
    same on every run.
    """
    if undirected.number_of_nodes() == 0:
        return []
    if undirected.number_of_edges() == 0:
        return [[n] for n in sorted(undirected.nodes())]
    communities = nx.community.greedy_modularity_communities(
        undirected, weight="weight", resolution=resolution
    )
    result = [sorted(c) for c in communities]
    result.sort(key=lambda c: (-len(c), c))
    return result


def louvain_communities(undirected: nx.Graph, seed: int = 7) -> list[list[str]]:
    """Louvain communities, reported next to greedy for comparison."""
    if undirected.number_of_edges() == 0:
        return [[n] for n in sorted(undirected.nodes())]
    communities = nx.community.louvain_communities(
        undirected, weight="weight", seed=seed
    )
    result = [sorted(c) for c in communities]
    result.sort(key=lambda c: (-len(c), c))
    return result


def modularity(undirected: nx.Graph, communities: list[list[str]]) -> float:
    """Newman modularity Q of a partition on the weighted graph."""
    if undirected.number_of_edges() == 0 or not communities:
        return 0.0
    return float(
        nx.community.modularity(
            undirected, [set(c) for c in communities], weight="weight"
        )
    )
