"""Feedback template: users write to the bot, the owner receives and answers in the bot."""

from __future__ import annotations

from ebuilder.presentation.telegram.templates.feedback.handlers import build_router

CODE = "feedback"

__all__ = ["CODE", "build_router"]
