"""Tenant bot templates: each template is an Aiogram ``Router`` factory keyed by template code.

A template's handlers receive ``tenant: TenantBot`` in their data (passed by ``TenantRuntime``),
and resolve use cases through Dishka (``FromDishka[...]``). Templates are registered in
``registry.py``.
"""
