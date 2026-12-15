from .auth import identifier


class Events:
    def __init__(self, messaging):
        self.messaging = messaging

    def subscribe(self, caller, event_type):
        identifier(event_type)
        with self.messaging.db.connect(write=True) as conn:
            conn.execute("INSERT OR IGNORE INTO subscriptions VALUES (?, ?)", (event_type, caller))
        return {"event_type": event_type, "subscribed": True}

    def publish(self, caller, event_type, payload):
        identifier(event_type)

        def subscribers(conn):
            return conn.execute(
                "SELECT agent_id FROM subscriptions WHERE event_type=? AND agent_id<>?",
                (event_type, caller),
            )

        return self.messaging.send(caller, "event", payload=payload, event_type=event_type,
                                   event_recipients=subscribers)
