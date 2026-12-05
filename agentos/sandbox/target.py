"""`SuiteTarget` backed by the Sandbox Broker (TEAM.md I7): what one test run may ask the control plane."""

from __future__ import annotations

from agentos.sandbox.broker import SandboxBroker, ToolBundle, ToolHandle


class BrokerSuiteTarget:
    """Starts the tool, resets staging and reports staging change counts for one session.

    `via_host=True` uses the dev relay URL (harness on the host); the per-session setup (I14) uses the
    in-network URL.
    """

    def __init__(self, broker: SandboxBroker, session: str, *, via_host: bool = False) -> None:
        self._broker = broker
        self._session = session
        self._via_host = via_host
        self.handle: ToolHandle | None = None

    async def start(self, bundle: ToolBundle) -> str:
        self.handle = await self._broker.start_tool(self._session, bundle)
        url = self.handle.host_url if self._via_host else self.handle.url
        if url is None:
            raise RuntimeError("via_host needs a broker with expose_on_host=True")
        return url

    async def stop(self) -> None:
        if self.handle is not None:
            await self._broker.stop_tool(self.handle)
            self.handle = None

    async def reset_staging(self) -> None:
        await self._broker.reset_staging(self._session)

    async def staging_changes(self) -> dict[str, int] | None:
        return await self._broker.staging_changes(self._session)
