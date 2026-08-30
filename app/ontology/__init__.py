"""Business-object contracts for the local Ontology boundary."""

from app.ontology.bindings import BindingResolutionError, DimensionBindingResolver
from app.ontology.contracts import (
    BusinessObject,
    CampaignEndedEarlyEvent,
    CampaignObject,
    DimensionBinding,
    MetricReference,
    OntologyEvent,
    OntologyLink,
    ProductCategoryObject,
    RegionObject,
)
from app.ontology.gateway import OntologyGateway

__all__ = [
    "BindingResolutionError",
    "BusinessObject",
    "CampaignEndedEarlyEvent",
    "CampaignObject",
    "DimensionBinding",
    "DimensionBindingResolver",
    "MetricReference",
    "OntologyEvent",
    "OntologyGateway",
    "OntologyLink",
    "ProductCategoryObject",
    "RegionObject",
]
