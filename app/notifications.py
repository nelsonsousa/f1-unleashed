"""Notifications."""

import logging

logger = logging.getLogger(__name__)


def send_notification(
    title: str,
    message: str,
    priority: str = "default",
    tags: str = "formula1",
) -> bool:
    """Send notification."""
    import requests

    from app import settings
    webhook_url = (settings.get("ntfy.webhookUrl") or "").strip()
    if not webhook_url:
        return False
    if not webhook_url.lower().startswith(("http://", "https://")):
        webhook_url = f"https://{webhook_url}"

    try:
        if "ntfy.sh" in webhook_url or "ntfy." in webhook_url:
            headers = {"Title": title, "Priority": priority, "Tags": tags}
            response = requests.post(webhook_url, data=message, headers=headers, timeout=10)
        elif "discord.com/api/webhooks" in webhook_url:
            payload = {"content": f"**{title}**\n\n{message}"}
            response = requests.post(webhook_url, json=payload, timeout=10)
        elif "hooks.slack.com" in webhook_url:
            payload = {"text": f"*{title}*\n\n{message}"}
            response = requests.post(webhook_url, json=payload, timeout=10)
        else:
            payload = {"title": title, "message": message}
            response = requests.post(webhook_url, json=payload, timeout=10)

        response.raise_for_status()
        logger.info(f"Notification sent: {title}")
        return True
    except Exception as e:
        logger.error(f"Failed to send notification: {type(e).__name__}")
        return False
