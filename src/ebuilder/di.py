"""Dependency-injection composition root.

This is the only module that names concrete infrastructure classes. Each process (API, worker,
HUMO listener) builds its container from the providers it needs, so a process never initialises
resources it does not use.
"""

from __future__ import annotations

from dishka import AsyncContainer, Provider, Scope, from_context, make_async_container

from ebuilder.config import Settings


class ConfigProvider(Provider):
    """Exposes the immutable ``Settings`` passed in when the container is created."""

    settings = from_context(provides=Settings, scope=Scope.APP)


def build_container(settings: Settings, *providers: Provider) -> AsyncContainer:
    """Create the application container.

    Extra providers can be passed in so tests and individual entrypoints can swap or extend
    bindings without changing this module.
    """
    return make_async_container(
        ConfigProvider(),
        *providers,
        context={Settings: settings},
    )
