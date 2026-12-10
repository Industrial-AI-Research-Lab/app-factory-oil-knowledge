
import logging
from collections.abc import Callable

from .config import RuntimeSettings
from .graph_csv import build_planning_csv
from .graph_mapping import map_works
from .graph_models import GraphMappingRequest, MappedGraphResult
from .graph_validation import ancestor_chain, parse_project_graph, validate_project_graph
from .reference_catalog import ReferenceCatalog, load_reference_catalog
from .typed_choice import TypedChoice, build_typed_chooser

__all__ = ("ancestor_chain", "build_planning_csv", "map_project_graph", "validate_project_graph")
logger = logging.getLogger(__name__)


def _mapping_metadata(settings: RuntimeSettings, catalog: ReferenceCatalog, chooser_from_settings: bool) -> dict:
    """Record what decided the mapping, for comparison between runs.

    A chooser injected from outside is not attributed to the configured model: its name is unknown here.
    """
    chat = settings.choice_api == "chat"
    selection_model = (settings.chat_model if chat else settings.jev_model) if chooser_from_settings else None
    return {
        "selection_model": selection_model,
        "model_identifier_is_mutable": selection_model is not None and (chat or selection_model.endswith("-latest")),
        "choice_min_confidence": settings.jev_min_confidence,
        "options_per_call": settings.jev_options_per_call,
        "catalog_id": catalog.catalog_id,
        "catalog_version": catalog.version,
    }


def map_project_graph(
    project: GraphMappingRequest | dict,
    settings: RuntimeSettings,
    *,
    catalog: ReferenceCatalog | None = None,
    chooser: TypedChoice | None = None,
    deadline: float | None = None,
    choice_post: Callable | None = None,
) -> MappedGraphResult:
    """Preserve the source graph and enrich its works; diagnostics prevent the Planning CSV.

    Without an explicit `catalog` or `chooser` they are built from the settings.
    `deadline` is a `time.monotonic()` instant; works not mapped before it go to review.
    """
    request = parse_project_graph(project)
    node_by_id, _ = validate_project_graph(request)
    logger.info(
        "[SEMANTIC_MCP][ADAPTER] op=map_project_graph works=%d nodes=%d -- start",
        len(request.works),
        len(request.hierarchy),
    )
    if catalog is None:
        catalog = load_reference_catalog(settings.normative_catalog)
    chooser_from_settings = chooser is None
    if chooser is None:
        chooser = build_typed_chooser(settings) if choice_post is None else build_typed_chooser(settings, post=choice_post)
    mapped_works, diagnostics, standards = map_works(
        request, settings, catalog, node_by_id, chooser, deadline=deadline
    )
    planning_csv = None
    if diagnostics:
        logger.warning(
            "[SEMANTIC_MCP][ADAPTER] op=map_project_graph diagnostics=%d -- Planning output blocked",
            len(diagnostics),
        )
    else:
        planning_csv = build_planning_csv(request, standards, node_by_id)
    logger.info(
        "[SEMANTIC_MCP][ADAPTER] op=map_project_graph diagnostics=%d -- finished",
        len(diagnostics),
    )
    return MappedGraphResult(
        input_graph=request.model_dump(mode="json"),
        mapping_metadata=_mapping_metadata(settings, catalog, chooser_from_settings),
        mapped_works=mapped_works,
        planning_csv=planning_csv,
        diagnostics=diagnostics,
    )
