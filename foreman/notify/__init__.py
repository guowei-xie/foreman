from .base import Note, Notifier


def get(cfg: dict, board=None) -> Notifier:
    if cfg["notify"]["type"] == "feishu_webhook":
        from .feishu_webhook import FeishuWebhook
        return FeishuWebhook(board)
    raise RuntimeError(f"还没有这种通知方式：{cfg['notify']['type']}")
