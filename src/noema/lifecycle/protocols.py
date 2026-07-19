from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol, runtime_checkable

from noema.lifecycle.events import ModelEvent
from noema.lifecycle.models import (
    ModelDescriptor,
    ModelOperation,
    ProviderDescriptor,
    ProviderStatus,
)

ModelEventCallback = Callable[[ModelEvent], None]


@runtime_checkable
class ModelProviderBase(Protocol):
    def descriptor(self) -> ProviderDescriptor:
        raise NotImplementedError


@runtime_checkable
class ProviderStatusReporter(ModelProviderBase, Protocol):
    def provider_status(self) -> ProviderStatus:
        raise NotImplementedError


@runtime_checkable
class ModelInventory(ModelProviderBase, Protocol):
    def list_installed(self) -> Sequence[ModelDescriptor]:
        raise NotImplementedError


@runtime_checkable
class ModelCatalog(ModelProviderBase, Protocol):
    def list_available(self) -> Sequence[ModelDescriptor]:
        raise NotImplementedError


@runtime_checkable
class ModelInspector(ModelProviderBase, Protocol):
    def inspect_model(self, model_id: str) -> ModelDescriptor:
        raise NotImplementedError


@runtime_checkable
class ModelInstaller(ModelProviderBase, Protocol):
    def install_model(
        self,
        model_id: str,
        *,
        on_event: ModelEventCallback | None = None,
    ) -> ModelOperation:
        raise NotImplementedError


@runtime_checkable
class ModelRemover(ModelProviderBase, Protocol):
    def remove_model(
        self,
        model_id: str,
        *,
        on_event: ModelEventCallback | None = None,
    ) -> ModelOperation:
        raise NotImplementedError
