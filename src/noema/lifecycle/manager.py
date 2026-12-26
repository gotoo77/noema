from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from noema.lifecycle.diagnostics import DiagnosticReporter, DiagnosticSnapshot
from noema.lifecycle.models import (
    ModelDescriptor,
    ModelError,
    ModelOperation,
    ModelOperationStatus,
    ProviderDescriptor,
    ProviderStatus,
    ProviderStatusState,
)
from noema.lifecycle.protocols import (
    ModelCatalog,
    ModelEventCallback,
    ModelInspector,
    ModelInstaller,
    ModelInventory,
    ModelProviderBase,
    ModelRemover,
    ProviderStatusReporter,
)


class ModelManager:
    def __init__(self, providers: Sequence[ModelProviderBase] = ()) -> None:
        self._providers: dict[str, ModelProviderBase] = {}
        for provider in providers:
            self.register(provider)

    def register(self, provider: ModelProviderBase) -> None:
        self._providers[provider.descriptor().id] = provider

    def providers(self) -> list[ProviderDescriptor]:
        return [provider.descriptor() for provider in self._providers.values()]

    def provider_status(self, provider_id: str) -> ProviderStatus:
        provider = self.provider(provider_id)
        descriptor = provider.descriptor()
        if isinstance(provider, ProviderStatusReporter):
            try:
                return provider.provider_status()
            except Exception as exc:
                return ProviderStatus(
                    provider_id=descriptor.id,
                    state=ProviderStatusState.UNKNOWN,
                    message="Provider status unavailable.",
                    error=ModelError(
                        code="provider_exception",
                        user_message="Provider status unavailable.",
                        technical_detail=repr(exc),
                        retryable=False,
                        cause=exc.__class__.__name__,
                    ),
                )
        state = ProviderStatusState.RUNNING if descriptor.available else ProviderStatusState.UNKNOWN
        return ProviderStatus(
            provider_id=descriptor.id,
            state=state,
            message=descriptor.status_message,
        )

    def provider(self, provider_id: str) -> ModelProviderBase:
        try:
            return self._providers[provider_id]
        except KeyError as exc:
            raise ValueError(f"Unknown model provider: {provider_id}") from exc

    def diagnostic_snapshot(self, provider_id: str) -> DiagnosticSnapshot | None:
        """Return None when no usable diagnostic is available.

        This covers an unsupported diagnostic facet, an invalid diagnostic
        configuration, or a provider observation failure. None never means
        that the provider is healthy or that the observed state is empty.
        """
        provider = self.provider(provider_id)
        if isinstance(provider, DiagnosticReporter):
            try:
                return provider.diagnostic_snapshot()
            except Exception:
                return None
        return None

    def list_installed(self, provider_id: str) -> list[ModelDescriptor]:
        provider = self.provider(provider_id)
        if not isinstance(provider, ModelInventory):
            raise ValueError(f"Provider {provider_id} does not support model inventory.")
        return list(provider.list_installed())

    def list_available(self, provider_id: str) -> list[ModelDescriptor]:
        provider = self.provider(provider_id)
        if not isinstance(provider, ModelCatalog):
            raise ValueError(f"Provider {provider_id} does not support model catalog.")
        return list(provider.list_available())

    def inspect_model(self, provider_id: str, model_id: str) -> ModelDescriptor | None:
        provider = self.provider(provider_id)
        if not isinstance(provider, ModelInspector):
            return None
        return provider.inspect_model(model_id)

    def install_model(
        self,
        provider_id: str,
        model_id: str,
        *,
        on_event: ModelEventCallback | None = None,
    ) -> ModelOperation:
        provider = self.provider(provider_id)
        if not isinstance(provider, ModelInstaller):
            return self._unsupported_operation(provider.descriptor(), model_id, "install")
        return self._run_operation(
            provider.descriptor(),
            model_id,
            "install",
            lambda: provider.install_model(model_id, on_event=on_event),
        )

    def remove_model(
        self,
        provider_id: str,
        model_id: str,
        *,
        on_event: ModelEventCallback | None = None,
    ) -> ModelOperation:
        provider = self.provider(provider_id)
        if not isinstance(provider, ModelRemover):
            return self._unsupported_operation(provider.descriptor(), model_id, "remove")
        return self._run_operation(
            provider.descriptor(),
            model_id,
            "remove",
            lambda: provider.remove_model(model_id, on_event=on_event),
        )

    def _run_operation(
        self,
        provider: ProviderDescriptor,
        model_id: str,
        action: str,
        operation: CallableOperation,
    ) -> ModelOperation:
        try:
            return operation()
        except Exception as exc:
            return ModelOperation(
                provider_id=provider.id,
                model_id=model_id,
                action=action,
                status=ModelOperationStatus.FAILED,
                error=ModelError(
                    code="provider_exception",
                    user_message=f"{provider.name} failed during model {action}.",
                    technical_detail=repr(exc),
                    retryable=False,
                    cause=exc.__class__.__name__,
                ),
                ended_at=datetime.now(UTC),
            )

    def _unsupported_operation(
        self,
        provider: ProviderDescriptor,
        model_id: str,
        action: str,
    ) -> ModelOperation:
        return ModelOperation(
            provider_id=provider.id,
            model_id=model_id,
            action=action,
            status=ModelOperationStatus.FAILED,
            error=ModelError(
                code="unsupported_operation",
                user_message=f"{provider.name} does not support model {action}.",
                retryable=False,
            ),
            ended_at=datetime.now(UTC),
        )


CallableOperation = Callable[[], ModelOperation]
