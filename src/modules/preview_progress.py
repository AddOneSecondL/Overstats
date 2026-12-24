"""Per-request progress for streamed browser previews."""
from contextvars import ContextVar

_sink = ContextVar("preview_progress", default=None)


def report(stage, step=1):
    sink = _sink.get()
    if sink is not None:
        sink({"stage": stage, "step": step})


async def track(coro, sink, history=None):
    from .preview_history import namespace, request_generation, generation
    version = request_generation.set(generation())
    binding = namespace.set(history)
    token = _sink.set(sink)
    try:
        report("等待查询队列")
        return await coro
    finally:
        _sink.reset(token)
        namespace.reset(binding)
        request_generation.reset(version)
