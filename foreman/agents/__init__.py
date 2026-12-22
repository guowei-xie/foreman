from .base import Agent, Caps, LocalSession, Reply


def get(cfg: dict) -> Agent:
    if cfg["agent"] == "claude":
        from .claude import Claude
        return Claude(cfg)
    raise RuntimeError(f"还没有这个 Agent 的适配器：{cfg['agent']}")
