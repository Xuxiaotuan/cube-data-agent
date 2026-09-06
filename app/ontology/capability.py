from __future__ import annotations

from datetime import date

from app.auth import Principal
from app.ontology.contracts import ObjectType
from app.ontology.gateway import OntologyGateway


class OntologyCapability:
    """Public, read-only Ontology surface available to AgentScope."""

    def __init__(self, gateway: OntologyGateway):
        self._gateway = gateway

    async def search_objects(
        self,
        query: str,
        *,
        object_types: set[ObjectType] | None,
        principal: Principal,
    ) -> dict:
        objects = await self._gateway.search_objects(
            query,
            object_types=object_types,
            principal=principal,
        )
        return {"objects": [item.model_dump(mode="json") for item in objects]}

    async def get_object(self, object_id: str, *, principal: Principal) -> dict:
        item = await self._gateway.get_object(object_id, principal=principal)
        return {"object": item.model_dump(mode="json")}

    async def get_object_context(
        self,
        object_id: str,
        *,
        valid_on: date | None,
        principal: Principal,
    ) -> dict:
        item = await self._gateway.get_object(object_id, principal=principal)
        links = await self._gateway.list_links(
            object_id,
            valid_on=valid_on,
            principal=principal,
        )
        related_object_ids = sorted(
            {
                endpoint_id
                for link in links
                for endpoint_id in (link.source_object_id, link.target_object_id)
                if endpoint_id != item.object_id
            }
        )
        related_objects = [
            await self._gateway.get_object(related_id, principal=principal)
            for related_id in related_object_ids
        ]
        bindings = await self._gateway.get_dimension_bindings(
            {object_id, *related_object_ids},
            principal=principal,
        )
        return {
            "objects": [
                item.model_dump(mode="json"),
                *(related.model_dump(mode="json") for related in related_objects),
            ],
            "links": [link.model_dump(mode="json") for link in links],
            "dimension_bindings": [binding.model_dump(mode="json") for binding in bindings],
        }

    async def get_related_events(
        self,
        object_id: str,
        *,
        start_date: date,
        end_date: date,
        principal: Principal,
    ) -> dict:
        events = await self._gateway.list_events(
            object_id,
            start_date=start_date,
            end_date=end_date,
            principal=principal,
        )
        return {"events": [event.model_dump(mode="json") for event in events]}
