from .base import Board


def get(cfg: dict) -> Board:
    if cfg["board"]["type"] == "feishu":
        from .feishu import FeishuBoard
        return FeishuBoard(cfg)
    raise RuntimeError(f"还没有这种看板的适配器：{cfg['board']['type']}")
