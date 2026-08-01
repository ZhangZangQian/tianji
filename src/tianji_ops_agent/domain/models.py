from pydantic import BaseModel, ConfigDict


class DomainModel(BaseModel):
    """Base type for immutable domain values."""

    model_config = ConfigDict(frozen=True)


class Actor(DomainModel):
    id: str
    organization_id: str
    roles: frozenset[str] = frozenset()


class Scope(DomainModel):
    organization_id: str
    environment: str | None = None
    cluster: str | None = None
    namespaces: tuple[str, ...] = ()
