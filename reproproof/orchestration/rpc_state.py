"""Per-request completion semantics of Pi 1.5.2."""


class Lifecycle:
    def __init__(self, request):
        self.request = request
        self.accepted = self.settled = self.handled = False

    def consume(self, event):
        if event.get("type") == "response" and event.get("id") == self.request:
            if not event.get("success"):
                raise ValueError(
                    "Pi rejected prompt: " + str(event.get("error", ""))[:160]
                )
            self.accepted = True
            self.handled = (event.get("data") or {}).get("disposition") == "handled"
        elif event.get("type") == "agent_settled":
            self.settled = True
        return self.accepted and (self.handled or self.settled)
