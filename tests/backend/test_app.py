"""backend/api/app.py lifespan entegrasyonu — register_all_tools()/set_engine() kablolaması."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.api import app as app_module


async def _noop_idle_watcher() -> None:
    return None


@pytest.mark.asyncio
async def test_lifespan_registers_tools_and_wires_engine_into_swarm_tools():
    mock_engine = MagicMock()
    mock_engine.close = AsyncMock()

    with patch("backend.api.app.init_db", new=AsyncMock()), \
         patch("backend.api.app.SwarmEngine", return_value=mock_engine), \
         patch("backend.api.app.register_all_tools") as mock_register_all, \
         patch("backend.api.app.swarm_tools.set_engine") as mock_set_engine, \
         patch("backend.api.app.idle_watcher", new=_noop_idle_watcher):
        async with app_module.lifespan(app_module.app):
            mock_register_all.assert_called_once()
            mock_set_engine.assert_called_once_with(mock_engine)
            assert app_module.engine is mock_engine
