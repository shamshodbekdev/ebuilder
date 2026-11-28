"""Referral template: invite links, a leaderboard and owner statistics."""

from __future__ import annotations

from ebuilder.presentation.telegram.templates.referral.handlers import build_router

CODE = "referral"

__all__ = ["CODE", "build_router"]
