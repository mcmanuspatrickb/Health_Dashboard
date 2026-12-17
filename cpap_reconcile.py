"""Compare inventories without modifying storage or silently replacing records."""
def reconcile(existing, incoming):
    def index(rows):
        result = {}
        for row in rows:
            key = tuple(row[k] for k in ("device_key", "recording_date", "session"))
            if key in result:
                raise ValueError("Duplicate session identity")
            result[key] = row
        return result
    old = index(existing)
    new = index(incoming)
    result = {"new": [], "unchanged": [], "completed": [], "conflict": [], "incomplete": []}
    for key, row in new.items():
        prior = old.get(key)
        if prior is None:
            status = "new" if row["complete"] else "incomplete"
        elif any(prior.get(k) and row.get(k) and prior[k] != row[k]
                 for k in ("event_hash", "signal_hash")):
            status = "conflict"
        elif prior == row:
            status = "unchanged"
        elif row["complete"] and not prior["complete"]:
            status = "completed"
        else:
            status = "incomplete"
        result[status].append(row)
    return result
