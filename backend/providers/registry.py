"""Extensible registry of LLM provider adapters."""

from __future__ import annotations

from typing import Dict, List

from backend.providers.base import BaseProviderAdapter
from backend.providers.gemini import GeminiAdapter
from backend.providers.groq import GroqAdapter


class ProviderRegistry:
    def __init__(self) -> None:
        self._adapters: Dict[str, BaseProviderAdapter] = {}

    def register(self, adapter: BaseProviderAdapter) -> None:
        self._adapters[adapter.name] = adapter

    def get(self, name: str) -> BaseProviderAdapter:
        if name not in self._adapters:
            raise KeyError(f"Provider '{name}' is not registered.")
        return self._adapters[name]

    def list_names(self) -> List[str]:
        return list(self._adapters.keys())

    def all(self) -> List[BaseProviderAdapter]:
        return list(self._adapters.values())


provider_registry = ProviderRegistry()
provider_registry.register(GeminiAdapter())
provider_registry.register(GroqAdapter())
