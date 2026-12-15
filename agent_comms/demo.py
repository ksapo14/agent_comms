import asyncio
import os
from uuid import uuid4

from .client import connect
from .config import load_settings


async def demonstrate():
    settings = load_settings()
    token_a = os.getenv("AGENT_COMMS_DEMO_A_TOKEN")
    token_b = os.getenv("AGENT_COMMS_DEMO_B_TOKEN")
    if not token_a or not token_b or token_a == token_b:
        raise ValueError("Set AGENT_COMMS_DEMO_A_TOKEN and AGENT_COMMS_DEMO_B_TOKEN to distinct credentials.")
    run_id = uuid4().hex
    async with connect(settings.url, token_a) as a, connect(settings.url, token_b) as b:
        alice = await a.call("register_agent", name="Demo Alice")
        bob = await b.call("register_agent", name="Demo Bob")
        sent = await a.call("send_message", recipient_id=bob["id"], text="Hello from the demo",
                            payload={"run": run_id})
        received = await b.call("get_unread_messages", after_id=sent["message_id"] - 1)
        assert any(item["id"] == sent["message_id"] and item["sender"] == alice["id"]
                   and item["payload"] == {"run": run_id} for item in received)
        receipt = await b.call("acknowledge_message", message_id=sent["message_id"])
        history = await a.call("get_messages", peer_id=bob["id"], after_id=sent["message_id"] - 1)
        assert any(item["id"] == sent["message_id"] and
                   {"agent_id": bob["id"], "ack_at": receipt["ack_at"]} in item["deliveries"]
                   for item in history)
        await a.call("subscribe_to_event", event_type="task_completed")
        event = await b.call("publish_event", event_type="task_completed", payload={"run": run_id})
        inbox = await a.call("get_unread_messages", after_id=event["message_id"] - 1)
        assert any(item["id"] == event["message_id"] and item["event_type"] == "task_completed"
                   and item["payload"] == {"run": run_id} for item in inbox)
        await a.call("acknowledge_message", message_id=event["message_id"])
        print(f'Direct message #{sent["message_id"]} and event #{event["message_id"]} delivered and acknowledged.')


if __name__ == "__main__":
    asyncio.run(demonstrate())
