"""Bilingual message catalog and locale helpers."""

from tianji_ops_agent.i18n.catalog import translate
from tianji_ops_agent.i18n.locale import normalize_locale

tr = translate

__all__ = ["normalize_locale", "tr", "translate"]
