"""Windows event-loop factory for uvicorn.

Psycopg's async mode cannot run on the ProactorEventLoop that uvicorn
selects by default on win32. Run uvicorn with
``--loop tianji_ops_agent.asyncio_windows:selector_loop_factory`` to
select a selector-based loop on Windows.

uvicorn passes a custom ``--loop module:attribute`` straight to
``asyncio.run(loop_factory=...)``, which calls it with no arguments and
expects an event-loop instance back.
"""

from __future__ import annotations

import asyncio
import selectors


def selector_loop_factory(
    use_subprocess: bool = False,
) -> asyncio.AbstractEventLoop:
    """Return a new ``asyncio.SelectorEventLoop`` instance.

    ``SelectSelector`` is what psycopg's async mode recommends on Windows.
    """
    return asyncio.SelectorEventLoop(selectors.SelectSelector())
