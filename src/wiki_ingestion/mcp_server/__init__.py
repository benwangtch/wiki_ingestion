"""MCP surface for the wiki. Import ``build_server`` to embed it elsewhere."""

__all__ = ["build_server"]


def __getattr__(name: str):  # lazy so importing the package never needs `mcp`
    if name == "build_server":
        from .server import build_server

        return build_server
    raise AttributeError(name)
